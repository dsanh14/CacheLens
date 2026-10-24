import pytest
from conftest import TINY_TOKENIZER
from typer.testing import CliRunner

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.cli import app
from cachelens.result import AnalysisResult
from cachelens.synth import SynthConfig, generate, write_trace

CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=16)


@pytest.fixture(scope="module")
def trace():
    return generate(SynthConfig(n_requests=80, n_templates=5, seed=4,
                                instruction_words=(40, 80)))  # fmt: skip


@pytest.fixture(scope="module")
def result(trace, renderer):
    return analyze(trace.records, CONFIG, renderer)


def test_result_validates_and_is_labeled_simulated(result):
    AnalysisResult.model_validate_json(result.model_dump_json())
    assert result.metadata.provenance == ["simulated"]
    assert result.overall.provenance == "simulated"
    assert result.metadata.block_size == 16
    assert result.metadata.chat_template_hash.startswith("sha256:")
    assert result.metadata.unmapped_segment_rate == 0.0


def test_analysis_is_deterministic(trace, renderer, result):
    assert analyze(trace.records, CONFIG, renderer) == result


def test_template_stats_sum_to_overall(result):
    assert sum(t.stats.request_count for t in result.templates) == result.overall.request_count
    assert sum(t.stats.cached_tokens for t in result.templates) == result.overall.cached_tokens
    assert [r.order for r in result.requests] == list(range(80))


def test_clean_templates_reuse_everything_but_the_user_turn(trace, result):
    clean = {label.template_id for label in trace.labels if label.fault == "clean"}
    assert clean
    for template in clean:
        rows = [r for r in result.requests if r.template_id == template]
        # Cold start: only boilerplate shared with other templates is reused.
        assert rows[0].cached_tokens < rows[0].reusable_prefix_tokens
        assert all(r.cached_tokens >= r.reusable_prefix_tokens for r in rows[1:])


def test_dynamic_field_templates_reuse_almost_nothing(trace, result):
    dynamic = {label.template_id for label in trace.labels if label.fault == "dynamic_field"}
    for template in dynamic:
        stats = next(t.stats for t in result.templates if t.template_id == template)
        assert stats.cached_token_share < 0.2


def test_inferred_template_source_is_exposed(renderer):
    trace = generate(SynthConfig(n_requests=10, n_templates=2, include_template_id=False))
    result = analyze(trace.records, CONFIG, renderer)
    assert {t.template_id_source for t in result.templates} == {"inferred"}


def test_unknown_rule_set_is_rejected(trace, renderer):
    with pytest.raises(ValueError, match="rule set"):
        analyze(trace.records, AnalysisConfig(tokenizer_id=TINY_TOKENIZER, rule_set="x"), renderer)


def test_cli_analyze_writes_valid_result(tmp_path, trace):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    out = tmp_path / "result.json"
    args = [
        "analyze",
        str(path),
        "-o",
        str(out),
        "--tokenizer",
        TINY_TOKENIZER,
        "--block-size",
        "16",
    ]
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 0, run.output
    parsed = AnalysisResult.model_validate_json(out.read_text())
    assert parsed.metadata.request_count == 80
    assert "cached-token share" in run.output and "simulated" in run.output
