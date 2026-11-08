"""Recommend a cache-friendlier prompt structure for each template, from its miss causes.

One rule per content cause (the other causes have no structural fix):

- ``dynamic_field`` → ``move_dynamic_field_late``: the lines of a message that vary
  across the template move to the start of the final user message.
- ``retrieval_placement`` → ``move_retrieved_content_late``: the same move for the
  retrieved block, plus a heading line ending in ``:`` directly above it.
- ``schema_ordering`` → ``canonical_tool_order``: tools sorted by name, JSON keys sorted.
- ``template_variant`` → ``consolidate_template_variants``: advice only. Picking one
  version changes the prompt's content, so it is reported and never applied.

The varying lines are found the way the classifier finds them: the text every
request in the template shares at the start and end of the message is fixed, and
whatever lies between, widened to whole lines, moves. The final user message is
the one part of a prompt that is expected to change, so moving text there keeps
everything before it reusable.

This module emits plans and restructured *copies* of the logged requests for
re-simulation. It never writes over user code, templates, or input records.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from cachelens.classify import GroupSpan, group_span_of
from cachelens.records import RequestRecord
from cachelens.result import Miss, PlanStep, Recommendation, RestructureRule

EXAMPLE_CHARS = 60
_MOVE_RULES: dict[str, RestructureRule] = {
    "dynamic_field": "move_dynamic_field_late",
    "retrieval_placement": "move_retrieved_content_late",
}


@dataclass(frozen=True)
class Restructuring:
    steps: dict[str, list[PlanStep]]  # template id → steps; templates with no steps omitted
    records: tuple[RequestRecord, ...]  # restructured copies, in input order


def _text(record: RequestRecord, index: int) -> str | None:
    if index >= len(record.messages):
        return None
    content = record.messages[index].get("content")
    return content if isinstance(content, str) else None


def _varying_lines(content: str, span: GroupSpan) -> tuple[int, int] | None:
    """The whole lines of ``content`` that hold its varying span, or None if nothing varies."""
    start, end = span.prefix, len(content) - span.suffix
    if start >= end:
        return None
    line_start = content.rfind("\n", 0, start) + 1
    line_end = content.find("\n", end - 1)
    line_end = len(content) if line_end < 0 else line_end
    if line_start > 0:  # a heading such as "Relevant documents:" travels with its block
        heading_start = content.rfind("\n", 0, line_start - 1) + 1
        if content[heading_start : line_start - 1].rstrip().endswith(":"):
            line_start = heading_start
    return line_start, line_end


def _cut(content: str, start: int, end: int) -> str:
    """``content`` without ``[start, end)``.

    When text is left on both sides they are joined with one paragraph break, a fixed
    one: whether a varying value happens to end in a newline mustn't change the text
    that stays behind. When only one side has text, it is kept exactly as it was, so
    shared blank lines at the edge of a message aren't lost.
    """
    before, after = content[:start], content[end:]
    head, tail = before.rstrip("\n"), after.lstrip("\n")
    if head and tail:
        return f"{head}\n\n{tail}"
    return before if head else after


def _canonical_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def name(tool: dict[str, Any]) -> str:
        return str(tool.get("function", tool).get("name", ""))

    return [json.loads(json.dumps(t, sort_keys=True)) for t in sorted(tools, key=name)]


def _same(a: Any, b: Any) -> bool:
    """Equal including key order, which ``==`` on dicts ignores."""
    return json.dumps(a) == json.dumps(b)


def _excerpt(text: str) -> str:
    """The first line of ``text`` that isn't a heading, shortened for display."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.rstrip().endswith(":")]
    line = lines[0].strip() if lines else text.strip()
    return line if len(line) <= EXAMPLE_CHARS else line[: EXAMPLE_CHARS - 1] + "…"


_HISTORY_NOTE: dict[str, str] = {
    "consolidate_template_variants": (
        "come in several versions each, but each is an assistant turn. In a conversation "
        "that grows by one turn per call the versions are most likely that growth, so there "
        "is nothing to consolidate."
    ),
    "move_dynamic_field_late": (
        "vary per request but follow an assistant turn; moving them would rewrite the "
        "conversation history."
    ),
    "move_retrieved_content_late": (
        "look like retrieved content but follow an assistant turn; moving them would rewrite "
        "the conversation history."
    ),
}


def _collapse_history(steps: list[PlanStep], history: set[int]) -> list[PlanStep]:
    """One note per rule for unapplied steps on messages that follow an assistant turn.

    A conversation that grows by one turn per call differs at a new assistant message
    every time, so a long log would otherwise produce one near-identical step per
    turn. A lone step, an applied step, and a step before any assistant turn are kept
    exactly as they were.
    """
    groups: dict[str, list[PlanStep]] = defaultdict(list)
    for step in steps:
        if not step.applied and step.message_index in history:
            groups[step.rule].append(step)
    merged = {}
    for rule, group in groups.items():
        if len(group) > 1:
            indices = sorted(s.message_index for s in group if s.message_index is not None)
            merged[rule] = group[0].model_copy(update={
                "message_index": indices[0],
                "detail": f"Messages {', '.join(map(str, indices))} ({len(indices)} in all) "
                f"{_HISTORY_NOTE[rule]} Left as they are.",
            })  # fmt: skip
    out, placed = [], set()
    for step in steps:
        rule = step.rule
        if rule in merged and not step.applied and step.message_index in history:
            if rule not in placed:
                out.append(merged[rule])
                placed.add(rule)
        else:
            out.append(step)
    return out


def _first_assistant(record: RequestRecord) -> int:
    """Index of the first assistant turn, or the message count if there is none."""
    for i, message in enumerate(record.messages):
        if message.get("role") == "assistant":
            return i
    return len(record.messages)


class _TemplatePlanner:
    """Steps for one template, and how to apply them to each of its requests."""

    def __init__(self, records: Sequence[RequestRecord], misses: Sequence[Miss]) -> None:
        self.records = records
        self.moves: dict[int, RestructureRule] = {}  # message index → move rule
        self.tools = False
        self.variant_messages: set[int] = set()
        lost: dict[tuple[int, str], int] = Counter()
        for miss in misses:
            label, facts = miss.cause.label, miss.cause.evidence.facts
            if label == "schema_ordering":
                self.tools = True
            elif label in _MOVE_RULES:
                lost[int(facts["message_index"]), label] += miss.tokens_lost
            elif label == "template_variant":
                self.variant_messages.add(int(facts["message_index"]))
        for (index, label), _ in sorted(lost.items(), key=lambda kv: (kv[0][0], -kv[1])):
            self.moves.setdefault(index, _MOVE_RULES[label])  # the cause that lost the most
        self.spans = {i: self._span(i) for i in {*self.moves, *self.variant_messages}}
        first = min((_first_assistant(r) for r in records), default=0)
        self.history = {i for i in self.moves if i >= first}  # at or after an assistant turn
        self.history_variants = {i for i in self.variant_messages if self._is_generated(i)}

    def _is_generated(self, index: int) -> bool:
        """Whether message ``index`` is an assistant message in every record that has it.

        Versions of text the model wrote are what a conversation growing by one turn per
        call produces. Versions of anything else, such as a user instruction after a fixed
        few-shot assistant turn, or a message that is the first turn in some requests, are
        real template variants and keep their consolidation advice.
        """
        roles = {r.messages[index].get("role") for r in self.records if index < len(r.messages)}
        return roles == {"assistant"}

    def _span(self, index: int) -> GroupSpan | None:
        present = [t for r in self.records if (t := _text(r, index)) is not None]
        return group_span_of(present) if present else None

    def apply(self, record: RequestRecord) -> tuple[RequestRecord, set[int]]:
        """A restructured copy of ``record``, and which moves changed it."""
        messages, moved, blocks = record.messages, set(), []
        final = len(messages) - 1
        if messages and messages[final].get("role") == "user" and _text(record, final) is not None:
            messages = [dict(m) for m in messages]
            for index in sorted(self.moves):
                content, span = _text(record, index), self.spans[index]
                if index >= final or index >= _first_assistant(record):
                    continue  # never rewrite conversation history
                if content is None or span is None:
                    continue
                lines = _varying_lines(content, span)
                if lines is None:
                    continue
                blocks.append(content[lines[0] : lines[1]])
                messages[index]["content"] = _cut(content, *lines)
                moved.add(index)
            if blocks:
                messages[final]["content"] = "\n\n".join([*blocks, messages[final]["content"]])
        tools = record.tools
        if self.tools and tools:
            tools = _canonical_tools(tools)
        if not moved and _same(tools, record.tools):
            return record, moved
        return replace(record, messages=messages if moved else record.messages, tools=tools), moved

    def steps(self, moved: Counter[int], changed_tools: bool) -> list[PlanStep]:
        steps = []
        if self.tools:
            variants = len({json.dumps(r.tools) for r in self.records})
            steps.append(PlanStep(
                rule="canonical_tool_order", cause="schema_ordering", applied=changed_tools,
                message_index=None,
                detail="Serialize the tools in one fixed order: sort them by name and sort "
                f"their JSON keys. This template sent them {variants} different ways.",
            ))  # fmt: skip
        for index, rule in sorted(self.moves.items()):
            steps.append(self._move_step(index, rule, moved[index]))
        for index in sorted(self.variant_messages):
            span = self.spans[index]
            versions = len(span.values) if span else 0
            top = span.values.most_common(1)[0][1] if span else 0
            steps.append(PlanStep(
                rule="consolidate_template_variants", cause="template_variant", applied=False,
                message_index=index,
                detail=f"Message {index} comes in {versions} versions, and each is cached "
                f"separately. Consolidate on one (the most common covers {top} of "
                f"{len(self.records)} requests). Not applied: changing the text could change "
                "the model's answers.",
            ))  # fmt: skip
        return _collapse_history(steps, self.history | self.history_variants)

    def _move_step(self, index: int, rule: RestructureRule, moved: int) -> PlanStep:
        example = ""
        for record in self.records:
            content, span = _text(record, index), self.spans[index]
            if content is not None and span is not None:
                lines = _varying_lines(content, span)
                if lines:
                    example = f' (e.g. "{_excerpt(content[lines[0] : lines[1]])}")'
                    break
        what = "text that changes per request" if rule == "move_dynamic_field_late" else (
            "retrieved content")  # fmt: skip
        detail = (
            f"Move the {what} in message {index}{example} to the start of the final user "
            "message, so everything before it stays the same across requests."
        )
        if index in self.history:
            detail += (
                f" Requests where message {index} comes after an assistant turn are left "
                "as they are: moving it would rewrite the conversation history."
            )
        elif not moved:
            detail += " Not applied: no request here ends with a plain-text user message."
        cause = "dynamic_field" if rule == "move_dynamic_field_late" else "retrieval_placement"
        return PlanStep(rule=rule, cause=cause, applied=moved > 0, message_index=index,
                        detail=detail)  # fmt: skip


def restructure(
    records: Sequence[RequestRecord], template_ids: Sequence[str], misses: Sequence[Miss]
) -> Restructuring:
    """Plan steps per template and apply them to copies of ``records``.

    ``template_ids[i]`` is the template of ``records[i]``. Templates whose misses have
    no content cause get no steps, and their records come back unchanged.

    Like the classifier, plans are made per (template, model): the cache keys blocks
    by model, and another model's prompts mustn't widen the span that moves. When a
    template spans several models, each model keeps its own steps, labeled with the
    model, because what applies (and the counts in the advice) can differ between them.
    """
    model_of = {r.request_id: r.model for r in records}
    misses_by_scope: dict[tuple[str, str], list[Miss]] = defaultdict(list)
    for miss in misses:
        misses_by_scope[miss.template_id, model_of[miss.request_id]].append(miss)
    members: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, template_id in enumerate(template_ids):
        members[template_id, records[i].model].append(i)

    models_in: dict[str, int] = Counter(template_id for template_id, _ in members)
    out = list(records)
    merged: dict[str, dict[tuple[str, int | None, str], PlanStep]] = defaultdict(dict)
    for scope in sorted(members):
        indices = members[scope]
        planner = _TemplatePlanner([records[i] for i in indices], misses_by_scope[scope])
        moved: Counter[int] = Counter()
        changed_tools = False
        for i in indices:
            out[i], moved_here = planner.apply(records[i])
            moved.update(moved_here)
            changed_tools |= not _same(out[i].tools, records[i].tools)
        template_steps = merged[scope[0]]
        several = models_in[scope[0]] > 1
        for step in planner.steps(moved, changed_tools):
            if several:  # what applies can differ by model, so each model keeps its own step
                step = step.model_copy(update={"detail": f"For model {scope[1]}: {step.detail}"})
            template_steps[step.rule, step.message_index, scope[1] if several else ""] = step
    steps = {
        tid: sorted(by_key.values(), key=_step_order)
        for tid, by_key in sorted(merged.items())
        if by_key
    }
    return Restructuring(steps, tuple(out))


def _step_order(step: PlanStep) -> tuple[int, int]:
    """Tool steps, then moves, then advice; each by message index."""
    rank = {"canonical_tool_order": 0, "consolidate_template_variants": 2}.get(step.rule, 1)
    return rank, -1 if step.message_index is None else step.message_index


def format_plan(recommendations: Sequence[Recommendation]) -> str:
    """The plan as text for people. The JSON plan is ``AnalysisResult.recommendations``."""
    if not recommendations:
        return "No restructuring recommended: no template lost reuse to its prompt structure.\n"
    lines = ["CacheLens restructuring plan (simulated; CacheLens never edits your files)", ""]
    for rec in recommendations:
        b = rec.before
        lines.append(f"Template {rec.template_id}: {b.request_count} requests, "
                     f"{b.cached_token_share:.1%} of prompt tokens cached (simulated)")  # fmt: skip
        if rec.after is not None:
            lines.append(f"  After: {rec.after.cached_token_share:.1%} cached (simulated)")
        for n, step in enumerate(rec.steps, start=1):
            lines.append(f"  {n}. [{step.rule}] {step.detail}")
        lines.append("")
    return "\n".join(lines)
