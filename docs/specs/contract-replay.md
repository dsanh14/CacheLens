# Contract 2: replay v0.1.0 (CAC-11)

**Status: proposed, pending Diego's review.** Marc delegated preparation and
design review to Codex on Oct 27, 2026. Neither this document nor passing tests
records Diego's sign-off. Contracts 1 and 3 are unchanged.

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
| `engine_info.block_size` | Positive integer tokens per cache block |
| `engine_info.chat_template_hash` | Renderer-compatible hash, including its `sha256:` prefix |
| `requests` | One `ReplayRequestResult` per input, in exactly the same order |
| `requests[].request_id` | Join key back to Contract 1 |
| `requests[].ttft_s` | Median time to first token across trials, in seconds |
| `requests[].output_text` | Representative deterministic output from the first trial |
| `requests[].prompt_tokens` | Prompt tokens for that request in the first trial |
| `requests[].cached_tokens` | Reused prompt tokens for that request in the first trial |
| `metrics_delta.prefix_cache_queries` | Sum of run-only query-counter deltas across trials |
| `metrics_delta.prefix_cache_hits` | Sum of run-only hit-counter deltas across trials |

Times and counters must be finite/nonnegative; cached tokens cannot exceed
prompt tokens, and hit-counter deltas cannot exceed query-counter deltas.
The adapter normalizes metric names and records the underlying names/units in
its run evidence. These logical counters must use the same unit (tokens or
blocks); do not equate them to request counts or divide by request count.

Use `result.engine_info.model_dump()` with
`VllmPrefixCache.from_engine_info(...)`. Rendering must use the same tokenizer
and template as the engine; a mismatched hash is not a valid comparison.
Serialization uses `result.model_dump_json()`; the complete fictional example
is [`tests/fixtures/replay-result.json`](../../tests/fixtures/replay-result.json).

## Real backend obligations (CAC-31)

Restart the engine for each variant/trial, keep fixed request order and
temperature 0, and perform a separate warmup before the run-counter baseline.
Warmup must not prepopulate the evaluated prefixes; reset prefix cache before
the baseline if needed. Measure TTFT to the first generated token, exclude
warmup from deltas, and take the median TTFT per request. If token counts or
outputs vary, retain the first trial's values as specified above and disclose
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
