# Offline HTML report

`cachelens report RESULT_JSON -o REPORT_HTML` renders a saved Contract-3
`AnalysisResult` (schema 0.3.0) as one offline HTML file. Jinja2 is already a
runtime dependency; the packaged template includes its own CSS and requires
no JavaScript, CDN, tokenizer download or model call.

Overview and per-template tables retain the source's counts, rates, cause
order and provenance. Every statistics block carries its own label; a report
never upgrades simulated values to measured ones. Missing templates have an
explicit empty state. Configuration is shown separately from measurements. The unmapped-segment
rate is labeled as a rendering diagnostic, not attributed to cache simulation
or published pricing.

Input JSON is validated before creating output. Output must be a new file:
existing reports, input aliases (including symlinks/hardlinks), and bundled
resources are protected by exclusive creation. `--force` replaces an existing
report via a fresh private sibling file and keeps its permissions, so a failed
write keeps the previous report; it still refuses input aliases. `-o -` is a
file named `-`, not stdout. Expected
validation and I/O errors exit nonzero; a newly created partial output is
removed on write failure. Integer token counts use thousands separators.
All input text is autoescaped, including identifiers and template-like text.

The [layout mock](../design/report-mock.html) and its
[browser capture](../design/report-mock.png) were retained before implementation.
It uses illustrative committed-fixture values. It was prepared locally because
Claude Design/v0 tools were unavailable; no external design-tool use is claimed.

## Miss evidence (CAC-25)

Every saved miss has a collapsible detail with its own provenance and request/
template ID, cached/reusable/lost tokens, classifier rule/explanation/facts and
recorded evidence excerpts. Reference request and token/character offsets are
shown when available; null divergence is explicitly unavailable. Positions are
zero-based offsets in that request's rendered prompt, not its raw messages.
Span ranges are half-open [start,end), and retain the span's own request ID.
No full prompt is reconstructed from an excerpt. Empty evidence is disclosed.

Print styles expose collapsed detail content in browsers supporting
[`::details-content`](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Selectors/::details-content).
Verified with Chrome156 PDF output. Expand details before printing in older
browsers that do not support this selector.

## Recommendations and estimates (CAC-30)

The report displays each template's ordered plan, with each step labeled
"Applied in simulation" or "Not applied". Before/after counts and shares come
from the saved result; absent after values and missing prompt diffs are explicit.
Unified diffs are escaped text and preserve their original line breaks.

Overall before/after statistics retain their separate provenance. A projection
is not a measured improvement or proof of behavior agreement. Optional input
costs are labeled "estimated from published pricing", retain the source/date/rates,
and price all requests at one selected rate. They use simulated reuse and exclude
cache-write charges; the report describes a scenario, not a provider bill.

## Verification (CAC-49)

Answers the [report request](../requests/report-verify-section.md). When
`verification` is null, the Verification section is one line saying the result
was not verified and how to run `cachelens verify`; it shows no measured value.

When present, the section is labeled "measured on vLLM CPU" and shows the
engine's tokenizer, revision, block size and trials per variant. It shows both
variants' measured cached-token share, hit rate and median TTFT. TTFT
is the median across requests of each request's median wall-clock time over
the trials on a shared CPU runner, not a benchmark.

Agreement shows the overall rate ("not available" when null), threshold and
judge. Each template's row puts its verdict ("Win" or "No win") in the same cell
as its agreement rate and the threshold, so a win never appears without them,
and its cached tokens original → recommended. The verdict is the second column
so it stays visible without scrolling on a phone. Template and overall rates
also say "below threshold" or "meets threshold" using unrounded values; rounded
percentages cannot hide why a template did not win.

The simulation gap lists, per variant, the simulated share next to the measured
one with their own labels, then the number and ids of flagged and
prompt-mismatch requests. Flags compare per-request cached-token counts with
one block of slack, not the aggregate shares. Ids are autoescaped like all other input text.
