# CacheLens: current working technical spec

**Provenance:** reconstructed on Oct 27, 2026 from the checked-in
[agent conventions](../CLAUDE.md), [analysis prompt](../prompts/analysis-core-v1.md),
[backlog](backlog.md), contracts, and implementation. **The original Oct 15
submitted spec is not available in this checkout or CAC-12's attachments.**
This working document restores current contributor context; it must not be
presented as the historical submission. Recovering that original remains open.

## Pipeline and current implementation

1. `records.py`: frozen Contract-1 `RequestRecord`, JSONL loading/writing,
   duplicate-ID rejection, and order preservation.
2. `render.py`: one tokenizer/chat-template path producing text, token IDs,
   offset mappings, and the chat-template hash. Unlocatable spans are reported.
3. `simulator.py`: full-block chained hashes, configurable block size, optional
   LRU capacity, and recomputation of the final token. Simulated reuse is not
   an engine measurement.
4. `grouping.py`: supplied template IDs or inferred groups with volatile spans
   masked. `divergence.py` locates the shared-prefix boundary and evidence.
5. `classify.py`: ordered rules for schema ordering, dynamic fields, retrieval
   placement, template variants, cold starts, below-block prefixes, eviction,
   and unknown causes. Evidence and lost-token totals accompany labels.
6. `analyze.py` orchestrates the pipeline; `result.py` defines Contract 3.
   `cli.py` exposes `synth`, `analyze`, and `schema`; these are implemented.

The current output covers per-template/overall simulated statistics and misses.
The renderer defaults to the Qwen2.5-0.5B-Instruct tokenizer; users can select
another tokenizer and must match the serving model when comparing results.
The simulator defaults to block size 16; replay comparisons must use the
actual engine block size and the same tokenizer/template.

## Planned additions

- Lossless adapters for external log formats beyond Contract-1 JSONL.
- A static HTML report consuming `AnalysisResult`.
- A restructurer emitting plans and diffs, re-simulation, and published-price
  cost projections. Template rewrites remain proposals, never in-place edits.
- Optional CPU replay returning per-request output, prompt/cached tokens, TTFT,
  metrics deltas, and engine identity. CAC-11 owns the proposed Contract-2
  boundary; CAC-31 owns the real adapter. Verify compares normalized outputs
  or parsed JSON and checks measured versus simulated reuse.

These features are not implied to exist merely because their tickets or
interface proposals exist. See the backlog for their specific acceptance.

## Interfaces and invariants

- [Contract 1](specs/contract-request-record.md): input order and whitespace
  carry diagnostic information; never normalize/sort them on ingestion.
- Contract 2: `replay(requests, engine, variant, trials=3) -> ReplayResult`,
  proposed in CAC-11; not frozen until both teammates sign off.
- [Contract 3](specs/contract-analysis-result.md): versioned Pydantic models
  and committed JSON schema; schema drift is checked by tests.
- One rendering path, seeded deterministic analysis, explicit provenance,
  no source rewriting, and no model/network access in unit tests.
- Python supports >=3.11; development is pinned to 3.12. Existing dependencies
  and their approved uses are listed in [dependencies](specs/dependencies.md).

## Evidence and limits

Use the existing offline suite and Ruff commands in the README. Held-out
synthetic classifier scores, real-log observations, and the local speed
benchmark are recorded under [eval](eval/classifier.md),
[real-log evaluation](eval/real-log.md), and [benchmark](eval/benchmark.md).
Synthetic accuracy is not real-world accuracy; see [known limits](specs/known-limits.md).
Runtime verification requires actual engine measurements, not fake replay data.
