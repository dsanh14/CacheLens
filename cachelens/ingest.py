"""Ingestion: raw chat-completions request logs to Contract-1 ``RequestRecord``s.

Each JSONL line is one request body as sent (``model``, ``messages``, optional
``tools`` and sampling params), optionally with ``request_id``, ``timestamp`` and
``provider``. Every other key is kept, in order, as ``params``. Nothing is sorted or
stripped: message, tool and key order, and whitespace, are data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cachelens.records import RequestRecord

_FIELDS = ("request_id", "timestamp", "provider", "model", "messages", "tools")


def normalize(raw: Any, default_id: str) -> RequestRecord:
    """One raw request as a ``RequestRecord``; ``default_id`` is used when it has none."""
    if not isinstance(raw, dict):
        raise ValueError(f"a request must be a JSON object, got {type(raw).__name__}")
    return RequestRecord.from_dict(
        {
            "request_id": raw.get("request_id", default_id),
            "timestamp": raw.get("timestamp"),
            "provider": raw.get("provider", "unknown"),
            "model": raw.get("model"),
            "messages": raw.get("messages"),
            "tools": raw.get("tools"),
            "params": {k: v for k, v in raw.items() if k not in _FIELDS},
        }
    )


def ingest_jsonl(path: str | Path) -> list[RequestRecord]:
    """Read a raw request log in file order. Blank lines are skipped; errors name the line.

    A request without a ``request_id`` gets ``line-<n>``.
    """
    records = []
    with Path(path).open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                records.append(normalize(json.loads(line), f"line-{lineno}"))
            except ValueError as exc:
                raise ValueError(f"{path}: line {lineno}: {exc}") from exc
    return records
