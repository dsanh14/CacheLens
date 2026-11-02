"""Classify why a request missed the prefix cache, with evidence.

A miss is a request that cached less than everything before its final message
(``AnalyzedRequest.is_miss``). Rules run in priority order; the first that fires
wins and records which rule it was plus the spans and facts behind it.

Content rules (1-4) look at where the prompt diverged from the closest earlier
request in its template (``divergence.py``) and at how that message varies across
the whole group. For a group and message index, the *varying span* of a request is
what's left after removing the text every request in the group shares at the start
and end of that message.

1. ``schema_ordering``: divergence lands in a tool schema, and the tool lists are
   equal after canonicalization (sort tools by name, sort keys) but differ raw.
2. ``dynamic_field``: the varying span is short and either matches a volatile
   pattern on its line, or differs in nearly every request of a large enough group.
3. ``retrieval_placement``: the varying span is long, takes many values (not a
   handful of variants), and at least a block of stable text follows it.
4. ``template_variant``: the group's varying spans take a handful of values, and
   this request's value recurs (consistent within a subgroup).
5. ``cold_start``: no earlier request in the template.
6. ``below_block``: the longest prefix shared with any earlier request in the
   template is shorter than one block.
7. ``evicted``: an unbounded cache would have served more of this request.
8. ``unknown``: none of the above.

Thresholds are fixed design constants below, chosen before evaluation; they are
not tuned on the evaluation seeds.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cachelens.divergence import DivergenceFinding
from cachelens.render import Segment
from cachelens.result import Evidence, EvidenceSpan, MissCause
from cachelens.volatile import find_volatile

if TYPE_CHECKING:
    from cachelens.analyze import AnalyzedRequest

SHORT_SPAN_CHARS = 160  # dynamic fields are short; retrieved documents are long
MIN_GROUP_FOR_VARIABILITY = 5  # "varies in nearly every request" needs enough requests
VARIES_EVERY_REQUEST = 0.9  # share of distinct values that counts as "nearly every"
MAX_VARIANTS = 5  # more distinct values than this is not "a few template variants"
EXCERPT_CHARS = 120


@dataclass(frozen=True)
class GroupSpan:
    """How one message varies across a template group."""

    prefix: int  # chars shared by every request at the start of the message
    suffix: int  # ... and at the end
    values: Counter[str]  # varying span → number of requests with it
    group_size: int

    @property
    def distinct_ratio(self) -> float:
        return len(self.values) / self.group_size


def _content(req: AnalyzedRequest, index: int) -> str | None:
    messages = req.record.messages
    if index >= len(messages) or not isinstance(messages[index].get("content"), str):
        return None
    return messages[index]["content"]


def _shared_start(strings: list[str]) -> int:
    """Length of the character prefix every string shares."""
    first, last = min(strings), max(strings)  # the lexicographic extremes bound the rest
    n = 0
    while n < min(len(first), len(last)) and first[n] == last[n]:
        n += 1
    return n


def group_span_of(contents: list[str]) -> GroupSpan:
    """The shared start and end of ``contents``, and what varies between them."""
    prefix = _shared_start(contents)
    suffix = _shared_start([c[::-1] for c in contents])
    suffix = min(suffix, min(len(c) for c in contents) - prefix)
    values = Counter(c[prefix : len(c) - suffix] for c in contents)
    return GroupSpan(prefix, suffix, values, len(contents))


def _canonical_tools(tools: list[dict[str, Any]]) -> str:
    def name(tool: dict[str, Any]) -> str:
        return str(tool.get("function", tool).get("name", ""))

    return json.dumps(sorted(tools, key=name), sort_keys=True)


def _excerpt(req: AnalyzedRequest, start: int, end: int) -> EvidenceSpan:
    text = req.rendered.text[start:end]
    if len(text) > EXCERPT_CHARS:
        text = text[: EXCERPT_CHARS - 1] + "…"
    return EvidenceSpan(
        request_id=req.record.request_id, char_start=start, char_end=end, excerpt=text
    )


def _cause(label: str, rule: str, detail: str, spans=(), **facts) -> MissCause:
    return MissCause(
        label=label, evidence=Evidence(rule=rule, detail=detail, spans=list(spans), facts=facts)
    )


def _scope(req: AnalyzedRequest) -> tuple[str, str]:
    """Template and model: the cache keys blocks by model, as the divergence search does."""
    return req.template.template_id, req.record.model


class MissClassifier:
    def __init__(
        self,
        analyzed: Sequence[AnalyzedRequest],
        findings: Sequence[DivergenceFinding | None],
        block_size: int,
    ) -> None:
        self.analyzed = analyzed
        self.findings = findings
        self.block_size = block_size
        self._group_spans: dict[tuple[str, str, int], GroupSpan | None] = {}
        self._members: dict[tuple[str, str], list[AnalyzedRequest]] = {}
        for req in analyzed:
            self._members.setdefault(_scope(req), []).append(req)

    def group_span(self, scope: tuple[str, str], message_index: int) -> GroupSpan | None:
        """How message ``message_index`` varies across the requests in ``scope``."""
        key = (*scope, message_index)
        if key not in self._group_spans:
            contents = [_content(r, message_index) for r in self._members[scope]]
            present = [c for c in contents if c is not None]
            self._group_spans[key] = group_span_of(present) if present else None
        return self._group_spans[key]

    def classify(self, position: int) -> MissCause:
        req, finding = self.analyzed[position], self.findings[position]
        if finding is None:
            return _cause(
                "cold_start", "cold_start.no_prior_request", "First request in this template group."
            )
        if finding.token_index < req.reusable_prefix_tokens:
            cause = self._content_rules(req, finding)
            if cause is not None:
                return cause
        if finding.token_index < self.block_size:
            return _cause(
                "below_block",
                "below_block.shared_prefix_under_one_block",
                "The longest prefix shared with an earlier request in this template "
                "is shorter than one block, so nothing can be reused.",
                shared_tokens=finding.token_index,
                block_size=self.block_size,
            )
        if req.unbounded_cached_tokens > req.outcome.cached_tokens:
            return _cause(
                "evicted",
                "evicted.unbounded_would_hit",
                "An unbounded cache would have reused more of this prompt.",
                cached_tokens=req.outcome.cached_tokens,
                unbounded_cached_tokens=req.unbounded_cached_tokens,
            )
        return _cause(
            "unknown",
            "unknown.no_rule_matched",
            "No rule explains this divergence.",
            [_excerpt(req, finding.char_index, finding.char_index + 40)],
        )

    def _content_rules(self, req: AnalyzedRequest, finding: DivergenceFinding) -> MissCause | None:
        seg = finding.segment
        if seg is None:
            return None
        if seg.kind == "tool":
            return self._schema_ordering(req, finding)
        stats = self.group_span(_scope(req), seg.index)
        content = _content(req, seg.index)
        if stats is None or content is None:
            return None
        start, end = stats.prefix, len(content) - stats.suffix  # varying span, message coords
        value = content[start:end]
        div = finding.char_index - seg.char_start
        lo, hi = min(start, div), max(end, div + 1)
        varying_chars = end - start
        abs_start, abs_end = seg.char_start + start, seg.char_start + end
        common = {
            "message_index": seg.index,
            "varying_chars": varying_chars,
            "group_size": stats.group_size,
            "distinct_ratio": round(stats.distinct_ratio, 3),
        }

        if varying_chars <= SHORT_SPAN_CHARS:
            line_start = content.rfind("\n", 0, lo) + 1
            line_end = content.find("\n", hi)
            line_end = len(content) if line_end < 0 else line_end
            for m in find_volatile(content[line_start:line_end]):
                m_start, m_end = line_start + m.start, line_start + m.end
                if m_start < hi and m_end > lo:
                    return _cause(
                        "dynamic_field",
                        "dynamic_field.volatile_pattern",
                        f"The varying text matches the {m.pattern} pattern.",
                        [_excerpt(req, seg.char_start + m_start, seg.char_start + m_end)],
                        pattern=m.pattern,
                        **common,
                    )
            if (
                stats.group_size >= MIN_GROUP_FOR_VARIABILITY
                and stats.distinct_ratio >= VARIES_EVERY_REQUEST
            ):
                return _cause(
                    "dynamic_field",
                    "dynamic_field.varies_every_request",
                    "A short span differs in nearly every request while the text "
                    "around it is identical across the template.",
                    [_excerpt(req, abs_start, abs_end)],
                    **common,
                )

        variant_like = len(stats.values) <= MAX_VARIANTS and stats.values[value] >= 2
        if varying_chars > SHORT_SPAN_CHARS and not variant_like:
            stable_after = self._stable_tokens_after(req, seg, abs_end)
            if stable_after >= self.block_size:
                return _cause(
                    "retrieval_placement",
                    "retrieval_placement.varying_before_stable",
                    "A long span that changes per request comes before text that is "
                    "stable across the template; moving it later would let that text "
                    "be reused.",
                    [_excerpt(req, abs_start, abs_end)],
                    stable_tokens_after=stable_after,
                    **common,
                )

        if 2 <= len(stats.values) <= MAX_VARIANTS and stats.values[value] >= 2:
            return _cause(
                "template_variant",
                "template_variant.few_recurring_versions",
                f"This message comes in {len(stats.values)} recurring versions; each "
                "version is cached separately.",
                [_excerpt(req, abs_start, abs_end)],
                variant_count=len(stats.values),
                requests_with_this_version=stats.values[value],
                **common,
            )
        return None

    def _stable_tokens_after(self, req: AnalyzedRequest, seg: Segment, char: int) -> int:
        """Tokens from ``char`` through text every request in the group shares.

        The rest of this message past the varying span is shared by construction. A
        later message (before the final one) counts while it is identical across the
        group; the first that isn't contributes only its shared opening, and one that
        can't be located ends the count before it.
        """
        rendered = req.rendered
        located = {s.index: s for s in rendered.segments if s.kind == "message" and s.mapped}
        stable_end = seg.char_end
        for j in range(seg.index + 1, len(req.record.messages) - 1):
            stats, later = self.group_span(_scope(req), j), located.get(j)
            if stats is None or later is None:
                break
            if stats.group_size >= 2 and len(stats.values) == 1:
                stable_end = later.char_end
                continue
            stable_end = later.char_start + stats.prefix
            break
        else:
            return rendered.final_message_token_start - rendered.token_at_char(char)
        return rendered.token_at_char(stable_end) - rendered.token_at_char(char)

    def _schema_ordering(
        self, req: AnalyzedRequest, finding: DivergenceFinding
    ) -> MissCause | None:
        ref = self.analyzed[finding.reference]
        mine, theirs = req.record.tools or [], ref.record.tools or []
        if json.dumps(mine) == json.dumps(theirs):
            return None
        if _canonical_tools(mine) != _canonical_tools(theirs):
            return None
        names = [str(t.get("function", t).get("name")) for t in mine]
        ref_names = [str(t.get("function", t).get("name")) for t in theirs]
        seg = finding.segment
        return _cause(
            "schema_ordering",
            "schema_ordering.equal_after_canonicalization",
            "The tool definitions are identical after sorting tools by name and JSON "
            "keys, but were serialized in a different order.",
            [_excerpt(req, seg.char_start, seg.char_end)],
            order_changed=names != ref_names,
            keys_changed=_keys_differ(mine, theirs),
        )


def _keys_differ(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> bool:
    """True when some tool, matched by name, serializes with a different key order."""

    def by_name(tools):
        return {str(t.get("function", t).get("name")): json.dumps(t) for t in tools}

    left, right = by_name(a), by_name(b)
    return any(left[n] != right.get(n) for n in left)
