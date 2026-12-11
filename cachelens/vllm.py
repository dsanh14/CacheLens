"""Contract 2 backend (CAC-31): replay rendered token ids on a vLLM OpenAI-compatible server.

Prefix-cache counters are tokens, per vLLM's metrics loggers
(https://github.com/vllm-project/vllm/blob/v0.32.0/vllm/v1/metrics/loggers.py).
"""

import http.client
import json
import math
import re
import subprocess
import time
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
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


@dataclass
class Completion:
    """Internal response details, including partial output useful after a failed replay."""

    ttft_s: float | None = None
    output_text: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    stream_complete: bool = False
    stream_error: str | None = None

    def require_stream(self) -> None:
        if (
            self.stream_error
            or not self.stream_complete
            or self.ttft_s is None
            or not math.isfinite(self.ttft_s)
            or self.ttft_s < 0
            or type(self.prompt_tokens) is not int
            or self.prompt_tokens < 1
        ):
            raise ValueError(
                f"incomplete SSE response: {self.stream_error or 'missing usage or DONE'}"
            )

    def require_complete(self) -> None:
        self.require_stream()
        if self.finish_reason != "stop":
            raise ValueError(f"incomplete completion: finish_reason={self.finish_reason!r}")
        if type(self.completion_tokens) is not int or self.completion_tokens < 0:
            raise ValueError("incomplete completion: missing or invalid completion_tokens")


def read_completion(lines: Iterable[bytes], started_at: float) -> Completion:
    """Read the single requested completion, retaining termination and partial evidence."""
    result = Completion()
    try:
        for raw in lines:
            line = raw.decode().strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                result.stream_complete = True
                break
            event = json.loads(data)
            if not isinstance(event, dict) or event.get("error"):
                raise ValueError("server returned an invalid completion event")
            choices = event.get("choices", [])
            if not isinstance(choices, list) or len(choices) > 1:
                raise ValueError("expected one streamed completion")
            if choices:
                choice = choices[0]
                chunk = choice.get("text", "")
                finish = choice.get("finish_reason")
                if not isinstance(chunk, str) or (
                    finish is not None and not isinstance(finish, str)
                ):
                    raise ValueError("invalid text or finish reason")
                if result.finish_reason is not None:
                    raise ValueError("received a choice after the terminal frame")
                if result.ttft_s is None and (chunk or finish):
                    result.ttft_s = time.perf_counter() - started_at
                result.output_text += chunk
                if finish is not None:
                    result.finish_reason = finish
            if event.get("usage") is not None:
                usage = event["usage"]
                result.prompt_tokens = usage.get("prompt_tokens")
                result.completion_tokens = usage.get("completion_tokens")
    except (
        OSError,
        http.client.HTTPException,
        UnicodeError,
        ValueError,
        TypeError,
        AttributeError,
    ) as exc:
        result.stream_error = f"{type(exc).__name__}: {exc}"
    return result


def read_stream(lines: Iterable[bytes], started_at: float) -> tuple[float, str, int]:
    """Compatibility API: return TTFT, generated text, and prompt tokens."""
    result = read_completion(lines, started_at)
    result.require_stream()
    return result.ttft_s, result.output_text, result.prompt_tokens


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
        max_output_tokens: int = 256,
    ) -> None:
        if type(max_output_tokens) is not int or max_output_tokens < 1:
            raise ValueError("max_output_tokens must be a positive integer")
        self.renderer = renderer
        self.model = model
        self.restart = restart
        self.url = url
        self.urlopen = urlopen
        self.max_output_tokens = max_output_tokens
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
        runs = []
        counters = {"prefix_cache_queries": QUERIES, "prefix_cache_hits": HITS, "unit": "tokens"}
        self.evidence.append({"variant": variant, "counters": counters, "trials": runs})
        for trial_index in range(trials):
            trial = {"requests": [], "queries": 0, "hits": 0}
            runs.append(trial)
            try:
                self._trial(prompts, trial)
            except (
                OSError,
                ValueError,
                http.client.HTTPException,
                subprocess.CalledProcessError,
            ) as exc:
                trial["error"] = f"{type(exc).__name__}: {exc}"
                raise ValueError(f"{variant} trial {trial_index + 1}: {exc}") from exc
        rows = []
        for samples in zip(*(run["requests"] for run in runs), strict=True):
            ttfts = tuple(s["ttft_s"] for s in samples)
            rows.append(
                ReplayRequestResult(
                    **{
                        key: samples[0][key]
                        for key in ("request_id", "output_text", "prompt_tokens", "cached_tokens")
                    },
                    ttft_s=median(ttfts),
                    ttft_trials_s=ttfts,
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

    def _trial(self, prompts: Sequence[tuple[str, Sequence[int]]], trial: dict) -> None:
        self.restart()
        warmup = [0] * (self.engine_info.block_size // 2)
        start = self._metrics()
        self._complete(warmup, max_tokens=1).require_stream()
        before = baseline = self._wait_metrics(start[QUERIES] + len(warmup))
        for request_id, prompt in prompts:
            row = {"request_id": request_id}
            trial["requests"].append(row)
            completion = self._complete(prompt, max_tokens=self.max_output_tokens)
            row.update(asdict(completion))
            try:
                completion.require_complete()
                if completion.completion_tokens > self.max_output_tokens:
                    raise ValueError("completion_tokens exceeds the requested output budget")
            except ValueError as exc:
                raise ValueError(f"request {request_id}: {exc}") from exc
            tokens = completion.prompt_tokens
            after = self._wait_metrics(before[QUERIES] + tokens)
            if after[HITS] < before[HITS]:
                raise ValueError("prefix-cache counters decreased mid-trial (engine reset?)")
            row["cached_tokens"] = int(after[HITS] - before[HITS])
            before = after
        trial.update(
            queries=before[QUERIES] - baseline[QUERIES], hits=before[HITS] - baseline[HITS]
        )

    def _complete(self, prompt: Sequence[int], *, max_tokens: int) -> Completion:
        payload = {
            "model": self.model,
            "prompt": list(prompt),
            "temperature": 0,
            "max_tokens": max_tokens,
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
            return read_completion(response, start)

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
