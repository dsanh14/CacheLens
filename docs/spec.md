# CacheLens Tech Spec

**Authors:** Diego Sanchez and Marc Bernardino.

Source supplied by Marc for CAC-12's Oct 15 technical-spec deliverable:
`CacheLens Tech Spec.pdf`, imported Oct 27, 2026. The
[original PDF](sources/technical-spec.pdf) is archived without byte changes,
including its architecture/API figures and reference links. This Markdown
adaptation presents its text and tables. The supplied design describes
planned behavior; implementation-status notes are separated below.

## Architecture

The original architecture and API diagrams are on page 1 of the archived PDF.
The pipeline starts with JSONL request logs, ingestion/validation/tokenization,
a vLLM block-match cache simulator, and an earliest-mismatch divergence finder.
Miss causes feed restructuring plans or template diffs; an optional prompt
template is another restructuring input. Re-simulation compares before/after.
Optional vLLM CPU replay exposes cache hits and TTFT, with behavior agreement
before a verified result reaches the static HTML report and `report.json`.
The design also includes a GitHub Action PR check and an LLM judge as a stretch
goal. The archived figures preserve the original branching and labels.

## API Design

| Interface | Purpose | Input → Output |
| --- | --- | --- |
| `cachelens analyze` | Simulate prefix-cache reuse, diagnose why prompts diverge, and recommend a fix | Request logs (JSONL, per `docs/log-schema`) and an optional prompt template → `report.html` and `report.json` |
| `cachelens verify` | Replay original and recommended prompts against vLLM to confirm the gain | Request log (JSONL, positional), `--vllm-url`, `--revision`, `--block-size`, and `--restart-command` → an `AnalysisResult` with measured cached-token share, time to first token (TTFT), and behavior agreement |
| `cachelens check` | Gate pull requests in CI through a GitHub Action | Report, baseline, and `--threshold` → exit 0 to pass, exit 1 if projected reuse drops |
| `POST /v1/completions` (vLLM) | Replay each prompt for verify, streaming at temperature 0 | Prompt → token stream, timed to the first token |
| `GET /metrics` (vLLM) | Read what the cache did during the replay | None → Prometheus counters for prefix-cache hits and queries |

The shipped `analyze` and `verify` take the log as a positional argument and
write with `-o`. `verify` has no `--recommended`: it builds the recommended prompts itself,
because the plan depends on the engine's block size (see
[`docs/specs/verify.md`](specs/verify.md)). The original API diagram sketched
`analyze --logs --template --out`, `verify --logs --recommended --vllm-url`, and
`check --report --baseline --threshold`; those were design interfaces, kept in
the archived figure only.

## Technical Stack

CacheLens is a Python 3.12 package. It has no web backend and no database.

| Layer | Tools | Purpose |
| --- | --- | --- |
| Core | Typer, Pydantic, Hugging Face tokenizers, Jinja2 | CLI, typed log records, tokens that match the served model, and template parsing |
| Report | Jinja2, inline SVG | One static HTML file with no server or JavaScript build |
| Verify | vLLM (CPU, in Docker), httpx, Prometheus metrics | Replay prompts, measure TTFT, and read cache hits |
| Dev tooling | uv, Ruff, Pyright, pytest, pytest-cov, Make | Dependencies, lint, type checks, and tests, all wrapped in `make check` |
| CI and release | GitHub Actions, Semgrep, PyPI | CI, nightly replay, the PR check as a composite action, and releases |

## Business Context Summary

Prefix caching cuts LLM input cost and prefill latency, but only for tokens
that match from the start of the prompt. Small changes near the top, such as
a timestamp or reordered tool schemas, silently break that reuse. CacheLens
finds where prompts diverge across a whole log, recommends a fix, and verifies
it. Primary users are indie developers and small teams building LLM apps on a
tight inference budget. Open-source agent-framework maintainers are a secondary
audience: a CacheLens check in their CI protects downstream users.

The source defines four success areas. Cache efficiency is prefix-cache hit
rate and the share of prompt tokens served from cache, before and after a
recommended change. Latency and cost are TTFT on vLLM CPU and dollar savings
estimated from published pricing. Behavior agreement is the share of requests
where both prompts give equivalent outputs, so a win never rests on caching
alone. Adoption is GitHub stars, external PRs, and projects reporting savings.

Targets for the **Dec 10 demo**, on three sample workloads (a RAG chatbot,
a tool-calling agent, and a batch summarizer):

- At least **+25 percentage points** of prefix-cache hit rate on **2 of 3**.
- TTFT at least **20% lower**.
- Behavior agreement of at least **95%**.
- At least **90%** of injected misses classified correctly.

These are original demo targets, not results established by the CPU gate or
current synthetic classifier evaluation.

## Agent Readiness

The source describes a repo with context, one command to check a task, and
tests that define done:

- **Context:** `CLAUDE.md` lists conventions, commands, and actions an agent
  must not take. `SPEC.md` gives build milestones acceptance criteria.
- **Isolation:** each pipeline stage is a typed module so an agent reads the
  stage it changes.
- **Checks:** `make check` runs lint, type checks, and fast tests after each
  change; vLLM replay runs nightly.
- **Tests as the oracle:** golden fixtures pin simulator behavior. Changes
  need explicit teammate review; expected outputs cannot be edited to pass.
- **Guardrails:** branch protection blocks pushes to main; the MVP core calls
  no hosted LLM, so the repo holds no API keys.

## Current implementation notes — Oct 27, 2026

The preceding sections preserve the supplied plan, rather than asserting live
tooling or settings. Current commands are `synth`, `analyze`, and `schema`;
`analyze` uses a positional trace and `-o`. The HTML report, `verify`, `check`,
and nightly replay remain backlog work. `make check` and Pyright are not
configured; use the existing uv/Ruff/pytest commands in the README. The proposed
httpx transport is not an approved direct project dependency yet.

Current input is [Contract 1](specs/contract-request-record.md), which replaces
the planned `docs/log-schema` reference. Output is
[Contract 3](specs/contract-analysis-result.md). CAC-11 proposes Contract 2;
both teammates must sign off before it is frozen. Python supports >=3.11 with
development pinned to 3.12; [dependencies](specs/dependencies.md) records the
current approvals. Current conventions/ownership remain in
[CLAUDE.md](../CLAUDE.md) and [ROLES.md](ROLES.md).

Branch protection still needs administrator verification in CAC-8. Follow the
[backlog](backlog.md) and current contract docs for ticket-level acceptance.
No planned tool or command is installed merely by importing this document.

## Current implementation notes — Nov 18, 2026

`verify` is implemented (CAC-49) as `cachelens verify TRACE -o OUT --vllm-url URL
--revision REV --block-size N --restart-command CMD`. It has run only against a
scripted engine so far; the first run on vLLM CPU is the workflow requested in
[`docs/requests/verify-workflow.md`](requests/verify-workflow.md). The API table
above now describes the shipped command.
