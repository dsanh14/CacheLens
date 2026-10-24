"""Contract 1: the normalized request model (ingestion output, analysis input).

This is the strawman from ``prompts/analysis-core-v1.md``, pending Marc's review;
see ``docs/specs/contract-request-record.md``. Order inside ``messages`` and
``tools`` (including JSON key order) is data: schema-ordering misses are what we
detect, so nothing here sorts or normalizes it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

_REQUIRED = ("request_id", "provider", "model", "messages")


@dataclass(frozen=True)
class RequestRecord:
    request_id: str
    timestamp: datetime | None
    provider: str
    model: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    params: dict[str, Any] = field(default_factory=dict)
    response_text: str | None = None
    reported_cached_tokens: int | None = None
    template_id: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RequestRecord:
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown RequestRecord field(s): {', '.join(unknown)}")
        missing = [name for name in _REQUIRED if data.get(name) is None]
        if missing:
            raise ValueError(f"missing required RequestRecord field(s): {', '.join(missing)}")
        timestamp = data.get("timestamp")
        return cls(
            request_id=data["request_id"],
            timestamp=datetime.fromisoformat(timestamp) if timestamp else None,
            provider=data["provider"],
            model=data["model"],
            messages=data["messages"],
            tools=data.get("tools"),
            params=data.get("params") or {},
            response_text=data.get("response_text"),
            reported_cached_tokens=data.get("reported_cached_tokens"),
            template_id=data.get("template_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "provider": self.provider,
            "model": self.model,
            "messages": self.messages,
            "tools": self.tools,
            "params": self.params,
            "response_text": self.response_text,
            "reported_cached_tokens": self.reported_cached_tokens,
            "template_id": self.template_id,
        }


def read_jsonl(path: str | Path) -> list[RequestRecord]:
    """Read Contract-1 JSONL. Blank lines are skipped; errors name the line number."""
    records = []
    with Path(path).open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                records.append(RequestRecord.from_dict(json.loads(line)))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}: line {lineno}: {exc}") from exc
    return records


def write_jsonl(records: Iterable[RequestRecord], path: str | Path) -> None:
    with Path(path).open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
