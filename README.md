# CacheLens

CacheLens is a command-line tool that reads LLM request logs and finds where prompt prefixes stop being reusable by a prefix cache. It explains why each miss happened, recommends a cache-friendlier prompt structure, and projects the improvement.

Inference engines such as vLLM reuse the computed state of a prompt's shared prefix across requests. A timestamp at the top of a system prompt, retrieved documents placed before static instructions, or tools serialized in a different order each time can quietly break that reuse. CacheLens points at the exact place the prefix diverged and names the cause.

It's a conventional developer tool, not an LLM product: it makes no model calls and needs no paid APIs or GPUs.

> **Status:** in development. This is the CS146S (Stanford, Autumn 2026) final project by Diego Sanchez and Marc Bernardino. The alpha (Observe + Diagnose on synthetic and real logs) is due Nov 5, 2026. See [`docs/backlog.md`](docs/backlog.md) for the plan.

## How it works

1. **Ingest:** read request logs as normalized `RequestRecord`s (Contract 1).
2. **Render:** turn each request into the exact token sequence the engine would cache, using the model's chat template and tokenizer.
3. **Simulate:** replay the requests through a vLLM-style block-hash prefix cache ([vLLM automatic prefix caching](https://docs.vllm.ai/en/latest/design/prefix_caching/)).
4. **Group** requests by prompt template.
5. **Diagnose:** find where each missed request diverged from its closest earlier request, and classify the cause: `dynamic_field`, `retrieval_placement`, `schema_ordering`, `template_variant`, `cold_start`, `below_block`, `evicted`, or `unknown`.
6. **Recommend** a restructured prompt and re-simulate it to project the gain.
7. **Verify (optional):** replay the original and recommended prompts on a real vLLM engine, and check that outputs still agree.

The result is an `AnalysisResult` JSON (Contract 3) that the HTML report renders.

Every number is labeled `simulated`, `measured` (replay only), or `estimated from published pricing` (costs). Simulated numbers are never presented as measured.

## Install

CacheLens isn't on PyPI yet. From a clone:

```sh
uv sync
uv run cachelens --version
```

Requires Python 3.11 or newer. Development is pinned to 3.12 (`.python-version`) and runs through [uv](https://docs.astral.sh/uv/).

## Development

```sh
uv sync                                                # create .venv with dev dependencies
uv run pytest                                          # all tests
uv run pytest --cov                                    # with coverage
uv run ruff check . && uv run ruff format --check .    # lint and format check
```

Tests run offline and never call the network or a model. Rendering tests use a small local tokenizer fixture (`tests/fixtures/tiny-tokenizer`) instead of downloading one.

On macOS, `uv sync` can mark the venv's `.pth` files hidden. Python then skips them, and `import cachelens` fails outside pytest. Fix it with `chflags nohidden .venv/lib/python3.12/site-packages/*.pth`, or run `uv run python -m cachelens` from the repo root.

## Project docs

| Path | What's there |
| --- | --- |
| [`CLAUDE.md`](CLAUDE.md) | Conventions, invariants and ownership, for humans and coding agents |
| [`docs/backlog.md`](docs/backlog.md) | The Linear backlog: projects, issues (CAC IDs), cycles |
| [`docs/specs/`](docs/specs/) | Contracts and recorded design decisions |
| [`docs/REFLECTION.md`](docs/REFLECTION.md) | Course log: what worked and what didn't when prompting AI tools, plus the AI review log |
| [`prompts/`](prompts/) | Versioned prompts that drive Claude Code, with a changelog |

## Contributing

- One branch and PR per Linear issue. Name the branch after the issue, e.g. `CAC-14-feat-render`.
- Use conventional commits, each ending with a `Linear: CAC-<id>` footer.
- Write the failing tests first, from the issue's acceptance criteria.
- Fill in the PR template: Linear issue, what changed and why, how tested (with the coverage delta), contract impact, and AI-review notes.
- Greptile reviews every PR. The teammate who didn't write the PR approves it. Don't merge your own PR.
- Changes to Contracts 1, 2 or 3 need sign-off from both of us.

## Team

- **Diego Sanchez:** analysis core (rendering, simulation, diagnosis, recommendations).
- **Marc Bernardino:** infrastructure (ingestion, vLLM replay, HTML report, CI, release).

## License

MIT. See [`LICENSE`](LICENSE).
