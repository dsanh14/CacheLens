"""``cachelens verify`` (CAC-52), run against a scripted engine: no server, no network."""

import http.client
import json
import os
import subprocess
from typing import ClassVar

import pytest
from conftest import TINY_TOKENIZER
from typer.testing import CliRunner

import cachelens.vllm
from cachelens import cli
from cachelens.records import write_jsonl
from cachelens.replay import ReplayResult
from cachelens.result import AnalysisResult
from cachelens.simulator import VllmPrefixCache
from cachelens.synth import SynthConfig, generate

RESTART = "docker restart some-engine"


class ScriptedEngine:
    """Stands in for ``VllmEngine``: reports what a cold simulation would, labeled measured."""

    made: ClassVar[list["ScriptedEngine"]] = []
    fail: ClassVar[Exception | None] = None
    provenance: ClassVar[str] = "measured"

    def __init__(self, renderer, *, model, revision, block_size, restart, url):
        self.renderer, self.restart = renderer, restart
        self.options = {"model": model, "revision": revision, "block_size": block_size, "url": url}
        self.evidence = []
        ScriptedEngine.made.append(self)

    def replay(self, requests, *, variant, trials):
        if self.fail is not None:
            raise self.fail
        cache = VllmPrefixCache(block_size=self.options["block_size"])
        rows = []
        for record in requests:
            sim = cache.process(self.renderer.render(record).token_ids, (record.model,))
            rows.append({
                "request_id": record.request_id, "ttft_s": 0.25, "ttft_trials_s": [0.25] * trials,
                "output_text": "ok", "prompt_tokens": sim.prompt_tokens,
                "cached_tokens": sim.cached_tokens,
            })  # fmt: skip
        self.evidence.append({"variant": variant, "trials": [{"requests": rows}] * trials})
        return ReplayResult.model_validate({
            "variant": variant, "trials": trials, "provenance": self.provenance,
            "engine_info": {
                "tokenizer_id": self.renderer.tokenizer_id,
                "revision": self.options["revision"],
                "block_size": self.options["block_size"],
                "chat_template_hash": self.renderer.chat_template_hash,
            },
            "metrics_delta": {"prefix_cache_queries": 0, "prefix_cache_hits": 0},
            "requests": rows,
        })  # fmt: skip


@pytest.fixture(autouse=True)
def engine(monkeypatch):
    monkeypatch.setattr(cachelens.vllm, "VllmEngine", ScriptedEngine)
    monkeypatch.setattr(ScriptedEngine, "made", [])
    monkeypatch.setattr(ScriptedEngine, "fail", None)
    monkeypatch.setattr(ScriptedEngine, "provenance", "measured")
    return ScriptedEngine


@pytest.fixture
def trace(tmp_path):
    return _write_trace(tmp_path, "dynamic_field")


def _write_trace(tmp_path, fault):
    config = SynthConfig(n_requests=12, n_templates=1, seed=11, fault_mix={fault: 1.0},
                         instruction_words=(100, 200))  # fmt: skip
    path = tmp_path / f"{fault}.jsonl"
    write_jsonl(generate(config).records, path)
    return path


def _run(trace, output, *extra, drop=()):
    options = {
        "--output": str(output),
        "--tokenizer": TINY_TOKENIZER,
        "--vllm-url": "http://127.0.0.1:8000",
        "--revision": "rev-1",
        "--block-size": "16",
        "--restart-command": RESTART,
        "--trials": "2",
    }
    args = [x for key, value in options.items() if key not in drop for x in (key, value)]
    return CliRunner().invoke(cli.app, ["verify", str(trace), *args, *extra])


def test_verify_writes_a_verified_result_and_labels_what_it_prints(trace, tmp_path, engine):
    output = tmp_path / "verified.json"
    run = _run(trace, output)
    assert run.exit_code == 0, run.output
    result = AnalysisResult.model_validate_json(output.read_text())
    v = result.verification
    assert v is not None and v.trials == 2 and v.engine.revision == "rev-1"
    assert v.agreement.templates[0].win
    assert "(simulated" in run.output
    assert "measured on vLLM CPU" in run.output
    assert f"{v.recommended.stats.cached_token_share:.1%}" in run.output
    assert "0.25 s" in run.output
    assert "win" in run.output and "100.0%" in run.output
    assert f"wrote {output}" in run.output
    (made,) = engine.made
    assert made.options == {
        "model": TINY_TOKENIZER, "revision": "rev-1", "block_size": 16,
        "url": "http://127.0.0.1:8000",
    }  # fmt: skip


def test_model_can_differ_from_the_tokenizer(trace, tmp_path, engine):
    assert _run(trace, tmp_path / "o.json", "--model", "served-name").exit_code == 0
    assert engine.made[0].options["model"] == "served-name"


def test_threshold_reaches_the_result_and_the_summary(trace, tmp_path):
    output = tmp_path / "o.json"
    run = _run(trace, output, "--threshold", "1.0")
    assert run.exit_code == 0
    assert "threshold 100%" in run.output
    assert (
        AnalysisResult.model_validate_json(output.read_text()).verification.agreement.threshold == 1
    )


def test_evidence_is_written_when_asked(trace, tmp_path):
    evidence = tmp_path / "evidence.json"
    run = _run(trace, tmp_path / "o.json", "--evidence", str(evidence))
    assert run.exit_code == 0, run.output
    assert [e["variant"] for e in json.loads(evidence.read_text())] == ["original", "recommended"]


@pytest.mark.parametrize("fault", ["clean", "template_variant"])
def test_nothing_to_verify_writes_nothing(tmp_path, fault):
    output = tmp_path / "o.json"
    run = _run(_write_trace(tmp_path, fault), output)
    assert run.exit_code == 1
    assert "nothing to verify" in run.output
    assert not output.exists()


def test_a_failed_replay_writes_nothing_and_claims_no_measurement(trace, tmp_path, monkeypatch):
    monkeypatch.setattr(ScriptedEngine, "fail", TimeoutError("engine did not become healthy"))
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 1
    assert "replay failed" in run.output and "nothing was measured" in run.output
    assert not output.exists()


def test_a_replay_that_is_not_a_measurement_writes_nothing(trace, tmp_path, monkeypatch):
    monkeypatch.setattr(ScriptedEngine, "provenance", "fixture")
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 1
    assert "not a measurement" in run.output
    assert "measured on vLLM CPU" not in run.output
    assert not output.exists()


def test_a_bad_trace_or_tokenizer_fails_before_the_engine_is_built(trace, tmp_path, engine):
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n")
    assert _run(bad, tmp_path / "o.json").exit_code == 2
    missing = str(tmp_path / "no-such-tokenizer")
    assert _run(trace, tmp_path / "o.json", "--tokenizer", missing).exit_code == 2
    assert engine.made == []


@pytest.mark.parametrize(
    "option", ["--vllm-url", "--revision", "--block-size", "--restart-command"]
)
def test_engine_options_are_required(trace, tmp_path, option, engine):
    run = _run(trace, tmp_path / "o.json", drop=(option,))
    assert run.exit_code == 2
    assert engine.made == []


@pytest.mark.parametrize("url", ["127.0.0.1:8000", "file:///etc/passwd", "ftp://host"])
def test_url_must_be_http(trace, tmp_path, url, engine):
    run = _run(trace, tmp_path / "o.json", "--vllm-url", url)
    assert run.exit_code == 2
    assert engine.made == []


@pytest.mark.parametrize("option", ["--output", "--evidence"])
def test_verify_refuses_to_overwrite_its_input(trace, tmp_path, option):
    before = trace.read_bytes()
    run = _run(trace, tmp_path / "o.json", option, str(trace))
    assert run.exit_code == 2
    assert trace.read_bytes() == before


def test_evidence_must_differ_from_output(trace, tmp_path):
    output = tmp_path / "o.json"
    assert _run(trace, output, "--evidence", str(output)).exit_code == 2


def test_empty_restart_command_is_rejected(trace, tmp_path):
    assert _run(trace, tmp_path / "o.json", "--restart-command", "  ").exit_code == 2


# --- the restart callable: run the command without a shell, then wait for /health ---


class _Health:
    def close(self):
        pass


def test_restart_runs_the_command_then_waits_for_health(monkeypatch):
    ran, polled = [], []

    def urlopen(url, timeout):
        polled.append(url)
        if len(polled) < 3:
            raise OSError("connection refused")
        return _Health()

    monkeypatch.setattr(cli.subprocess, "run", lambda argv, check: ran.append((argv, check)))
    monkeypatch.setattr(cli.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    cli._restarter("docker restart 'my engine'; rm -rf /", "http://h:1", 60)()
    assert ran == [(["docker", "restart", "my engine;", "rm", "-rf", "/"], True)]  # no shell
    assert polled == ["http://h:1/health"] * 3


def test_restart_gives_up_after_the_timeout(monkeypatch):
    def refuse(url, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(cli.subprocess, "run", lambda argv, check: None)
    monkeypatch.setattr(cli.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    with pytest.raises(TimeoutError, match="healthy"):
        cli._restarter("true", "http://h:1", 0)()


def test_a_failing_restart_command_is_an_error(monkeypatch):
    def fail(argv, check):
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(cli.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        cli._restarter("false", "http://h:1", 1)()


# --- Marc's review of #47: fail on unwritable paths before the replay; name engine errors ---


@pytest.mark.parametrize("option", ["--output", "--evidence"])
def test_a_missing_output_directory_fails_before_the_replay(trace, tmp_path, option, engine):
    output = tmp_path / "o.json"
    run = _run(trace, output, option, str(tmp_path / "no-such-dir" / "file.json"))
    assert run.exit_code == 2
    assert engine.made == []
    assert not output.exists()


@pytest.mark.parametrize("option", ["--output", "--evidence"])
def test_an_output_that_is_a_directory_fails_before_the_replay(trace, tmp_path, option, engine):
    run = _run(trace, tmp_path / "o.json", option, str(tmp_path))
    assert run.exit_code == 2
    assert engine.made == []


def test_evidence_is_written_before_the_result(trace, tmp_path, monkeypatch):
    written = []
    write_text = cli.Path.write_text

    def record(self, *args, **kwargs):
        written.append(self.name)
        return write_text(self, *args, **kwargs)

    monkeypatch.setattr(cli.Path, "write_text", record)
    run = _run(trace, tmp_path / "o.json", "--evidence", str(tmp_path / "e.json"))
    assert run.exit_code == 0, run.output
    assert written == ["e.json", "o.json"]


@pytest.mark.parametrize(
    "error",
    [
        ValueError("incomplete SSE response: need a generated token, usage, and DONE"),
        http.client.IncompleteRead(b"partial"),
        subprocess.CalledProcessError(1, ["docker", "restart", "x"]),
    ],
)
def test_engine_errors_mid_replay_are_replay_failures(trace, tmp_path, monkeypatch, error):
    monkeypatch.setattr(ScriptedEngine, "fail", error)
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 1 and isinstance(run.exception, SystemExit)
    assert "replay failed" in run.output and type(error).__name__ in run.output
    assert "verify stopped" not in run.output
    assert not output.exists()


# --- Greptile on #47: read-only paths must also fail before the replay ---

needs_permissions = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file permissions"
)


@needs_permissions
@pytest.mark.parametrize("option", ["--output", "--evidence"])
def test_a_read_only_file_fails_before_the_replay(trace, tmp_path, option, engine):
    locked = tmp_path / "locked.json"
    locked.write_text("keep me")
    locked.chmod(0o444)
    run = _run(trace, tmp_path / "o.json", option, str(locked))
    assert run.exit_code == 2
    assert engine.made == []
    assert locked.read_text() == "keep me"


@needs_permissions
@pytest.mark.parametrize("option", ["--output", "--evidence"])
def test_a_read_only_directory_fails_before_the_replay(trace, tmp_path, option, engine):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        run = _run(trace, tmp_path / "o.json", option, str(locked / "new.json"))
    finally:
        locked.chmod(0o755)
    assert run.exit_code == 2
    assert engine.made == []


def test_a_write_that_fails_after_the_replay_exits_cleanly(trace, tmp_path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise OSError("disk full")

    output = tmp_path / "o.json"
    monkeypatch.setattr(cli.Path, "write_text", refuse)
    run = _run(trace, output)
    assert run.exit_code == 1 and isinstance(run.exception, SystemExit)
    assert "could not save the result" in run.output and "disk full" in run.output
    assert "measured on vLLM CPU" in run.output  # the numbers were still printed
