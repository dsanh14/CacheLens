# CacheLens — Linear Backlog

*Team: **CacheLens** · Members: Diego Sanchez, Marc Bernardino · Created Oct 24, 2026*

## How this maps to Linear

- **Projects** play the role of epics. Each MVP rung is one project, plus Foundations, Release, and Course Deliverables.
- **Issues** are tickets. Each one maps to roughly one PR and includes acceptance criteria.
- **Cycles** are one week long, starting Monday.
- **Labels:**
  - Area: `analysis-core` (Diego) or `infra` (Marc)
  - Purpose: `contract`, `course-evidence`
  - Type: `feature`, `chore`, `docs`, `eval`
- **Owners:**
  - `Diego` items are confirmed.
  - `Marc (proposed)` items follow the proposal's split. Marc can reassign any of them, since the split isn't final.
- **Estimates** use Linear's default point scale: 1 = trivial, 2 = small, 3 = medium, 5 = large.
- **Free-plan limit:** 250 active issues. This backlog has about 45. Archive finished issues at the end of each cycle.

### Key dates

| Date | Milestone |
| --- | --- |
| Thu Nov 5 | Alpha release + backlog + AI-tool reflection |
| Thu Dec 10 | Final demo, final release, 4+ page report, 5-min presentation |

### Cycles

| Cycle | Dates | Goal |
| --- | --- | --- |
| C1 | Oct 26 – Nov 1 | Scaffold, contracts, render, synth, simulator; vLLM CPU gate |
| C2 | Nov 2 – Nov 8 | Grouping + CLI, divergence, classifier; **alpha Nov 5** |
| C3 | Nov 9 – Nov 15 | Classifier eval, restructurer, report v1 |
| C4 | Nov 16 – Nov 22 | Re-simulation, template diff, cost projection, replay harness |
| C5 | Nov 23 – Nov 29 | Behavior agreement, Verify end-to-end (Thanksgiving week: light load) |
| C6 | Nov 30 – Dec 6 | GitHub Action, PyPI release, real-traffic evaluation |
| C7 | Dec 7 – Dec 10 | Report, demo, presentation |

---

## Project: Foundations

**Goal:** a repo where both people and agents can work: shared conventions, contracts, tooling, and course-evidence scaffolding.

### CAC-7 · Scaffold package, tooling, and CLAUDE.md
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 2 · **Labels:** `chore`, `analysis-core`
- uv project (dev Python pinned to 3.12, `requires-python >=3.11`), package layout, ruff, pytest + hypothesis + pytest-cov, empty Typer app, committed `CLAUDE.md`, `prompts/analysis-core-v1.md` plus `prompts/CHANGELOG.md`.
- **Acceptance:** `cachelens --version` works; `uv run pytest` passes; ruff is clean.

### CAC-8 · CI skeleton: lint, tests, coverage, Semgrep on every PR
- **Owner:** Marc (proposed) · **Cycle:** C1 · **Estimate:** 2 · **Labels:** `chore`, `infra`
- **Acceptance:** GitHub Actions runs ruff, pytest with a coverage report, and Semgrep on every PR. Branch protection requires 1 approval and green CI.

### CAC-9 · Install AI PR review and branch protection
- **Owner:** Marc (proposed) · **Cycle:** C1 · **Estimate:** 1 · **Labels:** `chore`, `infra`
- Install CodeRabbit (free on public repos). Apply to Greptile's open-source program; if accepted, replace CodeRabbit rather than running both.
- **Acceptance:** an AI review posts on a test PR.

### CAC-10 · Contracts v0: RequestRecord, AnalysisResult, JSON schema
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 3 · **Labels:** `contract`, `analysis-core`
- `RequestRecord` dataclass plus a JSONL loader; `AnalysisResult` pydantic model with `schema_version`; committed JSON schema; `docs/specs/contract-analysis-result.md`.
- **Acceptance:**
  - JSONL round-trips.
  - Tool order is preserved exactly.
  - A schema-drift test fails if the model changes without the schema.
  - Every numeric field carries a provenance label (simulated, measured, or estimated).
- **Blocks:** everything downstream. **Needs Marc's review.**
- **Sub-issues:** CAC-45 · Contract 1: RequestRecord + JSONL loader; CAC-46 · Contract 3: AnalysisResult v0.1.0 + JSON schema (one PR each; CAC-10 stays open as the parent).

### CAC-11 · Replay API contract (Contract 2)
- **Owner:** Marc (proposed) · **Cycle:** C1 · **Estimate:** 2 · **Labels:** `contract`, `infra`
- Define the `replay()` signature and the `ReplayResult` shape in `docs/specs/contract-replay.md`, including `engine_info` (block size, chat-template hash).
- **Acceptance:** Diego reviews and approves; a fake implementation exists for analysis-core tests.

### CAC-12 · Add repo context docs
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 1 · **Labels:** `docs`, `course-evidence`
- `docs/CONTEXT.md` (requirements brief), `docs/spec.md` (the Oct 15 technical spec), `docs/ROLES.md` (current split and the two contracts), `docs/REFLECTION.md` (weekly log).
- **Acceptance:** all four files exist and are linked from the README.

### CAC-13 · Connect Linear MCP to Claude Code
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 1 · **Labels:** `chore`
- **Acceptance:** Claude Code can read and create CacheLens issues, and PRs link to issues automatically.

---

## Project: MVP-0 — Observe

**Goal:** given a JSONL log, report per-template prefix reuse from a vLLM-style block-matching simulator.

### CAC-14 · Rendering + tokenization utility (render.py)
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- Chat-template rendering via `apply_chat_template`, token ids, an offset map back to message/role/span, tool-schema spans marked, and a template hash. Unlocatable spans are marked `unmapped` and the unmapped rate is reported. Tests use a tiny local tokenizer fixture, with no network.
- **Acceptance:**
  - Output is deterministic across runs.
  - Offset-map spans join back into the rendered text.
  - The template hash is stable.

### CAC-15 · Synthetic trace generator with ground-truth labels
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- Faults: dynamic field, retrieval placement, schema ordering, template variant, plus a clean baseline. Knobs: request count, templates, fault mix, prompt length, seed. Writes a labels sidecar file.
- **Acceptance:** same seed gives the same output; labels match the injected faults; the clean baseline has no faults.

### CAC-16 · Cache simulator: block-hash chain, CacheRuleSet, LRU
- **Owner:** Diego · **Cycle:** C1 · **Estimate:** 5 · **Labels:** `feature`, `analysis-core`
- Follows the vLLM prefix-caching design: full blocks only, chained hashes, a configurable `block_size` that can be overridden from the replay's `engine_info`, and LRU eviction.
- **Acceptance:**
  - Golden tests: identical repeat, divergence at token k, shared prefix under one block, LRU eviction.
  - Hypothesis properties: cached ≤ prompt tokens; cached is a multiple of the block size.

### CAC-17 · Template grouping + `cachelens analyze` CLI
- **Owner:** Diego · **Cycle:** C2 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- Use `template_id` when present; otherwise infer the template by masking volatile spans. CLI: `cachelens analyze trace.jsonl -o result.json`.
- **Acceptance:**
  - Inferred groups match the synthetic templates.
  - The output validates against the schema.
  - A 10k-request benchmark runs in under 60 s on a laptop, with timing reported.

### CAC-18 · Week-1 gate: vLLM CPU exposes prefix-cache metrics
- **Owner:** Marc (proposed) · **Cycle:** C1 · **Estimate:** 3 · **Labels:** `infra`
- Pinned Docker vLLM CPU build with a small model (Qwen2.5-0.5B-Instruct is the candidate). Scrape `prefix_cache_queries`, `prefix_cache_hits`, and TTFT; confirm the hit counter grows by the shared prefix rounded down to full blocks; record the block size.
- **Acceptance:** results are written up in `docs/specs/verify-gate.md`; pass or fail plus fallback choice (SGLang or llama.cpp) is decided.
- **High priority:** if this fails, Verify changes shape.

### CAC-19 · Real-trace converter: public agent-trajectory dataset → Contract-1 JSONL
- **Owner:** Diego · **Cycle:** C2 · **Estimate:** 2 · **Labels:** `feature`
- Pick a permissively licensed public dataset, and record its source and license in the README.
- **Acceptance:** at least one real log runs through `cachelens analyze` for the alpha.

### CAC-20 · Log ingestion + normalization (JSONL first)
- **Owner:** Marc (proposed) · **Cycle:** C2 · **Estimate:** 3 · **Labels:** `feature`, `infra`
- Parsing that preserves record, message, tool and JSON key order and whitespace inside strings; it should eventually replace the direct Contract-1 loader.
- **Acceptance:** fixture logs round-trip into `RequestRecord`s with no reordering.

### CAC-21 · Static HTML report v0
- **Owner:** Marc (proposed) · **Cycle:** C2 · **Estimate:** 3 · **Labels:** `feature`, `infra`
- Renders an `AnalysisResult` to a single static HTML file showing per-template stats and top miss causes. Mock it first in Claude Design or v0, and keep the mock for the course report.
- **Acceptance:** the report renders from a synthetic run, and labels simulated vs. measured numbers.

---

## Project: MVP-1 — Diagnose

**Goal:** for every miss, locate where the prefix diverged and explain why.

### CAC-22 · Divergence finder
- **Owner:** Diego · **Cycle:** C2 · **Estimate:** 5 · **Labels:** `feature`, `analysis-core`
- Use the block-hash index to find candidate prior requests, then compare tokens. When the divergence falls inside the first block (no index candidates), fall back to recent requests in the same template group. Record the divergence index, message, role, span, whether it falls in a tool schema, actual reuse, and ideal reuse.
- **Acceptance:** golden divergence positions on synthetic faults; ideal reuse ≥ actual reuse; first-block divergences are found.

### CAC-23 · Miss classifier with evidence
- **Owner:** Diego · **Cycle:** C2 · **Estimate:** 5 · **Labels:** `feature`, `analysis-core`
- Rules in priority order: schema_ordering, dynamic_field, retrieval_placement, template_variant, cold_start, below_block, evicted, unknown. Each label carries its evidence. Top causes per template are ranked by tokens lost.
- **Acceptance:** one unit test per rule, plus tests for priority conflicts.

### CAC-24 · Classifier evaluation on held-out synthetic seeds
- **Owner:** Diego · **Cycle:** C3 · **Estimate:** 3 · **Labels:** `eval`, `analysis-core`, `course-evidence`
- Per-class precision, recall, F1, and a confusion matrix in `docs/eval/classifier.md`. Generation seeds stay separate from evaluation seeds.
- **Acceptance:**
  - Target ≥ 0.9 precision on the four main causes; any shortfall is reported honestly.
  - A leakage check exists.
  - It runs in CI-friendly time.

### CAC-25 · Report: miss causes and evidence view
- **Owner:** Marc (proposed) · **Cycle:** C3 · **Estimate:** 2 · **Labels:** `feature`, `infra`
- **Acceptance:** the report shows where the divergence lands in the prompt and why.

---

## Project: MVP-2 — Recommend

**Goal:** propose a cache-friendlier structure, with simulated before/after numbers. Never rewrite user source code.

### CAC-26 · Restructurer: transformation rules + plan output
- **Owner:** Diego · **Cycle:** C3 · **Estimate:** 5 · **Labels:** `feature`, `analysis-core`
- Rules:
  - Move dynamic fields after the static prefix.
  - Place retrieved content after the static instructions.
  - Put tools and JSON keys in canonical order.
  - For template variants, report them and recommend consolidating; don't rewrite.
- **Acceptance:** emits a JSON plan and a human-readable plan; templates with no faults are left unchanged.

### CAC-27 · Re-simulation + before/after stats + prompt diff
- **Owner:** Diego · **Cycle:** C4 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- **Acceptance:**
  - Each synthetic fault type shows improved simulated cached-token share, above a minimum threshold.
  - A unified diff of a representative prompt is produced.
  - A structural-invariant property test passes. Document it as structural only, not evidence of behavioral equivalence.

### CAC-28 · Optional Jinja template diff
- **Owner:** Diego · **Cycle:** C4 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- Map divergent spans to template variables and emit a proposed reordered template as a diff, written to a new file and never over the input.
- **Acceptance:** works on a fixture Jinja file; falls back to the plan when the mapping is uncertain.

### CAC-29 · Cost projection from pricing table
- **Owner:** Diego · **Cycle:** C4 · **Estimate:** 2 · **Labels:** `feature`, `analysis-core`
- A TOML pricing table where each entry has cached and uncached prices, a source URL, and an as-of date.
- **Acceptance:** output is labeled "estimated from published pricing."

### CAC-30 · Report: recommendations view
- **Owner:** Marc (proposed) · **Cycle:** C4 · **Estimate:** 2 · **Labels:** `feature`, `infra`
- **Acceptance:** shows the plan, the diff, and before/after stats per template.

---

## Project: MVP-3 — Verify

**Goal:** replace simulated numbers with measured ones, and never count a win on caching alone.

### CAC-31 · vLLM replay harness + metrics collection
- **Owner:** Marc (proposed) · **Cycle:** C4 · **Estimate:** 5 · **Labels:** `feature`, `infra`
- Implements Contract 2: restart the engine between variants, use a fixed order, warm up first, run multiple trials and report the median TTFT, and compute per-run metric deltas.
- **Acceptance:** reproducible across runs; `engine_info` reports the block size and template hash.

### CAC-32 · Behavior agreement
- **Owner:** Diego · **Cycle:** C5 · **Estimate:** 3 · **Labels:** `feature`, `analysis-core`
- Exact match on parsed JSON, or on normalized text at temperature 0. Agreement rate per template and overall. Include an `AgreementJudge` interface with a no-op default implementation.
- **Acceptance:** tested against the fake replay; a recommendation counts as a "win" only above the agreement threshold.

### CAC-33 · Simulated-vs-measured comparison
- **Owner:** Diego · **Cycle:** C5 · **Estimate:** 2 · **Labels:** `feature`, `analysis-core`
- **Acceptance:** flags gaps larger than one block per request; measured numbers are labeled "measured on vLLM CPU."

### CAC-34 · Nightly vLLM replay in CI
- **Owner:** Marc (proposed) · **Cycle:** C5 · **Estimate:** 2 · **Labels:** `infra`
- **Acceptance:** a scheduled GitHub Actions job runs the replay on a fixture trace and records the results.

---

## Project: Release

**Goal:** make CacheLens installable and usable on someone else's repo.

### CAC-35 · GitHub Action: PR check on projected reuse
- **Owner:** Marc (proposed) · **Cycle:** C6 · **Estimate:** 3 · **Labels:** `feature`, `infra`
- **Acceptance:** fails the PR when projected reuse drops below a threshold; posts a summary.

### CAC-36 · PyPI release via trusted publishing
- **Owner:** Marc (proposed) · **Cycle:** C6 · **Estimate:** 2 · **Labels:** `chore`, `infra`
- **Acceptance:** `pip install cachelens-cli` works from a tagged release (`cachelens` is taken on PyPI; see [release](specs/release.md)).

### CAC-37 · Hosted sample report on GitHub Pages
- **Owner:** Marc (proposed) · **Cycle:** C6 · **Estimate:** 1 · **Labels:** `chore`, `infra`
- **Acceptance:** a public link to a sample report, for graders and the README.

### CAC-38 · README, quickstart, contribution guide
- **Owner:** Shared · **Cycle:** C6 · **Estimate:** 2 · **Labels:** `docs`
- **Acceptance:** a new user goes from install to report in 3 commands.

### CAC-39 · Real-traffic evaluation for final demo
- **Owner:** Diego · **Cycle:** C6 · **Estimate:** 3 · **Labels:** `eval`, `course-evidence`
- **Acceptance:** the five demo metrics (hit rate, cached-token share, TTFT, estimated cost, agreement) are reported before and after on real logs.

---

## Project: Course Deliverables

**Goal:** the graded artifacts. About half the rubric depends on evidence gathered along the way.

### CAC-40 · Weekly reflection entries
- **Owner:** Shared · **Cycle:** every cycle · **Estimate:** 1 · **Labels:** `course-evidence`
- **Acceptance:** one `docs/REFLECTION.md` entry per person per week: where the AI tools succeeded or failed, and how prompts changed.

### CAC-41 · Versioned prompt log upkeep
- **Owner:** Shared · **Cycle:** every cycle · **Estimate:** 1 · **Labels:** `course-evidence`
- **Acceptance:** every reused agent prompt lives in `prompts/` with a changelog entry explaining why it changed.

### CAC-42 · Alpha release + backlog + AI-tool reflection (due Nov 5)
- **Owner:** Shared · **Cycle:** C2 · **Estimate:** 3 · **Labels:** `course-evidence`
- **Acceptance:**
  - A working demo of Observe and Diagnose on synthetic and real logs.
  - This Linear backlog, exported or shared.
  - A written reflection on AI tool use: successes, failures, surprises.

### CAC-43 · Final report, 4+ pages (due Dec 10)
- **Owner:** Shared · **Cycle:** C7 · **Estimate:** 5 · **Labels:** `course-evidence`, `docs`
- Must include:
  - a Business Context & Requirements Brief
  - real prompt examples and how they changed
  - test coverage and an assessment of AI-assisted QA
  - lessons learned
- **Acceptance:** addresses every rubric area.

### CAC-44 · Demo day + 5-minute presentation (Dec 10)
- **Owner:** Shared · **Cycle:** C7 · **Estimate:** 3 · **Labels:** `course-evidence`
- **Acceptance:** a rehearsed live run on a real log with the before → after numbers; a backup recording in case the live demo fails.
