import os

import pytest
from conftest import TINY_TOKENIZER
from typer.testing import CliRunner

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.cli import app
from cachelens.records import RequestRecord, write_jsonl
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


def test_renderer_must_match_the_configured_tokenizer(trace, renderer):
    with pytest.raises(ValueError, match="tokenizer"):
        analyze(trace.records, AnalysisConfig(tokenizer_id="some/other-model"), renderer)


def _cli(*args):
    return CliRunner().invoke(app, ["analyze", *map(str, args), "--tokenizer", TINY_TOKENIZER])


@pytest.mark.parametrize("link", ["same-path", "symlink", "hardlink"])
def test_cli_analyze_refuses_to_overwrite_its_input(tmp_path, trace, link):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    before = path.read_text()
    out = path
    if link == "symlink":
        out = tmp_path / "out.json"
        out.symlink_to(path)
    elif link == "hardlink":
        out = tmp_path / "out.json"
        os.link(path, out)
    run = _cli(path, "-o", out)
    assert run.exit_code == 2, run.output
    assert "Invalid value" in run.output
    assert path.read_text() == before


@pytest.mark.parametrize("option", [["--block-size", "0"], ["--capacity-blocks", "0"]])
def test_cli_analyze_rejects_non_positive_sizes(tmp_path, trace, option):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    run = _cli(path, "-o", tmp_path / "r.json", *option)
    assert run.exit_code == 2, run.output
    assert not (tmp_path / "r.json").exists()


def test_cli_analyze_reports_a_malformed_trace_line(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("{not json}\n")
    run = _cli(path, "-o", tmp_path / "r.json")
    assert run.exit_code == 2, run.output
    assert "Invalid value" in run.output and "line 1" in run.output


def test_cli_analyze_reports_a_missing_trace(tmp_path):
    run = _cli(tmp_path / "missing.jsonl", "-o", tmp_path / "r.json")
    assert run.exit_code == 2, run.output


def test_cli_analyze_reports_an_unloadable_tokenizer(tmp_path, trace):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    args = [
        "analyze",
        str(path),
        "-o",
        str(tmp_path / "r.json"),
        "--tokenizer",
        str(tmp_path / "nope"),
    ]
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 2, run.output
    assert "Invalid value" in run.output and "--tokenizer" in run.output


def test_cli_analyze_reports_a_request_it_cannot_render(tmp_path):
    image = [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]
    record = RequestRecord("img-1", None, "vllm", "m", [{"role": "user", "content": image}])
    path = tmp_path / "trace.jsonl"
    write_jsonl([record], path)
    run = _cli(path, "-o", tmp_path / "r.json")
    assert run.exit_code == 2, run.output
    assert "Invalid value" in run.output and "img-1" in run.output


def test_cli_analyze_writes_a_readable_plan(tmp_path, trace):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    plan = tmp_path / "plan.txt"
    run = _cli(path, "-o", tmp_path / "r.json", "--plan", plan)
    assert run.exit_code == 0, run.output
    parsed = AnalysisResult.model_validate_json((tmp_path / "r.json").read_text())
    assert parsed.recommendations
    text = plan.read_text()
    assert all(r.template_id in text for r in parsed.recommendations)
    assert f"wrote {plan}" in run.output


def test_cli_analyze_refuses_to_write_the_plan_over_its_input(tmp_path, trace):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    before = path.read_text()
    run = _cli(path, "-o", tmp_path / "r.json", "--plan", path)
    assert run.exit_code == 2, run.output
    assert path.read_text() == before
    assert not (tmp_path / "r.json").exists()


@pytest.mark.parametrize("alias", ["same-path", "symlink", "new-symlink"])
def test_cli_analyze_refuses_a_plan_that_would_overwrite_the_result(tmp_path, trace, alias):
    path = tmp_path / "trace.jsonl"
    write_trace(trace, path)
    out = tmp_path / "r.json"
    plan = out
    if alias == "symlink":
        out.write_text("{}")
        plan = tmp_path / "plan.txt"
        plan.symlink_to(out)
    elif alias == "new-symlink":  # neither exists yet
        plan = tmp_path / "plan.txt"
        plan.symlink_to(out)
    run = _cli(path, "-o", out, "--plan", plan)
    assert run.exit_code == 2, run.output
    assert "'--plan'" in run.output
    assert not out.exists() or out.read_text() == "{}"


# --- Review follow-ups ---------------------------------------------------------


def _clean_log():
    system = "Follow the support policy carefully and answer politely. " * 6
    return [
        RequestRecord(
            request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": f"Question number {i}?"}],
            tools=None, template_id="t",
        )
        for i in range(4)
    ]  # fmt: skip


def test_nothing_to_project_leaves_the_projection_null(renderer):
    result = analyze(_clean_log(), CONFIG, renderer)
    assert result.recommendations == []
    assert result.overall_after is None


def test_a_projection_exists_when_a_step_was_applied(result):
    assert any(s.applied for r in result.recommendations for s in r.steps)
    assert result.overall_after is not None
    assert result.overall_after.provenance == "simulated"


def test_a_changed_record_that_renders_the_same_has_no_prompt_diff(renderer):
    from dataclasses import replace

    from cachelens.analyze import _resimulate, simulate

    analyzed = simulate(_clean_log(), CONFIG, renderer)
    same_text = [replace(a.record) for a in analyzed]  # new objects, identical content
    assert _resimulate(analyzed, same_text, CONFIG, renderer).diffs == {}
