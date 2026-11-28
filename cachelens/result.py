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
import math
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SchemaVersion = Literal["0.3.0"]
SCHEMA_VERSION: SchemaVersion = "0.3.0"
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
RestructureRule = Literal[
    "move_dynamic_field_late",
    "move_retrieved_content_late",
    "canonical_tool_order",
    "consolidate_template_variants",
]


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


# rule → (cause it addresses, whether it can be applied, whether it names a message)
_RULES: dict[str, tuple[str, bool, bool]] = {
    "move_dynamic_field_late": ("dynamic_field", True, True),
    "move_retrieved_content_late": ("retrieval_placement", True, True),
    "canonical_tool_order": ("schema_ordering", True, False),
    "consolidate_template_variants": ("template_variant", False, True),
}


class PlanStep(_Model):
    """One change the restructurer recommends for a template."""

    rule: RestructureRule
    cause: MissCauseLabel = Field(description="The miss cause this step addresses.")
    applied: bool = Field(
        description="True when re-simulation applied this step; False for advice that is "
        "reported but not applied (consolidating template variants)."
    )
    message_index: int | None = Field(
        ge=0, description="Message the step changes; None for tool-schema steps."
    )
    detail: str = Field(description="Human-readable instruction.")

    @model_validator(mode="after")
    def _matches_its_rule(self) -> PlanStep:
        cause, can_apply, has_message = _RULES[self.rule]
        if self.cause != cause:
            raise ValueError(f"{self.rule} addresses cause {cause!r}, not {self.cause!r}")
        if self.applied and not can_apply:
            raise ValueError(f"{self.rule} is advice and is never applied")
        if has_message != (self.message_index is not None):
            need = "needs a message_index" if has_message else "takes no message_index"
            raise ValueError(f"{self.rule} {need}")
        return self


class Recommendation(_Model):
    """A restructuring plan for one template, with simulated before/after stats.

    Plans describe changes; CacheLens never rewrites the user's code or templates.
    """

    template_id: str
    steps: list[PlanStep] = Field(min_length=1)
    before: CacheStats
    after: CacheStats | None = Field(
        description="Stats re-simulated with the applied steps. None when no step is applied."
    )
    example_request_id: str | None = Field(description="The request `prompt_diff` shows.")
    prompt_diff: str | None = Field(
        description="Unified diff of the example's rendered prompt, before -> after."
    )

    @model_validator(mode="after")
    def _after_needs_an_applied_step(self) -> Recommendation:
        for stats in (self.before, self.after):
            if stats is not None and stats.provenance != "simulated":
                raise ValueError("recommendation stats must be labeled 'simulated'")
        if (self.after is not None) != any(s.applied for s in self.steps):
            raise ValueError("after stats are present exactly when a step is applied")
        return self


class CostEstimate(_Model):
    """Input-token cost of the log at one provider's published prices."""

    provenance: Literal["estimated"]
    pricing_key: str = Field(min_length=1, description="Entry in the pricing table.")
    source_url: str = Field(min_length=1, description="Where the prices were published.")
    as_of: date = Field(description="When the prices were read from the source.")
    uncached_input_usd_per_mtok: float = Field(ge=0)
    cached_input_usd_per_mtok: float = Field(ge=0)
    input_cost_before_usd: float = Field(ge=0, description="At the simulated cache reuse.")
    input_cost_after_usd: float | None = Field(
        ge=0, description="At the reuse projected by `overall_after`; None without one."
    )


class EngineIdentity(_Model):
    """The replay engine that produced the measurements (Contract 2's ``engine_info``)."""

    tokenizer_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    block_size: int = Field(gt=0)
    chat_template_hash: str = Field(pattern=r"^sha256:[0-9a-fA-F]{64}$")


class MeasuredStats(_Model):
    """What the replay measured for one variant. Render as "measured on vLLM CPU"."""

    provenance: Literal["measured"]
    stats: CacheStats
    ttft_median_s: float = Field(
        ge=0, description="Median over requests of each request's median time to first token."
    )

    @model_validator(mode="after")
    def _stats_are_measured(self) -> MeasuredStats:
        if self.stats.provenance != "measured":
            raise ValueError("replay stats must be labeled 'measured'")
        return self


class TemplateAgreement(_Model):
    provenance: Literal["measured"]
    template_id: str
    request_count: int = Field(gt=0)
    agreed: int = Field(ge=0, description="Requests whose two outputs were equivalent.")
    rate: float = Field(ge=0, le=1)
    cached_tokens_original: int = Field(ge=0)
    cached_tokens_recommended: int = Field(ge=0)
    win: bool = Field(
        description="rate meets the threshold and the recommended prompts cached more tokens."
    )

    @model_validator(mode="after")
    def _rate_matches_counts(self) -> TemplateAgreement:
        if self.agreed > self.request_count:
            raise ValueError("agreed can't exceed request_count")
        if not math.isclose(self.rate, self.agreed / self.request_count):
            raise ValueError("rate must equal agreed / request_count")
        return self


class BehaviorAgreement(_Model):
    """Whether the original and recommended prompts got equivalent outputs in the replay."""

    provenance: Literal["measured"]
    threshold: float = Field(ge=0, le=1)
    judge: str = Field(min_length=1, description="'none' when no judge settled mismatches.")
    overall_rate: float | None = Field(ge=0, le=1, description="None when nothing was replayed.")
    templates: list[TemplateAgreement] = Field(description="Sorted by template id.")

    @model_validator(mode="after")
    def _win_follows_the_rule(self) -> BehaviorAgreement:
        for t in self.templates:
            earned = (
                t.rate >= self.threshold and t.cached_tokens_recommended > t.cached_tokens_original
            )
            if t.win != earned:
                raise ValueError(
                    f"template {t.template_id!r}: win must be true exactly when rate meets "
                    "the threshold and the recommended prompts cached more tokens"
                )
        total = sum(t.request_count for t in self.templates)
        agreed = sum(t.agreed for t in self.templates)
        if (self.overall_rate is None) != (total == 0) or (
            total and not math.isclose(self.overall_rate, agreed / total)
        ):
            raise ValueError(
                "overall_rate must equal the templates' agreed / request_count (null when empty)"
            )
        return self


class SimulationGap(_Model):
    """The simulator re-run the way the replay ran, beside what the replay measured."""

    simulated: CacheStats
    flagged_request_ids: list[str] = Field(
        description="Measured and simulated cached tokens differ by more than one block."
    )
    prompt_mismatch_request_ids: list[str] = Field(
        description="The engine and the renderer counted different prompt tokens."
    )

    @model_validator(mode="after")
    def _simulation_is_simulated(self) -> SimulationGap:
        if self.simulated.provenance != "simulated":
            raise ValueError("the gap's simulation must be labeled 'simulated'")
        for ids in (self.flagged_request_ids, self.prompt_mismatch_request_ids):
            if len(ids) != len(set(ids)):
                raise ValueError("a gap list names each request at most once")
        return self


class SimulationGaps(_Model):
    original: SimulationGap
    recommended: SimulationGap


class Verification(_Model):
    """A measured vLLM replay of the original and recommended prompts.

    Only a measured replay is stored: a fixture replay never reaches this contract.
    """

    provenance: Literal["measured"]
    engine: EngineIdentity
    trials: int = Field(gt=0)
    original: MeasuredStats
    recommended: MeasuredStats
    agreement: BehaviorAgreement
    simulation_gap: SimulationGaps


class AnalysisResult(_Model):
    metadata: RunMetadata
    overall: CacheStats
    templates: list[TemplateSummary]
    requests: list[RequestOutcome]
    misses: list[Miss]
    recommendations: list[Recommendation] = []
    overall_after: CacheStats | None = Field(
        default=None, description="Overall stats re-simulated with every applied step."
    )
    cost_estimate: CostEstimate | None = None
    verification: Verification | None = Field(
        default=None, description="Present only when a measured replay ran."
    )

    @model_validator(mode="after")
    def _cross_references(self) -> AnalysisResult:
        known = {t.template_id for t in self.templates}
        template_of = {r.request_id: r.template_id for r in self.requests}
        seen: set[str] = set()
        for rec in self.recommendations:
            if rec.template_id not in known:
                raise ValueError(f"recommendation for unknown template {rec.template_id!r}")
            if rec.template_id in seen:
                raise ValueError(f"duplicate recommendation for template {rec.template_id!r}")
            seen.add(rec.template_id)
            if rec.example_request_id is not None and (
                template_of.get(rec.example_request_id) != rec.template_id
            ):
                raise ValueError(
                    f"example_request_id {rec.example_request_id!r} isn't a request in "
                    f"template {rec.template_id!r}"
                )
        if self.overall_after is not None and self.overall_after.provenance != "simulated":
            raise ValueError("overall_after must be labeled 'simulated'")
        applied = any(s.applied for rec in self.recommendations for s in rec.steps)
        if applied != (self.overall_after is not None):
            raise ValueError(
                "overall_after is present exactly when a recommendation applies a step"
            )
        if self.cost_estimate is not None and (
            (self.cost_estimate.input_cost_after_usd is None) != (self.overall_after is None)
        ):
            raise ValueError(
                "overall_after and cost_estimate.input_cost_after_usd are both set or both null"
            )
        if self.cost_estimate is not None and "estimated" not in self.metadata.provenance:
            raise ValueError("metadata.provenance must list 'estimated' when a cost is present")
        if self.verification is not None:
            self._check_verification(self.verification, known)
        return self

    def _check_verification(self, v: Verification, known: set[str]) -> None:
        meta = self.metadata
        if "measured" not in meta.provenance:
            raise ValueError(
                "metadata.provenance must list 'measured' when verification is present"
            )
        for field in ("tokenizer_id", "block_size"):
            if getattr(v.engine, field) != getattr(meta, field):
                raise ValueError(f"verification.engine.{field} must match the analysis metadata")
        if v.engine.chat_template_hash.lower() != meta.chat_template_hash.lower():
            raise ValueError("verification.engine.chat_template_hash must match the analysis's")
        for name in ("original", "recommended"):
            if getattr(v, name).stats.request_count != len(self.requests):
                raise ValueError(f"verification.{name} must cover every analyzed request")
        agreed_on = [t.template_id for t in v.agreement.templates]
        if len(agreed_on) != len(set(agreed_on)) or not set(agreed_on) <= known:
            raise ValueError("agreement must name each known template at most once")
        # Agreement gates `win`, so it has to cover the same requests the stats do.
        per_template = Counter(r.template_id for r in self.requests)
        if {t.template_id: t.request_count for t in v.agreement.templates} != per_template:
            raise ValueError(
                "agreement must cover every analyzed request: each template's request_count "
                "must equal its number of requests, with no template left out"
            )
        ids = {r.request_id for r in self.requests}
        for name, gap in (
            ("original", v.simulation_gap.original),
            ("recommended", v.simulation_gap.recommended),
        ):
            if gap.simulated.request_count != len(self.requests):
                raise ValueError(
                    f"simulation_gap.{name}.simulated must cover every analyzed request"
                )
            stray = set(gap.flagged_request_ids + gap.prompt_mismatch_request_ids) - ids
            if stray:
                raise ValueError(f"simulation gap names unknown request(s): {sorted(stray)}")


def schema_json() -> str:
    """The JSON schema for ``AnalysisResult``, as committed to the repo."""
    schema = AnalysisResult.model_json_schema()
    schema["$id"] = f"https://github.com/dsanh14/CacheLens/schemas/analysis-result/{SCHEMA_VERSION}"
    return json.dumps(schema, indent=2) + "\n"
