"""Find where each request's prompt first differs from its closest earlier request.

"Closest" means the earlier request in the same template group, *and for the same
model*, with the longest common token prefix. The model matters because the cache
keys blocks by model: another model's request could never have been reused, so it
can't explain a miss.

The search is exact and uses the simulator's chained block hashes:

1. Because hashes chain on their parent, a request that contains block d also
   contains blocks 1..d-1. Walk the new request's blocks while some earlier request
   in its scope has the same chain; stop at the first one nobody has.
2. Every earlier request that shares that chain is a candidate, and the divergence
   lies in the next block. ``_Continuations`` keeps, for each chain, every earlier
   request organized by that next block's tokens, and returns the longest match
   (the most recent request among ties) in at most ``block_size`` steps.
3. A request that doesn't even share block one is searched the same way, from the
   start of the prompt.

Unlike the cache itself, nothing here is evicted: it answers "what was the closest
prompt seen", not "what was cached".
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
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


_SCAN_UP_TO = 8  # chains shared by at most this many requests are compared directly


class _Continuations:
    """Earlier requests sharing one block chain, searchable by their next block.

    ``tokens_of(position)`` gives a request's token ids; ``start`` is where the
    next block begins. Up to ``_SCAN_UP_TO`` requests are compared one by one. Past
    that they move into a trie over the next block's tokens (at most ``block_size``
    deep) whose nodes remember the most recent request through them, so the deepest
    node a query reaches gives the longest match and, among ties, the most recent
    request. Most chains (everything after a prompt's first divergence) only ever
    hold one request, so they never pay for a trie.
    """

    __slots__ = ("_block_size", "_positions", "_start", "_tokens_of", "_trie")

    def __init__(self, tokens_of: Callable[[int], Sequence[int]], start: int, block_size: int):
        self._tokens_of, self._start, self._block_size = tokens_of, start, block_size
        self._positions: list[int] | None = []
        self._trie: list | None = None  # node: [latest position, {token: node}]

    def _next_block(self, position: int) -> Sequence[int]:
        return self._tokens_of(position)[self._start : self._start + self._block_size]

    def add(self, position: int) -> None:
        if self._positions is None:
            self._insert(position)
            return
        self._positions.append(position)
        if len(self._positions) > _SCAN_UP_TO:
            self._trie = [None, {}]
            for p in self._positions:
                self._insert(p)
            self._positions = None

    def _insert(self, position: int) -> None:
        node = self._trie
        node[0] = position
        for token in self._next_block(position):
            node = node[1].setdefault(token, [None, {}])
            node[0] = position

    def longest(self, block: Sequence[int]) -> tuple[int, int]:
        """(tokens shared within the next block, position) of the closest request."""
        if self._positions is not None:
            return max((_common_prefix(block, self._next_block(p), 0), p) for p in self._positions)
        node, depth = self._trie, 0
        for token in block:
            child = node[1].get(token)
            if child is None:
                break
            node, depth = child, depth + 1
        return depth, node[0]


def find_divergences(
    analyzed: Sequence[AnalyzedRequest], block_size: int
) -> list[DivergenceFinding | None]:
    """One finding per request, in processing order; None when nothing earlier is in its scope."""
    tokens_of = lambda position: analyzed[position].rendered.token_ids  # noqa: E731
    # (template, model, hash of the chain's last block, or None for the start of the prompt)
    chains: dict[tuple[str, str, bytes | None], _Continuations] = {}
    findings: list[DivergenceFinding | None] = []

    for position, req in enumerate(analyzed):
        scope = (req.template.template_id, req.record.model)
        tokens = req.rendered.token_ids
        hashes = block_hashes(tokens, block_size)

        depth = 0
        while depth < len(hashes) and (*scope, hashes[depth]) in chains:
            depth += 1
        shared = chains.get((*scope, hashes[depth - 1] if depth else None))
        if shared is None:
            findings.append(None)
        else:
            start = depth * block_size
            matched, ref = shared.longest(tokens[start : start + block_size])
            findings.append(_locate(req, analyzed[ref], start + matched, ref))

        for d, key in enumerate((None, *hashes)):
            chain = chains.get((*scope, key))
            if chain is None:
                chain = chains[(*scope, key)] = _Continuations(
                    tokens_of, d * block_size, block_size
                )
            chain.add(position)
    return findings
