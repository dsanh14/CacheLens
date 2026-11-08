# Contract 3: `AnalysisResult` (v0.2.0, draft)

**Status:** v0.2.0 proposed by Diego on 2026-10-28 and signed off by Marc in his review on #23 (see [Changes](#changes)). No separate sign-off was recorded for v0.1.0; the v0.2.0 sign-off covers the whole shape.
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
| `recommendations[]` | *(v0.2.0, may be empty)* Per template with something to fix: ordered `steps` (`PlanStep`), `before` and `after` `CacheStats`, and an example request with a unified `prompt_diff` of its rendered prompt. |
| `overall_after` | *(v0.2.0, may be `null`)* `CacheStats` across all requests, re-simulated with every applied step. |
| `cost_estimate` | *(v0.2.0, may be `null`)* Input-token cost before and after at one provider's published prices, with the pricing source and as-of date. |

`CacheStats` = request count, prompt tokens, cached tokens, hit count (cached > 0), hit rate, cached-token share.

`PlanStep` = `rule`, the miss `cause` it addresses, `applied`, the `message_index` it changes (`null` for tool steps), and a human-readable `detail`. For a note that stands for several messages of conversation history, `message_index` is the lowest message it covers; the rest are named in `detail`. Rules:

| `rule` | Addresses | Applied in re-simulation? |
| --- | --- | --- |
| `move_dynamic_field_late` | `dynamic_field` | yes |
| `move_retrieved_content_late` | `retrieval_placement` | yes |
| `canonical_tool_order` | `schema_ordering` | yes |
| `consolidate_template_variants` | `template_variant` | no: advice only, because consolidating changes content |

## Rules for consumers

- **Provenance.** Every model holding token counts or rates has `provenance`: `simulated` (the cache simulator), `measured` (only from the vLLM replay), or `estimated` (cost from published pricing). Render the label next to the number. Structural models (`RunMetadata`, `Divergence`, `EvidenceSpan`) hold configuration or positions, not measurements.
- **Character offsets** (`Divergence.char_index`, `EvidenceSpan.char_start/char_end`) are positions in that request's *rendered* prompt (after the chat template), not in the raw messages.
- **Miss definition.** A request is a miss when `cached_tokens < reusable_prefix_tokens`, where `reusable_prefix_tokens` is the number of full-block tokens before the final message. Divergence inside the final user turn is expected and is not a miss.
- **Cause labels:** `schema_ordering`, `dynamic_field`, `retrieval_placement`, `template_variant`, `cold_start`, `below_block`, `evicted`, `unknown`. `Evidence.rule` names the rule that fired; `spans` and `facts` say why.
- **Unknown fields are rejected** (`extra="forbid"`), so a schema change is always a version bump.
- **Version.** `schema_version` must be exactly `0.2.0`; a payload claiming any other version is rejected.
- **Bounds.** In `CacheStats`, counts are ≥ 0 and `hit_rate` and `cached_token_share` are between 0 and 1 (both in the JSON schema). `hit_count ≤ request_count` and `cached_tokens ≤ prompt_tokens` are enforced by the pydantic model only, because JSON Schema can't express cross-field rules; a consumer validating with the schema alone won't catch those two.
- **Ordering.** `top_causes` is sorted by `tokens_lost`, descending. The example fixture follows this, and a test checks it.
- **Recommendations are plans, not rewrites.** `after` and `prompt_diff` come from re-simulating restructured copies of the logged requests. CacheLens never writes over the user's code or templates. `after` is `null` when no step is applied. Every `recommendations[].template_id` names an entry in `templates[]` and appears once, and `example_request_id` names an entry in `requests[]`. A `PlanStep` must match its rule: `move_dynamic_field_late` addresses `dynamic_field`, `move_retrieved_content_late` addresses `retrieval_placement`, `canonical_tool_order` addresses `schema_ordering` and has no `message_index`, and `consolidate_template_variants` addresses `template_variant` and is never `applied`. `before`, `after` and `overall_after` must be labeled `simulated`. `after` is present exactly when a step is applied, `overall_after` exactly when some recommendation applies a step, and `example_request_id` names a request of the recommendation's own template.
- **Structural, not behavioral.** A recommendation keeps the prompt's content and moves it; a property test (`tests/test_resimulate.py`) checks that every restructured request keeps its roles, non-blank lines, and tools. That's a structural check only. Whether the model still answers the same way is measured only by the Verify agreement check.
- **Cost labels.** `cost_estimate.provenance` is always `estimated`; render it as "estimated from published pricing". Costs cover prompt (input) tokens only, since caching doesn't change output tokens. The cached-token counts behind them follow the simulated vLLM rules, not the provider's own caching rules (minimum prefix lengths, explicit breakpoints), so the estimate shows the size of the saving, not a quote. One `pricing_key` prices every request in the log at the same rate, whatever its model, so the figure is a scenario at the selected rate, not a per-model bill. It also has no cache-write price: providers that charge a premium to write a cache entry would show a smaller saving than `input_cost_after_usd` does. `input_cost_after_usd` is `null` exactly when `overall_after` is `null`. When `cost_estimate` is present, `metadata.provenance` includes `estimated`.

## Reserved for later versions

These sections from the plan are not in v0.2.0; each lands as a minor version with its own review:

- The optional Jinja template diff (CAC-28).
- `behavior_agreement` and measured stats (Step 4): present only when the replay ran. The agreement check (CAC-32) ships first as a library result; it joins this contract once Verify runs end to end and its shape is settled. The library's `AgreementReport` labels its numbers `measured` or `fixture`, but this contract's `Provenance` is only `simulated`, `measured` or `estimated`. When the report joins the contract, decide how `fixture` is carried (a separate label, or the report is omitted for fixture replays) so that fixture output is never shown as measured. Its `overall_rate` is `null` when no requests were replayed.

## Versioning

Semver on `schema_version`. Additive optional fields → minor; anything else → major. Every change needs sign-off from Diego and Marc and a note here.

## Changes

| Version | Date | Change | Sign-off |
| --- | --- | --- | --- |
| 0.1.0 | 2026-10-24 | First draft (CAC-46). | Diego; covered by the v0.2.0 sign-off |
| 0.2.0 | 2026-10-28 | Adds optional `recommendations[]` (`Recommendation`, `PlanStep`), `overall_after`, and `cost_estimate` (`CostEstimate`) for the restructurer (CAC-26), re-simulation (CAC-27) and cost projection (CAC-29). Every v0.1.0 field is unchanged and the new fields default to empty or `null`, so a v0.1.0 result's data is valid in v0.2.0. The version check is exact, so a v0.1.0 payload is still rejected until its `schema_version` is updated. | Diego; Marc (approved on #23) |
