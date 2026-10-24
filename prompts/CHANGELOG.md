# Prompt changelog

Versioned prompts used to drive Claude Code on CacheLens. Newest first.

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
