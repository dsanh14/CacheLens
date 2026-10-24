# Claude Code prompt — CacheLens analysis core (Diego's half)

> Suggested repo path: `prompts/analysis-core-v1.md` (log it in `prompts/CHANGELOG.md`; versioned prompts are graded evidence for CS146S).

> Recorded verbatim as sent on 2026-10-24, including transcription errors (e.g. "submittedct 15", "tokhed tokens", "inrt"). See `prompts/CHANGELOG.md` for how they were interpreted.

---

## Role and goal

You are implementing the **analysis core** of CacheLens, an open-source Python CLI that reads LLM request logs, finds where prompt prefixes stop being reusable by a prefix cache, explains why, recommends a cache-friendlier prompt structure, and projects the improvement. This is the CS146S (Stanford, Autumn 2026) final project for Diego Sanchez and Marc Bernardino.

I (Diego) own the analysis core. Marc owns infrastructure (ingestion, the vLLM replay harness, the HTML report pipeline, CI/CD, the GitHub Action, PyPI release). Your job is to build my half so it plugs cleanly into his through documented contracts.

## Before you write any code

1. **Survey the repo.** Read `CLAUDE.md`, `docs/CONTEXT.md`, `docs/ROLES.md`, everything under `docs/specs/`, the technical spec (submittedct 15), and the existing source and tests. Run the test suite.
2. **Report back** in a short summary:
   - what already exists for each item in the work plan below,
   - whether the contracts (request model, replay API, analysis output) are frozen in the repo, and whether they differ from the strawmen in this prompt,
   - the stack the repo uses (Python version, package manager, CLI framework, test tools).
3. **Propose a plan** for the next milestone (see Priorities) as a list of small PRs, each with its acceptance criteria and the tests you will write first.
4. **Stop and wait for my approval** before implementing.

**Anything already in the repo wins over this prompt.** If a frozen contract or an existing convention conflicts with what's written here, follow the repo and tell me about the difference.

## What you own and what you don't

**Own (create and modify freely):**
- shared prompt rendering and tokenization utility
- synthetic trace generator with ground-truth labels
- cache simulator and rule sets
- template grouping
- divergence finder
- miss classifier and its evaluation
- restructurer, re-simulation, and template diff
- cost projection
- behavior-agreement evaluation
- the analysis output (`AnalysisResult`) that Marc's report consumes

**Don't modify:** ingestion/parsers, the vLLM replay harness, the HTML report rendering, GitHub Actions workflows, packaging/release config.

If my half needs a change there, write it up in `docs/requests/<short-name>.md` (what, why, proposed interface) and tell me. Do not edit Marc's modules.

## Hard constraints

- **Zero cost.** No paid APIs, no paid GPUs, no hosted services. Everything runs on a laptop CPU or a free GitHub Actions runner. Downloading an open tokenizer from Hugging Face is fine.
- **No model calls by default.** The analysis core is conventional software. The only optional model call is the stretch LLM judge in behavior agreement, which is off by default behind an interface, and tests never call it.
- **No automatic source-code rewriting.** The restructurer emits plans and diffs. It never writes to the user's application code or templates.
- **Honest numbers.**
  - Simulated results are labeled "simulated."
  - Cost figures are labeled "estimated from published pricing."
  - Only Marc's replay produces "measured" numbers.
  - Never present a simulated number as measured.
- **Deterministic.** Same input, same config, same output. Seed all randomness. No wall-clock time inside analysis logic.

## Contracts

Use the frozen versions in the repo if they exist. Otherwise, use these strawmen and flag them for review.

**Contract 1 — normalized request model (Marc's ingestion output → my input).**

```python
@dataclass(frozen=True)
class RequestRecord:
    request_id: str
    timestamp: datetime | None
    provider: str                       # "openai" | "anthropic" | "vllm" | ...
    model: str
    messages: list[dict]                # [{role, content}], exactly as sent
    tools: list[dict] | None            # raw JSON as sent; ORDER MATTERS, never rrt on input
    params: dict
    response_text: str | None           # baseline output for behavior agreement
    reported_cached_tokens: int | None
    template_id: str | None
```

**Contract 2 — replay API (my recommendations in → Marc's measurements back).** You only call it, in MVP-3, through its public interface. The strawman shape:

```python
replay(requests, engine, variant: "original" | "recommended", trials=3) -> ReplayResult
```

`ReplayResult` contains:
- per-request `ttft_s`, `output_text`, `prompt_tokens`, and `cached_tokens`
- `metrics_delta`, the change in prefix-cache queries and hits
- `engine_info`, including `block_size` and a chat-template hash

**Contract 3 — `AnalysisResult` (my output → Marc's report).** Define it as a pydantic model with a JSON schema committed to the repo, and version it. It contains:
- **Run metadata:** config, rule set, block size, tokenizer id, CacheLens version, and the labels "simulated" vs "measured."
- **Per-template stats:** request count, prompt tokhed tokens, hit rate, and cached-token share.
- **Misses:** per request, the divergence position and the classified cause with evidence.
- **Recommendations:** per template, the transformation plan, before/after simulated stats, an example prompt diff, and the template diff if one was supplied.
- **Cost estimates:** labeled as estimates.
- **Behavior agreement:** present only when replay ran.

Write a short `docs/specs/contract-analysis-result.md` and ping me so Marc can review it before the report depends on it.

## Work plan

Build in this order. Every step is tests-first: write the failing tests from the acceptance criteria, then implement.

### Step 0 — Shared foundations

**Rendering utility** (`cachelens/render.py`). This turns a `RequestRecord` into exactly the token sequence the engine would cache:
- Apply the model's chat template with Hugging Face `tokenizer.apply_chat_template(messages, tools=tools, tokenize=False, add_generation_prompt=True)`, then tokenize.
- Return token ids plus an offset m from each token back to (message index, role, character span), and mark which spans came from tool schemas.
- The tokenizer id is configurable and must match the replay model; it defaults to whatever the repo's config uses.
- Expose a hash of the chat template so it can be compared with the replay's `engine_info`.
- This is the single rendering path. The simulator and the replay must agree, so coordinate with Marc rather than letting a second one appear.

**Synthetic trace generator** (`cachelens/synth.py`). This produces JSONL logs for a fake app, with ground-truth labels for every injected fault:
- **Faults:**
  - a timestamp or request ID near the top of the system prompt (dynamic field)
  - retrieved documents placed before static instructions (retrieval placement)
  - tools serialized in shuffled order or with shuffled JSON keys (schema ordering)
  - two or three versions of a system prompt in rotation (template variant)
  - a clean baseline with none of these
- **Knobs:** number of requests, templates, fault mix, prompt lengths, and seed.
- **Output:** records matching Contract 1 plus a sidecar labels file.
- This drives the tests, the classifier evaluation, and the demo, so make it good.

**Acceptance:**
- Rendering is stable across runs.
- The offset map round-trips: every token maps to a span, and the spans concatenate back to the rendered text.
- The generator is deterministic per seed, and its labels match what was injected.

### Step 1 — MVP-0, Observe: cache simulator

**Block-matching prefix cache (vLLM-style).** Match vLLM's automatic prefix caching design (https://docs.vllm.ai/en/latest/design/prefix_caching/) and cite it in the code.
- Split each rendered prompt into full blocks of `block_size` tokens. A trailing partial block is never cached.
- Each block's hash chains on its parent block's hash plus its token ids, plus extra keys (at minimum, model id).
- A request's cached tokens equal the number of leading blocks found in the cache times `block_size`.
- After a request is processed, inrt its full blocks.
- Use LRU eviction with a configurable capacity in blocks; the default is effectively unbounded, and configurable capacity enables an eviction-pressure analysis.
- Process requests in timestamp order, falling back to file order.

**Configuration and outputs:**
- `block_size` is configurable and must be overridable from the replay's reported block size, since simulated and measured numbers only line up if they match.
- Rule sets sit behind a small interface (`CacheRuleSet`) so the hosted-API stretch rule sets (explicit breakpoints, minimum prefix lengths) can plug in later. Ship only the vLLM rule set now.
- Per request, record prompt tokens, cached tokens, and hit (cached > 0).

**Template grouping.** Use `template_id` when present. Otherwise infer it:
- Mask volatile spans (ISO timestamps, UUIDs, long digit runs, emails, hex ids) in the system message.
- Combine with the sorted set of tool names and the model.
- Hash the result.
- Document this as a heuristic and expose the inferred grouping in the output.

**Acceptance:**
- Golden tests with hand-computed expectations:
  - two identical prompts → the second hits all full blocks
  - a prompt that diverges at token *k* → cached tokens equal floor(k / block_size) × block_size
  - a shared prefix shorter than one block → 0 cached
  - eviction behaves as LRU at small capacity
- Property tests (hypothesis):
  - cached ≤ prompt tokens, always a multiple of `block_size`
  - reprocessing an identical request immediately hits every full block
- Performance: 10k synthetic requests in under 60 s on a laptop CPU, after the tokenizer is loaded. Report actual timings.
- A CLI command produces an `AnalysisResult` with per-template stats from a JSONL file.

### Step 2 — MVP-1, Diagnose: divergence finder and miss classifier

**Divergence finder.** For each request with uncached full blocks:
- Find the prior request in the same template group with the longest common token prefix. Use a token trie or a bounded window of recent requests, and justice.
- Record the divergence token index.
- Using the offset map, record the message, role, character span, and whether the divergence falls in a tool schema.
- Record the reusable-prefix tokens actually achieved and the "ideal" reuse if the divergent span were moved.

**Miss classifier.** Rules over the divergence evidence, in priority order. Each label carries its evidence (the spans and which rule fired) so the report can show why.

| Label | Rule |
| --- | --- |
| `schema_ordering` | Tool lists or JSON objects are equal after canonicalization (sort by name, sort keys) but differ raw. |
| `dynamic_field` | The divergent span matches a volatile pattern, or varies across nearly every request while the surrounding text is identical. |
| `retrieval_placement` | A large varying span is followed by text that is stable across the group. |
| `template_variant` | The divergence is in static text that is consistent within subgroups of the template. |
| `cold_start` | The first time this prefix was seen. |
| `below_block` | The shared prefix is shorter than one block. |
| `evicted` | The request would have hit with unbounded capacity. |
| `unknown` | None of the above. |

**Classifier evaluation** (`cachelens/eval/classifier.py`):
- Run the classifier on synthetic traces with known labels.
- Report precision, recall, and F1 per class plus a confusion matrix, and commit the results as a markdown table under `docs/eval/`.
- Target ≥ 0.9 precision on the four main causes over the default synthetic mix. If a class falls short, report it honestly rather than tuning to the test set: hold out seeds for evaluation.

**Acceptance:**
- Unit tests per rule.
- The evaluation script runs in CI-friendly time.
- `AnalysisResult` includes misses with causes and evidence.
- The top causes per template are ranked by tokens lost.

### Step 3 — MVP-2, Recommend: restructurer, re-simulation, diff

**Transformation rules.** Each rule applies only when its cause is present:
- `dynamic_field` → move the volatile span out of the sharedx: to the final user turn, or to a trailing context block after static content.
- `retrieval_placement` → move retrieved content after static instructions.
- `schema_ordering` → canonical tool order (by name) and canonical JSON key order.
- `template_variant` → no rewrite. Report the variants and the cost of keeping both, and recommend consolidating.

**Outputs:**
- A machine-readable transformation plan (JSON) and a human-readable one.
- Transformed `RequestRecord`s.
- Re-simulated before/after stats per template.
- A unified diff (`difflib`) of one representative rendered prompt before and after.

**Optional template diff.** If the user supplies a Jinja or prompt-template file:
- Parse it with `jinja2`.
- Locate the variables that render into the divergent spans.
- Emit a proposed reordered template as a diff. Write it to an output file, never over the input.
- If you can't map spans to variables confidently, say so and fall back to the plan.

**Structural invariant** (property test): a transformed t contains the same multiset of content segments as the original; only order and placement change. Name this a structural check in code and docs. It is not evidence of behavioral equivalence, which only Step 4 establishes.

**Cost projection.** Use a YAML pricing table with cached and uncached input-token prices per provider and model, plus a source URL and an as-of date for each entry. The output is labeled "estimated from published pricing."

**Acceptance:**
- On each synthetic fault type, the recommendation raises simulated cached-token share, and tests assert the improvement direction and a minimum magnitude.
- Templates with no faults get no recommendation and no change.
- Template diffs are produced for a sample Jinja file in the test fixtures.

### Step 4 — MVP-3, Verify: behavior agreement (my half of verification)

This step depends on Marc's replay harness. Check its status first; if it isn't ready, build against a fake that implements the replay interface, and say so.

**What to build:**
- Callreplay(..., variant="original")` and `replay(..., variant="recommended")` through the interface.
- Agreement per request:
  - structured outputs (valid JSON) → parsed equality
  - otherwise, normalized-text exact match at temperature 0
- Report the agreement rate per template and overall.
- Put measured cached-token share and TTFT from the replay into `AnalysisResult`, labeled "measured on vLLM CPU." Compare measured against simulated cached tokens, and flag gaps larger than one block per request; a gap usually means the block size or chat template doesn't match.
- Stretch (off by default): an `AgreementJudge` interface for an LLM judge on free-text outputs. Ship only a no-op default implementation.

**Acceptance:**
- Agreement logic is unit-tested against fake replay results.
- The simulated-vs-measured comparison works end to end on the fake.
- A recommendation is reported as a "win" only if agreement passes the configured threshold.

## Engineering rules

- Follow the repo's conventions in `CLAUDE.md`.f none exist, use:
  - Python 3.11+, full type hints, pydantic for contracts, dataclasses internally
  - pytest + hypothesis for tests
  - the repo's existing package manager and CLI framework
- Small modules with docstrings that cite the design source (for example, the vLLM prefix caching doc for the simulator).
- No network access in tests: cache the tokenizer in a fixture, or use a tiny local tokenizer fixture.
- Keep coverage high on the core modules and report it per PR.
- Prefer clarity over cleverness. This code will be read by graders, and the final report explains it.

## Git, PRs, and Linear

- **Branching:** one branch and PR per coherent unit, roughly one per step or sub-step. Keep PRs reviewable, ideally under ~400 changed lines.
- **PR description:**
  - which Linear issue it closes (I'll give you the IDs, or ask me)
  - what changed and why
  - how it was tested
  - anything that touches a contract
- **Commits:** use conventional commit messages.
- **Merging:** don't merge. Marc approves my PRs; CodeRabbit, Semgrep, and the Claude Code review pass run automatically.
- **Evidence for the course:** when a session teaches us something about prompting you (what worked, what you got wrong, what instruction fixed it), append a short note to `docs/REFLECTION.md` under my name. We grade ourselves on this.

## Priorities and deadlines

Today is Oct 24, 2026.

1. **Alpha release, Nov 5 (12 days).** The bar is a working end-to-end demo.
   - Must have: Steps 0–2 working end to end on synthetic traces and at least one real log, producing an `AnalysisResult` that Marc's report can render.
   - Target: Step 3 if time allows.
2. **Final demo and report, Dec 10.** Step 3 complete, Step 4 integrated with the real replay harness, and classifier evaluation results committed.

If something threatens the Nov 5 bar, tell me early with options. Don't silently cut scope.

## When to stop and ask me

- Any change to Contract 1, 2, or 3.
- A design decision with real trade-offs: trie vs. window search, rule priority cflicts, how to treat multi-turn conversations.
- Anything that would need a paid service, a GPU, or a model call.
- Test failures you can't explain, or results that look too good. A suspiciously high classifier score usually means leakage between the synthetic generator and the classifier.

## What to report at the end of each session

- What's done, with PR links.
- Test results and coverage.
- Benchmark timings where relevant.
- Open questions and the next step you recommend.
