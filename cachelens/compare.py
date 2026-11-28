"""Simulated vs measured: does the cache simulator agree with the replay?

The replay (Contract 2) reports, per request, the prompt tokens the engine saw and
the prefix-cache tokens it reused. This module re-simulates the same requests and
puts the two side by side, so a simulated number is never quietly taken as true.

The simulation mirrors how the replay ran, not how ``analyze`` orders requests:

- a cold ``VllmPrefixCache`` (vLLM automatic prefix caching,
  https://docs.vllm.ai/en/latest/design/prefix_caching/) sized by the replay's
  ``engine_info.block_size`` (the replay restarts the engine per trial and
  reports the first trial), and
- the replay's fixed input order, not timestamp order.

A request is **flagged** when the measured and simulated cached tokens differ by
more than one block; one block of slack absorbs a boundary or last-token
recompute difference. A prompt-token mismatch is reported separately: it means
the renderer and the engine tokenized differently, so the cache numbers aren't
comparable for that request.

The renderer must match the engine's ``tokenizer_id`` and ``chat_template_hash``;
a mismatch is refused rather than compared. ``Renderer`` doesn't expose a
revision yet, so ``engine_info.revision`` isn't checked. The ``metrics_delta``
counters are summed across trials in an engine-defined unit, so they're not
compared per request (see docs/specs/contract-replay.md).

Both sides are labeled: the simulated side is always ``simulated``; the measured
side carries the replay's provenance, and only a ``measured`` replay is called
"measured on vLLM CPU".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from cachelens.records import RequestRecord
from cachelens.render import Renderer
from cachelens.replay import ReplayResult
from cachelens.simulator import VllmPrefixCache

MEASURED_LABEL = "measured on vLLM CPU"
FIXTURE_LABEL = "replay fixture, not a measurement"


@dataclass(frozen=True)
class RequestComparison:
    request_id: str
    prompt_tokens_simulated: int
    prompt_tokens_measured: int
    cached_tokens_simulated: int
    cached_tokens_measured: int
    gap: int  # measured minus simulated cached tokens
    flagged: bool  # |gap| is more than one block
    prompt_tokens_match: bool


@dataclass(frozen=True)
class ComparisonReport:
    simulated_provenance: Literal["simulated"]
    measured_provenance: Literal["measured", "fixture"]
    measured_label: str
    block_size: int
    simulated_cached_share: float
    measured_cached_share: float
    flagged_count: int
    prompt_mismatch_count: int
    requests: tuple[RequestComparison, ...]  # in replay order


def _share(cached: int, prompt: int) -> float:
    return cached / prompt if prompt else 0.0


def compare(
    records: Sequence[RequestRecord],
    replay: ReplayResult,
    renderer: Renderer,
    *,
    capacity_blocks: int | None = None,
    recompute_last_token: bool = True,
) -> ComparisonReport:
    """Re-simulate ``records`` as the replay ran them and compare per request."""
    info = replay.engine_info
    if info.tokenizer_id != renderer.tokenizer_id:
        raise ValueError(
            f"replay tokenizer {info.tokenizer_id!r} does not match the renderer's "
            f"{renderer.tokenizer_id!r}"
        )
    # The contract allows upper- and lowercase hex digits; a digest is equal either way.
    if info.chat_template_hash.lower() != renderer.chat_template_hash.lower():
        raise ValueError("replay chat template hash does not match the renderer's")
    if [r.request_id for r in records] != [r.request_id for r in replay.requests]:
        raise ValueError("replay request IDs must match the records in the same order")

    cache = VllmPrefixCache.from_engine_info(
        info.model_dump(),
        capacity_blocks=capacity_blocks,
        recompute_last_token=recompute_last_token,
    )
    rows = []
    for record, measured in zip(records, replay.requests, strict=True):
        simulated = cache.process(renderer.render(record).token_ids, (record.model,))
        gap = measured.cached_tokens - simulated.cached_tokens
        rows.append(
            RequestComparison(
                request_id=record.request_id,
                prompt_tokens_simulated=simulated.prompt_tokens,
                prompt_tokens_measured=measured.prompt_tokens,
                cached_tokens_simulated=simulated.cached_tokens,
                cached_tokens_measured=measured.cached_tokens,
                gap=gap,
                flagged=abs(gap) > info.block_size,
                prompt_tokens_match=simulated.prompt_tokens == measured.prompt_tokens,
            )
        )
    return ComparisonReport(
        simulated_provenance="simulated",
        measured_provenance=replay.provenance,
        measured_label=MEASURED_LABEL if replay.provenance == "measured" else FIXTURE_LABEL,
        block_size=info.block_size,
        simulated_cached_share=_share(
            sum(r.cached_tokens_simulated for r in rows),
            sum(r.prompt_tokens_simulated for r in rows),
        ),
        measured_cached_share=_share(
            sum(r.cached_tokens_measured for r in rows),
            sum(r.prompt_tokens_measured for r in rows),
        ),
        flagged_count=sum(r.flagged for r in rows),
        prompt_mismatch_count=sum(not r.prompt_tokens_match for r in rows),
        requests=tuple(rows),
    )
