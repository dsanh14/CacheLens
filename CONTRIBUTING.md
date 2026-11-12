# Contributing

CacheLens is built by Diego Sanchez and Marc Bernardino. This page is the short version for people. [`CLAUDE.md`](CLAUDE.md) has the full conventions and invariants, and [`docs/ROLES.md`](docs/ROLES.md) has ownership.

## Setup

```sh
git clone https://github.com/dsanh14/CacheLens && cd CacheLens
uv sync
uv run cachelens --version
```

Python 3.11 or newer; development is pinned to 3.12. On macOS, if `import cachelens` fails outside pytest, see the `.pth` note under [Development](README.md#development).

## Checks

Run these before opening a PR. CI runs them too, plus Semgrep.

```sh
uv run pytest --cov
uv run ruff check . && uv run ruff format --check .
```

Tests never use the network or call a model. Rendering tests use the local tokenizer in `tests/fixtures/`.

## Branches and PRs

- One branch and PR per Linear issue, named after it (e.g. `CAC-14-feat-render`), kept under about 400 changed lines.
- Conventional commits that mention the CAC ID.
- Write the failing tests first, from the issue's acceptance criteria in [`docs/backlog.md`](docs/backlog.md) and [`docs/specs/`](docs/specs/).
- Fill in the [PR template](.github/pull_request_template.md), including the coverage delta.
- The teammate who didn't write the PR approves it. Don't merge your own, and reply to Greptile comments instead of dismissing them.
- Ask before adding a dependency.

## Contracts

The two halves meet at three contracts: [1 `RequestRecord`](docs/specs/contract-request-record.md), [2 replay](docs/specs/contract-replay.md) and [3 `AnalysisResult`](docs/specs/contract-analysis-result.md). Changing one needs sign-off from both Diego and Marc, recorded in that contract's doc.

## Ownership

Diego owns the analysis core; Marc owns ingestion, replay, the HTML report, CI and release. [`docs/ROLES.md`](docs/ROLES.md) is the source of truth. Don't edit modules the other person owns. Write a request in `docs/requests/<short-name>.md` (what, why, proposed interface) instead.

## Course evidence

Log what you learn about prompting AI tools in [`docs/REFLECTION.md`](docs/REFLECTION.md) under your name. Keep reused prompts in [`prompts/`](prompts/) with an entry in its [changelog](prompts/CHANGELOG.md).
