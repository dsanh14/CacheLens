# CI checks (CAC-8)

The `CI` workflow runs on every pull request and pushes to `main`. Its stable
job names are `lint`, `tests`, and `semgrep`. Python 3.12 and uv 0.13.6 install
the committed lockfile with `uv sync --locked --dev`; a stale lockfile fails.

## Local checks

```sh
uv sync --locked --dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
HF_HUB_OFFLINE=1 NO_COLOR=1 TERM=dumb uv run --no-sync pytest --cov --cov-report=term-missing --cov-report=xml
uvx --python 3.12 --from semgrep==1.182.0 semgrep scan --config p/python --error --strict --metrics=off .
```

Installation and fetching the maintained Semgrep Python rules need network
access; the test suite uses local fixtures. Semgrep runs without an account
token, exits nonzero on findings or scan/configuration errors, and disables
rule telemetry. It is isolated tooling, not a CacheLens dependency.

The test job uses plain terminal output (`NO_COLOR=1`, `TERM=dumb`). Typer forces
terminal styling on GitHub Actions; ANSI styling otherwise splits option names
inside CLI error messages and breaks the existing diagnostic assertions.

Pytest prints coverage in its log and writes `coverage.xml`. CI attempts to
upload the XML even after failed tests; the `coverage` artifact is retained for
14 days. Coverage is reported without imposing an arbitrary threshold.

## Required main-branch protection

A repository administrator must configure protection for `main`:

- Require a pull request and **one approving review**.
- Require all three checks: **lint**, **tests**, **semgrep**. Select the actual
  contexts shown by the first CI run; do not select unrelated AI-review checks.

These settings live in GitHub, not in this workflow. After the CI PR lands on
`main`, an administrator must finish the protection. Do not require unavailable
checks before that workflow lands, or ordinary PRs can become unmergeable.

Verified Oct 27, 2026: the active
[`main-protection` ruleset](https://github.com/dsanh14/CacheLens/rules/25798311)
has an empty included-branch list and no `required_status_checks` rule. Its
pull-request rule specifies one approval, but GitHub's applied-rules endpoint
for `main` returns an empty list. No legacy branch-protection rule exists.
The ruleset's name and active flag therefore do not establish main protection.

An administrator should target `main` (or the default branch), retain the
existing one-approval PR rule and other safeguards, and add required checks
`lint`, `tests`, and `semgrep` from GitHub Actions. Then verify the applied rules
for `main` include both the approval and those checks. The current contributor
has `WRITE`/push access, with no admin/maintain role, so this settings change
remains outstanding; successful CI alone does not complete CAC-8.

## Reuse check action (CAC-35)

`action.yml` at the repository root is a composite action that fails a job when
a request log's simulated cached-token share is below a threshold. It installs
CacheLens from the action's own checkout with uv (locked, no dev group), so it
does not depend on a PyPI release, runs `cachelens analyze` on the log, and
gates with `python -m cachelens.reuse_gate`. It gates the prompts as they are
(`overall`), so a PR that makes prompts worse fails even if a recommendation
could undo it; the summary also shows `overall_after` when one applies, with the
provenance label (`simulated`). The summary goes to the
job summary (`$GITHUB_STEP_SUMMARY`), so no PR-comment token is needed.

```yaml
- uses: dsanh14/CacheLens@<full commit SHA>
  with:
    trace: logs/requests.jsonl # Contract-1 JSONL
    threshold: "0.6" # minimum share of the current prompts, 0 to 1
    tokenizer: Qwen/Qwen2.5-0.5B-Instruct # default; must match the serving model
    block-size: "16" # default; the serving engine's block size
    capacity-blocks: "4096" # optional; default unbounded, which can overstate reuse if the server evicts
```

The `Reuse check` workflow runs the action on every pull request against
`tests/fixtures/action-trace.jsonl` (`cachelens synth -n 12 -t 2 --seed 0
--min-words 20 --max-words 30`) with the local tiny tokenizer and
`HF_HUB_OFFLINE=1`, so it downloads no model files. To block merges on it, add
its `reuse-check` job to the required checks for `main`.
