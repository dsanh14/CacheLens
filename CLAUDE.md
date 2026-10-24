# CLAUDE.md

## What CacheLens is

CacheLens is a Python CLI. It reads LLM request logs, finds where prompt prefixes stop being reusable by a prefix cache, explains why, recommends a cache-friendlier prompt structure, and projects the improvement. It is a conventional developer tool, not an LLM product.

This is the CS146S (Stanford, Autumn 2026) final project by Diego Sanchez and Marc Bernardino. The driving prompt is versioned under `prompts/`; log new versions in `prompts/CHANGELOG.md`.

## Read first

- `docs/CONTEXT.md`: problem, users, success criteria
- `docs/spec.md`: technical spec
- `docs/ROLES.md`: current ownership, the source of truth
- `docs/specs/`: per-rung acceptance criteria

Implement against the spec. If the code and the spec disagree, ask.

## Commands

Dev Python is pinned to 3.12 via `.python-version`; the package supports `>=3.11`. Everything runs through uv.

```sh
uv sync                                   # create .venv and install package + dev deps
uv run pytest                             # all tests
uv run pytest tests/test_cli.py::test_no_args_shows_help   # a single test
uv run pytest --cov                       # with coverage (report it per PR)
uv run ruff check . && uv run ruff format --check .        # lint + format check
uv run cachelens --help                   # the CLI (Typer app in cachelens/cli.py)
```

Before saying anything is done, run ruff and the relevant tests.

On this macOS machine, `uv sync` can leave the venv's `.pth` files flagged hidden, and Python then skips them, so `import cachelens` fails outside pytest (pytest sets `pythonpath = ["."]`). Workarounds: `chflags nohidden .venv/lib/python3.12/site-packages/*.pth`, or run from the repo root with `PYTHONPATH=.` / `uv run python -m cachelens`.

## Ownership

The current split is in `docs/ROLES.md`, and it may change. Don't edit modules owned by the other person. If you need something changed there, write a request in `docs/requests/<short-name>.md` (what, why, proposed interface) and tell the user.

- **Diego, analysis core:**
  - rendering and tokenization (`render.py`)
  - synthetic traces (`synth.py`)
  - cache simulator and rule sets
  - template grouping
  - divergence finder
  - miss classifier and its eval
  - restructurer
  - cost projection
  - behavior agreement
  - the `AnalysisResult` output
- **Marc, infrastructure:**
  - ingestion and parsers
  - the vLLM replay harness
  - HTML report rendering
  - GitHub Actions
  - release and packaging config (Diego set up the initial scaffold; Marc takes over release config)

## Architecture (planned; contracts not yet frozen)

The pipeline runs in this order:

1. `RequestRecord`s arrive from ingestion (Contract 1).
2. Each request is rendered to token ids with an offset map.
3. A vLLM-style block-hash prefix cache is simulated over them.
4. Requests are grouped by template.
5. Divergence points are found.
6. Miss causes are classified.
7. Restructurings are recommended and re-simulated.
8. The result is an `AnalysisResult` (Contract 3), which Marc's report consumes.

Optional verification calls Marc's `replay()` (Contract 2).

Invariants that cut across modules:

- **One rendering path.** `render.py` is the only way prompts become tokens. The simulator and the replay must agree on chat template, tokenizer, and `block_size`.
- **Honest labels.** Every number is labeled `simulated`, `measured` (replay only), or `estimated from published pricing` (costs). Never present simulated as measured.
- **Deterministic.** Seed all randomness. No wall-clock time in analysis logic.
- **Zero cost, no model calls by default.** No paid APIs or GPUs. Tests have no network access; use the local tokenizer fixture.
- **No source rewriting.** The restructurer emits plans and diffs. It never writes over user code or templates.
- **Contract sign-off.** Changes to Contract 1, 2, or 3 need sign-off from both Diego and Marc, plus a note in the matching `docs/specs/contract-*.md`.

## Domain rules agents get wrong

- **Input order is data.** Tool order and JSON key order in `RequestRecord` are significant. Never sort or normalize them on input; schema-ordering misses are what we're detecting.
- **The simulator follows vLLM automatic prefix caching.** Cite https://docs.vllm.ai/en/latest/design/prefix_caching/ in the code.
  - Only full blocks are cached.
  - Block hashes chain on the parent block's hash.
  - `block_size` comes from config or from the replay's `engine_info`.
- **Structural is not behavioral.** A property test that a recommended prompt keeps the same content is a structural check only. Behavioral equivalence comes only from the Verify agreement check.

## Workflow

- **One branch and PR per coherent unit.**
  - Keep each PR under about 400 changed lines.
  - Use conventional commits.
  - Write the failing tests first, from the spec's acceptance criteria, then implement.
- **PR descriptions** name the Linear issue they close, explain what changed and why, say how it was tested (with the coverage delta), and flag any contract impact. Ask Diego for the Linear issue ID.
- **Don't merge.** The teammate who didn't write the PR approves it. Greptile (AI review), Semgrep, and CI run automatically.
- **Don't add dependencies without asking.**

## Stop and ask when

- a contract (1, 2, or 3) would change, or a new dependency would be added;
- something needs a paid service, a GPU, network access in tests, or a model call;
- a design choice has real trade-offs;
- tests fail for reasons you can't explain, or results look too good (check for classifier leakage between synthetic-trace and eval seeds).

## Course evidence (graded; don't skip)

- When a session teaches something about prompting Claude (what worked, what went wrong, what instruction fixed it), append a short dated note to `docs/REFLECTION.md` under the relevant author.
- Reusable prompts live in `prompts/`, with a `prompts/CHANGELOG.md` entry saying why they changed.
- Eval results go in `docs/eval/` as markdown tables, with the seed and config used.