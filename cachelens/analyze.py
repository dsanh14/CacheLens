"""The analysis pipeline: records in, ``AnalysisResult`` out.

order → render → group → simulate → find divergences → classify misses →
per-request and per-template stats → restructuring plan. Every number produced
here is ``simulated``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace

import cachelens
from cachelens.classify import MissClassifier
from cachelens.divergence import DivergenceFinding, find_divergences
from cachelens.grouping import TemplateAssignment, assign_templates
from cachelens.records import RequestRecord
from cachelens.render import DEFAULT_TOKENIZER_ID, RenderedPrompt, Renderer
from cachelens.restructure import restructure
from cachelens.result import (
    AnalysisResult,
    CacheStats,
    CauseSummary,
    Divergence,
    Miss,
    Recommendation,
    RequestOutcome,
    RunMetadata,
    TemplateSummary,
)
from cachelens.simulator import DEFAULT_BLOCK_SIZE, CacheOutcome, VllmPrefixCache, processing_order


@dataclass(frozen=True)
class AnalysisConfig:
    tokenizer_id: str = DEFAULT_TOKENIZER_ID
    block_size: int = DEFAULT_BLOCK_SIZE
    capacity_blocks: int | None = None
    rule_set: str = "vllm"
    recompute_last_token: bool = True


@dataclass(frozen=True)
class AnalyzedRequest:
    """Everything later stages (divergence, classification) need about one request."""

    order: int
    record: RequestRecord
    template: TemplateAssignment
    rendered: RenderedPrompt
    outcome: CacheOutcome
    reusable_prefix_tokens: int
    unbounded_cached_tokens: int  # what an unbounded cache would have served

    @property
    def is_miss(self) -> bool:
        """Less was cached than everything before the final message (the expected tail)."""
        return self.outcome.cached_tokens < self.reusable_prefix_tokens


def _make_cache(config: AnalysisConfig) -> VllmPrefixCache:
    if config.rule_set != "vllm":
        raise ValueError(f"unknown rule set {config.rule_set!r}; only 'vllm' ships today")
    return VllmPrefixCache(
        block_size=config.block_size,
        capacity_blocks=config.capacity_blocks,
        recompute_last_token=config.recompute_last_token,
    )


def simulate(
    records: Sequence[RequestRecord], config: AnalysisConfig, renderer: Renderer
) -> list[AnalyzedRequest]:
    """Render, group, and run the cache over ``records`` in processing order."""
    order = processing_order(records)
    templates = assign_templates(records)
    cache = _make_cache(config)
    unbounded = (
        _make_cache(replace(config, capacity_blocks=None)) if config.capacity_blocks else None
    )
    analyzed = []
    for position, i in enumerate(order):
        record = records[i]
        rendered = renderer.render(record)
        outcome = cache.process(rendered.token_ids, extra_keys=(record.model,))
        shadow = unbounded.process(rendered.token_ids, (record.model,)) if unbounded else outcome
        boundary = rendered.final_message_token_start
        analyzed.append(
            AnalyzedRequest(
                order=position,
                record=record,
                template=templates[i],
                rendered=rendered,
                outcome=outcome,
                reusable_prefix_tokens=(boundary // config.block_size) * config.block_size,
                unbounded_cached_tokens=shadow.cached_tokens,
            )
        )
    return analyzed


def _stats(requests: Sequence[AnalyzedRequest]) -> CacheStats:
    return CacheStats.from_counts(
        "simulated",
        request_count=len(requests),
        prompt_tokens=sum(r.outcome.prompt_tokens for r in requests),
        cached_tokens=sum(r.outcome.cached_tokens for r in requests),
        hit_count=sum(r.outcome.hit for r in requests),
    )


def _divergence_model(finding: DivergenceFinding, analyzed: Sequence[AnalyzedRequest]):
    seg = finding.segment
    return Divergence(
        reference_request_id=analyzed[finding.reference].record.request_id,
        token_index=finding.token_index,
        char_index=finding.char_index,
        segment_kind=seg.kind if seg else "template",
        message_index=seg.index if seg and seg.kind == "message" else None,
        tool_index=seg.index if seg and seg.kind == "tool" else None,
        role=seg.role if seg else None,
        in_tool_schema=finding.in_tool_schema,
    )


def _misses(analyzed: Sequence[AnalyzedRequest], config: AnalysisConfig) -> list[Miss]:
    findings = find_divergences(analyzed, config.block_size)
    classifier = MissClassifier(analyzed, findings, config.block_size)
    misses = []
    for position, req in enumerate(analyzed):
        if not req.is_miss:
            continue
        finding = findings[position]
        misses.append(
            Miss(
                provenance="simulated",
                request_id=req.record.request_id,
                template_id=req.template.template_id,
                cached_tokens=req.outcome.cached_tokens,
                reusable_prefix_tokens=req.reusable_prefix_tokens,
                tokens_lost=req.reusable_prefix_tokens - req.outcome.cached_tokens,
                divergence=_divergence_model(finding, analyzed) if finding else None,
                cause=classifier.classify(position),
            )
        )
    return misses


def _top_causes(misses: Sequence[Miss]) -> list[CauseSummary]:
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for miss in misses:
        counts[miss.cause.label][0] += 1
        counts[miss.cause.label][1] += miss.tokens_lost
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1][1], kv[0]))
    return [
        CauseSummary(provenance="simulated", label=label, miss_count=n, tokens_lost=lost)
        for label, (n, lost) in ranked
    ]


def analyze(
    records: Sequence[RequestRecord],
    config: AnalysisConfig | None = None,
    renderer: Renderer | None = None,
) -> AnalysisResult:
    config = config or AnalysisConfig()
    renderer = renderer or Renderer(config.tokenizer_id)
    if renderer.tokenizer_id != config.tokenizer_id:
        raise ValueError(
            f"renderer uses tokenizer {renderer.tokenizer_id!r} but the config says "
            f"{config.tokenizer_id!r}; the saved config must name the tokenizer that ran"
        )
    analyzed = simulate(records, config, renderer)
    misses = _misses(analyzed, config)
    misses_by_template: dict[str, list[Miss]] = defaultdict(list)
    for miss in misses:
        misses_by_template[miss.template_id].append(miss)

    by_template: dict[str, list[AnalyzedRequest]] = defaultdict(list)
    for a in analyzed:
        by_template[a.template.template_id].append(a)

    template_stats = {tid: _stats(group) for tid, group in by_template.items()}
    restructuring = restructure(
        [a.record for a in analyzed], [a.template.template_id for a in analyzed], misses
    )
    recommendations = [
        Recommendation(
            template_id=tid,
            steps=steps,
            before=template_stats[tid],
            after=None,
            example_request_id=None,
            prompt_diff=None,
        )
        for tid, steps in sorted(restructuring.steps.items())
    ]

    segments = [s for a in analyzed for s in a.rendered.segments]
    unmapped = sum(not s.mapped for s in segments)
    return AnalysisResult(
        metadata=RunMetadata(
            cachelens_version=cachelens.__version__,
            tokenizer_id=renderer.tokenizer_id,
            chat_template_hash=renderer.chat_template_hash,
            rule_set=config.rule_set,
            block_size=config.block_size,
            cache_capacity_blocks=config.capacity_blocks,
            config=asdict(config),
            request_count=len(analyzed),
            unmapped_segment_rate=unmapped / len(segments) if segments else 0.0,
            provenance=["simulated"],
        ),
        overall=_stats(analyzed),
        templates=[
            TemplateSummary(
                template_id=tid,
                template_id_source=group[0].template.source,
                stats=template_stats[tid],
                top_causes=_top_causes(misses_by_template[tid]),
            )
            for tid, group in sorted(by_template.items())
        ],
        requests=[
            RequestOutcome(
                provenance="simulated",
                request_id=a.record.request_id,
                template_id=a.template.template_id,
                order=a.order,
                prompt_tokens=a.outcome.prompt_tokens,
                cached_tokens=a.outcome.cached_tokens,
                hit=a.outcome.hit,
                reusable_prefix_tokens=a.reusable_prefix_tokens,
            )
            for a in analyzed
        ],
        misses=misses,
        recommendations=recommendations,
    )
