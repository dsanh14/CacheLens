# Real traffic: the five demo metrics, before and after

CAC-39 asks for five metrics before and after a recommendation, on real logs: hit rate, cached-token share, TTFT, estimated cost and behavior agreement. This page reports them on the only real log we have, the SWE-smith sample from [`real-log.md`](real-log.md). Three of the five can be reported. Two can't be measured on this log, and the reasons are given below rather than filled with synthetic numbers.

Labels follow CLAUDE.md: **simulated** (the vLLM-rule simulator), **estimated from published pricing** (cost), **measured** (a real engine replay only). Nothing on this page is measured.

## Run

- **Log:** the committed 100-trajectory sample of [`SWE-bench/SWE-smith-trajectories`](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories) (`tool` split, seed 146, dataset commit `08e109b4a59eaeebf80e4675cd125d42e7ac99a4`), converted to 3,046 requests and 67,232,913 prompt tokens. Same rows and conversion as `real-log.md`.
- **Code:** `main` at `73b862f` (Merge pull request #49), Contract 3 v0.2.0.
- **Config:** `Qwen/Qwen2.5-0.5B-Instruct` tokenizer and chat template, no capacity limit, `recompute_last_token` on, `--price openai/gpt-5-mini` (published 2026-10-28). Block size 16, the CLI default used in `real-log.md`, and 32, the block size the vLLM CPU engine actually runs ([`verify-gate.md`](verify-gate.md)).
- **Commands:**

  ```sh
  uv run python -m scripts.swe_smith.fetch
  uv run python -m scripts.swe_smith.convert data/swe-smith/rows.jsonl data/swe-smith/trace.jsonl
  uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result-b16.json \
    --plan data/swe-smith/plan-b16.txt --price openai/gpt-5-mini --block-size 16
  uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result-b32.json \
    --plan data/swe-smith/plan-b32.txt --price openai/gpt-5-mini --block-size 32
  ```

- **Fetch note (2026-11-26).** The Hugging Face rows API returned HTTP 500 on every try for 4 of the 100 sampled rows (indices 1068, 1250, 1295 and 1569, all in `data/tool-00000-of-00008.parquet`), across four attempts 10 minutes apart. Those 4 rows were read from that parquet file at the pinned dataset commit instead. All 100 rows passed the `traj_id` and sha256 checks against [`sample.json`](../../scripts/swe_smith/sample.json), so the input is byte-for-byte the committed sample. If `fetch` fails the same way for you, that is the cause.
- **Cost of the run:** block 16 took 108.7 s at 9.0 GB peak memory, block 32 took 98.9 s at 11.8 GB, on an Apple Silicon laptop with 36 GB of RAM. These are the CLI's own wall-clock and memory, not simulated numbers.

## The five metrics

| Metric | Label | Before, block 16 | Before, block 32 | After |
| --- | --- | --- | --- | --- |
| Hit rate | simulated | 99.9% (3,043 / 3,046) | 99.8% (3,040 / 3,046) | Same as before: no step applied |
| Cached-token share | simulated | 95.5% (64,191,936 / 67,232,913) | 95.4% (64,166,432 / 67,232,913) | Same as before: no step applied |
| Input cost | estimated from published pricing | $2.3650 | $2.3708 | Same as before: no step applied |
| TTFT | measured only | Not measured | Not measured | Not measured |
| Behavior agreement | measured only | Not measured | Not measured | Not measured |

The result files have `overall_after: null` and `input_cost_after_usd: null`, because no recommended variant of any request exists. "Same as before" is a reading of the plan, not a second simulation.

The block-16 column reproduces the 2026-11-01 diagnosis in `real-log.md` exactly: the same reuse, the same $2.3650, and the same 2,952 misses and 593,344 tokens lost. Nothing merged since then changed a simulated number on this log; only the plan's wording changed (next section).

## Why "after" equals "before"

The plan has 7 steps across 5 of the 6 templates, and **none is applied**:

| Rule | Steps | Applied | Why not |
| --- | --- | --- | --- |
| `consolidate_template_variants` | 5 | 0 | The varying messages are assistant turns. In a conversation that grows by one turn per call, the versions are that growth, so there's nothing to consolidate. |
| `move_retrieved_content_late` | 2 | 0 | The retrieved-looking messages (tool outputs) follow an assistant turn, and moving them would rewrite the conversation history. |

That is the same at both block sizes. Before #31 collapsed one note per message into one per rule, it was 150 steps (`real-log.md`).

| Miss cause | Block 16: misses | Tokens lost | Block 32: misses | Tokens lost |
| --- | --- | --- | --- | --- |
| `unknown` | 2,526 | 467,488 | 2,537 | 470,720 |
| `template_variant` | 286 | 71,936 | 286 | 72,032 |
| `retrieval_placement` | 134 | 51,184 | 122 | 48,064 |
| `cold_start` | 6 | 2,736 | 3 | 2,688 |
| **Total** | **2,952** | **593,344** | **2,948** | **593,504** |

**Reading it.** At block 16, 3,040,977 prompt tokens are uncached. Only 593,344 of them are what the classifier counts as lost, meaning a reusable prefix that wasn't cached. The rest lies outside the reusable prefix: mostly each call's final message, which is new, plus the partial last block. The lost tokens average about 201 per miss (593,344 ÷ 2,952), roughly one assistant turn. That fits `real-log.md`'s finding 3: the simulator caches prompt blocks only, so each call's previous assistant turn is never cached. These totals alone can't show that every miss is an assistant turn. Either way, every move the plan considered targets conversation history, which CacheLens won't rewrite. The finding is negative but honest: on this kind of traffic the restructurer has nothing safe to recommend, and it says so.

## Why TTFT and agreement aren't measured

Both come only from a real replay (`cachelens verify`, CAC-49), and this log can't be replayed with the engine we have:

- **The verify stack isn't merged yet.** `cachelens verify` and Contract 3 v0.3.0's `verification` block are in #45–#48. On `main` there is no command that produces a measured number.
- **The only engine is vLLM 0.32.0 on CPU, capped at 1,024 tokens** (`--max-model-len 1024` in `verify-gate.yml`). SWE-smith prompts run from 342 to 141,919 tokens, with a median of 17,353 and a mean of 22,073. Only 36 of the 3,046 requests fit in 1,023 prompt tokens plus one generated token. All 36 are in three of the six templates (`auto-7f30e866a6`, `auto-855d91787a`, `auto-8633e3848b`).
- **With no applied step, there's nothing to compare.** Agreement compares an original request's output with its recommended variant's, and TTFT before/after needs a recommended prompt that differs. With zero applied steps, every recommended request equals its original.

A measured before/after exists only for the tiny synthetic verify fixture from CAC-53 (#48): 0 of 959 tokens cached in the original, 640 of 959 in the recommended version, simulated at block size 32. When verify is merged and run on an engine, its measured TTFT and agreement go in a separate row of this page, labeled as a synthetic fixture, not real traffic.

## What would close the gap

None of these is done. All of them are outside this ticket's scope as agreed on 2026-11-26.

- A real log with a fixable fault (a timestamp in the system prompt, unstable tool order) and prompts under the engine's limit, so that a step applies and verify has two different variants to replay.
- An engine with a longer context (a GPU, or CPU vLLM with a larger `--max-model-len` and a longer time budget) for SWE-smith-sized prompts.
- Hand-labeled misses on this log, so the classifier can be scored on real data (`real-log.md` says the same).
