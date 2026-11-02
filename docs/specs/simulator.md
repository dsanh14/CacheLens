# Cache simulator

**Status:** approved by Diego, 2026-10-24. Code: `cachelens/simulator.py`.

The simulator follows vLLM automatic prefix caching: https://docs.vllm.ai/en/latest/design/prefix_caching/

## Rules (`VllmPrefixCache`, the only `CacheRuleSet` today)

- A rendered prompt is split into full blocks of `block_size` tokens. A trailing partial block is never cached.
- Each block's hash chains on its parent block's hash, its token ids, and extra keys (the model id), so a block matches only when its whole prefix matches.
- A request's cached tokens are the leading run of blocks already in the cache, times `block_size`.
- After a request, all its full blocks are cached. Eviction is LRU with a configurable capacity in blocks (unbounded by default). As in vLLM's free block queue, a finished request's blocks are freed tail-first, so prefix blocks outlive tail blocks under pressure.
- Requests are processed in timestamp order, or file order if any timestamp is missing. Timestamps without a timezone are read as UTC, so a trace that mixes both still sorts. Whether Contract 1 should require a timezone is an open question for Marc.
- `block_size` defaults to 16 (vLLM's default) and can be set from the replay's `engine_info` (`VllmPrefixCache.from_engine_info`), so simulated and measured numbers line up.

## Comparing with a replay (`cachelens/compare.py`, CAC-33)

`compare()` re-simulates a replay's requests with a cold cache, the replay's `engine_info.block_size`, and the replay's fixed **input order**, not timestamp order: Contract 2 replays in input order and restarts the engine per trial. Reusing `analyze()`'s timestamp-ordered outcomes would compare two different orderings. A request is flagged when simulated and measured cached tokens differ by more than one block; prompt-token mismatches (renderer and engine tokenized differently) are reported separately. A replay whose tokenizer or chat-template hash differs from the renderer's is refused.

## Decision: recompute the last prompt token by default

Like vLLM v1, at least the last prompt token is always recomputed, because the engine needs its logits. So a fully cached prompt of exactly k blocks reports k − 1 cached blocks.

- Flag: `recompute_last_token` (a `VllmPrefixCache` constructor argument), default `True`.
- Set it to `False` to model an engine that serves the whole prompt from cache.
- It matters only when a prompt's length is an exact multiple of `block_size` and every block hits.

## Labels

Every simulator number is labeled `simulated`. Only the replay produces `measured` numbers.
