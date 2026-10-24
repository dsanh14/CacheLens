"""Contract 3: ``AnalysisResult``, the analysis core's output, consumed by the report.

Spec: ``docs/specs/contract-analysis-result.md``. The JSON schema is committed at
``schemas/analysis-result.schema.json``; regenerate it with ``cachelens schema -o ...``
whenever these models change, and bump ``SCHEMA_VERSION`` (and the ``SchemaVersion``
literal, which rejects payloads claiming any other version).

Every model that carries token counts or rates has a ``provenance`` label, so a
simulated number can never be presented as measured.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SchemaVersion = Literal["0.1.0"]
SCHEMA_VERSION: SchemaVersion = "0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "analysis-result.schema.json"

Provenance = Literal["simulated", "measured", "estimated"]
MissCauseLabel = Literal[
    "schema_ordering",
    "dynamic_field",
    "retrieval_placement",
    "template_variant",
    "cold_start",
    "below_block",
    "evicted",
    "unknown",
]
SegmentKind = Literal["message", "tool", "template"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunMetadata(_Model):
    cachelens_version: str
    schema_version: SchemaVersion = SCHEMA_VERSION
    tokenizer_id: str
    chat_template_hash: str
    rule_set: str
    block_size: int = Field(gt=0)
    cache_capacity_blocks: int | None = Field(description="None means unbounded.")
    config: dict[str, Any]
    request_count: int
    unmapped_segment_rate: float = Field(
        description="Share of message/tool segments that could not be located in the "
        "rendered prompt. Their tokens are attributed to 'template'."
    )
    provenance: list[Provenance] = Field(description="Which kinds of numbers this result holds.")


class CacheStats(_Model):
    provenance: Provenance
    request_count: int = Field(ge=0)
    prompt_tokens: int = Field(ge=0)
    cached_tokens: int = Field(ge=0)
    hit_count: int = Field(ge=0, description="Requests with cached_tokens > 0.")
    hit_rate: float = Field(ge=0, le=1)
    cached_token_share: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _counts_are_consistent(self) -> CacheStats:
        if self.hit_count > self.request_count:
            raise ValueError("hit_count can't exceed request_count")
        if self.cached_tokens > self.prompt_tokens:
            raise ValueError("cached_tokens can't exceed prompt_tokens")
        return self

    @classmethod
    def from_counts(
        cls,
        provenance: Provenance,
        *,
        request_count: int,
        prompt_tokens: int,
        cached_tokens: int,
        hit_count: int,
    ) -> CacheStats:
        return cls(
            provenance=provenance,
            request_count=request_count,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            hit_count=hit_count,
            hit_rate=hit_count / request_count if request_count else 0.0,
            cached_token_share=cached_tokens / prompt_tokens if prompt_tokens else 0.0,
        )


class RequestOutcome(_Model):
    provenance: Provenance
    request_id: str
    template_id: str
    order: int = Field(description="Position in processing order (timestamp, else file order).")
    prompt_tokens: int
    cached_tokens: int
    hit: bool
    reusable_prefix_tokens: int = Field(
        description="Full-block tokens before the final user turn: the most this request "
        "could reuse if everything before its last message was already cached."
    )


class Divergence(_Model):
    """Where a request's prompt first differs from its closest prior request."""

    reference_request_id: str
    token_index: int
    char_index: int = Field(description="Offset in the rendered prompt text.")
    segment_kind: SegmentKind
    message_index: int | None
    tool_index: int | None
    role: str | None
    in_tool_schema: bool


class EvidenceSpan(_Model):
    request_id: str
    char_start: int
    char_end: int
    excerpt: str = Field(description="The span's text, truncated for display.")


class Evidence(_Model):
    rule: str = Field(description="Identifier of the classifier rule that fired.")
    detail: str
    spans: list[EvidenceSpan] = []
    facts: dict[str, str | int | float | bool] = {}


class MissCause(_Model):
    label: MissCauseLabel
    evidence: Evidence


class Miss(_Model):
    provenance: Provenance
    request_id: str
    template_id: str
    cached_tokens: int
    reusable_prefix_tokens: int
    tokens_lost: int = Field(description="reusable_prefix_tokens - cached_tokens.")
    divergence: Divergence | None = Field(description="None when there is no prior request.")
    cause: MissCause


class CauseSummary(_Model):
    provenance: Provenance
    label: MissCauseLabel
    miss_count: int
    tokens_lost: int


class TemplateSummary(_Model):
    template_id: str
    template_id_source: Literal["provided", "inferred"]
    stats: CacheStats
    top_causes: list[CauseSummary] = Field(description="Ranked by tokens_lost, descending.")


class AnalysisResult(_Model):
    metadata: RunMetadata
    overall: CacheStats
    templates: list[TemplateSummary]
    requests: list[RequestOutcome]
    misses: list[Miss]


def schema_json() -> str:
    """The JSON schema for ``AnalysisResult``, as committed to the repo."""
    schema = AnalysisResult.model_json_schema()
    schema["$id"] = f"https://github.com/dsanh14/CacheLens/schemas/analysis-result/{SCHEMA_VERSION}"
    return json.dumps(schema, indent=2) + "\n"
