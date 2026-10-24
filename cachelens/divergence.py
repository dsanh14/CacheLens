"""Find where each request's prompt first differs from its closest earlier request.

"Closest" means the earlier request in the same template group with the longest
common token prefix. Search uses the simulator's block-hash chain:

1. Index every request's full blocks per template: ``(template, block hash)`` →
   the most recent requests that produced that block.
2. Because hashes chain on their parent, a request containing block d also
   contains blocks 1..d-1. So walk the new request's blocks until one is missing
   from the index; requests holding the deepest present block are the candidates.
3. Compare tokens only past the shared blocks (at most about one block).
4. If not even the first block matches anything (the divergence is inside block
   one), compare against the template's most recent ``window`` requests instead.

Ties go to the most recent request. Unlike the cache itself, this index is never
evicted: it answers "what was the closest prompt seen", not "what was cached".
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cachelens.render import Segment
from cachelens.simulator import block_hashes

if TYPE_CHECKING:
    from cachelens.analyze import AnalyzedRequest


@dataclass(frozen=True)
class DivergenceFinding:
    reference: int  # position (processing order) of the closest earlier request
    token_index: int  # first token that differs (= common prefix length in tokens)
    char_index: int  # first character that differs, in the rendered text
    segment: Segment | None  # where char_index falls; None = template scaffolding

    @property
    def in_tool_schema(self) -> bool:
        return self.segment is not None and self.segment.kind == "tool"


def _common_prefix(a: Sequence[int], b: Sequence[int], start: int) -> int:
    i, limit = start, min(len(a), len(b))
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def _locate(req: AnalyzedRequest, ref: AnalyzedRequest, token_index: int, position: int):
    text, ref_text = req.rendered.text, ref.rendered.text
    spans = req.rendered.token_spans
    char = spans[token_index][0] if token_index < len(spans) else len(text)
    limit = min(len(text), len(ref_text))
    while char < limit and text[char] == ref_text[char]:
        char += 1
    return DivergenceFinding(position, token_index, char, req.rendered.segment_at_char(char))


def find_divergences(
    analyzed: Sequence[AnalyzedRequest],
    block_size: int,
    *,
    candidates_per_block: int = 8,
    window: int = 16,
) -> list[DivergenceFinding | None]:
    """One finding per request, in processing order; None when nothing earlier is in its group."""
    index: dict[tuple[str, bytes], deque[int]] = defaultdict(
        lambda: deque(maxlen=candidates_per_block)
    )
    recent: dict[str, deque[int]] = defaultdict(lambda: deque(maxlen=window))
    findings: list[DivergenceFinding | None] = []

    for position, req in enumerate(analyzed):
        group = req.template.template_id
        tokens = req.rendered.token_ids
        hashes = block_hashes(tokens, block_size, (req.record.model,))

        depth = 0
        while depth < len(hashes) and (group, hashes[depth]) in index:
            depth += 1
        candidates = index[(group, hashes[depth - 1])] if depth else recent[group]
        start = depth * block_size

        best: tuple[int, int] | None = None  # (common prefix, position)
        for cand in candidates:
            lcp = _common_prefix(tokens, analyzed[cand].rendered.token_ids, start)
            if best is None or (lcp, cand) > best:
                best = (lcp, cand)
        findings.append(
            _locate(req, analyzed[best[1]], best[0], best[1]) if best is not None else None
        )

        for h in hashes:
            index[(group, h)].append(position)
        recent[group].append(position)
    return findings
