# Contract 2: replay v0.1.0 (CAC-11)

**Status:** v0.1.0 proposed by Marc on 2026-10-27 (prepared with Codex, #17)
and **signed off by Diego on 2026-11-07** after both analysis-core consumers
(`compare.py`, CAC-33; `agreement.py`, CAC-32) had landed against it (see
[Analysis-core review](#analysis-core-review-diego-2026-11-07) and
[Changes](#changes)). Marc's approval of the sign-off PR (#33) records his side.
Contracts 1 and 3 are unchanged.

```python
from cachelens.replay import replay

result = replay(requests, engine, variant="original", trials=3)
```

`requests` is a sequence of Contract-1 `RequestRecord`s with unique IDs.
`engine` implements `ReplayEngine.replay(requests, *, variant, trials)` and
returns a `ReplayResult`. Variants are `original` and `recommended`. Trials must
be positive integers. The public wrapper passes a tuple in input order and
rejects missing, extra, duplicate, or reordered response IDs and mismatched
variant/trial counts. Empty input is permitted with an empty scripted result.
Engine failures propagate; no result or silent simulated fallback is invented.

## Result fields and units

| Field | Meaning |
| --- | --- |
| `variant`, `trials` | The requested variant and repetition count |
| `provenance` | Required: `measured` for actual engine runs, `fixture` for fakes |
| `engine_info.tokenizer_id` | Nonblank identity of the tokenizer actually used, matching renderer/Contract-3 `tokenizer_id` |
| `engine_info.revision` | Nonblank revision of that tokenizer/model repository; real runs record the resolved pinned revision |
| `engine_info.block_size` | Positive integer tokens per cache block |
| `engine_info.chat_template_hash` | Renderer-compatible hash: `sha256:` followed by exactly 64 hexadecimal digits |
| `requests` | Immutable tuple of one `ReplayRequestResult` per input, in exactly the same order; JSON array |
| `requests[].request_id` | Join key back to Contract 1 |
| `requests[].ttft_s` | Median of `ttft_trials_s`, in seconds; validated against the samples |
| `requests[].ttft_trials_s` | Required immutable tuple of per-trial TTFTs in execution order, in seconds; JSON array |
| `requests[].output_text` | Representative deterministic output from the first trial |
| `requests[].prompt_tokens` | Prompt tokens for that request in the first trial |
| `requests[].cached_tokens` | Reused prompt tokens for that request in the first trial |
| `metrics_delta.prefix_cache_queries` | Sum of run-only query-counter deltas across trials |
| `metrics_delta.prefix_cache_hits` | Sum of run-only hit-counter deltas across trials |

Every request must retain exactly `trials` TTFT samples (at least one). The
median must equal `ttft_s`, including the mean of the two middle values for
even trial counts. Sample order is preserved; no timing samples are discarded.
Times and counters must be finite/nonnegative; cached tokens cannot exceed
prompt tokens, and hit-counter deltas cannot exceed query-counter deltas.
The adapter normalizes metric names and records the underlying names/units in
its run evidence. These logical counters must use the same unit (tokens or
blocks); do not equate them to request counts or divide by request count.

Use `result.engine_info.model_dump()` with
`VllmPrefixCache.from_engine_info(...)`. Rendering must use the same tokenizer
identity, revision and template as the engine; mismatched metadata is not a valid comparison. `tokenizer_id` identifies
the actual tokenizer, including when an adapter overrides the model default.
The current model and tokenizer share one repository/revision; adapters using
separate revisions must extend this contract (new version, both sign-offs)
before claiming agreement.
These fields expose identity for consumers to check; `replay()` does not load a
renderer or silently verify tokenizer compatibility.
Serialization uses `result.model_dump_json()`; the complete fictional example
is [`tests/fixtures/replay-result.json`](../../tests/fixtures/replay-result.json).

## Real backend obligations (CAC-31)

Restart the engine for each variant/trial, keep fixed request order and
temperature 0, and perform a separate warmup before the run-counter baseline.
Warmup must not prepopulate the evaluated prefixes; reset prefix cache before
the baseline if needed. Measure TTFT to the first generated token, exclude
warmup from deltas, retain every per-trial TTFT in execution order and report
their median per request. Inspect the raw spread before latency claims; the
CAC-18 shared CPU runner demonstrated capability, not stable prefill timing.
If token counts or outputs vary, retain the first trial's values as specified above and disclose
that variation in run evidence. Counter resets/negative deltas are errors.

CAC-11 supplies the boundary, not a real backend. Importing or calling the fake
never starts an engine, calls a model, tokenizes, or accesses the network.

## Fake for analysis-core tests

```python
from pathlib import Path
from cachelens.replay import FakeReplayEngine, ReplayResult, replay

fixture = ReplayResult.model_validate_json(Path("tests/fixtures/replay-result.json").read_text())
fake = FakeReplayEngine({"original": fixture})
# requests must contain IDs a, b in that order, matching the fixture.
result = replay(requests, fake, "original")
assert result.provenance == "fixture"
```

Supply separate fixtures for each variant/trial count. Missing fixtures fail
explicitly. Constructor snapshots and returned deep copies keep repeated calls
independent. The fake forces `fixture` provenance even if the supplied payload
says `measured`. Consumers must check provenance before producing measured
Contract-3 fields; fixture outputs are never evidence of a performance win.

## Review revision — Oct 27, 2026

Addresses Diego's PR17 requests: tokenizer identity/revision, exact SHA-256
hash format, retained trial timings with median/count validation, and immutable
request/timing tuples. Signed off by Diego on 2026-11-07 (below).

## Analysis-core review (Diego, 2026-11-07)

What the analysis core reads from a `ReplayResult`, and how each use was checked:

| Field | Consumer | Check |
| --- | --- | --- |
| `engine_info.block_size` | `compare.py` | Builds the simulator with `VllmPrefixCache.from_engine_info(info.model_dump())`, as this document prescribes; `tests/test_compare.py` |
| `engine_info.tokenizer_id`, `engine_info.chat_template_hash` | `compare.py` | Must equal the renderer's identity (hash compared case-insensitively); a mismatch raises instead of comparing |
| `engine_info` (all four fields) | `agreement.py` | The `original` and `recommended` replays must report an identical `EngineInfo`, `revision` included; otherwise the outputs are not comparable and it raises |
| `requests[]` order, `requests[].request_id` | `compare.py`, `agreement.py` | Joined positionally to the Contract-1 records and to the other variant's replay; any reordering raises |
| `requests[].prompt_tokens`, `requests[].cached_tokens` | `compare.py` | `cached_tokens` compared per request with the simulation; a gap over one block is flagged. `prompt_tokens` must match exactly; a mismatch is counted separately, not flagged |
| `requests[].cached_tokens` | `agreement.py` | Summed per template for each variant; a recommendation is a win only when both replays are `measured`, the agreement rate meets the threshold, *and* the recommended sum exceeds the original |
| `requests[].output_text` | `agreement.py` | Compared between the `original` and `recommended` replays. JSON objects and arrays compare structurally: key order is ignored, so reordered keys still agree; numbers compare exactly (`Decimal`); `true` is not `1`. Anything else compares as text after Unicode NFC and whitespace normalization. A mismatch then goes to the optional judge |
| `provenance` | both | Only `measured` may be labeled "measured on vLLM CPU" or count as a win; `fixture` never can |
| `variant` | `agreement.py` | Must be `original` then `recommended` |

Not consumed yet: `ttft_s` and `ttft_trials_s` (CAC-39 reports TTFT once a
real engine exists, CAC-31) and `metrics_delta` (engine-wide counters across
trials; not comparable per request, as stated above).

Open note, no contract change needed: `compare.py` does not check
`engine_info.revision`, because the renderer does not record a tokenizer
revision. (`agreement.py` does compare the full `EngineInfo` between variants,
as in the table.) When CAC-31 pins a revision, the renderer gains one and
`compare.py` checks it (analysis core).

## Changes

| Version | Date | Change | Sign-off |
| --- | --- | --- | --- |
| 0.1.0 | 2026-10-27 | Replay boundary, `ReplayResult` shape, fixture fake (CAC-11, #17); revised the same day for tokenizer identity and revision, exact hash format, retained trial timings, immutable tuples. | Marc (author), approving #33; Diego, 2026-11-07, in `docs(contracts): sign off Contract 2 v0.1.0 for the analysis core` |
