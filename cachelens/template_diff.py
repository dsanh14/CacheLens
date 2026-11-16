"""Optional Jinja template diff (CAC-28): map the plan's moves onto the user's template.

The restructurer (``restructure.py``) works on logged requests. This module takes the
Jinja template that produced one of those messages and proposes a reordered *copy*
of it: the template lines that render the text the plan moves go to the end of the
template, after the static text, so everything before them stays reusable.

The mapping is established against the logged message, not against a guess:

1. The template is parsed with Jinja's own parser. Only literal text and simple
   ``{{ variable }}`` nodes are supported; any other construct is a fallback.
2. The literal text is matched, in order, against the actual message content of
   every request in the template group. Each literal must occur exactly once past
   the previous one, so the text between two literals is provably one variable's
   value. The first and last literals are anchored to the message's start and end.
3. The text the plan found to vary must lie inside exactly one variable's value,
   in every request. That variable's template line (plus a heading line ending in
   ``:`` above it, like the restructurer) is what moves.
4. Structural checks only: the original template, rendered with the request's
   extracted values, must reproduce the logged message exactly; the proposed
   template must still be only literal text and the same ``{{ variable }}`` set
   (a move can leave a comment's body behind as live code), and, rendered with
   sentinel values and with the real ones, must contain the same non-blank lines
   in a new order. None of this is evidence of behavioral equivalence; that comes
   only from the Verify agreement check.

When any step cannot be proven, the outcome carries the reason and the plan stands.
The module never writes a file; the CLI writes the proposal to a separate path.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from jinja2 import StrictUndefined, TemplateError, TemplateSyntaxError, nodes
from jinja2.sandbox import SandboxedEnvironment

from cachelens.classify import group_span_of
from cachelens.records import RequestRecord
from cachelens.result import Recommendation, RestructureRule

MOVE_RULES: frozenset[str] = frozenset({"move_dynamic_field_late", "move_retrieved_content_late"})
EXCERPT_CHARS = 40


@dataclass(frozen=True)
class StepOutcome:
    """What happened to one move step of the plan."""

    template_id: str
    message_index: int
    rule: RestructureRule
    variable: str | None  # the {{ variable }} whose value holds the varying text
    lines: tuple[int, int] | None  # 1-based, inclusive source lines moved to the end
    reason: str | None  # why the plan stands instead; None when mapped


@dataclass(frozen=True)
class TemplateDiff:
    source: str  # the input, untouched
    proposed: str | None  # the reordered template; None when no step could be mapped
    diff: str  # unified diff source -> proposed; "" when proposed is None
    outcomes: tuple[StepOutcome, ...]


@dataclass(frozen=True)
class _Segment:
    kind: Literal["text", "var"]
    value: str  # the literal text, or the variable name
    lineno: int  # source line of a variable; 0 for text


class _Fallback(Exception):
    """The plan stands; ``str(exc)`` says why."""


def _environment(keep_trailing_newline: bool, **options: object) -> SandboxedEnvironment:
    """A Jinja environment for prompt templates, which are plain text, never HTML.

    Autoescaping must stay off: the template has to reproduce the logged message
    byte for byte, and escaping ``<`` or ``&`` in a value would break that. Nothing
    rendered here reaches a browser.

    The environment is sandboxed as a second line of defense. Only templates that
    ``_segments`` accepted are rendered, and those hold nothing but literal text and
    ``{{ variable }}``.
    """
    return SandboxedEnvironment(
        keep_trailing_newline=keep_trailing_newline,
        # Deliberate: see the docstring.
        # nosemgrep: python.jinja2.security.audit.autoescape-disabled-false.incorrect-autoescape-disabled  # noqa: E501
        autoescape=False,
        **options,
    )


def _segments(source: str, *, keep_trailing_newline: bool) -> list[_Segment]:
    """The template as literal text and ``{{ variable }}`` segments, or a fallback."""
    env = _environment(keep_trailing_newline)
    try:
        tree = env.parse(source)
    except TemplateSyntaxError as exc:
        raise _Fallback(f"template does not parse: {exc.message} (line {exc.lineno})") from None
    out: list[_Segment] = []
    seen: set[str] = set()
    source_lines = source.split("\n")
    for node in tree.body:
        if not isinstance(node, nodes.Output):
            kind = type(node).__name__.lower()
            raise _Fallback(f"unsupported {{% {kind} %}} block at line {node.lineno}")
        for child in node.nodes:
            if isinstance(child, nodes.TemplateData):
                if out and out[-1].kind == "text":
                    out[-1] = _Segment("text", out[-1].value + child.data, 0)
                else:
                    out.append(_Segment("text", child.data, 0))
            elif isinstance(child, nodes.Name):
                if child.name in seen:
                    raise _Fallback(f"{{{{ {child.name} }}}} is used more than once")
                if out and out[-1].kind == "var":
                    raise _Fallback(
                        f"{{{{ {out[-1].value} }}}} and {{{{ {child.name} }}}} are adjacent, so "
                        "where one value ends cannot be known"
                    )
                line = source_lines[child.lineno - 1]
                if not re.search(r"\{\{-?\s*" + re.escape(child.name) + r"\s*-?\}\}", line):
                    raise _Fallback(f"{{{{ {child.name} }}}} spans several lines")
                seen.add(child.name)
                out.append(_Segment("var", child.name, child.lineno))
            else:
                raise _Fallback(
                    f"unsupported expression at line {child.lineno}: only {{{{ variable }}}} "
                    "is supported"
                )
    return out


def _excerpt(text: str) -> str:
    text = text.replace("\n", "\\n")
    return text if len(text) <= EXCERPT_CHARS else text[: EXCERPT_CHARS - 1] + "…"


def _locate(
    segments: Sequence[_Segment], content: str, request_id: str
) -> dict[str, tuple[int, int]]:
    """Each variable's ``[start, end)`` in ``content``, proven by the literals around it."""
    values: dict[str, tuple[int, int]] = {}
    pos, pending = 0, None
    last = len(segments) - 1
    for i, seg in enumerate(segments):
        if seg.kind == "var":
            pending = seg.value
            continue
        text = seg.value
        if i == 0:
            idx = 0 if content.startswith(text) else -1
        elif i == last:
            idx = len(content) - len(text) if content.endswith(text) else -1
            idx = idx if idx >= pos else -1
        else:
            idx = content.find(text, pos)
            if idx >= 0 and content.find(text, idx + 1) >= 0:
                raise _Fallback(
                    f'template text "{_excerpt(text)}" occurs more than once in the message '
                    f"of request {request_id}, so the value before it cannot be known"
                )
        if idx < 0:
            where = "at the start of" if i == 0 else "at the end of" if i == last else "in"
            raise _Fallback(
                f'template text "{_excerpt(text)}" not found {where} the message of '
                f"request {request_id}"
            )
        if pending is not None:
            values[pending] = (pos, idx)
            pending = None
        pos = idx + len(text)
    if pending is not None:
        values[pending] = (pos, len(content))
    elif pos != len(content):  # only when the template is a lone literal
        raise _Fallback(f"the message of request {request_id} continues past the template")
    return values


def _render(source: str, values: dict[str, str], *, keep_trailing_newline: bool) -> str:
    env = _environment(keep_trailing_newline, undefined=StrictUndefined)
    return env.from_string(source).render(**values)


def _nonblank(text: str) -> Counter[str]:
    return Counter(_nonblank_lines(text))


def _nonblank_lines(text: str) -> list[str]:
    return [line for line in text.split("\n") if line.strip()]


def _lines_to_move(source_lines: list[str], lineno: int) -> tuple[int, int]:
    """1-based inclusive lines: the variable's line, plus a heading above it ending in ``:``.

    The heading travels only when the variable's line ends its paragraph. If more
    lines follow, the heading introduces them too, and moving it (or leaving it
    behind) would change what the prompt says, so the plan stands.
    """
    if lineno == 1 or not source_lines[lineno - 2].rstrip().endswith(":"):
        return lineno, lineno
    if lineno < len(source_lines) and source_lines[lineno].strip():
        raise _Fallback(
            f"the heading on line {lineno - 1} also introduces the lines after line {lineno}, "
            "so it cannot move with the variable"
        )
    return lineno - 1, lineno


def _reorder(source: str, blocks: Sequence[tuple[int, int]]) -> str:
    """``source`` with the ``blocks`` of lines removed and appended at the end, in order."""
    source_lines = source.split("\n")
    trailing = source.endswith("\n")
    if trailing:
        source_lines = source_lines[:-1]
    moved_set = {n for start, end in blocks for n in range(start, end + 1)}
    kept: list[str] = []
    skipped = False  # a removed block leaves one paragraph break behind, not two
    for n, line in enumerate(source_lines, start=1):
        if n in moved_set:
            skipped = True
            continue
        if skipped and not line.strip() and kept and not kept[-1].strip():
            continue
        skipped = False
        kept.append(line)
    while kept and not kept[0].strip():
        kept.pop(0)
    while kept and not kept[-1].strip():
        kept.pop()
    moved = [source_lines[n - 1] for start, end in blocks for n in range(start, end + 1)]
    out = [*kept, "", *moved] if kept else moved
    return "\n".join(out) + ("\n" if trailing else "")


class _Mapper:
    """One parse of the template, matched against the records of a template group."""

    def __init__(self, source: str, records: Sequence[RequestRecord], index: int) -> None:
        self.source = source
        self.records = [r for r in records if isinstance(_content(r, index), str)]
        self.index = index
        self.keep_trailing_newline = False
        self.segments: list[_Segment] = []
        self.values: dict[str, dict[str, tuple[int, int]]] = {}  # request id → var → span
        if not self.records:
            raise _Fallback(f"no request has a text message at index {index}")
        errors: list[str] = []
        for keep in (False, True):  # Jinja drops one trailing newline unless told to keep it
            try:
                segments = _segments(source, keep_trailing_newline=keep)
                values = {
                    r.request_id: _locate(segments, _content(r, index), r.request_id)
                    for r in self.records
                }
            except _Fallback as exc:
                errors.append(str(exc))
                continue
            self.keep_trailing_newline, self.segments, self.values = keep, segments, values
            return
        raise _Fallback(errors[0])

    def variable_holding(self, record: RequestRecord, start: int, end: int) -> str:
        """The one variable whose value contains ``[start, end)`` of the record's message."""
        for name, (s, e) in self.values[record.request_id].items():
            if s <= start and end <= e:
                return name
        raise _Fallback(
            f"the text that varies in message {self.index} of request {record.request_id} "
            "is not inside one {{ variable }}"
        )

    def extracted(self, record: RequestRecord) -> dict[str, str]:
        content = _content(record, self.index)
        return {name: content[s:e] for name, (s, e) in self.values[record.request_id].items()}

    def lineno(self, name: str) -> int:
        return next(seg.lineno for seg in self.segments if seg.kind == "var" and seg.value == name)


def _content(record: RequestRecord, index: int) -> str | None:
    if index >= len(record.messages):
        return None
    content = record.messages[index].get("content")
    return content if isinstance(content, str) else None


def _check_subset(mapper: _Mapper, proposed: str) -> None:
    """The proposal is still only literal text and the source's ``{{ variable }}`` set.

    Moving a line that opens or closes a ``{# comment #}`` can turn the comment's body
    into live template code: Jinja accepts an unclosed ``{#`` when only whitespace
    follows it, so the moved opener is legal at the end of the file. This runs before
    the proposal is rendered, so such code is never evaluated.
    """
    try:
        segments = _segments(proposed, keep_trailing_newline=mapper.keep_trailing_newline)
    except _Fallback as exc:
        raise _Fallback(
            f"the reordered template is no longer plain text and variables ({exc}); "
            "the moved lines split a tag or comment"
        ) from None
    before = {seg.value for seg in mapper.segments if seg.kind == "var"}
    after = {seg.value for seg in segments if seg.kind == "var"}
    if before != after:
        changed = ", ".join(f"{{{{ {name} }}}}" for name in sorted(before ^ after))
        raise _Fallback(
            f"the reordered template would not use the same variables ({changed}); "
            "the moved lines split a tag or comment"
        )


def _check_structure(mapper: _Mapper, proposed: str) -> None:
    """Structural only: the mapping reproduces the logged message, and the proposal keeps
    the template's subset and every non-blank line (with sentinel values and with the
    real ones)."""
    keep = mapper.keep_trailing_newline
    _check_subset(mapper, proposed)
    record = mapper.records[0]
    real = mapper.extracted(record)
    logged = _content(record, mapper.index)
    if _render(mapper.source, real, keep_trailing_newline=keep) != logged:
        raise _Fallback(
            f"the template does not reproduce message {mapper.index} of request "
            f"{record.request_id} exactly"
        )
    sentinels = {name: f"«{name}»" for name in real}
    for values in (sentinels, real):
        before = _render(mapper.source, values, keep_trailing_newline=keep)
        try:
            after = _render(proposed, values, keep_trailing_newline=keep)
        except TemplateError as exc:  # unreachable once _check_subset has passed
            raise _Fallback(f"the reordered template does not render ({exc})") from None
        if _nonblank(before) != _nonblank(after):
            raise _Fallback(
                "the reordered template would not render the same lines (whitespace control "
                "such as {{- or -}} joins lines that the move would separate)"
            )


def diff_template(
    source: str,
    records: Sequence[RequestRecord],
    template_ids: Sequence[str],
    recommendations: Sequence[Recommendation],
    *,
    name: str = "template.j2",
    proposed_name: str = "template.recommended.j2",
) -> TemplateDiff:
    """Propose a reordered copy of ``source`` from the plan's applied move steps.

    ``template_ids[i]`` is the template of ``records[i]``, as for ``restructure()``.
    Every applied ``move_*`` step is tried against the template; each outcome says
    which variable and lines it mapped to, or why the plan stands for that step.
    """
    by_template: dict[str, list[RequestRecord]] = defaultdict(list)
    for record, template_id in zip(records, template_ids, strict=True):
        by_template[template_id].append(record)

    outcomes: list[StepOutcome] = []
    blocks: set[tuple[int, int]] = set()
    mappers: dict[tuple[str, int], _Mapper] = {}
    for rec in recommendations:
        for step in rec.steps:
            if step.rule not in MOVE_RULES or step.message_index is None:
                continue
            index, key = step.message_index, (rec.template_id, step.message_index)
            try:
                if not step.applied:
                    raise _Fallback("the plan did not apply this step")
                mapper = mappers.get(key) or _Mapper(source, by_template[rec.template_id], index)
                mappers[key] = mapper
                variable = _map_step(mapper)
                lines = _lines_to_move(source.split("\n"), mapper.lineno(variable))
                proposed = _reorder(source, sorted(blocks | {lines}))
                if _nonblank_lines(proposed) == _nonblank_lines(source):
                    raise _Fallback(f"{{{{ {variable} }}}} is already at the end of the template")
                _check_structure(mapper, proposed)
            except _Fallback as exc:
                outcomes.append(
                    StepOutcome(rec.template_id, index, step.rule, None, None, str(exc))
                )
                continue
            blocks.add(lines)
            outcomes.append(StepOutcome(rec.template_id, index, step.rule, variable, lines, None))

    if not blocks:
        return TemplateDiff(source, None, "", tuple(outcomes))
    proposed = _reorder(source, sorted(blocks))
    return TemplateDiff(
        source, proposed, _diff(source, proposed, name, proposed_name), tuple(outcomes)
    )


_NO_NEWLINE = "\\ No newline at end of file"


def _lf_lines(text: str) -> list[str]:
    """Physical lines split on LF only, each keeping its LF if it had one.

    ``str.splitlines`` would also split on form feeds and Unicode separators, which
    ``_reorder`` keeps inside a line.
    """
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _diff(source: str, proposed: str, name: str, proposed_name: str) -> str:
    """A unified diff that applies with ``patch`` and reproduces ``proposed`` byte for byte.

    Lines are compared with their line endings, so a line that moves to the end of a
    file without a final newline is a deletion and an addition, not context; the
    standard marker follows each line that has no newline. The two file headers are
    the first two records; a content line is never mistaken for one by its prefix.
    """
    records = difflib.unified_diff(
        _lf_lines(source), _lf_lines(proposed), fromfile=name, tofile=proposed_name,
        lineterm="",
    )  # fmt: skip
    out = []
    for i, line in enumerate(records):
        if i < 2 or line.startswith("@@ "):  # file headers, then hunk headers
            out.append(line)
        elif line.endswith("\n"):
            out.append(line[:-1])
        else:
            out.extend((line, _NO_NEWLINE))
    return "\n".join(out) + "\n"


def _map_step(mapper: _Mapper) -> str:
    """The variable holding the varying text of ``mapper.index`` in every request."""
    index = mapper.index
    by_model: dict[str, list[RequestRecord]] = defaultdict(list)
    for record in mapper.records:
        by_model[record.model].append(record)
    found: set[str] = set()
    for scope in by_model.values():  # the span is found per (template, model), as the plan is
        span = group_span_of([_content(r, index) for r in scope])
        for record in scope:
            content = _content(record, index)
            start, end = span.prefix, len(content) - span.suffix
            if start >= end:
                continue  # this request's value is the shared text; nothing varies here
            found.add(mapper.variable_holding(record, start, end))
    if not found:
        raise _Fallback(f"nothing varies in message {index} across these requests")
    if len(found) > 1:
        names = " and ".join(f"{{{{ {n} }}}}" for n in sorted(found))
        raise _Fallback(f"the text that varies in message {index} maps to {names}")
    return found.pop()


def describe(outcomes: Sequence[StepOutcome], name: str) -> list[str]:
    """One line per outcome, for the CLI."""
    out = []
    for o in outcomes:
        where = f"template {o.template_id}, message {o.message_index}, [{o.rule}]"
        if o.reason is None:
            start, end = o.lines
            lines = f"line {start} of {name} moves" if start == end else (
                f"lines {start}-{end} of {name} move")  # fmt: skip
            out.append(f"template diff: {where} maps to {{{{ {o.variable} }}}}; {lines} to the end")
        else:
            out.append(f"template diff skipped: {where}: {o.reason}. The plan stands.")
    return out
