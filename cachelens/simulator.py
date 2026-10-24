"""Prefix-cache simulator behind a small ``CacheRuleSet`` interface.

The only rule set so far follows vLLM's automatic prefix caching
(https://docs.vllm.ai/en/latest/design/prefix_caching/):

- A prompt is split into full blocks of ``block_size`` tokens; a trailing partial
  block is never cached.
- Each block's hash chains on its parent's hash, its token ids, and extra keys
  (here: the model id), so a block only matches when its whole prefix matches.
- A request's cached tokens are the leading run of blocks already in the cache.
  Like vLLM v1, at least the last prompt token is always recomputed (to produce
  logits), so a fully cached prompt of exactly k blocks reports k - 1 blocks.
- After a request, its full blocks are cached. Eviction is LRU; as in vLLM's free
  block queue, a finished request's blocks are freed tail-first, so its prefix
  blocks outlive its tail blocks under pressure.

Hosted-API rule sets (explicit breakpoints, minimum prefix lengths) are meant to
plug in later as other ``CacheRuleSet`` implementations.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from array import array
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from cachelens.records import RequestRecord

DEFAULT_BLOCK_SIZE = 16  # vLLM's default for CUDA and CPU backends


@dataclass(frozen=True)
class CacheOutcome:
    prompt_tokens: int
    cached_tokens: int

    @property
    def hit(self) -> bool:
        return self.cached_tokens > 0


class CacheRuleSet(ABC):
    name: str
    block_size: int

    @abstractmethod
    def process(self, token_ids: Sequence[int], extra_keys: tuple[str, ...] = ()) -> CacheOutcome:
        """Look up a request's prompt, then cache it. Requests arrive in processing order."""

    @abstractmethod
    def reset(self) -> None:
        """Empty the cache."""


def block_hashes(
    token_ids: Sequence[int], block_size: int, extra_keys: tuple[str, ...] = ()
) -> list[bytes]:
    """Chained hashes of every full block, root first."""
    extra = "\x00".join(extra_keys).encode("utf-8")
    hashes: list[bytes] = []
    parent = b""
    for end in range(block_size, len(token_ids) + 1, block_size):
        h = hashlib.blake2b(parent, digest_size=16)
        h.update(array("q", token_ids[end - block_size : end]).tobytes())
        h.update(extra)
        parent = h.digest()
        hashes.append(parent)
    return hashes


class VllmPrefixCache(CacheRuleSet):
    name = "vllm"

    def __init__(
        self,
        block_size: int = DEFAULT_BLOCK_SIZE,
        capacity_blocks: int | None = None,
        *,
        recompute_last_token: bool = True,
    ) -> None:
        if block_size < 1:
            raise ValueError("block_size must be positive")
        if capacity_blocks is not None and capacity_blocks < 1:
            raise ValueError("capacity_blocks must be positive or None (unbounded)")
        self.block_size = block_size
        self.capacity_blocks = capacity_blocks
        self.recompute_last_token = recompute_last_token
        self._blocks: OrderedDict[bytes, None] = OrderedDict()  # LRU first, MRU last

    @classmethod
    def from_engine_info(cls, engine_info: Mapping[str, object], **kwargs) -> VllmPrefixCache:
        """Match the replay engine's block size so simulated and measured numbers line up."""
        return cls(block_size=int(engine_info["block_size"]), **kwargs)

    def reset(self) -> None:
        self._blocks.clear()

    def process(self, token_ids: Sequence[int], extra_keys: tuple[str, ...] = ()) -> CacheOutcome:
        n = len(token_ids)
        hashes = block_hashes(token_ids, self.block_size, extra_keys)
        max_hit_tokens = max(n - 1, 0) if self.recompute_last_token else n
        hits = 0
        for h in hashes[: max_hit_tokens // self.block_size]:
            if h not in self._blocks:
                break
            hits += 1
        for h in reversed(hashes):  # freed tail-first: the root block ends up most recent
            self._blocks[h] = None
            self._blocks.move_to_end(h)
        if self.capacity_blocks is not None:
            while len(self._blocks) > self.capacity_blocks:
                self._blocks.popitem(last=False)
        return CacheOutcome(prompt_tokens=n, cached_tokens=hits * self.block_size)


def _as_utc(ts: datetime) -> datetime:
    """Naive timestamps (no timezone) are read as UTC, so they order with aware ones."""
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts


def processing_order(records: Sequence[RequestRecord]) -> list[int]:
    """Indices in timestamp order (stable), or file order if any timestamp is missing.

    Contract 1 accepts timestamps with or without a timezone; ones without are UTC.
    """
    if any(r.timestamp is None for r in records):
        return list(range(len(records)))
    return sorted(range(len(records)), key=lambda i: _as_utc(records[i].timestamp))
