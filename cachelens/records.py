"""Contract 1: the normalized request model (ingestion output, analysis input).

This is the strawman from ``prompts/analysis-core-v1.md``, pending Marc's review;
see ``docs/specs/contract-request-record.md``. Order inside ``messages`` and
``tools`` (including JSON key order) is data: schema-ordering misses are what we
detect, so nothing here sorts or normalizes it.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

_REQUIRED = ("request_id", "provider", "model", "messages")


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_object_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


# Type check and description per field. null is allowed for optional fields and
# caught by the required-field check otherwise, so these only see non-null values.
_TYPES: dict[str, tuple[Callable[[Any], bool], str]] = {
    "request_id": (_is_str, "a string"),
    "timestamp": (_is_str, "an ISO 8601 string"),
    "provider": (_is_str, "a string"),
    "model": (_is_str, "a string"),
    "messages": (_is_object_list, "a list of objects"),
    "tools": (_is_object_list, "a list of objects"),
    "params": (lambda v: isinstance(v, dict), "an object"),
    "response_text": (_is_str, "a string"),
    "reported_cached_tokens": (
        lambda v: isinstance(v, int) and not isinstance(v, bool),
        "an integer",
    ),
    "template_id": (_is_str, "a string"),
}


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
        if not isinstance(data, dict):
            raise ValueError(f"a RequestRecord must be a JSON object, got {type(data).__name__}")
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown RequestRecord field(s): {', '.join(unknown)}")
        missing = [name for name in _REQUIRED if data.get(name) is None]
        if missing:
            raise ValueError(f"missing required RequestRecord field(s): {', '.join(missing)}")
        for name, value in data.items():
            is_valid, expected = _TYPES[name]
            if value is not None and not is_valid(value):
                raise ValueError(
                    f"RequestRecord field {name!r} must be {expected}, got {type(value).__name__}"
                )
        timestamp = data.get("timestamp")
        if timestamp is not None:
            try:
                timestamp = datetime.fromisoformat(timestamp)
            except ValueError:
                raise ValueError(
                    f"RequestRecord field 'timestamp' is not an ISO 8601 datetime: {timestamp!r}"
                ) from None
        return cls(
            request_id=data["request_id"],
            timestamp=timestamp,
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
    """Read Contract-1 JSONL. Blank lines are skipped; errors name the line number.

    ``request_id`` must be unique within the file; a repeat is rejected.
    """
    with Path(path).open(encoding="utf-8") as fh:
        return _read_jsonl_lines(fh, path)


def read_jsonl_bytes(data: bytes, source: str | Path = "<snapshot>") -> list[RequestRecord]:
    """Parse the same captured bytes used to identify a verification run."""
    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8") as fh:
        return _read_jsonl_lines(fh, source)


def _read_jsonl_lines(lines: Iterable[str], source: str | Path) -> list[RequestRecord]:
    records = []
    first_line: dict[str, int] = {}
    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = RequestRecord.from_dict(json.loads(line))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{source}: line {lineno}: {exc}") from exc
        if record.request_id in first_line:
            raise ValueError(
                f"{source}: line {lineno}: duplicate request_id {record.request_id!r} "
                f"(first on line {first_line[record.request_id]})"
            )
        first_line[record.request_id] = lineno
        records.append(record)
    return records


def write_jsonl(records: Iterable[RequestRecord], path: str | Path) -> None:
    with Path(path).open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
