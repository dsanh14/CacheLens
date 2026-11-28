from datetime import UTC, datetime, timedelta

import pytest

from cachelens.compare import MEASURED_LABEL, compare
from cachelens.records import RequestRecord
from cachelens.replay import ReplayResult
from cachelens.simulator import VllmPrefixCache

BLOCK = 4
SYSTEM = "You are a careful assistant who answers briefly. " * 4


def _record(request_id, user, timestamp=None):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    return RequestRecord(request_id, timestamp, "vllm", "fixture", messages)


@pytest.fixture
def records():
    return [_record(rid, f"question {rid}?") for rid in ("a", "b", "c")]


def _simulated(records, renderer, block_size=BLOCK, capacity_blocks=None):
    cache = VllmPrefixCache(block_size=block_size, capacity_blocks=capacity_blocks)
    return [cache.process(renderer.render(r).token_ids, (r.model,)) for r in records]


def _replay(
    records,
    renderer,
    *,
    cached=None,
    prompt=None,
    block_size=BLOCK,
    provenance="measured",
    **engine,
):
    sim = _simulated(records, renderer, block_size)
    cached = [o.cached_tokens for o in sim] if cached is None else cached
    prompt = [o.prompt_tokens for o in sim] if prompt is None else prompt
    rows = [
        {
            "request_id": r.request_id,
            "ttft_s": 0.1,
            "ttft_trials_s": [0.1],
            "output_text": "ok",
            "prompt_tokens": p,
            "cached_tokens": c,
        }
        for r, p, c in zip(records, prompt, cached, strict=True)
    ]
    engine_info = {
        "tokenizer_id": renderer.tokenizer_id,
        "revision": "fixture-v1",
        "block_size": block_size,
        "chat_template_hash": renderer.chat_template_hash,
    } | engine
    return ReplayResult.model_validate(
        {
            "variant": "original",
            "trials": 1,
            "provenance": provenance,
            "engine_info": engine_info,
            "metrics_delta": {"prefix_cache_queries": 0, "prefix_cache_hits": 0},
            "requests": rows,
        }
    )


def test_exact_agreement_has_no_flags(records, renderer):
    sim = _simulated(records, renderer)
    assert sim[1].cached_tokens > 0  # the shared system prompt is reused
    report = compare(records, _replay(records, renderer), renderer)
    assert [r.request_id for r in report.requests] == ["a", "b", "c"]
    assert [r.cached_tokens_simulated for r in report.requests] == [o.cached_tokens for o in sim]
    assert all(r.gap == 0 and not r.flagged and r.prompt_tokens_match for r in report.requests)
    assert report.flagged_count == 0
    assert report.prompt_mismatch_count == 0
    assert report.simulated_cached_share == report.measured_cached_share > 0
    assert report.block_size == BLOCK
    assert report.simulated_provenance == "simulated"
    assert report.measured_provenance == "measured"
    assert report.measured_label == MEASURED_LABEL == "measured on vLLM CPU"


@pytest.mark.parametrize(
    ("index", "blocks", "flagged"),
    [(0, 1, False), (0, 2, True), (1, -1, False), (1, -2, True)],
)
def test_one_block_gap_is_tolerated_and_more_is_flagged(records, renderer, index, blocks, flagged):
    cached = [o.cached_tokens for o in _simulated(records, renderer)]
    cached[index] += blocks * BLOCK
    assert cached[index] >= 0
    report = compare(records, _replay(records, renderer, cached=cached), renderer)
    row = report.requests[index]
    assert row.gap == blocks * BLOCK
    assert row.flagged is flagged
    assert report.flagged_count == int(flagged)


def test_prompt_token_mismatch_is_flagged_separately(records, renderer):
    prompt = [o.prompt_tokens for o in _simulated(records, renderer)]
    prompt[2] += 1
    report = compare(records, _replay(records, renderer, prompt=prompt), renderer)
    assert [r.prompt_tokens_match for r in report.requests] == [True, True, False]
    assert report.requests[2].prompt_tokens_measured == prompt[2]
    assert report.prompt_mismatch_count == 1
    assert report.flagged_count == 0


def test_simulation_uses_the_engine_block_size(records, renderer):
    replay = _replay(records, renderer, block_size=8)
    report = compare(records, replay, renderer)
    assert report.block_size == 8
    expected = [o.cached_tokens for o in _simulated(records, renderer, block_size=8)]
    assert [r.cached_tokens_simulated for r in report.requests] == expected
    assert report.flagged_count == 0


def test_simulation_follows_replay_order_not_timestamps(renderer):
    start = datetime(2026, 10, 28, tzinfo=UTC)
    records = [
        _record(rid, f"question {rid}?", start - timedelta(minutes=i))
        for i, rid in enumerate(("a", "b", "c"))
    ]
    report = compare(records, _replay(records, renderer), renderer)
    first, *rest = report.requests
    assert first.cached_tokens_simulated == 0  # cold: the replay sent "a" first
    assert all(r.cached_tokens_simulated > 0 for r in rest)


def test_capacity_limits_the_simulated_cache(records, renderer):
    replay = _replay(records, renderer)
    report = compare(records, replay, renderer, capacity_blocks=1)
    expected = _simulated(records, renderer, capacity_blocks=1)
    assert [r.cached_tokens_simulated for r in report.requests] == [
        o.cached_tokens for o in expected
    ]
    unbounded = compare(records, replay, renderer).requests[1].cached_tokens_simulated
    assert report.requests[1].cached_tokens_simulated < unbounded


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"tokenizer_id": "other/tokenizer"}, "tokenizer"),
        ({"chat_template_hash": "sha256:" + "b" * 64}, "chat template"),
    ],
)
def test_mismatched_engine_identity_is_refused(records, renderer, override, match):
    with pytest.raises(ValueError, match=match):
        compare(records, _replay(records, renderer, **override), renderer)


def test_the_template_hash_matches_whatever_the_case_of_its_hex_digits(records, renderer):
    """The contract allows upper- and lowercase hex, and a digest is the same either way."""
    prefix, digest = renderer.chat_template_hash.split(":")
    upper = f"{prefix}:{digest.upper()}"
    assert upper != renderer.chat_template_hash  # the case the renderer never emits
    replay = _replay(records, renderer, chat_template_hash=upper)
    assert compare(records, replay, renderer).requests


def test_replay_that_does_not_join_back_is_refused(records, renderer):
    replay = _replay(records, renderer)
    with pytest.raises(ValueError, match="request IDs"):
        compare(list(reversed(records)), replay, renderer)
    with pytest.raises(ValueError, match="request IDs"):
        compare(records[:2], replay, renderer)


def test_fixture_is_never_labeled_measured(records, renderer):
    report = compare(records, _replay(records, renderer, provenance="fixture"), renderer)
    assert report.simulated_provenance == "simulated"
    assert report.measured_provenance == "fixture"
    assert report.measured_label != MEASURED_LABEL
    assert "fixture" in report.measured_label


def test_empty_replay_compares_to_nothing(renderer):
    report = compare([], _replay([], renderer), renderer)
    assert report.requests == ()
    assert report.simulated_cached_share == report.measured_cached_share == 0.0
    assert report.flagged_count == report.prompt_mismatch_count == 0


def test_recompute_last_token_setting_reaches_the_simulation(renderer):
    """With one-token blocks every prompt is whole blocks, so the last token decides."""
    twins = [_record("a", "same question?"), _record("b", "same question?")]
    replay = _replay(twins, renderer, block_size=1)
    tokens = replay.requests[1].prompt_tokens
    default = compare(twins, replay, renderer).requests[1]
    kept = compare(twins, replay, renderer, recompute_last_token=False).requests[1]
    assert (default.cached_tokens_simulated, kept.cached_tokens_simulated) == (tokens - 1, tokens)
