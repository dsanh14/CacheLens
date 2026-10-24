## Linear issue

<!-- e.g. Closes CAC-12. Branch names start with the issue ID so the Linear GitHub integration links the PR. -->

Closes CAC-

## What changed and why

<!-- What this PR does, and the reason for each non-obvious choice. -->

## How tested

<!-- Commands run and their results. Include the coverage delta against the base branch. -->

- `uv run pytest --cov`: 
- `uv run ruff check . && uv run ruff format --check .`: 
- Coverage: base __% → this PR __%

## Contract impact

<!-- Does this change Contract 1 (RequestRecord), 2 (replay), or 3 (AnalysisResult)?
     If yes: both Diego and Marc must sign off, and docs/specs/contract-*.md must say what changed. -->

None.

## AI-review notes

<!-- After CodeRabbit / Greptile post: what each flagged, which comments were accepted or declined and why.
     Don't resolve or dismiss bot comments without replying. -->
