"""Ingestion: raw chat-completions request logs to Contract-1 ``RequestRecord``s.

Each line is one request body as sent, optionally with ``request_id``, ``timestamp``
and ``provider``; every other key is kept, in order, as ``params``. Record order,
message and tool order, JSON key order and whitespace inside string values are
preserved; formatting between JSON tokens is not. A body's own top-level ``params``
key is kept as ``params["params"]``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cachelens.records import RequestRecord

_FIELDS = ("request_id", "timestamp", "provider", "model", "messages", "tools")


def _or_default(value: Any, default: str) -> Any:
    return default if value is None else value


def _normalize(raw: Any, default_id: str) -> RequestRecord:
    if not isinstance(raw, dict):
        raise ValueError(f"a request must be a JSON object, got {type(raw).__name__}")
    return RequestRecord.from_dict(
        {
            "request_id": _or_default(raw.get("request_id"), default_id),
            "timestamp": raw.get("timestamp"),
            "provider": _or_default(raw.get("provider"), "unknown"),
            "model": raw.get("model"),
            "messages": raw.get("messages"),
            "tools": raw.get("tools"),
            "params": {k: v for k, v in raw.items() if k not in _FIELDS},
        }
    )


def ingest_jsonl(path: str | Path) -> list[RequestRecord]:
    """Read a raw request log in file order; a request without request_id gets line-<n>."""
    records = []
    first_line: dict[str, int] = {}  # request_id -> line it first appeared on
    with Path(path).open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                record = _normalize(json.loads(line), f"line-{lineno}")
                if record.request_id in first_line:
                    raise ValueError(
                        f"duplicate request_id {record.request_id!r} "
                        f"(first on line {first_line[record.request_id]})"
                    )
            except ValueError as exc:
                raise ValueError(f"{path}: line {lineno}: {exc}") from exc
            first_line[record.request_id] = lineno
            records.append(record)
    return records
