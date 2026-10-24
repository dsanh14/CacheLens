# Reflection: prompting Claude Code

Short notes on what worked, what went wrong, and which instruction fixed it.

## AI review log

Greptile is the only AI PR reviewer for now (CodeRabbit isn't in use). One row per PR, added once Greptile has posted.

| PR | Greptile caught | Missed by Greptile | Accepted |
| --- | --- | --- | --- |
| #1 CAC-7 scaffold | Nothing: 16 files reviewed, 0 comments. | Nothing known yet. | n/a |
| #2 CAC-45 Contract 1 | 2 P2 comments in `records.py`: (1) a non-object JSONL line such as `[]` raised a bare `AttributeError` without its line number; (2) wrongly typed values loaded silently (`messages: "hello"` accepted, `params: []` became `{}`). | An empty-string `timestamp` silently became null (found while fixing Greptile's comments; now rejected, along with unparseable timestamps). | Both, fixed in fde4f37 with 17 new tests. |

Note (Diego, 2026-10-24): Claude's own tests for the "strict" loader covered field *names* (unknown and missing) but not value *types*, so "strict" was only half true. Greptile caught the gap on the first pass. Next time, ask for type and shape validation explicitly when a prompt calls an input contract "strict."

## Diego

- **2026-10-24 — survey-first paid off.** `analysis-core-v1` told Claude to survey the repo and stop before coding. The survey found the repo was empty (no docs, specs or contracts), so the plan started from the strawman contracts instead of assuming frozen ones. Without the stop, Claude would have built against files that didn't exist.
- **2026-10-24 — paste the prompt carefully.** The pasted prompt had about ten transcription errors ("inrt", "sharedx", "and justice"). Claude inferred them correctly, but the plan should list each interpretation so a wrong guess gets caught at approval time. The errors are recorded in `prompts/CHANGELOG.md`.
