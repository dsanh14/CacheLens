"""The verify pipeline (CAC-51): analysis + both replays + agreement + simulation gap.

No engine runs here. ``FakeReplayEngine`` covers the fixture path; ``Scripted`` hands
back hand-built results labeled ``measured`` so the measured path can be checked too.
"""

from statistics import median

import pytest
from conftest import TINY_TOKENIZER

import cachelens.verify
from cachelens.analyze import AnalysisConfig, analyze, run_analysis
from cachelens.replay import FakeReplayEngine, ReplayResult
from cachelens.result import AnalysisResult
from cachelens.simulator import VllmPrefixCache
from cachelens.synth import SynthConfig, generate
from cachelens.verify import verify

BLOCK = 16
CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=BLOCK)


def _trace(fault="dynamic_field"):
    config = SynthConfig(n_requests=12, n_templates=1, seed=11, fault_mix={fault: 1.0},
                         instruction_words=(100, 200))  # fmt: skip
    return list(generate(config).records)


class Scripted:
    """A ``ReplayEngine`` that returns the results it was given, label included."""

    def __init__(self, results):
        self.results = results
        self.calls = []

    def replay(self, requests, *, variant, trials):
        self.calls.append((variant, list(requests)))
        return self.results[variant]


def _replay(records, renderer, variant, *, provenance="measured", outputs=None, ttft=None,
            cached=None, prompt=None, block=BLOCK, **engine):  # fmt: skip
    """A replay whose token counts equal a cold simulation of ``records``, unless overridden."""
    cache = VllmPrefixCache(block_size=block)
    rows = []
    for i, record in enumerate(records):
        sim = cache.process(renderer.render(record).token_ids, (record.model,))
        t = ttft[i] if ttft else 0.5
        rows.append({
            "request_id": record.request_id,
            "ttft_s": t,
            "ttft_trials_s": [t, t],
            "output_text": outputs[i] if outputs else f"answer {i}",
            "prompt_tokens": (prompt or {}).get(i, sim.prompt_tokens),
            "cached_tokens": (cached or {}).get(i, sim.cached_tokens),
        })  # fmt: skip
    info = {
        "tokenizer_id": renderer.tokenizer_id,
        "revision": "fixture-v1",
        "block_size": block,
        "chat_template_hash": renderer.chat_template_hash,
    } | engine
    return ReplayResult.model_validate({
        "variant": variant, "trials": 2, "provenance": provenance, "engine_info": info,
        "metrics_delta": {"prefix_cache_queries": 0, "prefix_cache_hits": 0}, "requests": rows,
    })  # fmt: skip


@pytest.fixture
def run(renderer):
    return run_analysis(_trace(), CONFIG, renderer)


def _engine(run, renderer, original=None, recommended=None):
    return Scripted({
        "original": _replay([a.record for a in run.analyzed], renderer, "original",
                            **(original or {})),
        "recommended": _replay(run.restructured, renderer, "recommended", **(recommended or {})),
    })  # fmt: skip


def _verify(engine, renderer, records=None, **kwargs):
    return verify(records or _trace(), engine, config=CONFIG, renderer=renderer, trials=2, **kwargs)


def test_run_analysis_keeps_analyze_unchanged(run, renderer):
    assert run.result == analyze(_trace(), CONFIG, renderer)
    assert len(run.restructured) == len(run.analyzed) == 12
    assert any(new is not a.record for a, new in zip(run.analyzed, run.restructured, strict=True))


def test_measured_replay_fills_verification(run, renderer):
    outcome = _verify(_engine(run, renderer), renderer)
    v = outcome.result.verification
    assert v is not None and v.provenance == "measured" and v.trials == 2
    assert "measured" in outcome.result.metadata.provenance
    assert (v.engine.block_size, v.engine.revision) == (BLOCK, "fixture-v1")
    assert v.engine.chat_template_hash == renderer.chat_template_hash
    # The scripted engine reports what a cold simulation would, so both sides agree.
    assert v.original.stats.cached_tokens == run.result.overall.cached_tokens
    assert v.recommended.stats.cached_tokens == run.result.overall_after.cached_tokens
    assert v.recommended.stats.cached_tokens > v.original.stats.cached_tokens
    for gap, measured in ((v.simulation_gap.original, v.original),
                          (v.simulation_gap.recommended, v.recommended)):  # fmt: skip
        assert gap.simulated == measured.stats.model_copy(update={"provenance": "simulated"})
        assert gap.flagged_request_ids == gap.prompt_mismatch_request_ids == []
    (template,) = v.agreement.templates
    assert (template.agreed, template.rate, template.win) == (12, 1.0, True)
    assert v.agreement.overall_rate == 1.0 and v.agreement.judge == "none"
    # Everything but the replay is the plain analysis, and the whole result is valid Contract 3.
    plain = outcome.result.model_copy(
        update={"verification": None, "metadata": run.result.metadata}
    )
    assert plain == run.result
    assert AnalysisResult.model_validate_json(outcome.result.model_dump_json()) == outcome.result


def test_fixture_replay_leaves_no_verification(run, renderer):
    scripted = _engine(run, renderer).results
    outcome = _verify(FakeReplayEngine(scripted), renderer)
    assert outcome.result == run.result
    assert outcome.result.verification is None
    assert outcome.agreement.provenance == "fixture"
    assert not any(t.win for t in outcome.agreement.templates)
    assert outcome.original_gap.measured_provenance == "fixture"


def test_replays_run_in_processing_order_with_the_restructured_prompts(run, renderer):
    engine = _engine(run, renderer)
    outcome = _verify(engine, renderer, records=_trace()[::-1])  # file order reversed
    ordered = [r.request_id for r in outcome.result.requests]
    assert ordered == [a.record.request_id for a in run.analyzed]
    (first, original), (second, recommended) = engine.calls
    assert (first, second) == ("original", "recommended")
    assert [r.request_id for r in original] == [r.request_id for r in recommended] == ordered
    assert original == [a.record for a in run.analyzed]
    assert recommended == list(run.restructured)


def test_disagreeing_outputs_block_the_win(run, renderer):
    outputs = [f"answer {i}" for i in range(11)] + ["something else"]
    outcome = _verify(_engine(run, renderer, recommended={"outputs": outputs}), renderer)
    (template,) = outcome.result.verification.agreement.templates
    assert template.agreed == 11 and template.rate == pytest.approx(11 / 12)
    assert not template.win
    assert outcome.result.verification.agreement.overall_rate == pytest.approx(11 / 12)


def test_threshold_decides_the_win(run, renderer):
    outputs = [f"answer {i}" for i in range(11)] + ["something else"]
    engine = _engine(run, renderer, recommended={"outputs": outputs})
    outcome = _verify(engine, renderer, threshold=0.9)
    assert outcome.result.verification.agreement.threshold == 0.9
    assert outcome.result.verification.agreement.templates[0].win


def test_a_gap_over_one_block_is_flagged_by_request(run, renderer):
    last = run.analyzed[-1].record.request_id
    engine = _engine(run, renderer, original={"cached": {11: 0}})
    v = _verify(engine, renderer).result.verification
    assert run.analyzed[-1].outcome.cached_tokens > BLOCK
    assert v.simulation_gap.original.flagged_request_ids == [last]
    assert v.simulation_gap.recommended.flagged_request_ids == []
    assert v.original.stats.cached_tokens < v.simulation_gap.original.simulated.cached_tokens


def test_prompt_token_mismatches_are_listed_by_request(run, renderer):
    first = run.analyzed[0].record.request_id
    tokens = run.analyzed[0].outcome.prompt_tokens
    engine = _engine(run, renderer, recommended={"prompt": {0: tokens + 100}})
    v = _verify(engine, renderer).result.verification
    assert v.simulation_gap.recommended.prompt_mismatch_request_ids == [first]
    assert v.simulation_gap.original.prompt_mismatch_request_ids == []


def test_ttft_is_the_median_over_requests(run, renderer):
    ttft = [0.1 * (i + 1) for i in range(11)] + [60.0]  # one cold outlier
    v = _verify(_engine(run, renderer, original={"ttft": ttft}), renderer).result.verification
    assert v.original.ttft_median_s == pytest.approx(median(ttft))
    assert v.recommended.ttft_median_s == 0.5


@pytest.mark.parametrize(
    ("engine_info", "message"),
    [
        ({"block_size": 32}, "block size"),
        ({"tokenizer_id": "other/tokenizer"}, "tokenizer"),
        ({"chat_template_hash": "sha256:" + "0" * 64}, "chat template"),
    ],
)
def test_an_engine_that_differs_from_the_analysis_is_refused(run, renderer, engine_info, message):
    engine = _engine(run, renderer, original=engine_info, recommended=engine_info)
    with pytest.raises(ValueError, match=message):
        _verify(engine, renderer)


def test_block_size_mismatch_is_refused_before_the_second_replay(run, renderer):
    engine = _engine(run, renderer, original={"block_size": 32}, recommended={"block_size": 32})
    with pytest.raises(ValueError, match="block_size=32"):
        _verify(engine, renderer)
    assert [variant for variant, _ in engine.calls] == ["original"]


def test_a_real_run_cannot_be_mixed_with_a_fixture(run, renderer):
    engine = _engine(run, renderer, recommended={"provenance": "fixture"})
    with pytest.raises(ValueError, match="provenance"):
        _verify(engine, renderer)


@pytest.mark.parametrize("fault", ["clean", "template_variant"])
def test_nothing_is_replayed_when_no_step_applies(renderer, fault):
    engine = Scripted({})
    with pytest.raises(ValueError, match="nothing to verify"):
        _verify(engine, renderer, records=_trace(fault))
    assert engine.calls == []


def test_config_tokenizer_must_be_the_renderers(renderer):
    with pytest.raises(ValueError, match="tokenizer"):
        verify(_trace(), Scripted({}), config=AnalysisConfig(block_size=BLOCK), renderer=renderer)


def test_the_gap_simulation_uses_the_analysis_cache_settings(run, renderer, monkeypatch):
    seen = []

    def spy(records, replay, renderer, **settings):
        seen.append(settings)
        return real(records, replay, renderer, **settings)

    real = cachelens.verify.compare
    monkeypatch.setattr(cachelens.verify, "compare", spy)
    config = AnalysisConfig(
        tokenizer_id=TINY_TOKENIZER, block_size=BLOCK, capacity_blocks=4096,
        recompute_last_token=False,
    )  # fmt: skip
    verify(_trace(), _engine(run, renderer), config=config, renderer=renderer, trials=2)
    assert seen == [{"capacity_blocks": 4096, "recompute_last_token": False}] * 2


@pytest.mark.parametrize("threshold", [95, -0.1])
def test_a_bad_threshold_is_refused_before_any_replay(renderer, threshold):
    engine = Scripted({})
    with pytest.raises(ValueError, match="threshold"):
        _verify(engine, renderer, threshold=threshold)
    assert engine.calls == []
