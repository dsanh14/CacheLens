# Contract 3: `AnalysisResult` (v0.1.0, draft)

**Status:** draft from the analysis core, **awaiting Marc's review** before the report depends on it.
**Producer:** analysis core (`cachelens analyze`). **Consumer:** the HTML report.
**Source of truth:** `cachelens/result.py`; JSON schema at `schemas/analysis-result.schema.json` (regenerate with `cachelens schema -o schemas/analysis-result.schema.json`). A test fails if the two drift.

## Shape

| Field | What it holds |
| --- | --- |
| `metadata` | CacheLens and schema versions, tokenizer id, chat-template hash, rule set, `block_size`, cache capacity (`null` = unbounded), the full analysis config, request count, unmapped-segment rate, and which provenance labels appear. |
| `overall` | `CacheStats` across all requests. |
| `templates[]` | Per template: id, whether the id was `provided` or `inferred`, `CacheStats`, and `top_causes` ranked by tokens lost. |
| `requests[]` | Per request: processing order, prompt tokens, cached tokens, hit, and `reusable_prefix_tokens`. |
| `misses[]` | Per missed request: tokens lost, the `Divergence` (where its prompt first differs from the closest earlier request in its template), and the classified `cause` with `Evidence`. |

`CacheStats` = request count, prompt tokens, cached tokens, hit count (cached > 0), hit rate, cached-token share.

## Rules for consumers

- **Provenance.** Every model holding token counts or rates has `provenance`: `simulated` (the cache simulator), `measured` (only from the vLLM replay), or `estimated` (cost from published pricing). Render the label next to the number. Structural models (`RunMetadata`, `Divergence`, `EvidenceSpan`) hold configuration or positions, not measurements.
- **Character offsets** (`Divergence.char_index`, `EvidenceSpan.char_start/char_end`) are positions in that request's *rendered* prompt (after the chat template), not in the raw messages.
- **Miss definition.** A request is a miss when `cached_tokens < reusable_prefix_tokens`, where `reusable_prefix_tokens` is the number of full-block tokens before the final message. Divergence inside the final user turn is expected and is not a miss.
- **Cause labels:** `schema_ordering`, `dynamic_field`, `retrieval_placement`, `template_variant`, `cold_start`, `below_block`, `evicted`, `unknown`. `Evidence.rule` names the rule that fired; `spans` and `facts` say why.
- **Unknown fields are rejected** (`extra="forbid"`), so a schema change is always a version bump.
- **Version.** `schema_version` must be exactly `0.1.0`; a payload claiming any other version is rejected.
- **Bounds.** In `CacheStats`, counts are ≥ 0 and `hit_rate` and `cached_token_share` are between 0 and 1 (both in the JSON schema). `hit_count ≤ request_count` and `cached_tokens ≤ prompt_tokens` are enforced by the pydantic model only, because JSON Schema can't express cross-field rules; a consumer validating with the schema alone won't catch those two.
- **Ordering.** `top_causes` is sorted by `tokens_lost`, descending. The example fixture follows this, and a test checks it.

## Reserved for later versions

These sections from the plan are not in v0.1.0; each lands as a minor version with its own review:

- `recommendations` (Step 3): per-template plan, before/after simulated stats, prompt diff, optional template diff.
- `cost_estimates` (Step 3): `provenance: estimated`, with pricing source and as-of date.
- `behavior_agreement` and measured stats (Step 4): present only when the replay ran. The library's `AgreementReport` labels its numbers `measured` or `fixture`, but this contract's `Provenance` is only `simulated`, `measured` or `estimated`. When the report joins the contract, decide how `fixture` is carried (a separate label, or the report is omitted for fixture replays) so that fixture output is never shown as measured. Its `overall_rate` is `null` when no requests were replayed.

## Versioning

Semver on `schema_version`. Additive optional fields → minor; anything else → major. Every change needs sign-off from Diego and Marc and a note here.
