# Request: show `verification` in the HTML report

**From:** Diego (CAC-52) · **To:** Marc (owner of `cachelens/report.py` and its templates)

**What:** when `AnalysisResult.verification` is not `null` (Contract 3 v0.3.0, #45), render a "Verification" section. When it is `null`, render nothing, or one line saying the result was not verified.

**Why:** the report is where graders and users read the numbers. Without this section the measured cache reuse, TTFT and behavior agreement exist only in the JSON and the CLI output. The Dec 10 demo needs them on screen.

**Proposed content:**

| Block | Fields | Label to show |
| --- | --- | --- |
| Header | `engine.tokenizer_id`, `engine.revision`, `engine.block_size`, `trials` | "measured on vLLM CPU" |
| Before / after | `original.stats` and `recommended.stats` (`cached_token_share`, `hit_rate`), `ttft_median_s` for both | measured |
| Agreement | `agreement.overall_rate`, `threshold`, `judge`; per template `agreed` / `request_count`, cached tokens for both variants, `win` | measured |
| Simulation gap | per variant: `simulated.cached_token_share` next to the measured share, the number of `flagged_request_ids` and of `prompt_mismatch_request_ids`, and the ids | simulated next to measured |

**Rules the section must follow (from the contract):**

- Never show a `win` without its agreement rate and threshold next to it.
- TTFT is wall-clock time on a shared CPU runner. Show it with `trials`, not as a benchmark.
- `overall_rate` can be `null`.
- Ids and other strings are untrusted text, like the rest of the report.

**Fixture:** `tests/fixtures/analysis-result.verified.example.json` is a valid verified result. `tests/fixtures/analysis-result.example.json` stays unverified.

**Also yours, small:** `docs/specs/html-report.md` and `prompts/reporting-v1.md` still say schema 0.2.0.
