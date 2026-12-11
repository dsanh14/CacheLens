# Verification Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve complete replay evidence and display explicit task checks separately from strict agreement, on a local branch only.

**Architecture:** Keep Contracts 1–3 and the strict win rule unchanged. Extend the infrastructure backend's internal completion records, validate declarative expectations, and bind a separate review file to the existing verified JSON. The offline report renders both documents after cross-validation.

**Tech Stack:** Python 3.11+, Pydantic, Typer, Jinja2, pytest, uv; existing vLLM CPU runtime.

**Spec:** `docs/superpowers/specs/2026-12-10-verification-review-design.md`

## Global Constraints

- Branch `CAC-44-verify-review-local`; Marc subsequently authorized a feature-branch push and Qwen3 demo configuration. No PR, main merge, hosted sample update, release tag, or publication.
- Do not change Diego-owned modules or Contracts 1–3; use infrastructure review attachments.
- Configurable output budget defaults to 256; temperature remains 0; warmup uses one output token and is excluded from evaluation.
- Only explicit stop termination with valid usage is complete. Truncated evaluated responses cannot produce a verified result.
- Preserve every trial, raw outputs, completion status, and partial diagnostics.
- Keep strict agreement/win unchanged; task passes never promote No win; no approval workflow or LLM judge.
- Verify requires fresh destination paths, publishes without replacement, and publishes verified JSON last.
- Unknown metadata is not a task pass; checks require exact request coverage before inference.
- No new dependencies, external model calls in unit tests, or modification of original prompts/files.
- Use concise idiomatic code and focused modules; every new test starts with a one-line intent comment and exercises a distinct behavior.

## Review Focus

- A finishing frame can precede a separate usage frame; completion metadata must survive both.
- A later trial can fail even when the representative first-trial output passes; task scoring must cover all trials.
- JSON booleans, duplicate keys, non-finite numbers, and additional tool arguments must not pass accidentally.
- A valid review file for a different result, or a destination created concurrently, must never be accepted/overwritten.
- Failed publication can leave orphaned review/evidence files; old verified results and unrelated inputs must remain intact.

---

### Task 1: Complete replay evidence

**Files:** Modify `cachelens/vllm.py`, `tests/test_vllm.py`; add `tests/test_completion.py`.

**Interfaces:** Produce `Completion` and `read_completion(lines, started_at)` with TTFT, text, prompt/output usage and finish reason. Preserve `read_stream`'s three-value compatibility API. `VllmEngine(..., max_output_tokens=256)` retains richer dictionaries in `evidence` and projects existing public replay fields explicitly.

- [x] Write failing tests for split finishing/usage frames, rejected length/missing finish metadata, retained offending output, one-token warmup exclusion, and configurable evaluated budget.
- [x] Run `uv run pytest tests/test_completion.py -q`; expected failure because the richer parser/budget behavior is absent.
- [x] Implement the parser and backend changes; record trial evidence incrementally before returning/raising.
- [x] Update the existing external-server double to supply actual terminal/usage frames; preserve the old helper characterization test.
- [x] Run `uv run pytest tests/test_completion.py tests/test_vllm.py -q`; expected all pass.
- [x] Commit the replay changes with `Linear: CAC-44`.

### Task 2: Declarative task checks and review binding

**Files:** Add `cachelens/task_checks.py`, `cachelens/review.py`, `tests/test_task_checks.py`, `tests/test_review.py`.

**Interfaces:** `load_checks(path, request_ids)` returns validated `TaskChecks`; `check_output(text, expectation)` returns a failure reason or None. `build_review(...)` constructs a versioned `ReviewFile` containing copied checks, hashes, configuration and raw evidence. `validate_review(review, result, result_bytes)` returns derived per-request and per-template summaries after binding/coverage/measurement checks.

- [x] Write failing tests for approved paraphrases, exact JSON/tool-call rules, added arguments, duplicates, non-finite numbers, bool/number differences, missing coverage, later-trial failure and result-hash mismatch.
- [x] Run `uv run pytest tests/test_task_checks.py tests/test_review.py -q`; expected failure because these interfaces are absent.
- [x] Implement strict manifest parsing and pure validators using existing dependencies.
- [x] Implement review serialization and validation against actual verified result bytes, IDs, engine, trial counts and representative statistics; derive task/strict comparisons from raw outputs.
- [x] Run the task's tests; expected all pass.
- [x] Commit the checks/review changes with `Linear: CAC-44`.

### Task 3: CLI and safe artifact publication

**Files:** Add `cachelens/artifacts.py`, `tests/test_artifacts.py`; modify `cachelens/cli.py`, `tests/test_verify_cli.py`, `tests/test_report_cli.py`.

**Interfaces:** `publish_new(path, data)` stages bytes in a sibling file and atomically publishes without replacing an existing destination. Verify adds `--max-output-tokens`, `--checks`, `--review-output`; default sidecar is `output.with_suffix('.review.json')`. Report adds `--review` and passes a validated attachment to rendering.

- [x] Write failing tests for destination/input collisions, pre-inference checks validation, output budget propagation, preserved failed replay evidence, result-last publication, concurrent destination creation and existing-file preservation.
- [x] Run `uv run pytest tests/test_artifacts.py tests/test_verify_cli.py tests/test_report_cli.py -q`; expected new behavior failures.
- [x] Implement exclusive publication and CLI integration; error messages distinguish failed replay, diagnostics, and orphaned artifacts without claiming a new verified result.
- [x] Update the scripted engine boundary to retain realistic completion metadata while preserving the public ReplayResult shape.
- [x] Run the task's tests; expected all pass.
- [x] Commit the CLI/artifact changes with `Linear: CAC-44`.

### Task 4: Offline report-only review

**Files:** Modify `cachelens/report.py`, `cachelens/templates/report.html`, `tests/test_report.py`, `tests/test_report_cli.py`; add `tests/test_review_report.py`.

**Interfaces:** `render_report(result, review=None)` retains the existing one-argument API. Review details expose completion status, original/recommended task scores, per-trial outputs and checker explanations without mutating recorded strict wins.

- [x] Write failing tests for task-pass/strict-difference review state, task failures despite a recorded strict win, absent checks/legacy metadata, escaped malicious output, and a self-contained offline report.
- [x] Run `uv run pytest tests/test_review_report.py -q`; expected failures until rendering supports attachments.
- [x] Add separate strict/task labels, expandable evidence and neutral CPU timing wording; never introduce an overall approval/Win badge from task checks.
- [x] Run `uv run pytest tests/test_report.py tests/test_report_cli.py tests/test_review_report.py -q`; expected all pass.
- [x] Commit report changes with `Linear: CAC-44`.

### Task 5: Realistic examples and whole-branch verification

**Files:** Add support/tool examples under `examples/verification/`, associated expectation manifests and tests; update `README.md`, `docs/REFLECTION.md` as warranted, and record local evidence under ignored scratch.

**Interfaces:** Versioned traces use unchanged RequestRecord format; check manifests use TaskChecks v1. Source examples are not advertised as wheel contents.

- [x] Add independent acceptance tests for coherent support facts, supplied address arguments and meaningful negative controls, then create the example traces/manifests.
- [x] Run the entire offline suite, lint, format and schema consistency checks; expected all pass without changing shared schemas.
- [x] Use the local CPU engine for deliberate truncation and full two-trial verification of both workloads; keep actual No win outcomes and record finish reasons.
- [x] Build wheel/sdist; install the wheel in a fresh environment and exercise CLI analysis, review validation and HTML generation. Keep the version unchanged pending a separate release decision and identify the branch commit in local evidence.
- [x] Obtain a fresh whole-branch review; fix important findings with regression tests and rerun appropriate checks.
- [x] Commit changes and push only the feature branch after validation/review, as subsequently requested. Summarize concrete test results and demo commands; do not merge or publish.

## Execution choice

Marc approved the design and explicitly requested implementation on a branch without upstream changes. Execute inline without an additional permission round. A fresh reviewer checks the whole branch after implementation; review does not authorize pushing.

## Completed validation

- Final source suite: 786 passed; 97% combined coverage. Ruff lint and formatting passed.
- Independent whole-branch review: nine findings addressed with regression checks (setup-order correction was prose only); no re-review loop.
- Semgrep: 151 Python rules, 38 files, zero findings.
- Qwen2.5: both coherent six-request workloads completed two trials per variant; deliberate one-token truncation rejected with evidence retained.
- Qwen3-0.6B: two-request tools smoke, one trial per variant; both variants passed 2/2 explicit task checks, strict agreement 1/2, review required. Cached-token share 0% to 42%; zero prompt mismatches. This is demo readiness evidence, not a benchmark or full Qwen3 workload validation.
- Wheel/sdist rebuilt; fresh Python 3.11 wheel installation analyzed the six-request Qwen3 trace and rendered the real bound review report outside the checkout. The installed verify command exposes the new options.
- Feature branch pushed. Main, PRs, package releases, and hosting remain unchanged.

Decisions: raw evidence and copied expectations are authoritative; derived task scores are recomputed on validation. A separate per-template task-score aggregate table is deferred; request-level task evidence retains template IDs. Preserve the worktree and prepared runtime for Marc's demo.
