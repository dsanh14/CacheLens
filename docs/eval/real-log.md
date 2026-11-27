# Real log: SWE-smith agent trajectories

The first CacheLens run on a log we didn't generate. Every number below is **simulated** (vLLM rules, `Qwen/Qwen2.5-0.5B-Instruct` tokenizer and chat template, block size 16). The conversations are real; how a Qwen-served agent would cache them is simulated.

## Source

- **Dataset:** [`SWE-bench/SWE-smith-trajectories`](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories), the agent trajectories released with SWE-smith ([Yang et al., 2025](https://arxiv.org/abs/2504.21798)).
- **License:** MIT, checked on the dataset card (`license: mit`) and its tags. The dataset isn't gated.
- **Sample:** 100 of the 24,100 rows in the `tool` split (function-calling trajectories). The rows were picked with seed 146 from dataset commit `08e109b4a59eaeebf80e4675cd125d42e7ac99a4`. Row indices and trajectory ids are committed in [`scripts/swe_smith/sample.json`](../../scripts/swe_smith/sample.json). The rows themselves are not committed.
- **Models in the sample:** 71 trajectories from `claude-3-7-sonnet-20250219`, 24 from `claude-3-5-sonnet-20241022`, 5 from `gpt-4o-2024-08-06`.

## Reproduce

```sh
uv run python -m scripts.swe_smith.fetch          # ~52 MB into data/swe-smith/rows.jsonl (needs network)
uv run python -m scripts.swe_smith.convert data/swe-smith/rows.jsonl data/swe-smith/trace.jsonl
uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result.json
```

`fetch` checks every row's `traj_id` against the sample, so a changed dataset fails loudly. The conversion rules are in the docstring of [`scripts/swe_smith/convert.py`](../../scripts/swe_smith/convert.py). In short: each assistant turn is one model call whose request is every message before it; agent bookkeeping is dropped; text-only content blocks are joined the way vLLM's chat endpoint joins them; tool schemas aren't in the dataset, so `tools` is null.

## Results

100 trajectories → **3,046 requests**, **67,232,913 prompt tokens** (each call resends the growing history).

| Template (inferred) | Model | System prompt | Requests | Prompt tokens | Hit rate | Cached-token share |
| --- | --- | --- | --- | --- | --- | --- |
| `auto-9139b2f67f` | claude-3-7-sonnet | long (3,913 chars) | 1,784 | 42,011,344 | 100.0% | 95.7% |
| `auto-8633e3848b` | claude-3-7-sonnet | short (77 chars) | 570 | 10,762,872 | 99.8% | 95.5% |
| `auto-d0e027c664` | claude-3-5-sonnet | long | 296 | 6,798,109 | 100.0% | 95.6% |
| `auto-7f30e866a6` | claude-3-5-sonnet | short | 222 | 4,697,290 | 99.5% | 93.3% |
| `auto-855d91787a` | gpt-4o | short | 136 | 1,948,509 | 99.3% | 96.4% |
| `auto-5064e11006` | gpt-4o | long | 38 | 1,014,789 | 100.0% | 94.7% |
| **All** | | | **3,046** | **67,232,913** | **99.9%** | **95.5%** |

The run took 79 s with a peak resident memory of 8.1 GB (wall-clock and memory of the CLI itself, not simulated), on an Apple Silicon laptop with 36 GB of RAM.

## Diagnosis with the full pipeline (2026-11-01)

The same 100 trajectories, re-run on `main` at `3f4a83f` after the classifier (CAC-23), restructurer (CAC-26), re-simulation (CAC-27) and cost projection (CAC-29) landed.

- **Sample and config:** seed 146 and dataset commit `08e109b4a59eaeebf80e4675cd125d42e7ac99a4` as above; `Qwen/Qwen2.5-0.5B-Instruct`, block size 16, no capacity limit, `--price openai/gpt-5-mini`.
- **Command:** `uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result.json --plan data/swe-smith/plan.txt --price openai/gpt-5-mini`
- **Run:** 95 s, 9.8 GB peak memory (the CLI's own wall-clock and memory), same laptop. 3.7% of message segments are unmapped (17% before the renderer fix in CAC-47).
- **Reuse (simulated):** 95.5% of prompt tokens cached overall; the per-template rows are unchanged from the table above.
- **Cost (estimated from published pricing):** $2.3650 of input at openai/gpt-5-mini prices (published 2026-10-28). No "after" figure, because no step was applied.

| Miss cause | Misses | Tokens lost (classifier's count) | Share of tokens lost |
| --- | --- | --- | --- |
| `unknown` | 2,526 | 467,488 | 78.8% |
| `template_variant` | 286 | 71,936 | 12.1% |
| `retrieval_placement` | 134 | 51,184 | 8.6% |
| `cold_start` | 6 | 2,736 | 0.5% |
| **Total** | **2,952** | **593,344** | |

**Reading it.** Every `template_variant` and `retrieval_placement` miss points at an assistant message (420 of 420), so these labels describe an append-only conversation growing by one assistant turn per call, not a fix a developer could make. The restructurer refuses to move content that follows an assistant turn, so the plan has 150 steps and none is applied: 106 consolidation notes and 44 refused moves. The result is correct but noisy.

**What this does and doesn't show.** It shows the pipeline runs end to end on a log we didn't generate, and that grouping, simulation and cost estimation hold up. It does not show classifier accuracy, because no hand-labeled misses exist for this log. The synthetic 1.000 score does not carry over.

Follow-ups: collapse refused steps into one line per template (done in #31; the plan is now 7 steps), label append-only growth instead of `unknown`, and hand-label a held-out set. The five demo metrics, before and after, are in [`real-traffic.md`](real-traffic.md) (re-run 2026-11-26).

## Findings (2026-10-25, before the classifier and the renderer fix)

These were written on the first run. The renderer bug in finding 2 was fixed by CAC-47 (3.7% of segments are unmapped now), and the diagnosis section above supersedes the 920,496-token figure and the renderer bullet in finding 3. Finding 3's first point still holds: the simulator caches prompt blocks only, so each call's previous assistant turn is never cached. That fits the diagnosis numbers: 2,952 of 3,046 requests miss, at about 201 tokens per miss (593,344 ÷ 2,952), roughly one assistant turn. The totals alone can't show that every follow-up call misses, since the 94 requests without a classified miss aren't known to be first calls (`cold_start` counts first requests per template, and there are 6 templates). In the simulation, with no capacity limit, this makes 95.5% reuse an underestimate of what vLLM could reuse; a capacity-limited replay can evict prompt blocks, so measured reuse need not come out higher.

1. **Template grouping holds up on real data.** The heuristic inferred 6 groups, and each one is exactly one (model, system prompt) pair. The sample mixes two SWE-agent configurations: a 77-character system prompt with native tool calling, and a 3,913-character prompt that spells the tool specs out in text. On synthetic data, "groups match the templates" is circular, a known limit recorded with the classifier evaluation (CAC-24); this is the first check against templates we didn't design.
2. **17% of message segments couldn't be located, because of a renderer bug.** The Qwen template writes assistant content only `{%- if message.content %}`, but the renderer's skeleton swaps in a non-empty placeholder, so an assistant turn with **empty content** (a pure tool call) shifts the alignment by one newline. Every later message in that conversation is then marked unmapped, by design. 21 of the 100 trajectories have at least one such turn (GPT-4o: 74 of 174 assistant turns). This doesn't change cached-token counts, which come from token ids. It does affect segment evidence and where each request's final message starts. A fix to `render.py` (don't substitute a placeholder for empty content) is a follow-up.
3. **Almost every call "misses" a little.** 2,952 of 3,046 requests cached less than everything before their final message, but together they lost only 920,496 tokens (1.37% of prompt tokens). Two causes:
   - The simulator caches **prompt** blocks only. vLLM also caches blocks of **generated** tokens, which a follow-up turn reuses when the chat template re-renders the assistant turn the same way. So the previous assistant turn always looks uncached here.
   - For the conversations hit by finding 2, the final message can't be located, so the whole prompt counts as reusable.

   Both point to follow-ups: the renderer fix, and a decision on modeling generated-token caching.
4. **Memory, not time, limits log size.** Keeping every rendered prompt (token ids plus one character span per token) costs about 120 bytes per token: 8.1 GB at 67M tokens. Compact storage would matter for logs several times larger.
