"""Isolated Qwen3 non-thinking replay; truncated evaluated answers cannot pass."""

import json
import os
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from cachelens.analyze import AnalysisConfig
from cachelens.cli import _restarter
from cachelens.records import read_jsonl
from cachelens.render import Renderer
from cachelens.report import render_report
from cachelens.verify import verify
from cachelens.vllm import VllmEngine


def checked_opener(observations: list[dict], *, block_size: int):
    @contextmanager
    def open_response(request, **kwargs):
        with urllib.request.urlopen(request, **kwargs) as response:
            if not isinstance(request, urllib.request.Request) or not request.full_url.endswith(
                "/v1/completions"
            ):
                yield response
                return
            payload = json.loads(request.data)
            warmup = payload["prompt"] == [0] * (block_size // 2)
            observation = {"warmup": warmup, "max_tokens": payload["max_tokens"]}
            observations.append(observation)

            def events():
                for raw in response:
                    line = raw.decode().strip()
                    if line.startswith("data:") and line[5:].strip() != "[DONE]":
                        event = json.loads(line[5:])
                        if event.get("usage"):
                            observation["usage"] = event["usage"]
                        for choice in event.get("choices", []):
                            reason = choice.get("finish_reason")
                            if reason:
                                observation["finish_reason"] = reason
                                if not warmup and reason != "stop":
                                    raise RuntimeError(f"evaluated completion ended with {reason}")
                    yield raw

            yield events()
            if not warmup and observation.get("finish_reason") != "stop":
                raise RuntimeError("evaluated completion has no valid finish reason")

    return open_response


def main() -> None:
    artifacts = Path("qwen3-artifacts")
    artifacts.mkdir(exist_ok=True)
    renderer = Renderer(str(Path("qwen3-tokenizer").resolve()))
    observations = []
    engine = VllmEngine(
        renderer,
        model=os.environ["EXPERIMENT_MODEL"],
        revision=os.environ["EXPERIMENT_REVISION"],
        block_size=32,
        restart=_restarter("docker restart cachelens-qwen3", "http://127.0.0.1:8000", 600),
        urlopen=checked_opener(observations, block_size=32),
    )
    try:
        outcome = verify(
            read_jsonl("tests/fixtures/verify-trace.jsonl"),
            engine,
            config=AnalysisConfig(tokenizer_id=renderer.tokenizer_id, block_size=32),
            renderer=renderer,
            trials=2,
        )
    finally:
        (artifacts / "completion-status.json").write_text(json.dumps(observations, indent=2) + "\n")
        (artifacts / "verify-evidence.json").write_text(
            json.dumps(engine.evidence, indent=2) + "\n"
        )
    assert outcome.result.verification is not None
    (artifacts / "verified.json").write_text(outcome.result.model_dump_json(indent=2) + "\n")
    (artifacts / "verified-report.html").write_text(render_report(outcome.result))
    print(outcome.result.verification.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
