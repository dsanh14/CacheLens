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

    def __init__(
        self, renderer, *, model, revision, block_size, restart, url, max_output_tokens=256
    ):
        self.renderer, self.restart = renderer, restart
        self.options = {"model": model, "revision": revision, "block_size": block_size, "url": url}
        self.options["max_output_tokens"] = max_output_tokens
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
        raw = [
            {
                **{k: v for k, v in row.items() if k != "ttft_trials_s"},
                "finish_reason": "stop",
                "completion_tokens": 2,
                "stream_complete": True,
                "stream_error": None,
            }
            for row in rows
        ]
        self.evidence.append(
            {
                "variant": variant,
                "trials": [
                    {
                        "requests": raw,
                        "queries": sum(r["prompt_tokens"] for r in rows),
                        "hits": sum(r["cached_tokens"] for r in rows),
                    }
                ]
                * trials,
            }
        )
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
        "max_output_tokens": 256,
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


def test_output_budget_and_task_checks_produce_a_bound_review(trace, tmp_path, engine):
    # A complete checked replay persists a review tied to the exact verified JSON bytes.
    from cachelens.records import read_jsonl
    from cachelens.review import ReviewFile, validate_review

    checks = tmp_path / "checks.json"
    checks.write_text(
        json.dumps(
            {
                "version": "1.0.0",
                "description": "Accept the declared support answer",
                "requests": {
                    r.request_id: {"kind": "text_one_of", "answers": ["ok"]}
                    for r in read_jsonl(trace)
                },
            }
        )
    )
    output = tmp_path / "o.json"
    run = _run(trace, output, "--checks", str(checks), "--max-output-tokens", "73")
    assert run.exit_code == 0, run.output
    attachment = ReviewFile.model_validate_json((tmp_path / "o.review.json").read_text())
    summary = validate_review(
        attachment, AnalysisResult.model_validate_json(output.read_bytes()), output.read_bytes()
    )
    assert summary.original.passed == summary.recommended.passed == 12
    assert engine.made[0].options["max_output_tokens"] == 73


def test_incomplete_task_check_coverage_is_rejected_before_engine_creation(trace, tmp_path, engine):
    # Wrong expectation coverage cannot consume inference or become an implicit pass.
    checks = tmp_path / "checks.json"
    checks.write_text(
        json.dumps(
            {
                "version": "1.0.0",
                "description": "Missing expectations",
                "requests": {},
            }
        )
    )
    run = _run(trace, tmp_path / "o.json", "--checks", str(checks))
    assert run.exit_code == 2 and "coverage" in run.output
    assert engine.made == []


def test_verify_hashes_and_replays_one_trace_snapshot(trace, tmp_path, monkeypatch):
    # Rotating a live log after capture cannot bind execution to different input bytes.
    import hashlib

    original = trace.read_bytes()
    read = cli.Path.read_bytes

    def rotate_after_capture(path):
        data = read(path)
        if path == trace:
            trace.write_text("the live log rotated\n")
        return data

    monkeypatch.setattr(cli.Path, "read_bytes", rotate_after_capture)
    output = tmp_path / "v.json"
    run = _run(trace, output)
    assert run.exit_code == 0, run.output
    saved = json.loads((tmp_path / "v.review.json").read_text())
    assert saved["trace_sha256"] == hashlib.sha256(original).hexdigest()
    assert len(AnalysisResult.model_validate_json(output.read_bytes()).requests) == 12


@pytest.mark.parametrize("option", ["--output", "--evidence", "--review-output"])
def test_existing_verify_destinations_fail_before_inference(trace, tmp_path, engine, option):
    # A new attempt cannot overwrite previous results or review evidence.
    old = tmp_path / "existing.json"
    old.write_text("keep this file")
    run = _run(trace, tmp_path / "o.json", option, str(old))
    assert run.exit_code == 2 and "already exists" in run.output
    assert old.read_text() == "keep this file"
    assert engine.made == []


def test_failed_replay_preserves_partial_output_in_a_new_diagnostic(trace, tmp_path, monkeypatch):
    # A truncated request is diagnosable but cannot leave a verified result behind.
    def fail(self, requests, *, variant, trials):
        self.evidence.append(
            {
                "variant": variant,
                "trials": [
                    {
                        "requests": [
                            {
                                "request_id": requests[0].request_id,
                                "output_text": "unfinished {",
                                "finish_reason": "length",
                            }
                        ]
                    }
                ],
            }
        )
        raise ValueError("finish_reason=length")

    monkeypatch.setattr(ScriptedEngine, "replay", fail)
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 1 and not output.exists()
    diagnostics = list(tmp_path.glob("o.failed-*.json"))
    assert len(diagnostics) == 1
    saved = json.loads(diagnostics[0].read_text())
    assert saved["state"] == "error" and saved["result_sha256"] is None
    assert saved["evidence"][0]["trials"][0]["requests"][0]["output_text"] == "unfinished {"
    assert "diagnostic" in run.output


@pytest.mark.parametrize("fault", ["clean", "template_variant"])
def test_nothing_to_verify_writes_nothing(tmp_path, fault):
    output = tmp_path / "o.json"
    run = _run(_write_trace(tmp_path, fault), output)
    assert run.exit_code == 1
    assert "nothing to verify" in run.output
    assert not output.exists()


def test_a_failed_replay_does_not_write_a_verified_result(trace, tmp_path, monkeypatch):
    # Failure diagnostics are permitted, but an incomplete replay is never a verified result.
    monkeypatch.setattr(ScriptedEngine, "fail", TimeoutError("engine did not become healthy"))
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 1
    assert "replay failed" in run.output and "no verified result" in run.output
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
    # The final verified JSON is published only after its supporting files exist.
    written = []
    publish = cli.publish_new

    def record(path, data):
        written.append(path.name)
        return publish(path, data)

    monkeypatch.setattr(cli, "publish_new", record)
    run = _run(trace, tmp_path / "o.json", "--evidence", str(tmp_path / "e.json"))
    assert run.exit_code == 0, run.output
    assert written == ["e.json", "o.review.json", "o.json"]


def test_staging_cleanup_failure_keeps_successful_result(trace, tmp_path, monkeypatch):
    # A cleanup warning must not claim that a committed verified result is missing.
    def deny_unlink(path, *args, **kwargs):
        raise PermissionError("directory became read-only")

    monkeypatch.setattr(cli.Path, "unlink", deny_unlink)
    output = tmp_path / "o.json"
    run = _run(trace, output)
    assert run.exit_code == 0, run.output
    assert output.exists() and output.with_suffix(".review.json").exists()
    assert "could not remove staging file" in run.output
    assert "no new verified result" not in run.output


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
    # A publication error is reported cleanly after the measured summary is printed.
    def refuse(self, *args, **kwargs):
        raise OSError("disk full")

    output = tmp_path / "o.json"
    monkeypatch.setattr(cli, "publish_new", refuse)
    run = _run(trace, output)
    assert run.exit_code == 1 and isinstance(run.exception, SystemExit)
    assert "could not save the result" in run.output and "disk full" in run.output
    assert "measured on vLLM CPU" in run.output  # the numbers were still printed
