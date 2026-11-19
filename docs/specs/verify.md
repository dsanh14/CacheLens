# Verify pipeline and command (CAC-51, CAC-52)

**Owner:** Diego (analysis core). **Code:** `cachelens/verify.py`, and the `verify` command in `cachelens/cli.py`. **Tests:** `tests/test_verify.py`, `tests/test_verify_cli.py`.
The report's verify section and the workflow that runs the command are Marc's ([report request](../requests/report-verify-section.md), [workflow request](../requests/verify-workflow.md)).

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

## The `cachelens verify` command (CAC-52)

```sh
cachelens verify trace.jsonl -o verified.json \
  --vllm-url http://127.0.0.1:8000 --revision <model revision> --block-size 32 \
  --restart-command "docker restart cachelens-gate" --trials 3
```

- `--vllm-url`, `--revision`, `--block-size` and `--restart-command` are required. `--block-size` is the server's; the analysis uses the same value.
- The restart command runs before every trial, without a shell. The command then waits for `/health` (`--restart-timeout`, 600 s by default).
- `--tokenizer` and `--model` default to the same Qwen id as `analyze`. `--threshold` defaults to 0.95. `--capacity-blocks` matches `analyze`.
- `--evidence PATH` writes every trial's raw measurements.
- The command prints the simulated summary, then the verification: cached-token share and median TTFT per variant, labeled "measured on vLLM CPU", the agreement rate, and `win` or `no win` per template.
- It exits 1 and writes nothing when there is nothing to verify, when the engine differs from the analysis, or when the replay fails. A failed replay is never reported as a measurement.
- `--output` and `--evidence` must be writable files in existing directories; that is checked before the replay starts, so a bad path can't cost a run. Evidence is written before the result.
- Any error the engine raises during a replay (transport, an incomplete stream, a bad metric) is reported as "replay failed". "verify stopped" means verify declined: nothing to verify, or an engine that differs from the analysis.
- It never writes over the input log.

Acceptance criteria are the bullets above; the tests replace `VllmEngine` with a scripted engine.

`docs/spec.md` describes this command as shipped. Its original sketch (`verify --logs --recommended --vllm-url`) was dropped: the command takes the log positionally, like `analyze`, and builds the recommended prompts itself, because the plan depends on the engine's block size.

## Fixture for the first real run (CAC-53)

`tests/fixtures/verify-trace.jsonl` holds six short requests from one template with one fixable fault: a `Current time:` line at the top of the system prompt. `tests/test_verify_fixture.py` checks that it stays under the gate's model length, yields exactly one applied `move_dynamic_field_late` step, and verifies end to end on a scripted engine. The text is hand-written, not generated, so it uses no seed.

## Limits

- `VllmEngine` reports the block size it was given; it doesn't read it from the server. A wrong `--block-size` shows up as flagged simulation gaps, not as an error.
- This Mac has no Docker runtime, so the command has only run against a scripted engine. The first real run is the workflow in the [workflow request](../requests/verify-workflow.md).
- The simulated side of the gap uses the analysis's `capacity_blocks` (unbounded by default), not the engine's real KV-cache capacity, which nothing exposes. If the engine evicts blocks, that shows up as flagged requests.
- The engine's tokenizer `revision` is recorded but not checked ([request](../requests/renderer-revision.md)).
- The real engine reports each request's token counts from its first trial; verify doesn't look at run-to-run variation.
- The caller must analyze at the engine's block size. Verify doesn't re-run the analysis at a different block size by itself.
