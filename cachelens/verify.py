"""Verify: replay the original and recommended prompts and record what was measured.

analyze → replay ``original`` → replay ``recommended`` (Contract 2) → behavior
agreement (``agreement.py``) → simulated vs measured (``compare.py``) → the
``verification`` block of the ``AnalysisResult`` (Contract 3 v0.3.0).

Both replays use the analysis's processing order, so the simulator and the engine
see the same sequence. The analysis must already use the engine's block size
(vLLM automatic prefix caching, https://docs.vllm.ai/en/latest/design/prefix_caching/,
caches full blocks only, so a plan made at another block size isn't the plan the
engine ran). An engine whose block size, tokenizer or chat template differs from
the analysis is refused rather than compared.

Only two ``measured`` replays produce a ``verification`` block. A fixture replay
returns the plain analysis; its agreement and gap reports are still returned,
labeled ``fixture``, and can never report a win. Nothing here calls a model: the
engine behind ``replay()`` is the caller's.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from cachelens.agreement import (
    DEFAULT_THRESHOLD,
    AgreementJudge,
    AgreementReport,
    measure_agreement,
)
from cachelens.analyze import AnalysisConfig, run_analysis
from cachelens.compare import ComparisonReport, compare
from cachelens.records import RequestRecord
from cachelens.render import Renderer
from cachelens.replay import ReplayEngine, ReplayResult, replay
from cachelens.result import (
    AnalysisResult,
    BehaviorAgreement,
    CacheStats,
    EngineIdentity,
    MeasuredStats,
    SimulationGap,
    SimulationGaps,
    TemplateAgreement,
    Verification,
)


@dataclass(frozen=True)
class VerifyOutcome:
    result: AnalysisResult  # ``verification`` is set only when both replays were measured
    agreement: AgreementReport  # per-request detail; labeled ``measured`` or ``fixture``
    original_gap: ComparisonReport
    recommended_gap: ComparisonReport


def _measured(run: ReplayResult) -> MeasuredStats:
    rows = run.requests
    return MeasuredStats(
        provenance="measured",
        stats=CacheStats.from_counts(
            "measured",
            request_count=len(rows),
            prompt_tokens=sum(r.prompt_tokens for r in rows),
            cached_tokens=sum(r.cached_tokens for r in rows),
            hit_count=sum(r.cached_tokens > 0 for r in rows),
        ),
        ttft_median_s=median(r.ttft_s for r in rows),
    )


def _gap(report: ComparisonReport) -> SimulationGap:
    rows = report.requests
    return SimulationGap(
        simulated=CacheStats.from_counts(
            "simulated",
            request_count=len(rows),
            prompt_tokens=sum(r.prompt_tokens_simulated for r in rows),
            cached_tokens=sum(r.cached_tokens_simulated for r in rows),
            hit_count=sum(r.cached_tokens_simulated > 0 for r in rows),
        ),
        flagged_request_ids=[r.request_id for r in rows if r.flagged],
        prompt_mismatch_request_ids=[r.request_id for r in rows if not r.prompt_tokens_match],
    )


def verify(
    records: Sequence[RequestRecord],
    engine: ReplayEngine,
    *,
    config: AnalysisConfig | None = None,
    renderer: Renderer | None = None,
    trials: int = 3,
    threshold: float = DEFAULT_THRESHOLD,
    judge: AgreementJudge | None = None,
) -> VerifyOutcome:
    """Analyze ``records``, replay both variants on ``engine``, and attach what was measured."""
    # Checked here, not only in measure_agreement, so a bad value costs no replay.
    if not 0 <= threshold <= 1:
        raise ValueError(f"threshold must be between 0 and 1, got {threshold}")
    config = config or AnalysisConfig()
    renderer = renderer or Renderer(config.tokenizer_id)
    run = run_analysis(records, config, renderer)
    result = run.result
    if result.overall_after is None:
        raise ValueError("no recommendation applies a step, so there is nothing to verify")
    originals = [a.record for a in run.analyzed]
    template_of = {r.request_id: r.template_id for r in result.requests}

    original = replay(originals, engine, "original", trials)
    info = original.engine_info
    if info.block_size != config.block_size:
        raise ValueError(
            f"the engine's block size is {info.block_size} but the analysis used "
            f"{config.block_size}; analyze again with block_size={info.block_size}"
        )
    # The gap simulation uses the analysis's cache settings, so its numbers match `overall`.
    simulation = {
        "capacity_blocks": config.capacity_blocks,
        "recompute_last_token": config.recompute_last_token,
    }
    original_gap = compare(originals, original, renderer, **simulation)
    recommended = replay(run.restructured, engine, "recommended", trials)
    recommended_gap = compare(run.restructured, recommended, renderer, **simulation)
    agreement = measure_agreement(
        original, recommended, template_of, threshold=threshold, judge=judge
    )

    if agreement.provenance == "measured":
        verification = Verification(
            provenance="measured",
            engine=EngineIdentity(**info.model_dump()),
            trials=trials,
            original=_measured(original),
            recommended=_measured(recommended),
            agreement=BehaviorAgreement(
                provenance="measured",
                threshold=agreement.threshold,
                judge=agreement.judge,
                overall_rate=agreement.overall_rate,
                templates=[
                    TemplateAgreement(
                        provenance="measured",
                        template_id=t.template_id,
                        request_count=t.request_count,
                        agreed=t.agreed,
                        rate=t.rate,
                        cached_tokens_original=t.cached_tokens_original,
                        cached_tokens_recommended=t.cached_tokens_recommended,
                        win=t.win,
                    )
                    for t in agreement.templates
                ],
            ),
            simulation_gap=SimulationGaps(
                original=_gap(original_gap), recommended=_gap(recommended_gap)
            ),
        )
        metadata = result.metadata.model_copy(
            update={"provenance": [*result.metadata.provenance, "measured"]}
        )
        # Rebuilt, not copied, so Contract 3's cross-checks run on the verified result.
        result = AnalysisResult(
            **{**dict(result), "metadata": metadata, "verification": verification}
        )
    return VerifyOutcome(result, agreement, original_gap, recommended_gap)
