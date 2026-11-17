"""Replay a Contract-1 trace on the verify-gate container (CAC-31). CI only: needs Docker."""

import argparse
import json
import subprocess
import time
import urllib.request
from pathlib import Path

from cachelens.records import read_jsonl
from cachelens.render import Renderer
from cachelens.replay import replay
from cachelens.vllm import VllmEngine
from scripts.verify_gate import BLOCK_SIZE, MODEL, REVISION, URL

CONTAINER = "cachelens-gate"


def restart() -> None:
    subprocess.run(["docker", "restart", CONTAINER], check=True)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(URL + "/health", timeout=5).close()
            return
        except OSError:
            time.sleep(5)
    raise TimeoutError("engine did not become healthy after restart")


def reproducible(trials: list[dict]) -> bool:
    """Every trial cached the same tokens, and the last request reused at least one block."""
    cached = [[r["cached_tokens"] for r in t["requests"]] for t in trials]
    return all(c == cached[0] for c in cached) and cached[0][-1] >= BLOCK_SIZE


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("gate-artifacts/replay-result.json"))
    args = parser.parse_args()
    engine = VllmEngine(
        Renderer(MODEL), model=MODEL, revision=REVISION, block_size=BLOCK_SIZE, restart=restart
    )
    result = replay(read_jsonl(args.trace), engine, "original", args.trials)
    report = {
        "result": result.model_dump(mode="json"),
        "evidence": engine.evidence,
        "tokenizer_revision": "unpinned; see docs/requests/renderer-revision.md",
    }
    text = json.dumps(report, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text)
    print(text)
    return 0 if reproducible(engine.evidence[0]["trials"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
