import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cachelens.records import RequestRecord
from cachelens.replay import FakeReplayEngine, ReplayResult, replay
from cachelens.simulator import VllmPrefixCache


@pytest.fixture
def payload():
    return json.loads((Path(__file__).parent / "fixtures/replay-result.json").read_text())


@pytest.fixture
def records():
    return [
        RequestRecord(id_, None, "vllm", "fixture", [{"role": "user", "content": id_}])
        for id_ in ("a", "b")
    ]


def test_fake_replay_preserves_order_units_and_never_claims_measurements(payload, records):
    payload["provenance"] = "measured"
    source = ReplayResult.model_validate(payload)
    engine = FakeReplayEngine({"original": source})
    result = replay(records, engine, "original")
    assert [r.request_id for r in result.requests] == ["a", "b"]
    assert [r.ttft_s for r in result.requests] == [0.2, 0.1]
    assert [r.cached_tokens for r in result.requests] == [0, 16]
    assert result.metrics_delta.prefix_cache_hits == 48
    assert result.trials == 3
    assert result.provenance == "fixture"
    assert VllmPrefixCache.from_engine_info(result.engine_info.model_dump()).block_size == 16
    result.requests.clear()
    source.requests.clear()
    assert len(replay(records, engine, "original").requests) == 2
    assert [r.request_id for r in records] == ["a", "b"]


def test_variants_have_distinct_fixture_outputs(payload, records):
    original = ReplayResult.model_validate(payload)
    payload["variant"] = "recommended"
    payload["requests"][0]["output_text"] = "different answer"
    engine = FakeReplayEngine(
        {"original": original, "recommended": ReplayResult.model_validate(payload)}
    )
    assert replay(records, engine, "original").requests[0].output_text == "answer a"
    assert replay(records, engine, "recommended").requests[0].output_text == "different answer"
    assert replay(records, engine, "original") == replay(records, engine, "original")


@pytest.mark.parametrize("trials", [0, -1, 1.5, True, "3"])
def test_invalid_trials_fail_before_engine_call(records, trials):
    with pytest.raises(ValueError, match="trials"):
        replay(records, None, "original", trials=trials)


def test_unknown_variant_and_duplicate_ids_fail_before_engine_call(records):
    with pytest.raises(ValueError, match="variant"):
        replay(records, None, "other")
    with pytest.raises(ValueError, match="duplicate"):
        replay([records[0], records[0]], None, "original")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("engine_info", "block_size"), 0),
        (("engine_info", "block_size"), True),
        (("engine_info", "chat_template_hash"), ""),
        (("requests", 0, "ttft_s"), -1),
        (("requests", 0, "ttft_s"), float("nan")),
        (("requests", 0, "ttft_s"), float("inf")),
        (("requests", 0, "prompt_tokens"), -1),
        (("requests", 0, "cached_tokens"), 33),
        (("requests", 0, "cached_tokens"), True),
        (("metrics_delta", "prefix_cache_hits"), -1),
        (("metrics_delta", "prefix_cache_queries"), float("inf")),
        (("metrics_delta", "prefix_cache_hits"), 241),
        (("trials",), 0),
        (("provenance",), "simulated"),
    ],
)
def test_result_rejects_impossible_measurements(payload, path, value):
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        ReplayResult.model_validate(payload)


@pytest.mark.parametrize("ids", [["b", "a"], ["a"], ["a", "a"], ["a", "b", "c"]])
def test_backend_cannot_reorder_drop_duplicate_or_add_results(payload, records, ids):
    row = payload["requests"][0]
    payload["requests"] = [{**row, "request_id": id_} for id_ in ids]
    engine = FakeReplayEngine({"original": ReplayResult.model_validate(payload)})
    with pytest.raises(ValueError, match="request"):
        replay(records, engine, "original")


@pytest.mark.parametrize(("field", "value"), [("variant", "recommended"), ("trials", 1)])
def test_backend_must_match_requested_run(payload, records, field, value):
    payload[field] = value
    engine = FakeReplayEngine({"original": ReplayResult.model_validate(payload)})
    with pytest.raises(ValueError, match=field):
        replay(records, engine, "original")


def test_missing_variant_and_engine_failures_propagate(payload, records):
    engine = FakeReplayEngine({"original": ReplayResult.model_validate(payload)})
    with pytest.raises(ValueError, match="fixture"):
        replay(records, engine, "recommended")

    class BrokenEngine:
        def replay(self, requests, *, variant, trials):
            raise RuntimeError("engine stopped")

    with pytest.raises(RuntimeError, match="engine stopped"):
        replay(records, BrokenEngine(), "original")


def test_empty_input_has_an_empty_scripted_result(payload):
    payload["requests"] = []
    payload["metrics_delta"] = {"prefix_cache_queries": 0, "prefix_cache_hits": 0}
    engine = FakeReplayEngine({"original": ReplayResult.model_validate(payload)})
    assert replay([], engine, "original").requests == []
