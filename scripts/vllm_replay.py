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
from scripts.verify_gate import MODEL, REVISION, URL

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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("gate-artifacts/replay-result.json"))
    args = parser.parse_args()
    engine = VllmEngine(
        Renderer(MODEL), model=MODEL, revision=REVISION, block_size=32, restart=restart
    )
    result = replay(read_jsonl(args.trace), engine, "original", args.trials)
    report = {"result": result.model_dump(mode="json"), "evidence": engine.evidence}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(args.output.read_text())


if __name__ == "__main__":
    main()
