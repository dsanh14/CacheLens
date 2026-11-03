# Known limits

**Status:** recorded by Diego, 2026-10-24. Keep these visible in the report and the final write-up until real-log results replace them (one partial update and one new limit from the real log below).

## The 1.000 classifier score is a benchmark limitation, not a result

`docs/eval/classifier.md` shows 1.000 precision and recall for every class on held-out synthetic seeds (1000–1004). The leakage checks pass: analysis modules can't import the generator, and evaluation seeds are separate from test seeds. The score is still not evidence of real-world accuracy. The generator injects exactly one clean fault per template, which is the case the rules were designed for, so the evaluation mostly confirms that the classifier agrees with the generator's fault model.

What would make it a result:

- A harder synthetic generator: mixed faults per template, near-miss formats, noise.
- A hand-labeled set of misses from a real log, tuned on a small split and reported on an untouched held-out split.

## Template grouping "recovered exactly" is circular on synthetic data

Inferred template groups match the synthetic templates exactly (`test_inferred_groups_match_synthetic_templates`, and the `inferred-groups` row of the classifier eval). That's circular: the same person designed both the generator's templates and the grouping heuristic (shared model + tool-name set + matching masked system-message edges). It has to be re-tested on the real log, where templates aren't known in advance and the heuristic's documented failure modes may show up: templates that share opening or closing boilerplate get merged, and a template whose head and tail both vary gets split.

**Update, 2026-10-25:** the first real log ([`docs/eval/real-log.md`](../eval/real-log.md), 100 SWE-smith trajectories) is a non-circular check, and grouping held up: 6 inferred groups, each exactly one (model, system prompt) pair, covering two SWE-agent configurations we didn't design. That's one dataset with very distinct system prompts (77 vs 3,913 characters), so the merge and split failure modes above are still untested.

## The classifier over-reads append-only agent conversations

**Added 2026-11-01.** On the SWE-smith log, every `template_variant` (286) and `retrieval_placement` (134) miss points at an assistant message, and 86% of misses are `unknown`. In an append-only conversation the newest assistant turn is new text on every call, so these labels describe normal growth rather than a fault. The restructurer's refusal to move content after an assistant turn keeps this from changing any prompt, but the plan lists 150 steps with none applied. See [`docs/eval/real-log.md`](../eval/real-log.md). What would fix it: label append-only growth explicitly, collapse refused steps, and hand-label real misses.

## The simulator doesn't cache generated tokens

**Added 2026-11-03.** The simulator caches prompt blocks only. vLLM also caches blocks of generated tokens, which a follow-up turn reuses when the chat template re-renders the assistant turn the same way. On the SWE-smith log 2,952 of 3,046 requests miss, at about 201 tokens per miss (roughly one assistant turn), which fits that gap; the totals alone don't prove it for every follow-up call. The simulation has no capacity limit, so its 95.5% reuse understates what vLLM could reuse on multi-turn logs. A capacity-limited replay can evict prompt blocks, so measured reuse need not come out higher than simulated. Modeling generated-token caching stays an open follow-up.
