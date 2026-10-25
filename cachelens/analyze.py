"""The analysis pipeline: records in, ``AnalysisResult`` out.

order → render → group → simulate → per-request and per-template stats.
Every number produced here is ``simulated``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass

import cachelens
from cachelens.grouping import TemplateAssignment, assign_templates
from cachelens.records import RequestRecord
from cachelens.render import DEFAULT_TOKENIZER_ID, RenderedPrompt, Renderer
from cachelens.result import (
    AnalysisResult,
    CacheStats,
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
    analyzed = []
    for position, i in enumerate(order):
        record = records[i]
        rendered = renderer.render(record)
        outcome = cache.process(rendered.token_ids, extra_keys=(record.model,))
        boundary = rendered.final_message_token_start
        analyzed.append(
            AnalyzedRequest(
                order=position,
                record=record,
                template=templates[i],
                rendered=rendered,
                outcome=outcome,
                reusable_prefix_tokens=(boundary // config.block_size) * config.block_size,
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

    by_template: dict[str, list[AnalyzedRequest]] = defaultdict(list)
    for a in analyzed:
        by_template[a.template.template_id].append(a)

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
                stats=_stats(group),
                top_causes=[],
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
        misses=[],
    )
