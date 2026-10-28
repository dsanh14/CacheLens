"""Contract 2: replay boundary and a fixture-only fake; no inference backend.

See docs/specs/contract-replay.md. The real engine adapter belongs to CAC-31.
"""

from collections.abc import Mapping, Sequence
from statistics import median
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cachelens.records import RequestRecord

Variant = Literal["original", "recommended"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class EngineInfo(_Model):
    tokenizer_id: str = Field(min_length=1, pattern=r"\S")
    revision: str = Field(min_length=1, pattern=r"\S")
    block_size: int = Field(gt=0, strict=True)
    chat_template_hash: str = Field(pattern=r"^sha256:[0-9a-fA-F]{64}$")


class ReplayRequestResult(_Model):
    request_id: str
    ttft_s: float = Field(ge=0)
    ttft_trials_s: tuple[Annotated[float, Field(ge=0)], ...] = Field(min_length=1)
    output_text: str
    prompt_tokens: int = Field(ge=0, strict=True)
    cached_tokens: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def _consistent_measurements(self) -> "ReplayRequestResult":
        if self.cached_tokens > self.prompt_tokens:
            raise ValueError("cached_tokens cannot exceed prompt_tokens")
        if self.ttft_s != median(self.ttft_trials_s):
            raise ValueError("ttft_s must equal the median of ttft_trials_s")
        return self


class MetricsDelta(_Model):
    prefix_cache_queries: float = Field(ge=0)
    prefix_cache_hits: float = Field(ge=0)

    @model_validator(mode="after")
    def _consistent_counters(self) -> "MetricsDelta":
        if self.prefix_cache_hits > self.prefix_cache_queries:
            raise ValueError("prefix_cache_hits cannot exceed prefix_cache_queries")
        return self


class ReplayResult(_Model):
    variant: Variant
    trials: int = Field(gt=0, strict=True)
    provenance: Literal["measured", "fixture"]
    engine_info: EngineInfo
    metrics_delta: MetricsDelta
    requests: tuple[ReplayRequestResult, ...]

    @model_validator(mode="after")
    def _consistent_trials(self) -> "ReplayResult":
        if any(len(row.ttft_trials_s) != self.trials for row in self.requests):
            raise ValueError("each request must have exactly trials TTFT samples")
        return self


class ReplayEngine(Protocol):
    def replay(
        self, requests: Sequence[RequestRecord], *, variant: Variant, trials: int
    ) -> ReplayResult: ...


def replay(
    requests: Sequence[RequestRecord],
    engine: ReplayEngine,
    variant: Variant,
    trials: int = 3,
) -> ReplayResult:
    """Replay in input order; reject results that cannot be joined back safely."""
    if variant not in ("original", "recommended"):
        raise ValueError("variant must be original or recommended")
    if type(trials) is not int or trials < 1:
        raise ValueError("trials must be a positive integer")
    records = tuple(requests)
    ids = [r.request_id for r in records]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate request IDs are not allowed")
    result = engine.replay(records, variant=variant, trials=trials)
    if result.variant != variant:
        raise ValueError("engine result variant does not match requested variant")
    if result.trials != trials:
        raise ValueError("engine result trials does not match requested trials")
    if [r.request_id for r in result.requests] != ids:
        raise ValueError("engine result request IDs must match input order exactly")
    return result


class FakeReplayEngine:
    """Return scripted results, never generated or measured numbers.

    Snapshot at construction and copy per call so consumer mutations cannot
    change a later call. Use the public replay() wrapper to check run identity.
    """

    def __init__(self, results: Mapping[Variant, ReplayResult]) -> None:
        self._results = {
            variant: result.model_copy(update={"provenance": "fixture"}, deep=True)
            for variant, result in results.items()
        }

    def replay(
        self, requests: Sequence[RequestRecord], *, variant: Variant, trials: int
    ) -> ReplayResult:
        if variant not in self._results:
            raise ValueError(f"no replay fixture for variant {variant!r}")
        return self._results[variant].model_copy(deep=True)
