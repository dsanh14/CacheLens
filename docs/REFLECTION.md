# Reflection: prompting Claude Code

Short notes on what worked, what went wrong, and which instruction fixed it.

## AI review log

Greptile is the only AI PR reviewer for now (CodeRabbit isn't in use). One row per PR, added once Greptile has posted.

| PR | Greptile caught | Missed by Greptile | Accepted |
| --- | --- | --- | --- |
| #1 CAC-7 scaffold | Nothing: 16 files reviewed, 0 comments. | Nothing known yet. | n/a |
| #2 CAC-45 Contract 1 | 2 P2 comments in `records.py`: (1) a non-object JSONL line such as `[]` raised a bare `AttributeError` without its line number; (2) wrongly typed values loaded silently (`messages: "hello"` accepted, `params: []` became `{}`). | An empty-string `timestamp` silently became null (found while fixing Greptile's comments; now rejected, along with unparseable timestamps). | Both, fixed in the `fix(contracts): reject non-object lines and wrongly typed RequestRecord fields` commit, with 17 new tests. |
| #3 CAC-46 Contract 3 | 3 comments: (1) `CacheStats` accepted negative counts and rates outside 0–1 (`hit_count=2` of 1 request gave `hit_rate=2.0`); (2) `schema_version` accepted any string, so a `9.9.9` payload validated; (3) the example fixture ranked `top_causes` ascending, against the declared order. | Bounds only on `CacheStats`: `RequestOutcome`, `Miss` and `CauseSummary` still accept negative token counts (and `cached_tokens > prompt_tokens` per request). Also, JSON Schema can't express the new cross-field rules, so a schema-only consumer won't catch them. | All three, fixed in the `fix(contracts): bound CacheStats, pin schema_version, rank example causes` commit, with 13 new tests. |
| #4 CAC-7 leftovers (README, CodeRabbit removal) | 1 P2: the README claimed tests use a local tokenizer fixture, which doesn't exist until render lands. | Nothing known yet. | Yes, reworded (Greptile's suggestion). |
| #5 CAC-45 Contract 1 (re-open of #2) | 2 P2: (1) `read_jsonl` accepted repeated `request_id`s despite the spec; (2) no test checked key order after `write_jsonl`, so a writer that sorted keys would pass. | Both slipped past Greptile's first review of the same code in #2 and were caught on the re-review. | Both, fixed in the `fix(contracts): reject duplicate request IDs; test writer key order` commit; the order test was mutation-checked. |

Note (Diego, 2026-10-24): Claude's own tests for the "strict" loader covered field *names* (unknown and missing) but not value *types*, so "strict" was only half true. Greptile caught the gap on the first pass. Next time, ask for type and shape validation explicitly when a prompt calls an input contract "strict."

## Diego

- **2026-10-24 — survey-first paid off.** `analysis-core-v1` told Claude to survey the repo and stop before coding. The survey found the repo was empty (no docs, specs or contracts), so the plan started from the strawman contracts instead of assuming frozen ones. Without the stop, Claude would have built against files that didn't exist.
- **2026-10-24 — paste the prompt carefully.** The pasted prompt had about ten transcription errors ("inrt", "sharedx", "and justice"). Claude inferred them correctly, but the plan should list each interpretation so a wrong guess gets caught at approval time. The errors are recorded in `prompts/CHANGELOG.md`.
- **2026-10-24 — stacked PRs merged out of order.** Claude opened the stack one PR at a time, each based on the previous branch. The prompt told Claude never to merge, but said nothing about how *we* would merge. I merged #1 into `main`, then merged #2, whose base was still `CAC-7-chore-scaffold`. GitHub merges a PR into whatever its base is, so Contract 1 landed on that already-merged branch instead of `main`. GitHub only retargets the next PR to `main` when the merged base branch is deleted. #1 had also been merged at an older head, so two follow-up commits (CodeRabbit removal and the README) never reached `main`. Fix: rebase the stack onto `main`, reopen the leftover commits as a new PR against `main` and Contract 1 as a new PR stacked on it, and retarget #3. From now on: merge only the bottom PR, into `main`, with a merge commit (squashing makes every PR above it show its parent's commits again). Turn on "Automatically delete head branches" so GitHub retargets the next PR, and protect `main` with one required approval so the rule is enforced, not just a habit. Prompting lesson: when asking an agent to build a PR stack, put the merge procedure and repo settings in the prompt too, not just how to open the PRs.
