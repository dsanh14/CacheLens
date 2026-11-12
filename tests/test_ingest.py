import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cachelens.ingest import ingest_jsonl
from cachelens.records import read_jsonl, write_jsonl

RAW = Path(__file__).parent / "fixtures" / "raw-chat.jsonl"


def test_fixture_round_trips_without_reordering(tmp_path):
    out = tmp_path / "trace.jsonl"
    write_jsonl(ingest_jsonl(RAW), out)
    records = read_jsonl(out)
    raws = [json.loads(line) for line in RAW.read_text().splitlines()]
    assert [r.request_id for r in records] == ["req-1", "line-2", "req-3"]
    assert [r.provider for r in records] == ["unknown", "unknown", "vllm"]
    assert [list(r.params.items()) for r in records] == [
        [("temperature", 0), ("tool_choice", "auto")],
        [("max_tokens", 64), ("stream", False)],
        [],
    ]
    assert records[0].timestamp == datetime(2026, 11, 1, 9, tzinfo=UTC)
    for raw, record in zip(raws, records, strict=True):
        # Compare serialized JSON: dict equality would ignore key order.
        assert json.dumps(record.messages) == json.dumps(raw["messages"])
        assert json.dumps(record.tools) == json.dumps(raw.get("tools"))


@pytest.mark.parametrize(
    ("line", "error"),
    [
        ("not json", "Expecting value"),
        ("[1]", "a request must be a JSON object, got list"),
        (RAW.read_text().splitlines()[0], r"duplicate request_id 'req-1' \(first on line 1\)"),
    ],
)
def test_bad_line_is_rejected_with_its_line_number(tmp_path, line, error):
    path = tmp_path / "raw.jsonl"
    path.write_text(RAW.read_text().splitlines()[0] + "\n\n" + line + "\n")
    with pytest.raises(ValueError, match=f"line 3: {error}"):
        ingest_jsonl(path)


def test_null_request_id_and_provider_get_the_defaults(tmp_path):
    path = tmp_path / "raw.jsonl"
    path.write_text(
        json.dumps({"request_id": None, "provider": None, "model": "m", "messages": []})
    )
    [record] = ingest_jsonl(path)
    assert (record.request_id, record.provider) == ("line-1", "unknown")


def test_empty_request_id_and_provider_are_kept(tmp_path):
    path = tmp_path / "raw.jsonl"
    path.write_text(json.dumps({"request_id": "", "provider": "", "model": "m", "messages": []}))
    [record] = ingest_jsonl(path)
    assert (record.request_id, record.provider) == ("", "")


@pytest.mark.parametrize("field", ["request_id", "provider"])
@pytest.mark.parametrize("value", [False, 0])
def test_falsy_non_string_id_or_provider_is_rejected(tmp_path, field, value):
    path = tmp_path / "raw.jsonl"
    path.write_text(json.dumps({field: value, "model": "m", "messages": []}))
    with pytest.raises(ValueError, match=f"line 1: .*'{field}' must be a string"):
        ingest_jsonl(path)
