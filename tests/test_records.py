import json
from datetime import UTC, datetime

import pytest

from cachelens.records import RequestRecord, read_jsonl, write_jsonl

FULL = {
    "request_id": "r1",
    "timestamp": "2026-10-24T10:31:05Z",
    "provider": "vllm",
    "model": "Qwen/Qwen2.5-0.5B-Instruct",
    "messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}],
    "tools": [
        {"type": "function", "function": {"name": "zeta", "parameters": {"b": 1, "a": 2}}},
        {"type": "function", "function": {"name": "alpha", "parameters": {}}},
    ],
    "params": {"temperature": 0},
    "response_text": "Hello",
    "reported_cached_tokens": 32,
    "template_id": "chat-v1",
}


def test_jsonl_round_trip_is_lossless(tmp_path):
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(FULL) + "\n")
    records = read_jsonl(path)
    out = tmp_path / "out.jsonl"
    write_jsonl(records, out)
    assert read_jsonl(out) == records
    assert json.loads(out.read_text()) == {**FULL, "timestamp": "2026-10-24T10:31:05+00:00"}


def test_tool_order_and_key_order_are_preserved(tmp_path):
    # Check both the record read from disk and one written back out: dict equality
    # ignores key order, so a writer that sorted keys would otherwise go unnoticed.
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(FULL) + "\n")
    (record,) = read_jsonl(path)
    out = tmp_path / "out.jsonl"
    write_jsonl([record], out)
    (written,) = read_jsonl(out)
    for item in (record, written):
        assert [t["function"]["name"] for t in item.tools] == ["zeta", "alpha"]
        assert list(item.tools[0]["function"]["parameters"]) == ["b", "a"]
        assert list(item.tools[0]) == ["type", "function"]
    assert list(json.loads(out.read_text())) == list(FULL)


def test_duplicate_request_id_is_rejected_with_its_line(tmp_path):
    other = {**FULL, "response_text": "Different"}
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(FULL) + "\n\n" + json.dumps(other) + "\n")
    with pytest.raises(ValueError, match=r"line 3: duplicate request_id 'r1' \(first on line 1\)"):
        read_jsonl(path)


def test_timestamp_is_parsed_as_aware_datetime():
    record = RequestRecord.from_dict(FULL)
    assert record.timestamp == datetime(2026, 10, 24, 10, 31, 5, tzinfo=UTC)


def test_optional_fields_default_to_none():
    minimal = {k: FULL[k] for k in ("request_id", "provider", "model", "messages")}
    record = RequestRecord.from_dict(minimal)
    assert record.timestamp is None
    assert record.tools is None
    assert record.params == {}
    assert record.template_id is None


def test_missing_required_field_is_rejected():
    with pytest.raises(ValueError, match="model"):
        RequestRecord.from_dict({k: v for k, v in FULL.items() if k != "model"})


def test_unknown_field_is_rejected():
    with pytest.raises(ValueError, match="surprise"):
        RequestRecord.from_dict({**FULL, "surprise": 1})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("request_id", 1),
        ("timestamp", 1729765865),
        ("provider", ["vllm"]),
        ("model", None),
        ("messages", "hello"),
        ("messages", ["hello"]),
        ("tools", {"name": "zeta"}),
        ("tools", ["zeta"]),
        ("params", []),
        ("response_text", 5),
        ("reported_cached_tokens", "32"),
        ("reported_cached_tokens", True),
        ("template_id", 3),
    ],
)
def test_wrong_field_type_is_rejected(field, value):
    with pytest.raises(ValueError, match=field):
        RequestRecord.from_dict({**FULL, field: value})


@pytest.mark.parametrize("value", ["", "yesterday", "2026-13-40"])
def test_empty_or_invalid_timestamp_is_rejected(value):
    with pytest.raises(ValueError, match="timestamp"):
        RequestRecord.from_dict({**FULL, "timestamp": value})


def test_null_params_default_to_empty():
    assert RequestRecord.from_dict({**FULL, "params": None}).params == {}


@pytest.mark.parametrize("line", ["[]", "42", '"r1"', "null"])
def test_non_object_line_is_rejected_with_its_line(tmp_path, line):
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(FULL) + "\n" + line + "\n")
    with pytest.raises(ValueError, match=r"line 2: .*JSON object"):
        read_jsonl(path)


def test_blank_lines_are_skipped_and_errors_name_the_line(tmp_path):
    path = tmp_path / "trace.jsonl"
    path.write_text(json.dumps(FULL) + "\n\n{not json}\n")
    with pytest.raises(ValueError, match="line 3"):
        read_jsonl(path)
