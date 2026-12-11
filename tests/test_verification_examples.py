import json
from pathlib import Path

from cachelens.records import read_jsonl
from cachelens.task_checks import check_output, load_checks

ROOT = Path(__file__).resolve().parents[1] / "examples/verification"


def test_support_examples_check_independent_policy_facts():
    # The declared checks accept the policy facts and reject wrong facts or extra assertions.
    records = read_jsonl(ROOT / "support-trace.jsonl")
    checks = load_checks(ROOT / "support-checks.json", [r.request_id for r in records])
    answers = [
        '{"standard_shipping_days":5}',
        '{"express_shipping_days":2}',
        '{"return_window_days":30}',
        '{"refund_processing_days":7}',
        '{"warehouse_city":"Portland"}',
        '{"gift_cards_expire":false}',
    ]
    assert len(records) == 6
    for record, answer in zip(records, answers, strict=True):
        assert check_output(answer, checks.requests[record.request_id]) is None
    first = checks.requests[records[0].request_id]
    assert check_output('{"standard_shipping_days":2}', first)
    assert check_output('{"standard_shipping_days":5,"free_shipping":true}', first)


def test_tool_examples_require_the_supplied_address_and_registered_tool():
    # Address-update checks reject invented arguments and unrelated tools.
    records = read_jsonl(ROOT / "tools-trace.jsonl")
    checks = load_checks(ROOT / "tools-checks.json", [r.request_id for r in records])
    addresses = [
        "10 Cedar Lane, Palo Alto, CA 94301",
        "20 Birch Road, Boston, MA 02110",
        "30 Maple Drive, Portland, OR 97201",
        "40 Pine Street, Seattle, WA 98101",
        "50 Oak Avenue, Austin, TX 78701",
        "60 Elm Court, Denver, CO 80201",
    ]
    assert len(records) == 6
    for i, (record, address) in enumerate(zip(records, addresses, strict=True), 1):
        answer = {
            "name": "update_shipping_address",
            "arguments": {
                "order_id": f"A10{i}",
                "new_address": address,
            },
        }
        expectation = checks.requests[record.request_id]
        assert check_output(json.dumps(answer), expectation) is None
        answer["arguments"]["country"] = "invented"
        assert check_output(json.dumps(answer), expectation)
        answer["name"] = "book_hotel"
        assert check_output(json.dumps(answer), expectation)
