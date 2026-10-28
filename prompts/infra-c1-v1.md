# CacheLens infrastructure workflow v1

Prepared by Codex for Marc, Oct 27, 2026. Reusable codification of this session's
instructions, rather than a verbatim historical transcript.

Work on the remaining C1 infrastructure tickets in CacheLens, one coherent
ticket at a time. Read CLAUDE.md, existing code/contracts, and the current Linear
acceptance criteria before deciding what is missing. Keep code concise and
avoid abstractions, dependencies, or future features the ticket does not need.

For each ticket use brainstorming → writing-plans → executing-plans → GOAT
review. Keep designs, plans, and execution records local and uncommitted. If
the user explicitly delegated routine design/plan approval, review and approve
on their behalf only when the plan is clean, small, and within that authority;
otherwise obtain the skill-required approval. Preserve explicit user choices.

Implement on an isolated ticket branch. Write meaningful failing tests for
behavior changes, then implement and run the full offline suite and Ruff.
Configuration and human prose need proportionate executable/manual checks,
not tests that merely mirror their text. Run GOAT on the whole ticket diff;
verify findings, add regression coverage where appropriate, fix, and repeat
review until no blocking findings remain.

Honor ownership and input/tool/key order. Use one application rendering path.
Keep fake replay results labeled fixture; never turn them into measured
performance evidence. A stream/transport failure is distinct from a completed
engine measurement that disagrees with the expected cache behavior.

Use actual command, hosted-run, and artifact evidence before claiming success.
Do not substitute a working Codex connector for Claude Code authentication,
file existence for the original submitted spec, or a settings guide for live
branch-protection enforcement. Record unavailable acceptance requirements
explicitly. Never record the other teammate's sign-off without their approval.

Commit implementation files only, prepare a reviewable PR with the CAC ID,
and do not merge. If PRs are stacked, document their base and retarget remaining
PRs to main after the base lands; do not merge children into an old topic branch.
Preserve reflection history and record actual session lessons under the correct
author. Update the prompt changelog when reusing or revising this prompt.
