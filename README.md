# CacheLens

[![CI](https://github.com/dsanh14/CacheLens/actions/workflows/ci.yml/badge.svg)](https://github.com/dsanh14/CacheLens/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/dsanh14/CacheLens/blob/main/LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

CacheLens is a command-line tool that reads LLM request logs and finds where prompt prefixes stop being reusable by a prefix cache. It explains why each miss happened, recommends a cache-friendlier prompt structure, and projects the improvement.

Inference engines such as vLLM reuse the computed state of a prompt's shared prefix across requests. A timestamp at the top of a system prompt, retrieved documents placed before static instructions, or tools serialized in a different order each time can quietly break that reuse. CacheLens points at the exact place the prefix diverged and names the cause.

It's a conventional developer tool, not an LLM product: it makes no model calls and needs no paid APIs or GPUs.

> **Status:** pre-1.0, under active development, so expect interface changes before 1.0. CacheLens is the CS146S (Stanford, Autumn 2026) final project by Diego Sanchez and Marc Bernardino. The alpha (Observe + Diagnose on synthetic and real logs) is written up in [`docs/alpha.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/alpha.md), and [`docs/backlog.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/backlog.md) has the plan.

## Quickstart

Install the CLI, analyze a request log, and render the report:

```sh
pip install cachelens-cli
cachelens analyze requests.jsonl -o result.json
cachelens report result.json -o report.html
```

`requests.jsonl` is your request log, one [Contract 1](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/contract-request-record.md) object per line. No log yet? `cachelens synth -o requests.jsonl` writes a synthetic one, which makes it four commands. The first `analyze` downloads the tokenizer from Hugging Face. Open `report.html` in a browser.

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

The PyPI distribution is `cachelens-cli`; the command and Python import remain
`cachelens`. Install with pip in a virtual environment, or use uv's isolated tool
installation:

```sh
pip install cachelens-cli
# Or:
uv tool install cachelens-cli
```

For the latest development version, use
`uv tool install git+https://github.com/dsanh14/CacheLens`.

To work on it, install from a clone:

```sh
git clone https://github.com/dsanh14/CacheLens && cd CacheLens
uv sync
uv run cachelens --version
```

Requires Python 3.11 or newer. Development is pinned to 3.12 (`.python-version`) and runs through [uv](https://docs.astral.sh/uv/).

## Usage

Generate a synthetic trace, then analyze it:

```sh
uv run cachelens synth -o trace.jsonl -n 200 -t 5 --seed 7
uv run cachelens analyze trace.jsonl -o result.json
```

`synth` writes a fake app's request log plus a `trace.labels.jsonl` sidecar recording which fault was injected into each template. `analyze` writes the full `AnalysisResult` to `result.json` and prints a per-template summary:

```text
Prefix reuse (simulated, vLLM rules)
template  requests  hit rate  cached-token share
tmpl-03   31        97%       1.5%
tmpl-04   44        98%       6.2%
tmpl-02   42        98%       61.5%
tmpl-00   46        96%       90.3%
tmpl-01   37        97%       94.0%
ALL       200       97%       45.8%
```

In this trace, `tmpl-03` has a timestamp near the top of its system prompt (`dynamic_field`), `tmpl-04` puts retrieved documents before its instructions (`retrieval_placement`), `tmpl-02` shuffles its tools (`schema_ordering`), `tmpl-00` rotates prompt versions (`template_variant`), and `tmpl-01` is clean.

**Watch cached-token share, not hit rate.** A request counts as a hit when any block is cached, and nearly every request shares at least the chat template's opening block. So hit rate stays near 100% even when almost nothing useful is reused.

Options for `analyze`:

- `--tokenizer`: a Hugging Face tokenizer id or local path. It must match the serving model. The default is `Qwen/Qwen2.5-0.5B-Instruct`.
- `--block-size`: set this to the engine's block size. The default is 16, vLLM's default.
- `--capacity-blocks`: simulate a bounded cache with LRU eviction. The default is unbounded.

The first run downloads the tokenizer (not the model) from Hugging Face. After that it's cached, and `HF_HUB_OFFLINE=1` works.

If you have the Jinja template that renders one of the logged messages, add `--template prompt.j2 --template-out prompt.recommended.j2`: the plan's moves are mapped onto the template and a reordered copy is proposed, with the diff printed. The input template is never modified, and when a step can't be mapped the reason is printed and the plan stands. Only literal text and `{{ variable }}` nodes are supported; see [`docs/specs/template-diff.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/template-diff.md).

To analyze your own logs, write one JSON object per request in the [Contract 1 format](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/contract-request-record.md), or convert a log of raw chat-completions request bodies (one per line) with `uv run cachelens ingest raw.jsonl -o trace.jsonl`. The output format is [Contract 3](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/contract-analysis-result.md), and `uv run cachelens schema` prints its JSON schema.

### Real logs

To try CacheLens on real agent traffic, fetch a fixed sample of 100 [SWE-smith trajectories](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories) (MIT license) and convert it to Contract 1, with one request per model call:

```sh
uv run python -m scripts.swe_smith.fetch
uv run python -m scripts.swe_smith.convert data/swe-smith/rows.jsonl data/swe-smith/trace.jsonl
uv run cachelens analyze data/swe-smith/trace.jsonl -o data/swe-smith/result.json
```

The fetch is about 52 MB and needs network access. The converted log is about 250 MB, and the analysis takes about 80 s and 8 GB of memory. Fetched and converted files go under `data/`, which git ignores. Results and caveats are in [`docs/eval/real-log.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/eval/real-log.md).

## Offline HTML report

Render saved analysis without rerunning tokenization or analysis:

```sh
uv run cachelens report result.json -o report.html
```

Open `report.html` in a browser. It shows overview and per-template statistics with provenance labels and the top miss causes. Expand a miss's evidence to see where in the rendered prompt it diverged, with an excerpt. Each recommendation shows the plan, simulated reuse before and after, and the prompt diff. Saved cost estimates show their pricing source and date. An existing report is kept unless you pass `--force`. See [report behavior](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/html-report.md).

## Verify on a real engine (optional)

Simulated numbers are a projection. To measure them, `verify` replays the original and recommended prompts on a vLLM server started with `--enable-prefix-caching`, restarting it before every trial so no replay starts with a warm cache, and checks that the outputs still agree:

```sh
uv run cachelens verify trace.jsonl -o verified.json \
  --vllm-url http://127.0.0.1:8000 --revision 7ae557604adf67be50417f59c2c2f167def9a775 --block-size 32 \
  --restart-command "docker restart cachelens-gate" --trials 3
```

`--vllm-url`, `--revision`, `--block-size` (the server's) and `--restart-command` are required. The revision shown is the one the CI gate pins for the default `Qwen/Qwen2.5-0.5B-Instruct` model. Use the revision your server was started with. A recommendation counts as a win only when the recommended prompts cached more tokens and the outputs agree at least `--threshold` of the time (0.95 by default). The measured results land in the `verification` block of the `AnalysisResult`, labeled `measured`. It needs a running vLLM server, but no GPU: the official vLLM CPU image works ([gate results](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/verify-gate.md)). See [`docs/specs/verify.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/verify.md).

### Completion and task review (unreleased source branch)

This source checkout adds `--max-output-tokens` (default 256), records finish
reasons and output usage, and rejects truncated evaluated answers before a
verified result can be written. The one-token warmup is separate from evaluated
answers. A failed replay saves partial failure diagnostics at a new path printed
by the CLI. Each verify output, review, and evidence destination must be new;
choose a fresh directory when repeating a run.

Optional `--checks` accepts a JSON file containing explicit expectations for
every request ID. Supported checks are `text_one_of` (enumerated approved answers),
`json_exact` (equal JSON values), and `tool_call_exact` (one complete call with
the exact tool and arguments). These checks do not infer meaning or execute tools.
Without a checks file, task correctness is **not evaluated**.

```sh
tokenizer_dir="$PWD/.superpowers/qwen3-tokenizer"
uv run python -m scripts.prepare_qwen3_tokenizer --output "$tokenizer_dir"
run_dir="$(mktemp -d /tmp/cachelens-review-XXXXXX)"
uv run python -m cachelens verify examples/verification/support-trace.jsonl \
  -o "$run_dir/verified.json" --checks examples/verification/support-checks.json \
  --vllm-url http://127.0.0.1:8000 \
  --tokenizer "$tokenizer_dir" --model Qwen/Qwen3-0.6B \
  --revision c1899de289a04d12100db370d81485cdf75e47ca --block-size 32 \
  --restart-command "docker restart cachelens-vllm" --trials 2 \
  --max-output-tokens 256 --evidence "$run_dir/evidence.json"

uv run python -m cachelens report "$run_dir/verified.json" \
  --review "$run_dir/verified.review.json" -o "$run_dir/report.html"
```

The matching review JSON is written alongside the verified result by default;
`--review-output` changes its destination. `report --review` validates its binding
to the exact verified JSON and displays completion details, every trial's
outputs, and original/recommended task-check scores. Reports remain offline and
self-contained. Old results without review evidence remain readable, with
completion status shown as unrecorded.

Strict output agreement and its existing win rule are unchanged. Differing
outputs that pass the supplied checks show **Task checks passed — human review
required**; a task pass never upgrades a recorded No win. The report stores no
approval. See [the coherent synthetic examples](examples/verification/README.md)
for expectations, limitations, and a tool-call workload.

## Sample report

A [public synthetic sample](https://dsanh14.github.io/CacheLens/) demonstrates
the report's evidence and recommendations. [Reproduction and setup](https://github.com/dsanh14/CacheLens/blob/main/docs/sample/README.md)
are documented. Its numbers are simulated, with dated cost estimates.

## Evaluation

- **Miss classifier:** [`docs/eval/classifier.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/eval/classifier.md) reports per-class precision, recall and F1, plus confusion matrices, on held-out synthetic seeds. Regenerate it with `uv run python -m cachelens.eval.classifier --out docs/eval/classifier.md`.
- **Real log:** [`docs/eval/real-log.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/eval/real-log.md) runs 100 SWE-smith agent trajectories (3,046 requests) end to end.
- **Real traffic, before and after:** [`docs/eval/real-traffic.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/eval/real-traffic.md) reports the five demo metrics on that log. No recommendation applies to append-only agent traffic, and TTFT and agreement can't be measured on it yet.
- **Speed:** [`docs/eval/benchmark.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/eval/benchmark.md) shows 10,000 synthetic requests (7.7M prompt tokens) analyzed in about 18 s on an Apple Silicon laptop, after the tokenizer loads.

**Read the classifier numbers with care.** The classifier scores 1.000 on every synthetic class. That reflects a limitation of the benchmark, not real-world accuracy: each synthetic template carries exactly one clean fault, which is the case the rules were designed for. Inferred template groups also match the synthetic templates exactly, but that's circular, because the same person designed both. The real log is the first non-circular check, and grouping held up there. [`docs/specs/known-limits.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/specs/known-limits.md) explains both limits and what will replace them: a harder generator and a hand-labeled real log.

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
| [`CLAUDE.md`](https://github.com/dsanh14/CacheLens/blob/main/CLAUDE.md) | Conventions, invariants and ownership, for humans and coding agents |
| [`docs/CONTEXT.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/CONTEXT.md) | Requirements brief, users, and delivery goals |
| [`docs/spec.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/spec.md) | Supplied technical spec, original PDF/diagrams, and current implementation notes |
| [`docs/ROLES.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/ROLES.md) | Ownership and contract handoffs |
| [`docs/backlog.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/backlog.md) | The Linear backlog: projects, issues (CAC IDs), cycles |
| [`docs/specs/`](https://github.com/dsanh14/CacheLens/tree/main/docs/specs) | Contracts and recorded design decisions |
| [`docs/REFLECTION.md`](https://github.com/dsanh14/CacheLens/blob/main/docs/REFLECTION.md) | Course log: what worked and what didn't when prompting AI tools, plus the AI review log |
| [`prompts/`](https://github.com/dsanh14/CacheLens/tree/main/prompts) | Versioned prompts that drive Claude Code, with a changelog |

## Contributing

Bug reports and questions are welcome as [GitHub issues](https://github.com/dsanh14/CacheLens/issues). See [`CONTRIBUTING.md`](https://github.com/dsanh14/CacheLens/blob/main/CONTRIBUTING.md) for setup, checks and ownership. In short, the two of us work like this:

- One branch and PR per Linear issue. Name the branch after the issue, e.g. `CAC-14-feat-render`.
- Use conventional commits, each ending with a `Linear: CAC-<id>` footer.
- Write the failing tests first, from the issue's acceptance criteria.
- Fill in the PR template: Linear issue, what changed and why, how tested (with the coverage delta), contract impact, and AI-review notes.
- Greptile and Devin review every PR. The teammate who didn't write the PR approves it. Don't merge your own PR.
- Changes to Contracts 1, 2 or 3 need sign-off from both of us.

## Team

- **Diego Sanchez:** analysis core (rendering, simulation, diagnosis, recommendations).
- **Marc Bernardino:** infrastructure (ingestion, vLLM replay, HTML report, CI, release).

## License

MIT. See [`LICENSE`](https://github.com/dsanh14/CacheLens/blob/main/LICENSE).
