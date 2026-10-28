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
