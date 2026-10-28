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

These settings live in GitHub, not in this workflow. The current contributor
has push access but no admin access; enforcement has not been verified. CAC-8
remains incomplete until hosted checks run and an administrator verifies the
protection. Do not enable required checks before their workflow is available
on the target branch, or ordinary pull requests can become unmergeable.
