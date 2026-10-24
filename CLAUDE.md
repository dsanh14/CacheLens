# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What CacheLens is

A Python CLI that reads LLM request logs, finds where prompt prefixes stop being reusable by a prefix cache, explains why, recommends a cache-friendlier prompt structure, and projects the improvement. CS146S (Stanford, Autumn 2026) final project by Diego Sanchez and Marc Bernardino. The technical spec is `docs/spec.md`; the driving prompt is versioned under `prompts/` (log new versions in `prompts/CHANGELOG.md`).

## Commands

Dev Python is pinned to 3.12 via `.python-version`; the package supports `>=3.11`. Everything runs through uv.

```sh
uv sync                                   # create .venv and install package + dev deps
uv run pytest                             # all tests
uv run pytest tests/test_cli.py::test_no_args_shows_help   # a single test
uv run pytest --cov                       # with coverage (report it per PR)
uv run ruff check . && uv run ruff format --check .        # lint + format check
uv run cachelens --help                   # the CLI (Typer app in cachelens/cli.py)
```

## Ownership

- **Diego — analysis core:** rendering/tokenization (`render.py`), synthetic traces (`synth.py`), cache simulator and rule sets, template grouping, divergence finder, miss classifier and its eval, restructurer, cost projection, behavior agreement, and the `AnalysisResult` output.
- **Marc — infrastructure:** ingestion/parsers, the vLLM replay harness, HTML report rendering, GitHub Actions, release/packaging config (Diego set up the initial scaffold; Marc takes over release config).

When working on the analysis core, don't edit Marc's modules. Write a request in `docs/requests/<short-name>.md` (what, why, proposed interface) instead.

## Architecture (planned; contracts not yet frozen)

The pipeline is: `RequestRecord`s (Contract 1, from ingestion) → render to token ids with an offset map → simulate a vLLM-style block-hash prefix cache → group by template → find divergence points → classify miss causes → recommend restructurings and re-simulate → `AnalysisResult` (Contract 3, consumed by Marc's report). Optional verification calls Marc's `replay()` (Contract 2).

Invariants that cut across modules:
- **One rendering path.** `render.py` is the only way prompts become tokens; the simulator and the replay must agree on chat template, tokenizer and `block_size`.
- **Honest labels.** Every number is labeled `simulated`, `measured` (only from replay), or `estimated from published pricing` (costs). Never present simulated as measured.
- **Deterministic.** Seed all randomness; no wall-clock time in analysis logic.
- **Zero cost, no model calls by default.** No paid APIs/GPUs. Tests have no network access (use the local tokenizer fixture).
- **No source rewriting.** The restructurer emits plans and diffs, never writes over user code or templates.
- Contract changes (1, 2 or 3) need Diego's sign-off and Marc's review.

## Workflow

- One branch and PR per coherent unit (~400 changed lines max), conventional commits, tests first. Don't merge; Marc reviews.
- PR descriptions name the Linear issue they close. Ask Diego for the ID.
- When a session teaches something about prompting Claude, append a short note to `docs/REFLECTION.md` under the relevant author.
