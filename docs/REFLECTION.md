# Reflection: prompting Claude Code

Short notes on what worked, what went wrong, and which instruction fixed it.

## Diego

- **2026-10-24 — survey-first paid off.** `analysis-core-v1` told Claude to survey the repo and stop before coding. The survey found the repo was empty (no docs, specs or contracts), so the plan started from the strawman contracts instead of assuming frozen ones. Without the stop, Claude would have built against files that didn't exist.
- **2026-10-24 — paste the prompt carefully.** The pasted prompt had about ten transcription errors ("inrt", "sharedx", "and justice"). Claude inferred them correctly, but the plan should list each interpretation so a wrong guess gets caught at approval time. The errors are recorded in `prompts/CHANGELOG.md`.
