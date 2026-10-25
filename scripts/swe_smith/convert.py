"""Turn SWE-smith trajectories into Contract-1 request logs.

An agent trajectory is the final message list of one run: a system prompt, the
task, then alternating assistant turns (with tool calls) and tool observations.
Each assistant turn is one model call, and the request for it is every message
before it. So a trajectory with N assistant turns becomes N ``RequestRecord``s
whose histories grow call by call: the prefix-reuse pattern CacheLens analyzes.

What is kept, and why:

- ``role``, ``content``, ``tool_calls`` and ``tool_call_ids`` are kept. They are what
  the model was sent (``tool_call_ids`` is kept as recorded, for traceability).
- SWE-agent bookkeeping (``agent``, ``message_type``, ``thought``, which duplicates
  the assistant content, and ``action``) is dropped: it was never model input.
- ``cache_control`` is dropped. It is an Anthropic prompt-caching marker that the
  trajectory records only as of the final call, and a vLLM request has no such field.
- Content that is a list of text blocks is joined with newlines into one string, as
  vLLM's OpenAI-compatible server does before applying a string chat template. A
  list with any other block type is left as is (the renderer marks it unmapped).

The dataset records no tool *schemas*, only the calls, so ``tools`` is null. There
are no per-call timestamps either, so records keep file order (trajectory by
trajectory). ``template_id`` is left null so that template grouping is inferred.

Usage:
  uv run python -m scripts.swe_smith.convert data/swe-smith/rows.jsonl data/swe-smith/trace.jsonl
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from cachelens.records import RequestRecord, write_jsonl

AGENT_ONLY_KEYS = frozenset({"agent", "message_type", "thought", "action", "cache_control"})
_PROVIDERS = (("claude", "anthropic"), ("gpt", "openai"), ("o1", "openai"), ("o3", "openai"))


def provider_for(model: str) -> str:
    """Provider from the model name; "unknown" rather than a guess."""
    name = model.lower()
    return next((p for prefix, p in _PROVIDERS if name.startswith(prefix)), "unknown")


def flatten_content(content: Any) -> Any:
    """Join a text-only list of content blocks into one string; leave anything else."""
    if (
        isinstance(content, list)
        and content
        and all(
            isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
            for b in content
        )
    ):
        return "\n".join(b["text"] for b in content)
    return content


def _model_input(message: dict[str, Any]) -> dict[str, Any]:
    return {
        key: flatten_content(value) if key == "content" else value
        for key, value in message.items()
        if key not in AGENT_ONLY_KEYS
    }


def trajectory_to_records(row: dict[str, Any]) -> list[RequestRecord]:
    """One record per assistant turn, carrying the history sent for that call."""
    raw = row["messages"]
    messages = json.loads(raw) if isinstance(raw, str) else raw
    history = [_model_input(m) for m in messages]
    records = []
    for i, message in enumerate(messages):
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        records.append(
            RequestRecord(
                request_id=f"{row['traj_id']}#{len(records):03d}",
                timestamp=None,
                provider=provider_for(row["model"]),
                model=row["model"],
                messages=history[:i],
                tools=None,
                params={},
                response_text=content if isinstance(content, str) else None,
            )
        )
    return records


def _read_rows(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def convert(rows_path: str | Path, out_path: str | Path) -> tuple[int, int]:
    """Convert fetched rows (JSONL) to a Contract-1 log; returns (trajectories, records)."""
    trajectories, records = 0, []
    for row in _read_rows(Path(rows_path)):
        trajectories += 1
        records.extend(trajectory_to_records(row))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    write_jsonl(records, out_path)
    return trajectories, len(records)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("rows", type=Path, help="Fetched trajectories (JSONL from fetch.py).")
    parser.add_argument("out", type=Path, help="Contract-1 JSONL to write.")
    args = parser.parse_args(argv)
    n_traj, n_records = convert(args.rows, args.out)
    print(f"wrote {n_records} requests from {n_traj} trajectories to {args.out}")


if __name__ == "__main__":
    main()
