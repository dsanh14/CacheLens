import json
from pathlib import Path

import pytest

from cachelens.agreement import NoJudge, compare_outputs, measure_agreement
from cachelens.records import RequestRecord
from cachelens.replay import FakeReplayEngine, ReplayResult, replay

FIXTURE = json.loads((Path(__file__).parent / "fixtures/replay-result.json").read_text())
ROW = FIXTURE["requests"][0]


def result(variant, rows, **engine):
    """A replay result with one row per (request_id, output_text, cached_tokens)."""
    return ReplayResult.model_validate({
        **FIXTURE, "variant": variant,
        "engine_info": {**FIXTURE["engine_info"], **engine},
        "requests": [{**ROW, "request_id": rid, "output_text": text, "cached_tokens": cached}
                     for rid, text, cached in rows],
    })  # fmt: skip


def measured(*results):
    """The same results labeled as real engine runs, as a vLLM replay would label them."""
    return [r.model_copy(update={"provenance": "measured"}) for r in results]


def replayed(original_rows, recommended_rows):
    ids = [rid for rid, _, _ in original_rows]
    records = [RequestRecord(i, None, "vllm", "m", [{"role": "user", "content": i}]) for i in ids]
    engine = FakeReplayEngine({"original": result("original", original_rows),
                               "recommended": result("recommended", recommended_rows)})  # fmt: skip
    return replay(records, engine, "original"), replay(records, engine, "recommended")


# --- Comparing two outputs -------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "agree", "method"),
    [
        ('{"a": 1, "b": [1, 2]}', '{ "b": [1,2], "a": 1 }', True, "json"),
        ('{"a": 1}', '{"a": 2}', False, "json"),
        ('{"enabled": true}', '{"enabled": 1}', False, "json"),
        ('{"enabled": false}', '{"enabled": 0}', False, "json"),
        ("[1, [true]]", "[1, [1]]", False, "json"),
        ('{"n": 1}', '{"n": 1.0}', True, "json"),  # one JSON number, two spellings
        ('{"a": [1]}', '{"a": {"0": 1}}', False, "json"),
        ('{"value": NaN}', '{"value": NaN}', True, "text"),  # not JSON: NaN != NaN
        ('{"value": Infinity}', '{"value": -Infinity}', False, "text"),
        ("Your order ships  Monday.\n", "Your order ships Monday.", True, "text"),
        ("Your order ships Monday.", "your order ships monday.", False, "text"),
        ('{"a": 1}', "a is 1", False, "text"),
        ("1.0", "1", False, "text"),  # bare scalars are text, not JSON numbers
        ('{"v": 1e400}', '{"v": 1e401}', False, "json"),  # both overflow a float to infinity
        ('{"v": 0.1000000000000000055}', '{"v": 0.1}', False, "json"),  # beyond float precision
        ('{"v": 1e2}', '{"v": 100}', True, "json"),  # one number, two spellings
        ('{"v": 0.10}', '{"v": 0.1}', True, "json"),
    ],
)
def test_compare_outputs(a, b, agree, method):
    assert compare_outputs(a, b, NoJudge()) == (agree, method)


class Lenient:
    name = "lenient"

    def __init__(self):
        self.calls = []

    def judge(self, original, recommended):
        self.calls.append((original, recommended))
        return True


def test_judge_decides_only_mismatches():
    judge = Lenient()
    assert compare_outputs("same", "same", judge) == (True, "text")
    assert judge.calls == []
    assert compare_outputs("yes", "Yes!", judge) == (True, "judge")
    assert judge.calls == [("yes", "Yes!")]


def test_default_judge_abstains():
    assert NoJudge().judge("a", "b") is None
    assert compare_outputs("a", "b", NoJudge()) == (False, "text")


# --- Agreement over a replay -------------------------------------------------------


def test_rates_and_wins_per_template():
    original, recommended = replayed(
        [("a1", "x", 0), ("a2", "y", 0), ("b1", "x", 0), ("b2", "y", 0), ("c1", "z", 16)],
        [("a1", "x", 16), ("a2", "y", 32), ("b1", "x", 16), ("b2", "Y?", 32), ("c1", "z", 16)],
    )
    templates = {"a1": "A", "a2": "A", "b1": "B", "b2": "B", "c1": "C"}
    original, recommended = measured(original, recommended)
    report = measure_agreement(original, recommended, templates)
    by_id = {t.template_id: t for t in report.templates}
    assert [t.template_id for t in report.templates] == ["A", "B", "C"]
    assert (by_id["A"].rate, by_id["A"].win) == (1.0, True)
    assert (by_id["B"].rate, by_id["B"].win) == (0.5, False)  # cache gain, but answers changed
    assert (by_id["C"].rate, by_id["C"].win) == (1.0, False)  # agrees, but no cache gain
    assert by_id["A"].cached_tokens_recommended == 48
    assert report.overall_rate == pytest.approx(4 / 5)
    assert report.provenance == "measured"
    assert report.judge == "none"
    assert [r.agree for r in report.requests] == [True, True, True, False, True]


def test_threshold_is_inclusive():
    rows = [(f"r{i}", "same" if i else "diff", 0) for i in range(20)]
    original, recommended = replayed(rows, [(rid, "same", 16) for rid, _, _ in rows])
    original, recommended = measured(original, recommended)
    templates = dict.fromkeys((r for r, _, _ in rows), "T")
    assert measure_agreement(original, recommended, templates, threshold=0.95).templates[0].win
    assert not measure_agreement(original, recommended, templates, threshold=0.96).templates[0].win


def test_rejects_results_that_are_not_comparable():
    original, recommended = replayed([("a", "x", 0)], [("a", "x", 16)])
    templates = {"a": "T"}
    with pytest.raises(ValueError, match="variant"):
        measure_agreement(recommended, original, templates)
    other_engine = recommended.model_copy(
        update={"engine_info": result("recommended", [], block_size=32).engine_info}
    )
    with pytest.raises(ValueError, match="engine"):
        measure_agreement(original, other_engine, templates)
    _, other_ids = replayed([("b", "x", 0)], [("b", "x", 16)])
    with pytest.raises(ValueError, match="request"):
        measure_agreement(original, other_ids, templates)
    with pytest.raises(ValueError, match="template"):
        measure_agreement(original, recommended, {})
    with pytest.raises(ValueError, match="threshold"):
        measure_agreement(original, recommended, templates, threshold=1.5)


# --- Review follow-ups -------------------------------------------------------------


def test_an_empty_replay_has_no_agreement_rate():
    original, recommended = replayed([], [])
    report = measure_agreement(original, recommended, {})
    assert report.overall_rate is None  # 0 of 0 isn't 0% agreement
    assert report.templates == () and report.requests == ()


def test_the_same_requests_in_a_different_order_are_rejected():
    original, _ = replayed([("a", "x", 0), ("b", "y", 0)], [("a", "x", 16), ("b", "y", 16)])
    _, reordered = replayed([("b", "y", 0), ("a", "x", 0)], [("b", "y", 16), ("a", "x", 16)])
    with pytest.raises(ValueError, match="same request IDs in the same order"):
        measure_agreement(original, reordered, {"a": "T", "b": "T"})


def test_two_measured_replays_give_a_measured_report():
    original, recommended = replayed([("a", "x", 0)], [("a", "x", 16)])
    real = measured(original, recommended)
    assert measure_agreement(*real, {"a": "T"}).provenance == "measured"
    assert measure_agreement(original, recommended, {"a": "T"}).provenance == "fixture"


def test_a_measured_replay_is_never_compared_with_a_fixture():
    original, recommended = replayed([("a", "x", 0)], [("a", "x", 16)])
    real_original, _ = measured(original, recommended)
    with pytest.raises(ValueError, match="provenance"):
        measure_agreement(real_original, recommended, {"a": "T"})


def test_fixture_replays_never_report_a_win():
    """Fake outputs aren't evidence of a performance win, however much they gain."""
    original, recommended = replayed([("a", "x", 0)], [("a", "x", 32)])
    report = measure_agreement(original, recommended, {"a": "T"})
    assert report.provenance == "fixture"
    assert report.templates[0].rate == 1.0
    assert report.templates[0].cached_tokens_recommended == 32
    assert not report.templates[0].win
    real_original, real_recommended = measured(original, recommended)
    assert measure_agreement(real_original, real_recommended, {"a": "T"}).templates[0].win
    assert not measure_agreement(real_original, recommended, {"a": "T"}).templates[0].win
