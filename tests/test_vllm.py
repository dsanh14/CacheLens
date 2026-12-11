import io
import json
from pathlib import Path

import pytest

from cachelens.records import read_jsonl
from cachelens.replay import replay
from cachelens.vllm import VllmEngine, read_stream
from scripts.vllm_replay import reproducible

TRACE = Path(__file__).parent / "fixtures" / "replay-trace.jsonl"
BLOCK = 16


def metrics(queries, hits):
    return io.BytesIO(
        f'vllm:prefix_cache_queries_total{{engine="0"}} {queries}\n'
        f'vllm:prefix_cache_hits_total{{engine="0"}} {hits}\n'.encode()
    )


def sse(prompt_tokens):
    usage = json.dumps(
        {
            "choices": [],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 2},
        }
    )
    return io.BytesIO(
        b'data: {"choices":[{"text":"o"}]}\n'
        b'data: {"choices":[{"text":"k"}]}\n'
        b'data: {"choices":[{"text":"","finish_reason":"stop"}]}\n'
        + f"data: {usage}\n".encode()
        + b"data: [DONE]\n"
    )


class FakeVllm:
    """Stands in for urlopen: an engine that caches full-block prefixes until restarted."""

    def __init__(self):
        self.restarts = 0
        self.prompts = []

    def restart(self):
        self.restarts += 1
        self.queries = self.hits = 0
        self.cached = set()

    def urlopen(self, request, timeout):
        if isinstance(request, str):
            return metrics(self.queries, self.hits)
        prompt = json.loads(request.data)["prompt"]
        blocks = [tuple(prompt[:end]) for end in range(BLOCK, len(prompt) + 1, BLOCK)]
        self.queries += len(prompt)
        self.hits += BLOCK * sum(block in self.cached for block in blocks)
        self.cached.update(blocks)
        self.prompts.append(prompt)
        return sse(len(prompt))


def engine(renderer, fake_urlopen, restart):
    return VllmEngine(
        renderer,
        model="Qwen/Qwen2.5-0.5B-Instruct",
        revision="7ae557604adf67be50417f59c2c2f167def9a775",
        block_size=BLOCK,
        restart=restart,
        urlopen=fake_urlopen,
    )


def test_each_trial_restarts_warms_up_and_replays_in_order(renderer):
    fake = FakeVllm()
    records = read_jsonl(TRACE)
    vllm = engine(renderer, fake.urlopen, fake.restart)
    result = replay(records, vllm, "original", trials=2)

    rendered = [list(renderer.render(r).token_ids) for r in records]
    warmup = [0] * (BLOCK // 2)
    assert fake.restarts == 2
    assert fake.prompts == [warmup, *rendered] * 2
    assert result.provenance == "measured"
    assert result.engine_info.block_size == BLOCK
    assert result.engine_info.tokenizer_id == renderer.tokenizer_id
    assert result.engine_info.chat_template_hash == renderer.chat_template_hash

    first, second = result.requests
    assert first.cached_tokens == 0
    assert second.cached_tokens == 160  # the tiny tokenizer renders a 162-token shared prefix
    assert [r.output_text for r in result.requests] == ["ok", "ok"]
    assert [len(r.ttft_trials_s) for r in result.requests] == [2, 2]
    assert result.metrics_delta.prefix_cache_queries == 2 * sum(map(len, rendered))
    assert result.metrics_delta.prefix_cache_hits == 2 * second.cached_tokens

    assert vllm.evidence[0]["counters"]["unit"] == "tokens"
    cached = [[r["cached_tokens"] for r in t["requests"]] for t in vllm.evidence[0]["trials"]]
    assert cached == [[0, second.cached_tokens]] * 2


@pytest.mark.parametrize("trials", [1, 2])
def test_counter_reset_is_an_error(renderer, trials):
    clean = [(0, 0), (BLOCK // 2, 0), (10_000, 100)]
    reset = [(0, 40), (BLOCK // 2, 40), (10_000, 0)]  # hits drop mid-trial
    readings = iter(clean * (trials - 1) + reset)

    def urlopen(request, timeout):
        if isinstance(request, str):
            return metrics(*next(readings))
        return sse(len(json.loads(request.data)["prompt"]))

    records = read_jsonl(TRACE)[:1]
    with pytest.raises(ValueError, match="counters decreased"):
        replay(records, engine(renderer, urlopen, lambda: None), "original", trials=trials)


@pytest.mark.parametrize(
    ("cached", "ok"),
    [([[0, 32], [0, 32]], True), ([[0, 32], [0, 0]], False), ([[0, 0], [0, 0]], False)],
)
def test_replay_step_requires_reproducible_reuse(cached, ok):
    trials = [{"requests": [{"cached_tokens": c} for c in trial]} for trial in cached]
    assert reproducible(trials) is ok


def test_completion_that_stops_on_eos_is_a_measurement(monkeypatch):
    # An immediate EOS sends no text, only a finishing frame; that is a valid empty answer.
    monkeypatch.setattr("cachelens.vllm.time.perf_counter", lambda: 10.5)
    lines = [
        b'data: {"choices":[{"text":""}]}\n',
        b'data: {"choices":[{"text":"","finish_reason":"stop"}]}\n',
        b'data: {"choices":[],"usage":{"prompt_tokens":40}}\n',
        b"data: [DONE]\n",
    ]
    assert read_stream(lines, 10) == (0.5, "", 40)
