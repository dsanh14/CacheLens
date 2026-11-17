# CacheLens alpha (CAC-42)

**Status:** prepared 2026-11-01 for the Nov 5 alpha. Version `0.0.1`, commit [`3f4a83f`](https://github.com/dsanh14/CacheLens/commit/3f4a83f) on `main`.

The alpha asks for three things: a working demo of Observe and Diagnose on synthetic and real logs, the Linear backlog, and a written reflection on AI tool use. They are in that order below. Every number is labeled `simulated`, `measured` or `estimated`; nothing here is `measured`, because the real vLLM replay (CAC-31) doesn't exist yet.

## 1. What works

| Stage | Command or module | State |
| --- | --- | --- |
| Observe | `cachelens analyze` renders each request (Qwen chat template and tokenizer), simulates vLLM-style prefix caching, and groups requests by template | Works on synthetic and real logs |
| Diagnose | Divergence finder and miss classifier with evidence per miss | Works; weak on real agent logs (see 3) |
| Recommend | Restructurer plan (`--plan`), re-simulation, prompt diff | Works on synthetic traces; found nothing to apply on the real log |
| Estimate | `--price <key>`: input cost before and after, from a published price table | Works; labeled "estimated from published pricing" |
| Verify | `measure_agreement`, `compare` (simulated vs measured) | Libraries only, tested against the fake replay. Not wired into the CLI. |

Quality gates on `main`: ruff clean, 484 tests, 98% coverage, CI (lint, tests, Semgrep) on every PR, with Greptile and Devin Review comments on most.

## 2. Demo

Install once with `uv sync`. The first run downloads the Qwen tokenizer from Hugging Face.

### Synthetic log (seed 7, 400 requests, 8 templates)

```sh
mkdir -p data/demo
uv run cachelens synth -o data/demo/trace.jsonl -n 400 -t 8 --seed 7
uv run cachelens analyze data/demo/trace.jsonl -o data/demo/result.json --plan data/demo/plan.txt --price openai/gpt-5-mini
```

```
Prefix reuse (simulated, vLLM rules)
template  requests  hit rate  cached-token share
tmpl-02   60        98%       3.2%
tmpl-05   49        98%       3.2%
tmpl-07   46        98%       5.5%
tmpl-03   38        97%       6.0%
tmpl-00   52        98%       72.3%
tmpl-01   54        94%       91.5%
tmpl-06   50        98%       95.2%
tmpl-04   51        98%       96.0%
ALL       400       98%       45.1%
After recommendations: 89.4% (simulated)
Input cost: $0.0440 -> $0.0145 (estimated from published pricing: openai/gpt-5-mini, as of 2026-10-28)
```

Diagnosis on this trace, by cause: 107 `dynamic_field`, 82 `retrieval_placement`, 29 `schema_ordering`, 8 `cold_start`, 2 `template_variant`. The plan moves a per-request timestamp or retrieved documents out of the system message in four templates, canonicalizes tool order in one, and only advises on a template with three variants. It never edits files.

This is the case CacheLens was built for, but the generator injected the faults, so it shows the pipeline works, not that it generalizes. See `docs/specs/known-limits.md`.

### Real log (100 SWE-smith agent trajectories, 3,046 requests)

```sh
uv run python -m scripts.swe_smith.fetch      # ~52 MB, needs network
uv run python -m scripts.swe_smith.convert data/swe-smith/rows.jsonl data/swe-smith/trace.jsonl
uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result.json --plan data/swe-smith/plan.txt --price openai/gpt-5-mini
```

The run took 95 s and 9.8 GB of peak memory on an Apple Silicon laptop (the CLI's own wall-clock time and memory, not a simulated or replay figure). Overall simulated reuse is **95.5%** of prompt tokens (hit rate 99.9%: 3,043 of 3,046 requests hit), estimated input cost **$2.3650** at gpt-5-mini prices. Per-template results are in [`docs/eval/real-log.md`](eval/real-log.md), along with the diagnosis below.

## 3. What the real log shows, including what doesn't work yet

Reuse is already high, so there is little to gain, and the diagnosis is weak:

- **2,952 of 3,046 requests** have a miss (all counts in this section are the classifier's simulated labels), but 86% of them (2,526) get the label `unknown`, which is 79% of the tokens the classifier reports lost. The other 426 are 286 `template_variant`, 134 `retrieval_placement` and 6 `cold_start`.
- The two named causes are `template_variant` (286) and `retrieval_placement` (134). **All 420 of them point at an assistant message** (checked in `result.json`: 134 of 134 and 286 of 286). In an append-only agent conversation the newest assistant turn is new text every call, so these labels describe normal growth, not a fault a developer can fix. That is a count from the data; there is still no hand-labeled ground truth.
- **The plan has 150 steps and none is applied**: 106 advise consolidating template variants, and 44 propose moving content that sits after an assistant turn, which the restructurer refuses to move because it would rewrite conversation history. The refusal is correct; the 150-line plan is noise.
- No labeled ground truth exists for this log, so no precision or recall can be quoted for it. The classifier's 1.000 score is on synthetic data only.

Planned fixes, none done: collapse the skipped steps into one summary line per template, label append-only growth explicitly instead of `unknown`, and hand-label a held-out set of real misses.

## 4. Backlog

Exported from Linear on 2026-11-01 and compared with what is merged. **Linear is stale for five of Diego's issues** (CAC-26, 27, 29, 32, 33: merged, but still Todo). CAC-48 (a canceled smoke test) and CAC-5 (a workspace sample issue) are left out.

| Issue | Title | Owner | Linear (read 2026-11-01) | In the repo |
| --- | --- | --- | --- | --- |
| CAC-7 | Scaffold package, tooling, and CLAUDE.md | Diego | Done | Merged (#1, #4) |
| CAC-8 | CI: lint, tests, coverage, Semgrep | Marc | Done | Merged (#15) |
| CAC-9 | AI PR review and branch protection | Diego | Done | Done |
| CAC-10 | Contracts v0 (parent of CAC-45, CAC-46) | Diego | Done | Merged (#2, #3, #5) |
| CAC-11 | Replay API contract (Contract 2) | Marc | Done | Merged (#17); Diego signed off 2026-11-07 |
| CAC-12 | Repo context docs | Marc | Done | Merged (#18) |
| CAC-13 | Connect Linear MCP to Claude Code | Marc | Done | Merged (#19) |
| CAC-14 | Rendering + tokenization (render.py) | Diego | Done | Merged (#6) |
| CAC-15 | Synthetic trace generator | Diego | Done | Merged (#7) |
| CAC-16 | Cache simulator | Diego | Done | Merged (#8) |
| CAC-17 | Template grouping + `analyze` CLI | Diego | Done | Merged (#9) |
| CAC-18 | Week-1 gate: vLLM CPU prefix-cache metrics | Marc | Done | Merged (#16) |
| CAC-19 | Real-trace converter (SWE-smith) | Diego | Done | Merged (#12) |
| CAC-20 | Log ingestion + normalization | Marc | Todo | Not started (JSONL loader exists from Contract 1) |
| CAC-21 | Static HTML report v0 | Marc | Todo | Not started |
| CAC-22 | Divergence finder | Diego | Done | Merged (#10) |
| CAC-23 | Miss classifier with evidence | Diego | Done | Merged (#11) |
| CAC-24 | Classifier evaluation, held-out seeds | Diego | Done | Merged (#14) |
| CAC-25 | Report: miss causes view | Marc | Todo | Not started |
| CAC-26 | Restructurer: rules + plan output | Diego | Todo | **Merged (#24)**; Linear is stale |
| CAC-27 | Re-simulation + before/after + prompt diff | Diego | Todo | **Merged (#24, via #25)**; Linear is stale |
| CAC-28 | Optional Jinja template diff | Diego | Todo | Not started (optional) |
| CAC-29 | Cost projection from pricing table | Diego | Todo | **Merged (#26)**; Linear is stale |
| CAC-30 | Report: recommendations view | Marc | Todo | Not started |
| CAC-31 | vLLM replay harness + metrics | Marc | Todo | Not started (fake engine only) |
| CAC-32 | Behavior agreement | Diego | Todo | **Merged (#27)**; Linear is stale |
| CAC-33 | Simulated-vs-measured comparison | Diego | Todo | **Merged (#29)**; Linear is stale |
| CAC-34 | Nightly vLLM replay in CI | Marc | Todo | Not started |
| CAC-35 | GitHub Action: PR check on projected reuse | Marc | Todo | Not started |
| CAC-36 | PyPI release via trusted publishing | Marc | Todo | Not started |
| CAC-37 | Hosted sample report on GitHub Pages | Marc | Todo | Not started |
| CAC-38 | README, quickstart, contribution guide | Shared | Todo | README written; quickstart not started |
| CAC-39 | Real-traffic evaluation for final demo | Diego | Todo | Partial: reuse, cost and diagnosis on one real log; TTFT and agreement need CAC-31 |
| CAC-40 | Weekly reflection entries | Shared | Done | Ongoing, one entry per person per week |
| CAC-41 | Versioned prompt log upkeep | Shared | Done | Ongoing |
| CAC-42 | Alpha release + backlog + reflection (Nov 5) | Shared | Todo | This document |
| CAC-43 | Final report (Dec 10) | Shared | Todo | Not started |
| CAC-44 | Demo day + presentation (Dec 10) | Shared | Todo | Not started |
| CAC-45 | Contract 1: RequestRecord + JSONL loader | Diego | Done | Merged (#2, #5) |
| CAC-46 | Contract 3: AnalysisResult + JSON schema | Diego | Done | Merged (#3, #23) |
| CAC-47 | Renderer: empty and non-string content | Diego | Done | Merged (#13) |

## 5. AI-tool reflection (Diego)

The dated entries are in [`REFLECTION.md`](REFLECTION.md). In summary:

**What worked**
- **Plan and survey before code.** The first prompt told Claude to survey the repo and stop before coding. It found the repo empty, so the plan started from the strawman contracts instead of assuming frozen ones.
- **Tests first, then a reproduction.** Several bugs were found only by reproducing the trigger first. A multi-turn test I wrote passed on the unfixed code, because the classifier labeled the case `unknown`. Running each new test against the old code is now routine.
- **AI reviewers on every PR.** Greptile and Devin Review found real bugs that tests had missed: float overflow making `1e400` equal `1e401` in the agreement check, a CLI option that could overwrite the bundled pricing table, and fixture replays reporting a performance win.
- **"Results look too good" as a tripwire.** The 1.000 classifier score led to a leakage check and a written limitation instead of a headline.

**What went wrong**
- **Claimed parity without reading the reference.** Twice Claude said the renderer matched vLLM's content-format detection without opening vLLM's code. Only a port with vLLM's own expected values fixed it.
- **A number written before the run.** A benchmark share was drafted into a doc before the script ran; the run gave 93.5%, not 89.6%.
- **Process mistakes.** Stacked PRs merged out of order and lost commits. A chained shell command pushed a failing test because `grep` hid the test failure.
- **Reviewer blind spot.** Claude's notes said Greptile was the only reviewer, so it hadn't looked for Devin until asked.

**Surprises**
- A contract fix that was correct (an `after` projection must exist when a step is applied) broke the staging of the PR stack, because the producer and the code that fills the field were in different PRs. We shipped the two together.
- The first real log found three things the synthetic tests never could: a renderer misalignment, the simulator not caching generated tokens, and, now, that the classifier over-reads append-only growth.

Marc's reflection entries are under his name in `REFLECTION.md`; this section is Diego's account only.

## 6. Known limits at alpha

- Verify is untested on real vLLM output: `compare` and `measure_agreement` have only run against fixtures. CAC-31 (Marc) is the blocker.
- Contract 2 was still "proposed, pending Diego's review" at the alpha; Diego signed it off on 2026-11-07.
- Costs are estimated from OpenAI's published prices and the simulated vLLM reuse, not a provider bill. One price applies to every request regardless of model.
- The simulator caches prompt blocks only. vLLM also caches generated tokens, so the previous assistant turn of a follow-up call looks uncached. With no capacity limit in the simulation, 95.5% reuse therefore understates what vLLM could reuse for multi-turn logs, and a simulated-below-measured gap is possible once `compare` runs against real vLLM. A capacity-limited replay can evict prompt blocks, so measured reuse need not come out higher. Modeling generated-token caching is an open follow-up.
- Only one real log, and no hand-labeled misses.
- No HTML report yet (CAC-21, CAC-25, CAC-30 are Marc's).
