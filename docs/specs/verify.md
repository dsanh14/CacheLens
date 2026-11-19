# Verify pipeline (CAC-51)

**Owner:** Diego (analysis core). **Code:** `cachelens/verify.py`. **Tests:** `tests/test_verify.py`.
The CLI command is CAC-52; the report's verify section is Marc's.

`verify(records, engine, *, config, renderer, trials, threshold, judge)` returns a `VerifyOutcome`: the `AnalysisResult`, the per-request `AgreementReport`, and one `ComparisonReport` per variant.

## Steps

1. Check `threshold` is between 0 and 1, then analyze the records (`run_analysis`). If no recommendation applies a step, stop: there is nothing to verify, and nothing is replayed.
2. Replay the original requests through Contract 2's `replay()`, in the analysis's processing order.
3. Refuse the engine if its block size differs from the analysis's. The error names the block size to analyze with.
4. Compare the replay with the simulator (`compare.py`). This refuses a tokenizer or chat-template mismatch.
5. Replay the recommended (restructured) requests in the same order, and compare them the same way.
6. Measure behavior agreement between the two replays (`agreement.py`).
7. If both replays are `measured`, attach Contract 3's `verification` block and add `measured` to `metadata.provenance`.

## Acceptance criteria

- Both replays receive the same request ids in processing order, whatever the file order.
- A measured replay fills `verification`; the rest of the result equals the plain analysis.
- A fixture replay leaves `verification` as `null` and the result unchanged. Its reports are labeled `fixture` and report no win.
- A template wins only when its agreement rate meets the threshold and the recommended prompts cached more tokens.
- A request whose measured and simulated cached tokens differ by more than one block is listed in `flagged_request_ids`; a prompt-token mismatch is listed in `prompt_mismatch_request_ids`.
- `ttft_median_s` is the median over requests of each request's median TTFT.
- A measured replay is never combined with a fixture replay.
- Tests run no engine, no model and no network.

## Limits

- The simulated side of the gap uses the analysis's `capacity_blocks` (unbounded by default), not the engine's real KV-cache capacity, which nothing exposes. If the engine evicts blocks, that shows up as flagged requests.
- The engine's tokenizer `revision` is recorded but not checked ([request](../requests/renderer-revision.md)).
- The real engine reports each request's token counts from its first trial; verify doesn't look at run-to-run variation.
- The caller must analyze at the engine's block size. Verify doesn't re-run the analysis at a different block size by itself.
