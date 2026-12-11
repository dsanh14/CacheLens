import json

import pytest

from cachelens import task_checks


def manifest(expectation):
    return json.dumps(
        {
            "version": "1.0.0",
            "description": "Explicit acceptance criteria",
            "requests": {"r1": expectation},
        }
    )


@pytest.mark.parametrize(
    "expectation,output,passes",
    [
        (
            {"kind": "text_one_of", "answers": ["Five days.", "It takes five days."]},
            "It  takes five days.\n",
            True,
        ),
        ({"kind": "text_one_of", "answers": ["Five days."]}, "Two days.", False),
        ({"kind": "json_exact", "expected": {"days": 5}}, '{"days":5}', True),
        ({"kind": "json_exact", "expected": {"days": 5}}, '{"days":5,"extra":1}', False),
        ({"kind": "json_exact", "expected": {"ok": True}}, '{"ok":1}', False),
        ({"kind": "json_exact", "expected": {"days": 5}}, '{"days":2,"days":5}', False),
        ({"kind": "json_exact", "expected": {"value": 1}}, '{"value":NaN}', False),
        ({"kind": "json_exact", "expected": {"value": 1}}, '{"value":1.00000000000000001}', False),
    ],
)
def test_only_explicitly_accepted_answers_pass(expectation, output, passes):
    # Task checks accept declared alternatives but catch factual and JSON-structure regressions.
    checks = task_checks.parse_checks(manifest(expectation), ["r1"])
    assert (task_checks.check_output(output, checks.requests["r1"]) is None) is passes


@pytest.mark.parametrize(
    "output,passes",
    [
        ('<tool_call>{"name":"update_address","arguments":{"id":"1"}}</tool_call>', True),
        ('{"name":"update_address","arguments":{"id":"1","new_address":"invented"}}', False),
        ('{"name":"book_hotel","arguments":{"id":"1"}}', False),
        ('<tool_call>{"name":"update_address","arguments":{"id":"1"}}', False),
        ('{"name":"update_address","arguments":{"id":"1"}} trailing prose', False),
    ],
)
def test_tool_checks_require_one_complete_call_and_exact_arguments(output, passes):
    # Invented arguments, wrong tools, and incomplete calls cannot count as correct task behavior.
    checks = task_checks.parse_checks(
        manifest(
            {
                "kind": "tool_call_exact",
                "expected": {
                    "name": "update_address",
                    "arguments": {"id": "1"},
                },
            }
        ),
        ["r1"],
    )
    assert (task_checks.check_output(output, checks.requests["r1"]) is None) is passes


@pytest.mark.parametrize("ids", [[], ["r2"], ["r1", "r2"]])
def test_check_coverage_must_equal_the_trace_ids(ids):
    # Missing or unrelated expectations fail before any model work can begin.
    with pytest.raises(ValueError, match="coverage"):
        task_checks.parse_checks(manifest({"kind": "text_one_of", "answers": ["ok"]}), ids)


def test_duplicate_manifest_keys_are_not_silently_replaced():
    # Duplicate JSON keys cannot silently change the declared acceptance criteria.
    with pytest.raises(ValueError, match="duplicate"):
        task_checks.parse_checks('{"version":"1.0.0","version":"2.0.0"}', [])


def test_loading_preserves_manifest_bytes_including_crlf(tmp_path):
    # The copied expectation file must hash exactly like the supplied Windows-format input.
    original = (
        json.dumps(
            {
                "version": "1.0.0",
                "description": "Windows file",
                "requests": {"r1": {"kind": "text_one_of", "answers": ["ok"]}},
            },
            indent=2,
        )
        .replace("\n", "\r\n")
        .encode()
    )
    path = tmp_path / "checks.json"
    path.write_bytes(original)
    checks = task_checks.load_checks(path, ["r1"])
    assert checks.source_json.encode() == original


def test_nonfinite_and_unknown_expectations_are_rejected():
    # A malformed checker cannot become an implicit pass or unsupported semantic judge.
    for expectation in [
        {"kind": "llm_judge"},
        {"kind": "text_one_of", "answers": []},
        {"kind": "json_exact", "expected": {"x": float("inf")}},
        {"kind": "text_one_of", "answers": ["ok"], "ignored": True},
    ]:
        with pytest.raises(ValueError):
            task_checks.parse_checks(manifest(expectation), ["r1"])
