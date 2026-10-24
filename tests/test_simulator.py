from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cachelens.records import RequestRecord
from cachelens.simulator import VllmPrefixCache, block_hashes, processing_order

B = 4


def seq(n, start=0):
    return list(range(start, start + n))


# Golden tests with hand-computed expectations.


def test_identical_prompt_hits_all_full_blocks():
    cache = VllmPrefixCache(block_size=B)
    first = cache.process(seq(11))
    second = cache.process(seq(11))
    assert (first.cached_tokens, first.hit) == (0, False)
    assert (second.cached_tokens, second.hit) == (8, True)  # 11 tokens = 2 full blocks + 3


def test_trailing_partial_block_is_never_cached():
    cache = VllmPrefixCache(block_size=B)
    cache.process(seq(7))
    assert cache.process(seq(7)).cached_tokens == 4


def test_fully_cached_prompt_recomputes_last_token_like_vllm():
    # 12 tokens = exactly 3 blocks; vLLM v1 caps hits at n - 1 tokens to get logits.
    cache = VllmPrefixCache(block_size=B)
    cache.process(seq(12))
    assert cache.process(seq(12)).cached_tokens == 8
    exact = VllmPrefixCache(block_size=B, recompute_last_token=False)
    exact.process(seq(12))
    assert exact.process(seq(12)).cached_tokens == 12


@pytest.mark.parametrize("k", [0, 1, 3, 4, 5, 8, 9, 15, 16, 19])
def test_divergence_at_token_k_caches_floor_k_over_block(k):
    cache = VllmPrefixCache(block_size=B)
    base = seq(21)
    changed = list(base)
    changed[k] = 999
    cache.process(base)
    assert cache.process(changed).cached_tokens == (k // B) * B


def test_shared_prefix_shorter_than_one_block_caches_nothing():
    cache = VllmPrefixCache(block_size=B)
    cache.process([1, 2, 3, 4, 5, 6, 7, 8, 9])
    assert cache.process([1, 2, 3, 0, 5, 6, 7, 8, 9]).cached_tokens == 0


def test_model_is_part_of_the_block_key():
    cache = VllmPrefixCache(block_size=B)
    cache.process(seq(9), extra_keys=("model-a",))
    assert cache.process(seq(9), extra_keys=("model-b",)).cached_tokens == 0
    assert cache.process(seq(9), extra_keys=("model-a",)).cached_tokens == 8


def test_lru_eviction_at_small_capacity():
    a, b, c = seq(9, 0), seq(9, 100), seq(9, 200)  # 2 full blocks each
    cache = VllmPrefixCache(block_size=B, capacity_blocks=4)
    cache.process(a)
    cache.process(b)  # cache: a1 a2 b1 b2 (full)
    assert cache.process(a).cached_tokens == 8  # refreshes a
    cache.process(c)  # evicts b, the least recently used
    assert cache.process(a).cached_tokens == 8
    assert cache.process(b).cached_tokens == 0


def test_eviction_takes_tail_blocks_before_prefix_blocks():
    # Like vLLM's free queue: a finished request's blocks are freed tail-first,
    # so under pressure the shared prefix survives longer than the tail.
    cache = VllmPrefixCache(block_size=B, capacity_blocks=3)
    cache.process(seq(13))  # 3 blocks: p1 p2 p3
    cache.process([*seq(4, 500), 0])  # 1 new block evicts p3, not p1
    assert cache.process(seq(13)).cached_tokens == 8


def test_unbounded_by_default():
    cache = VllmPrefixCache(block_size=B)
    for i in range(50):
        cache.process(seq(9, 1000 * i))
    assert cache.process(seq(9)).cached_tokens == 8


def test_reset_clears_the_cache():
    cache = VllmPrefixCache(block_size=B)
    cache.process(seq(9))
    cache.reset()
    assert cache.process(seq(9)).cached_tokens == 0


def test_block_size_can_come_from_replay_engine_info():
    cache = VllmPrefixCache.from_engine_info({"block_size": 32, "chat_template_hash": "x"})
    assert cache.block_size == 32


def test_block_hashes_chain_on_parent():
    h1 = block_hashes([1, 2, 3, 4, 5, 6, 7, 8], B)
    h2 = block_hashes([0, 2, 3, 4, 5, 6, 7, 8], B)
    assert len(h1) == 2 and h1[0] != h2[0]
    assert h1[1] != h2[1]  # same tokens in block 2, different parent


def test_invalid_config_rejected():
    with pytest.raises(ValueError):
        VllmPrefixCache(block_size=0)
    with pytest.raises(ValueError):
        VllmPrefixCache(block_size=B, capacity_blocks=0)


# Property tests.

tokens = st.lists(st.integers(0, 5), max_size=40)  # small alphabet → lots of shared prefixes


@settings(max_examples=200, deadline=None)
@given(
    requests=st.lists(tokens, min_size=1, max_size=12),
    block_size=st.integers(1, 6),
    capacity=st.one_of(st.none(), st.integers(1, 20)),
)
def test_cached_is_a_block_multiple_and_never_exceeds_prompt(requests, block_size, capacity):
    cache = VllmPrefixCache(block_size=block_size, capacity_blocks=capacity)
    for request in requests:
        outcome = cache.process(request)
        assert outcome.cached_tokens <= outcome.prompt_tokens == len(request)
        assert outcome.cached_tokens % block_size == 0
        assert outcome.hit == (outcome.cached_tokens > 0)


@settings(max_examples=200, deadline=None)
@given(history=st.lists(tokens, max_size=8), request=tokens, block_size=st.integers(1, 6))
def test_immediate_repeat_hits_every_full_block(history, request, block_size):
    cache = VllmPrefixCache(block_size=block_size, recompute_last_token=False)
    for h in history:
        cache.process(h)
    cache.process(request)
    assert cache.process(request).cached_tokens == (len(request) // block_size) * block_size


# Processing order.


def rec(i, ts):
    return RequestRecord(f"r{i}", ts, "vllm", "m", [{"role": "user", "content": "x"}])


def test_processing_order_sorts_by_timestamp_stably():
    t = [datetime(2026, 1, 1, h, tzinfo=UTC) for h in (3, 1, 3, 2)]
    assert processing_order([rec(i, ts) for i, ts in enumerate(t)]) == [1, 3, 0, 2]


def test_processing_order_falls_back_to_file_order():
    records = [rec(0, datetime(2026, 1, 2, tzinfo=UTC)), rec(1, None), rec(2, None)]
    assert processing_order(records) == [0, 1, 2]


def test_processing_order_reads_naive_timestamps_as_utc():
    # Contract 1 accepts timestamps with and without a timezone; naive ones are UTC.
    stamps = ["2026-10-24T10:31:05", "2026-10-24T10:31:00Z", "2026-10-24T12:31:02+02:00"]
    records = [
        RequestRecord.from_dict(
            {"request_id": f"r{i}", "timestamp": stamp, "provider": "vllm", "model": "m",
             "messages": [{"role": "user", "content": "x"}]}
        )
        for i, stamp in enumerate(stamps)
    ]  # fmt: skip
    assert processing_order(records) == [1, 2, 0]  # 10:31:00Z, 10:31:02Z, 10:31:05 (naive)
