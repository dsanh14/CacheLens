# Five-minute presentation and demo draft (CAC-44)

Open [slides.html](slides.html) locally in a browser, enter full screen, and use
PageDown/PageUp. On narrow or short screens, slides grow and scroll normally;
use1280×720or larger for one slide per viewport. [slides.pdf](slides.pdf) is the six-slide print/export version;
it prints portable relative filenames instead of machine-specific clickable links.
[backup.mp4](backup.mp4) is a **75-second silent visual fallback** made from the
saved slide/report outputs below, not a new live engine run or an oral rehearsal.
The earlier Nov7 alpha recording remains under `docs/alpha/`.

## Before the session

- Both authors review these proposed notes, verify contribution statements and
  the course rubric, and rehearse once with a timer. No rehearsal is claimed yet.
- Keep a checkout with the reviewed report PR54 (or merged main), `uv sync` done,
  and Qwen/Qwen2.5-0.5B-Instruct cached. Run the commands once before presenting.
- Have these files locally: slides/PDF, backup MP4, and the two evidence reports.
  They have no CDN/JS/font dependency. Avoid relying on a download or live Docker
  restart during the five-minute presentation.
- Real-log evaluation is precomputed: showing the saved result is appropriate,
  but call it simulated. The measured fixture is from saved run46349345192.

## Five-minute speaking plan

| Time | Slide/action | Proposed speaker notes |
| --- | --- | --- |
| 0:00–0:35 | 1 · Problem | Repeated prompts can lose cached prefixes because a timestamp or retrieved text changes near the start. A request can still count as a cache hit while reusing very little. CacheLens makes that loss inspectable and proposes a safer structure. The claim is not that every rewrite is good: we separate simulated reuse from measured behavior. |
| 0:35–1:15 | 2 · Pipeline | We ingest request records without changing ordering, render with the tokenizer and chat template, simulate full cache blocks, locate divergence and classify it with excerpts. A recommendation is a plan or new-file diff, not an overwrite. The optional replay checks answers and measured cache use. Saved JSON lets the report work offline. |
| 1:15–2:15 | 3 · Synthetic demo | This small seed7 trace has24requests in3templates. Run or open its saved report. Cached-token share increases from30.9% to77.5% in the simulator. Show one recommendation and its excerpt/diff. The cost row is a dated pricing scenario. These are synthetic prompts, so this demonstrates the pipeline, not a production win or equivalent outputs. |
| 2:15–3:10 | 4 · Measured check | Open the saved measured report. On six synthetic requests the real CPU engine reused640of959tokens after the recommendation, versus zero originally. The observed median TTFT decreased from0.64s to0.20s in two trials. But only4of6answers agreed, below95%, so the product correctly saysNo win. Cache savings alone are insufficient. |
| 3:10–4:05 | 5 · Real-data result | Our100SWE-smithtrajectories contain3,046requests. Simulated cache share is already95.5%. The possible moves target assistant-turn history, which the system refuses to rewrite, so no step applies. TTFT/agreement on this log remain unmeasured; only35requests fit the current CPU prompt budget. Show this as a useful negative result, not an invented improvement. |
| 4:05–5:00 | 6 · QA and close | The reviewed report branch has710passingoffline tests and99%Pythoncoverage. Those do not replace real artifact checks: wheel installation and390pxbrowser checks found gaps beyond unit tests. Synthetic classifier perfection is not real-world accuracy. The next experiment needs a small real log with a fixable fault and held-out human labels. Close with the distinction between structural gains and preserved behavior. |

These are timing targets, not a completed five-minute rehearsal. Adapt the words
to your speaking rate; keep the saved-output fallback ready if a command is slow.

## Live commands (short synthetic run)

Use a fresh output folder because existing outputs are protected. Analysis uses
cached tokenizer files with `HF_HUB_OFFLINE=1`; if unavailable, use the saved report.

```sh
(
  set -e
  demo_dir="$(mktemp -d)"
  uv run cachelens synth -o "$demo_dir/trace.jsonl" -n 24 -t 3 --seed 7
  HF_HUB_OFFLINE=1 uv run cachelens analyze "$demo_dir/trace.jsonl" -o "$demo_dir/result.json" --price openai/gpt-5-mini
  uv run cachelens report "$demo_dir/result.json" -o "$demo_dir/report.html"
  printf '%s\n' "$demo_dir/report.html"
)
```

The final line prints the report path; open it in your browser. Each run gets
a new temporary directory, so preflight cannot overwrite the live output. The retained [synthetic trace](evidence/synthetic-trace.jsonl),
[analysis JSON](evidence/synthetic-result.json) and
[HTML report](evidence/synthetic-report.html) are an offline fallback.
The trace uses the real Qwen tokenizer, blocksize16, unbounded cache, seed7.

## Measured evidence and what not to claim

[verified.json](evidence/verified.json) was downloaded unchanged from artifact
15346191757 of [run46349345192](https://github.com/dsanh14/CacheLens/actions/runs/46349345192).
SHA256: `edf36eaf1564d3e05a5059877716c7ab80628bdfc098a8a43742782d309ab457`.
[Its HTML report](evidence/verified-report.html) is rendered by the reviewed
report branch. It is a measured replay of a **synthetic** fixture, not real traffic.
The2-trial shared-CPU TTFT is directional evidence for this run, not a general
latency benchmark. Agreement4/6fails the0.95threshold, so do not call it a win.

The [real-traffic evaluation](../eval/real-traffic.md) separately records all five
metrics, including unavailable measurements. Original workload targets, real
classification accuracy, live Pages/PyPI deployment, final author approval and
course submission are not established by this presentation pack.

## Backup video provenance

The silent video uses six12.5-second viewport captures: title, synthetic overview,
synthetic recommendations, measured before/after, measured agreement, and the
real-data limitations slide. Report frames are labeled saved artifacts and
reference the original source run; no footage is presented as a new engine run.
It was assembled with ffmpeg from actual headless-Chrome captures. The local
reports, slides and PDF are independent fallbacks if a media player is unavailable.
