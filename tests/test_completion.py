import io
import json
from pathlib import Path

import pytest

import cachelens.vllm as vllm
from cachelens.records import read_jsonl


def stream(prompt_tokens=40, finish="stop", completion_tokens=2):
    events = [
        {"choices": [{"text": "ok"}]},
        {"choices": [{"text": "", "finish_reason": finish}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        },
    ]
    return io.BytesIO(
        b"".join(b"data: " + json.dumps(event).encode() + b"\n" for event in events)
        + b"data: [DONE]\n"
    )


def test_finish_reason_survives_a_separate_usage_frame(monkeypatch):
    # A later usage-only frame must not erase the terminal finish reason.
    monkeypatch.setattr(vllm.time, "perf_counter", lambda: 10.5)
    completion = vllm.read_completion(stream(), 10)
    completion.require_complete()
    assert completion.finish_reason == "stop"
    assert completion.output_text == "ok"
    assert completion.prompt_tokens == 40
    assert completion.completion_tokens == 2
    assert completion.ttft_s == 0.5


@pytest.mark.parametrize(
    "finish,usage",
    [("length", 2), (None, 2), ("content_filter", 2), ("stop", None)],
)
def test_incomplete_completions_cannot_be_validated(finish, usage):
    # DONE alone cannot certify complete generation or missing output usage.
    completion = vllm.read_completion(stream(finish=finish, completion_tokens=usage), 0)
    with pytest.raises(ValueError):
        completion.require_complete()
    assert completion.output_text == "ok"


@pytest.mark.parametrize("tail", [b"", b"data: {broken}\n"])
def test_partial_stream_preserves_text_but_cannot_be_measured(tail):
    # A transport-short or malformed stream retains the available diagnostic text.
    completion = vllm.read_completion([b'data: {"choices":[{"text":"partial"}]}\n', tail], 0)
    assert completion.output_text == "partial"
    with pytest.raises(ValueError):
        completion.require_complete()


@pytest.mark.parametrize("invalid_text", [False, 0, [], None])
def test_falsey_nontext_chunks_are_not_silently_discarded(invalid_text):
    # A malformed terminal chunk cannot certify a previously generated prefix as complete.
    events = [
        {"choices": [{"text": "prefix"}]},
        {"choices": [{"text": invalid_text, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 2}},
    ]
    lines = [b"data: " + json.dumps(e).encode() for e in events] + [b"data: [DONE]"]
    result = vllm.read_completion(lines, 0)
    assert result.output_text == "prefix"
    with pytest.raises(ValueError):
        result.require_complete()


class CompletionServer:
    def __init__(self, truncate=False):
        self.payloads = []
        self.queries = 0
        self.truncate = truncate

    def urlopen(self, request, timeout):
        if isinstance(request, str):
            return io.BytesIO(
                f"vllm:prefix_cache_queries_total {self.queries}\n"
                "vllm:prefix_cache_hits_total 0\n".encode()
            )
        payload = json.loads(request.data)
        self.payloads.append(payload)
        self.queries += len(payload["prompt"])
        warmup = len(self.payloads) == 1
        return stream(
            len(payload["prompt"]),
            "length" if warmup or self.truncate else "stop",
            1 if warmup else 2,
        )


def make_engine(renderer, server, **kwargs):
    return vllm.VllmEngine(
        renderer,
        model="test",
        revision="rev",
        block_size=16,
        restart=lambda: None,
        urlopen=server.urlopen,
        **kwargs,
    )


def test_warmup_budget_is_separate_from_evaluated_budget(renderer):
    # A deliberately length-limited warmup is allowed and excluded from measured rows.
    server = CompletionServer()
    engine = make_engine(renderer, server, max_output_tokens=128)
    records = read_jsonl(Path(__file__).parent / "fixtures/replay-trace.jsonl")[:1]
    result = engine.replay(records, variant="original", trials=1)
    assert [p["max_tokens"] for p in server.payloads] == [1, 128]
    assert result.requests[0].output_text == "ok"
    assert result.metrics_delta.prefix_cache_queries == result.requests[0].prompt_tokens
    row = engine.evidence[0]["trials"][0]["requests"][0]
    assert row["finish_reason"] == "stop" and row["completion_tokens"] == 2


def test_truncated_evaluated_request_is_retained_before_failure(renderer):
    # Truncation stops verification but preserves the offending variant/trial/request.
    server = CompletionServer(truncate=True)
    engine = make_engine(renderer, server)
    records = read_jsonl(Path(__file__).parent / "fixtures/replay-trace.jsonl")[:1]
    with pytest.raises(ValueError, match=r"recommended trial 1.*length"):
        engine.replay(records, variant="recommended", trials=1)
    trial = engine.evidence[0]["trials"][0]
    assert engine.evidence[0]["variant"] == "recommended"
    assert trial["requests"][0]["request_id"] == records[0].request_id
    assert trial["requests"][0]["output_text"] == "ok"
    assert trial["requests"][0]["finish_reason"] == "length"
    assert trial["error"]
