# Dependencies

**Status:** approved by Diego, 2026-10-24.

CacheLens keeps runtime dependencies small. Adding anything beyond this list needs approval first (see `CLAUDE.md`, "Stop and ask when").

## Runtime

| Package | Why | Introduced in |
| --- | --- | --- |
| `typer` | CLI framework. | scaffold (CAC-7) |
| `pydantic` | Contract 3 `AnalysisResult` model and its JSON schema. | Contract 3 (CAC-46) |
| `transformers` | **Tokenizer and chat template only** (`AutoTokenizer`, `apply_chat_template`). No model weights, no inference. | render (CAC-14) |
| `jinja2` | Required by `apply_chat_template` (transformers doesn't declare it as a hard dependency); later, parsing user prompt templates for the optional template diff (CAC-28). | render (CAC-14) |

## Dev

`pytest`, `pytest-cov`, `hypothesis`, `ruff`, in the uv `dev` dependency group.

## Constraints

- No paid APIs, no GPUs, no model calls by default.
- Tests have no network access. They use a small local tokenizer fixture.
- Real-log tooling (e.g. the dataset converter, CAC-19) uses the standard library only.
