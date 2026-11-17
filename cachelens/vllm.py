"""Contract 2 backend (CAC-31): replay rendered token ids on a vLLM OpenAI-compatible server.

Prefix-cache counters are tokens, per vLLM's metrics loggers
(https://github.com/vllm-project/vllm/blob/v0.32.0/vllm/v1/metrics/loggers.py).
"""

import json
import math
import re
import time
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from statistics import median

from cachelens.records import RequestRecord
from cachelens.render import Renderer
from cachelens.replay import EngineInfo, MetricsDelta, ReplayRequestResult, ReplayResult, Variant

QUERIES = "vllm:prefix_cache_queries"
HITS = "vllm:prefix_cache_hits"


def parse_metrics(text: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"([\w:]+)(?:\{.*\})?\s+(\S+)(?:\s+\S+)?", line)
        if match:
            name = match[1].removesuffix("_total")
            values[name] = values.get(name, 0) + float(match[2])
    return values


def metric(values: dict[str, float], name: str) -> float:
    value = values.get(name)
    if value is None or not math.isfinite(value) or value < 0:
        raise ValueError(f"missing or invalid metric {name}")
    return value


def read_stream(lines: Iterable[bytes], started_at: float) -> tuple[float, str, int]:
    """Return (seconds to the first generated text, the text, prompt tokens) from an SSE stream.

    A completion that stops on EOS before any text is timed at its finishing frame.
    """
    ttft = tokens = None
    text = []
    done = False
    for raw in lines:
        line = raw.decode().strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            done = True
            break
        event = json.loads(data)
        choices = event.get("choices", [])
        chunk = "".join(choice.get("text") or "" for choice in choices)
        if ttft is None and (chunk or any(choice.get("finish_reason") for choice in choices)):
            ttft = time.perf_counter() - started_at
        text.append(chunk)
        if event.get("usage"):
            tokens = event["usage"].get("prompt_tokens")
    if not done or ttft is None or type(tokens) is not int or tokens < 1:
        raise ValueError("incomplete SSE response: need a generated token, usage, and DONE")
    return ttft, "".join(text), tokens


class VllmEngine:
    """A ``ReplayEngine`` for a vLLM server started with ``--enable-prefix-caching``.

    Every trial restarts the engine (``restart`` returns once it is healthy), warms it up
    below one block so nothing evaluated is cached, then sends each prompt in order.
    """

    def __init__(
        self,
        renderer: Renderer,
        *,
        model: str,
        revision: str,
        block_size: int,
        restart: Callable[[], None],
        url: str = "http://127.0.0.1:8000",
        urlopen: Callable = urllib.request.urlopen,
    ) -> None:
        self.renderer = renderer
        self.model = model
        self.restart = restart
        self.url = url
        self.urlopen = urlopen
        self.engine_info = EngineInfo(
            tokenizer_id=renderer.tokenizer_id,
            revision=revision,
            block_size=block_size,
            chat_template_hash=renderer.chat_template_hash,
        )
        self.evidence: list[dict] = []  # every trial's raw measurements, per replay call

    def replay(
        self, requests: Sequence[RequestRecord], *, variant: Variant, trials: int
    ) -> ReplayResult:
        """Per-request values come from the first trial; every trial is kept in
        ``evidence``, so callers that need run-to-run agreement must check it there."""
        prompts = [(r.request_id, self.renderer.render(r).token_ids) for r in requests]
        runs = [self._trial(prompts) for _ in range(trials)]
        counters = {"prefix_cache_queries": QUERIES, "prefix_cache_hits": HITS, "unit": "tokens"}
        self.evidence.append({"variant": variant, "counters": counters, "trials": runs})
        rows = []
        for samples in zip(*(run["requests"] for run in runs), strict=True):
            ttfts = tuple(s["ttft_s"] for s in samples)
            rows.append(
                ReplayRequestResult(
                    **{**samples[0], "ttft_s": median(ttfts), "ttft_trials_s": ttfts}
                )
            )
        return ReplayResult(
            variant=variant,
            trials=trials,
            provenance="measured",
            engine_info=self.engine_info,
            metrics_delta=MetricsDelta(
                prefix_cache_queries=sum(run["queries"] for run in runs),
                prefix_cache_hits=sum(run["hits"] for run in runs),
            ),
            requests=tuple(rows),
        )

    def _trial(self, prompts: Sequence[tuple[str, Sequence[int]]]) -> dict:
        self.restart()
        warmup = [0] * (self.engine_info.block_size // 2)
        start = self._metrics()
        self._complete(warmup)
        before = baseline = self._wait_metrics(start[QUERIES] + len(warmup))
        rows = []
        for request_id, prompt in prompts:
            ttft, text, tokens = self._complete(prompt)
            after = self._wait_metrics(before[QUERIES] + tokens)
            if after[HITS] < before[HITS]:
                raise ValueError("prefix-cache counters decreased mid-trial (engine reset?)")
            rows.append(
                {
                    "request_id": request_id,
                    "ttft_s": ttft,
                    "output_text": text,
                    "prompt_tokens": tokens,
                    "cached_tokens": int(after[HITS] - before[HITS]),
                }
            )
            before = after
        return {
            "requests": rows,
            "queries": before[QUERIES] - baseline[QUERIES],
            "hits": before[HITS] - baseline[HITS],
        }

    def _complete(self, prompt: Sequence[int]) -> tuple[float, str, int]:
        payload = {
            "model": self.model,
            "prompt": list(prompt),
            "temperature": 0,
            "max_tokens": 32,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        request = urllib.request.Request(
            self.url + "/v1/completions",
            json.dumps(payload).encode(),
            {"Content-Type": "application/json"},
        )
        start = time.perf_counter()
        with self.urlopen(request, timeout=300) as response:
            return read_stream(response, start)

    def _metrics(self) -> dict[str, float]:
        with self.urlopen(self.url + "/metrics", timeout=10) as response:
            values = parse_metrics(response.read().decode())
        return {name: metric(values, name) for name in (QUERIES, HITS)}

    def _wait_metrics(self, queries: float) -> dict[str, float]:
        deadline = time.monotonic() + 30
        while (values := self._metrics())[QUERIES] < queries:
            if time.monotonic() > deadline:
                raise TimeoutError("engine did not publish request metrics before deadline")
            time.sleep(1)
        return values
