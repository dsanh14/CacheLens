"""Contract 2 backend (CAC-31): replay rendered token ids on a vLLM OpenAI-compatible server.

Prefix-cache counters are tokens, per vLLM's metrics loggers
(https://github.com/vllm-project/vllm/blob/v0.32.0/vllm/v1/metrics/loggers.py).
"""

import json
import math
import re
import time
from collections.abc import Iterable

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
    """Return (seconds to the first generated text, the text, prompt tokens) from an SSE stream."""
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
        chunk = "".join(choice.get("text") or "" for choice in event.get("choices", []))
        if ttft is None and chunk:
            ttft = time.perf_counter() - started_at
        text.append(chunk)
        if event.get("usage"):
            tokens = event["usage"].get("prompt_tokens")
    if not done or ttft is None or type(tokens) is not int or tokens < 1:
        raise ValueError("incomplete SSE response: need generated text, usage, and DONE")
    return ttft, "".join(text), tokens
