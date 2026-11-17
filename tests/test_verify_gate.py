import json
import math
import sys

import pytest

from scripts import verify_gate as gate


def counters(queries=0, hits=0, count=0, seconds=0):
    return {
        "vllm:prefix_cache_queries": queries,
        "vllm:prefix_cache_hits": hits,
        "vllm:time_to_first_token_seconds_count": count,
        "vllm:time_to_first_token_seconds_sum": seconds,
    }


def test_prometheus_labels_counter_aliases_and_engine_series():
    result = gate.parse_metrics(
        "# HELP ignored comment\n"
        'vllm:prefix_cache_hits_total{model_name="Qwen test",engine="0"} 16\n'
        'vllm:prefix_cache_hits_total{model_name="Qwen test",engine="1"} 32\n'
        'vllm:prefix_cache_queries{model_name="Qwen"} 1.28e2\n'
    )
    assert result["vllm:prefix_cache_hits"] == 48
    assert result["vllm:prefix_cache_queries"] == 128


def test_full_block_and_below_block_deltas():
    gate.check_delta(counters(), counters(258, 256, 1, 0.2), 256, 258)
    gate.check_delta(counters(258, 256, 1, 0.2), counters(266, 256, 2, 0.4), 0, 8)


@pytest.mark.parametrize(
    "after",
    [
        counters(258, 0, 1, 0.2),
        counters(258, 257, 1, 0.2),
        counters(257, 256, 1, 0.2),
        counters(258, 256, 0, 0.2),
        counters(258, 256, 1, -1),
        counters(258, math.nan, 1, 0.2),
        counters(258, 256, 1, math.inf),
        {},
    ],
)
def test_missing_wrong_or_nonfinite_metrics_cannot_pass(after):
    with pytest.raises(ValueError):
        gate.check_delta(counters(), after, 256, 258)


def test_counter_reset_cannot_pass():
    with pytest.raises(ValueError):
        gate.check_delta(counters(300, 100, 2, 1), counters(258, 0, 1, 0.2), 0, 258)


def test_sse_ignores_empty_frames_and_measures_first_generated_text(monkeypatch):
    monkeypatch.setattr(gate.time, "perf_counter", lambda: 10.25)
    lines = [
        b": keepalive\n",
        b"\n",
        b'data: {"choices":[{"text":""}]}\n',
        b'data: {"choices":[{"text":"K"}]}\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":258}}\n',
        b"data: [DONE]\n",
    ]
    assert gate.read_stream(lines, 10) == (0.25, "K", 258)


@pytest.mark.parametrize(
    "lines",
    [
        [b"data: [DONE]\n"],
        [b"data: broken\n"],
        [b'data: {"choices":[{"text":"K"}]}\n', b"data: [DONE]\n"],
        [b'data: {"choices":[{"text":"K"}],"usage":{"prompt_tokens":258}}\n'],
    ],
)
def test_incomplete_or_malformed_stream_is_not_a_measurement(lines):
    with pytest.raises(ValueError):
        gate.read_stream(lines, 0)


def test_metric_publication_lag_is_polled(monkeypatch):
    readings = iter(["vllm:prefix_cache_queries_total 0", "vllm:prefix_cache_queries_total 258"])
    monkeypatch.setattr(gate, "scrape", lambda: next(readings))
    monkeypatch.setattr(gate.time, "sleep", lambda _: None)
    _, metrics = gate.wait_metrics(258)
    assert metrics["vllm:prefix_cache_queries"] == 258


def test_metric_polling_has_a_deadline(monkeypatch):
    ticks = iter([0, 0, 31])
    monkeypatch.setattr(gate, "scrape", lambda: "vllm:prefix_cache_queries_total 0")
    monkeypatch.setattr(gate.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(gate.time, "sleep", lambda _: None)
    with pytest.raises(TimeoutError):
        gate.wait_metrics(258)


@pytest.mark.parametrize(
    "lines",
    [[b"data: broken\n"], [b'data: {"choices":[{"text":"K"}],"usage":{"prompt_tokens":258}}\n']],
)
def test_broken_stream_does_not_choose_a_backend_fallback(monkeypatch, tmp_path, lines):
    output = tmp_path / "gate.json"
    monkeypatch.setattr(sys, "argv", ["verify_gate", "--output", str(output)])
    monkeypatch.setattr(gate, "scrape", lambda: "vllm:prefix_cache_queries_total 0")
    monkeypatch.setattr(gate, "complete", lambda _: gate.read_stream(lines, 0))
    assert gate.main() == 1
    report = json.loads(output.read_text())
    assert report["status"] == "error"
    assert "undecided" in report["fallback"]
    assert report["cases"] == []
    assert report["provenance"] is None


def test_gate_uses_two_full_blocks_and_a_partial_block(monkeypatch, tmp_path):
    output = tmp_path / "gate.json"
    monkeypatch.setattr(sys, "argv", ["verify_gate", "--block-size", "32", "--output", str(output)])
    state = [counters()]
    snapshots = iter(
        [
            counters(66, 0, 1, 0.1),
            counters(132, 64, 2, 0.2),
            counters(163, 64, 3, 0.3),
            counters(194, 64, 4, 0.4),
        ]
    )
    lengths = iter([66, 66, 31, 31])
    prompts = []

    def as_text(values):
        return "\n".join(f"{key} {value}" for key, value in values.items())

    def complete(prompt):
        prompts.append(prompt)
        return 0.1, "K", next(lengths)

    def wait_metrics(_):
        state[0] = next(snapshots)
        return as_text(state[0]), state[0]

    monkeypatch.setattr(gate, "scrape", lambda: as_text(state[0]))
    monkeypatch.setattr(gate, "complete", complete)
    monkeypatch.setattr(gate, "wait_metrics", wait_metrics)
    assert gate.main() == 0
    report = json.loads(output.read_text())
    assert report["status"] == "pass"
    assert [row["hits_delta"] for row in report["cases"]] == [0, 64, 0, 0]
    assert [len(p) for p in prompts] == [66, 66, 31, 31]
    assert prompts[0][:-1] == [42] * 65
    assert prompts[1][:-1] == [42] * 65
    assert prompts[0][-1] != prompts[1][-1]


def test_completed_cache_mismatch_reports_fail_and_backend_fallback(monkeypatch, tmp_path):
    output = tmp_path / "gate.json"
    monkeypatch.setattr(sys, "argv", ["verify_gate", "--output", str(output)])
    readings = iter(
        [counters(), counters(66, 0, 1, 0.1), counters(66, 0, 1, 0.1), counters(132, 63, 2, 0.2)]
    )
    monkeypatch.setattr(
        gate,
        "scrape",
        lambda: "\n".join(f"{key} {value}" for key, value in next(readings).items()),
    )
    lines = [
        b'data: {"choices":[{"text":"K"}]}\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":66}}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr(gate, "complete", lambda _: gate.read_stream(lines, 0))
    assert gate.main() == 1
    report = json.loads(output.read_text())
    assert report["status"] == "fail"
    assert report["fallback"] == "investigate llama.cpp next"
    assert report["provenance"] == "measured"
    assert len(report["cases"]) == 2
    mismatch = report["cases"][-1]
    assert mismatch["name"] == "shared-long"
    assert mismatch["queries_delta"] == 66
    assert mismatch["hits_delta"] == 63
    assert mismatch["expected_cached_tokens"] == 64
    assert "vllm:prefix_cache_hits 63" in (tmp_path / "shared-long-after.prom").read_text()
