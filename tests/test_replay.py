import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cachelens.records import RequestRecord
from cachelens.replay import EngineInfo, FakeReplayEngine, ReplayResult, replay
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
    payload["requests"].clear()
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
    if field == "trials":
        for row in payload["requests"]:
            row["ttft_trials_s"] = [row["ttft_s"]]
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
    assert replay([], engine, "original").requests == ()


def test_engine_identity_roundtrips_with_the_result(payload):
    result = ReplayResult.model_validate(payload)
    restored = ReplayResult.model_validate_json(result.model_dump_json())
    assert restored.engine_info.tokenizer_id == "fixture/tokenizer"
    assert restored.engine_info.revision == "fixture-v1"
    assert restored.engine_info.chat_template_hash == "sha256:" + "a" * 64


@pytest.mark.parametrize("field", ["tokenizer_id", "revision"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_engine_identity_must_be_present_and_nonblank(payload, field, value):
    info = payload["engine_info"]
    if value is None:
        del info[field]
    else:
        info[field] = value
    with pytest.raises(ValidationError) as caught:
        EngineInfo.model_validate(info)
    assert any(error["loc"] == (field,) for error in caught.value.errors())


@pytest.mark.parametrize(
    "digest",
    [
        "fixture",
        "sha256:fixture",
        "sha256:" + "a" * 63,
        "sha256:" + "a" * 65,
        "sha256:" + "g" * 64,
        "md5:" + "a" * 64,
        "sha256:" + "a" * 64 + "\n",
    ],
)
def test_template_hash_requires_the_full_sha256_digest(payload, digest):
    payload["engine_info"]["chat_template_hash"] = digest
    with pytest.raises(ValidationError) as caught:
        EngineInfo.model_validate(payload["engine_info"])
    assert any(error["loc"] == ("chat_template_hash",) for error in caught.value.errors())


def test_trial_timings_and_immutable_results_survive_json_roundtrip(payload):
    result = ReplayResult.model_validate(payload)
    restored = ReplayResult.model_validate_json(result.model_dump_json())
    assert restored == result
    assert restored.requests[0].ttft_trials_s == (0.3, 0.1, 0.2)
    assert restored.requests[0].ttft_s == 0.2
    serialized = json.loads(result.model_dump_json())
    assert serialized["requests"][0]["ttft_trials_s"] == [0.3, 0.1, 0.2]
    with pytest.raises(AttributeError):
        result.requests.clear()
    with pytest.raises(TypeError):
        result.requests[0].ttft_trials_s[0] = 5
    payload["requests"][0]["ttft_trials_s"].clear()
    payload["requests"].clear()
    assert len(result.requests) == 2
    assert result.requests[0].ttft_trials_s == (0.3, 0.1, 0.2)


@pytest.mark.parametrize("samples", [[], [0.1, 0.3], [0.1, 0.2, 0.2, 0.3]])
def test_each_request_needs_exactly_the_declared_trial_count(payload, samples):
    payload["requests"][0]["ttft_trials_s"] = samples
    with pytest.raises(ValidationError, match=r"(at least 1|exactly)"):
        ReplayResult.model_validate(payload)


@pytest.mark.parametrize("value", [-0.1, float("nan"), float("inf")])
def test_trial_timings_reject_negative_or_nonfinite_values(payload, value):
    payload["requests"][0]["ttft_trials_s"][0] = value
    with pytest.raises(ValidationError) as caught:
        ReplayResult.model_validate(payload)
    assert any(
        error["loc"] == ("requests", 0, "ttft_trials_s", 0) for error in caught.value.errors()
    )


def test_trial_timings_are_required(payload):
    del payload["requests"][0]["ttft_trials_s"]
    with pytest.raises(ValidationError):
        ReplayResult.model_validate(payload)


def test_reported_ttft_must_be_the_samples_median(payload):
    payload["requests"][0]["ttft_s"] = 0.25
    with pytest.raises(ValidationError, match="median"):
        ReplayResult.model_validate(payload)


@pytest.mark.parametrize(("samples", "median"), [([0.25], 0.25), ([0.3, 0.1, 0.5, 0.9], 0.4)])
def test_single_and_even_trial_counts_have_valid_medians(payload, samples, median):
    payload["trials"] = len(samples)
    for row in payload["requests"]:
        row.update(ttft_trials_s=samples, ttft_s=median)
    result = ReplayResult.model_validate(payload)
    assert result.requests[0].ttft_s == median
    assert result.requests[0].ttft_trials_s == tuple(samples)
