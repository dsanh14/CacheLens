# Prompt changelog

Versioned prompts for agent-assisted work on CacheLens. Newest first.

## linear-mcp-smoke-v1 — 2026-10-27 (Codex/Claude Code for Marc)

File: prompts/linear-mcp-smoke-v1.md. Exact prompt executed through authenticated
Claude Code for CAC-13: read the target ticket, search before creating at most
one clearly named smoke issue, fetch, cancel, and verify. The fixed team/date
label is a session snapshot; a rerun must report reuse honestly.

**Why:** a working connector in one client does not prove another client's
read/write access. The actual native trace created CAC-48 and cleaned it up.
The assistant batched its last cancel/fetch despite the requested order, so a
separate read-only native invocation confirmed the final state after the first
process ended. Future prompts should require separate dependent tool turns;
passing backend state is not proof that the assistant followed every step.

## infra-c1-v1 — 2026-10-27 (prepared by Codex for Marc)

File: `prompts/infra-c1-v1.md`. Reusable codification of this C1 session's
workflow and approval delegation; not a verbatim transcript or a claim that
this new file was already pasted into Claude Code.

**Why:** preserve the requested per-ticket skill/review loop and local-only
planning, keep implementation small, and distinguish local tests from hosted
engine, authentication, historical-document, and administrator evidence. The
session exposed repeated approval stalls, ANSI-dependent CLI assertions, and
an SSE error classification that could select a fallback without measurements.
Existing `analysis-core-v1` content and its historical notes remain unchanged.

## analysis-core-v1 — 2026-10-24 (Diego)

File: `prompts/analysis-core-v1.md`. Initial prompt for the analysis core (Steps 0–4).

**Survey result:** the repo held only a README and a LICENSE. None of the referenced docs, specs or contracts existed, so Contracts 1–3 start from the prompt's strawmen and are flagged for review.

**Decisions made in the approval reply (not in the prompt text):**
- Diego owns the scaffold (`pyproject.toml`, layout) for now; Marc takes over release/packaging config later.
- Dev Python is pinned to 3.12 with uv (`requires-python >=3.11`). CLI framework: Typer.
- Divergence search: use the simulator's block-hash index to find the earlier requests with the longest full-block match, then compare tokens. When there are no block candidates (divergence inside the first block), fall back to recent requests in the same template group.
- Multi-turn conversations get no special handling; each request is simulated on its own.
- Offset map: locate message contents in the rendered text in order. Spans that can't be located are marked unmapped (never guessed), and the unmapped rate is reported.
- Default tokenizer: `Qwen/Qwen2.5-0.5B-Instruct`, behind config, pending Marc's confirmation for the vLLM replay.
- Real log: a small converter from a permissively licensed public agent-trajectory dataset to Contract-1 JSONL (dataset to be confirmed before download).
- Linear issue IDs are requested per PR until the Linear MCP server is connected.

**Transcription errors in the prompt text, and how they were read:**
- "submittedct 15" → the technical spec submitted Oct 15 (to be added as `docs/spec.md`)
- "prompt tokhed tokens" → prompt tokens, cached tokens
- "never rrt on input" → never reorder/sort on input
- "inrt its full blocks" → insert its full blocks
- "and justice" → and justify the choice
- "out of the sharedx" → out of the shared prefix
- "offset m" → offset map; "a transformed t" → a transformed request
- "Callreplay(" → call `replay(`; "`CLAUDE.md`.f none exist" → if none exist; "cflicts" → conflicts

## 2026-11-09 — reporting-v1

Codifies the report session's provenance/escaping/output protections and offline
verification. Adds exact browser-viewport checks after a headless window capture
was cropped, and requires installed-wheel verification of packaged templates.
The prompt is a reusable codification, not a claim of a verbatim original.

## 2026-11-29 — reporting-v1 (schema note)

The report now renders Contract 3 v0.3.0's `verification` block, so the prompt's
input is AnalysisResult 0.3.0, not 0.2.0. Diego's
[report request](../docs/requests/report-verify-section.md) pointed out the
stale version. No other instruction changed.
