"""Explicit, real-engine CAC-18 probe. Unit tests exercise parsing only, offline."""

import argparse
import json
import time
import urllib.request
from pathlib import Path

from cachelens.vllm import HITS, QUERIES, metric, parse_metrics, read_stream

IMAGE = (
    "vllm/vllm-openai-cpu@sha256:827ef38187f9b52f2bb838695ef815ec5b65f4bf3e4c061b002b2b0a19cb0701"
)
MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
REVISION = "7ae557604adf67be50417f59c2c2f167def9a775"
BLOCK_SIZE = 32
URL = "http://127.0.0.1:8000"
TTFT = "vllm:time_to_first_token_seconds"


class GateMismatch(ValueError):
    """A completed measurement disagrees with the gate's expected behavior."""


def check_delta(before, after, expected_hits: int, prompt_tokens: int) -> None:
    delta = {
        key: metric(after, key) - metric(before, key)
        for key in (QUERIES, HITS, TTFT + "_count", TTFT + "_sum")
    }
    if delta[QUERIES] != prompt_tokens or delta[HITS] != expected_hits:
        raise GateMismatch(f"unexpected prefix-cache token deltas: {delta}")
    if delta[TTFT + "_count"] != 1 or delta[TTFT + "_sum"] < 0:
        raise GateMismatch(f"unexpected engine TTFT histogram deltas: {delta}")


def scrape() -> str:
    with urllib.request.urlopen(URL + "/metrics", timeout=10) as response:
        return response.read().decode()


def wait_metrics(minimum_queries: float, timeout: float = 30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        text = scrape()
        values = parse_metrics(text)
        if metric(values, QUERIES) >= minimum_queries:
            return text, values
        time.sleep(1)
    raise TimeoutError("engine did not publish request metrics before deadline")


def complete(prompt: list[int]) -> tuple[float, str, int]:
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "temperature": 0,
        "max_tokens": 1,
        "ignore_eos": True,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    request = urllib.request.Request(
        URL + "/v1/completions", json.dumps(payload).encode(), {"Content-Type": "application/json"}
    )
    start = time.perf_counter()
    with urllib.request.urlopen(request, timeout=300) as response:
        return read_stream(response, start)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("gate-artifacts/gate-result.json"))
    parser.add_argument("--block-size", type=int, default=BLOCK_SIZE)
    args = parser.parse_args()
    if args.block_size < 2:
        parser.error("--block-size must be at least 2")
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "image": IMAGE,
        "model": MODEL,
        "revision": REVISION,
        "block_size": args.block_size,
        "provenance": "measured",
        "cases": [],
    }
    shared = args.block_size * 2 + 1
    cases = [
        ("cold-long", [42] * shared + [43], 0),
        ("shared-long", [42] * shared + [44], shared // args.block_size * args.block_size),
        ("cold-short", [46] * (args.block_size - 2) + [47], 0),
        ("shared-short", [46] * (args.block_size - 2) + [48], 0),
    ]
    try:
        for name, prompt, expected in cases:
            before_text = scrape()
            before = parse_metrics(before_text)
            ttft, _, prompt_tokens = complete(prompt)
            after_text, after = wait_metrics(metric(before, QUERIES) + len(prompt))
            output.with_name(name + "-before.prom").write_text(before_text)
            output.with_name(name + "-after.prom").write_text(after_text)
            report["cases"].append(
                {
                    "name": name,
                    "prompt_tokens": prompt_tokens,
                    "expected_cached_tokens": expected,
                    "client_ttft_s": ttft,
                    "queries_delta": metric(after, QUERIES) - metric(before, QUERIES),
                    "hits_delta": metric(after, HITS) - metric(before, HITS),
                }
            )
            if prompt_tokens != len(prompt):
                raise GateMismatch("engine changed the supplied token-ID prompt length")
            check_delta(before, after, expected, prompt_tokens)
        report.update(status="pass", fallback="none; keep vLLM CPU")
    except GateMismatch as exc:
        report.update(status="fail", error=str(exc), fallback="investigate llama.cpp next")
    except Exception as exc:
        report.update(
            status="error",
            error=f"{type(exc).__name__}: {exc}",
            fallback="undecided; environment/transport error is not a cache verdict",
        )
    report["provenance"] = "measured" if report["cases"] else None
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output.read_text())
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
