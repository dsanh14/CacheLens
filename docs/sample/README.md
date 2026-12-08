# Public sample report (CAC-37)

[Landing page](https://dsanh14.github.io/CacheLens/) ·
[Report](https://dsanh14.github.io/CacheLens/report.html)

Deployment is pending the first merged workflow run. This folder contains only
public synthetic data:24 requests,3 templates,seed7. `result.json` is a saved
Contract-3 analysis; its counts/rates are simulated. Prices are estimates from
the bundled table's Oct28,2026 source. No measured performance or behavior win
is claimed. The generated HTML is a snapshot, not a separately maintained UI.

## Reproduce

From a checkout containing the sample, run into a fresh directory (requires
the Qwen tokenizer cached locally or network for its first download):

```sh
mkdir -p data/public-sample
uv run cachelens synth -o data/public-sample/trace.jsonl -n 24 -t 3 --seed 7
uv run cachelens analyze data/public-sample/trace.jsonl -o data/public-sample/result.json --price openai/gpt-5-mini
uv run cachelens report data/public-sample/result.json -o data/public-sample/report.html
```

The sample was generated from CAC-36-first-release at e7a32cc, using its existing
renderer and cached Qwen tokenizer. Input trace and saved analysis are retained
here; source schema0.3.0, block size16, capacityunbounded. Regenerate the HTML with
`uv run cachelens report docs/sample/result.json -o NEW_REPORT.html`.

## Enable and deploy (repository admin)

1. In repository **Settings → Pages**, choose **GitHub Actions** as the source.
2. Review/merge the sample PR after its parent release-preparation PR. The Pages
   workflow deploys on relevant pushes to `main`; alternatively run **Sample
   report → Run workflow → main** after enabling Pages.
3. Check the deployment URL and README links anonymously. Mark CAC-37 Done only
   when the public report actually loads.

The workflow uploads only `docs/sample/`, runs only on `main`, and uses the
`github-pages` environment. It adds no build/runtime dependency. If the report
renderer changes, regenerate this static sample in a new PR.
