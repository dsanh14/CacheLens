# vLLM CPU verification gate (CAC-18)

**Capability: PASS, measured on vLLM CPU, Oct 27, 2026.** The actual hosted
[run 40611453722](https://github.com/dsanh14/CacheLens/actions/runs/40611453722)
passed all four cases. **Decision: keep vLLM CPU; no fallback is needed.**
Measured values and limits are recorded in [the evaluation](../eval/verify-gate.md).

**Current fixture verified:** the 65-token shared prefix reused 64 tokens;
the below-block control reused zero. The earlier cold timeout and workload
correction are documented below; timings remain dependent on the runner.

This Mac has no Docker runtime; the separate GitHub Linux workflow supplies
the actual CPU environment. It runs when the gate changes in a PR, on manual
workflow dispatch, and nightly at 09:17 UTC on `main`. The nightly gate and
fixture replay are regression checks, not a latency benchmark; full verify
remains manual.

## Pinned environment

- Official `vllm/vllm-openai-cpu:v0.32.0-x86_64`, pinned to
  `sha256:827ef38187f9b52f2bb838695ef815ec5b65f4bf3e4c061b002b2b0a19cb0701`.
- Public `Qwen/Qwen2.5-0.5B-Instruct`, revision
  `7ae557604adf67be50417f59c2c2f167def9a775`.
- CPU only, float32, 1 GiB KV cache, max model length 1024, block size **32**.
- Runner: Ubuntu 24.04; hardware flags and server logs are retained.

The [official CPU installation guide](https://docs.vllm.ai/en/v0.32.0/getting_started/installation/cpu/)
describes the published CPU images. The pinned
[metrics implementation](https://github.com/vllm-project/vllm/blob/v0.32.0/vllm/v1/metrics/loggers.py)
defines prefix queries and hits in **tokens**, not requests or blocks. The
Prometheus samples may end in `_total`; the probe handles that suffix.

## Probe and pass criteria

Use known raw token IDs to isolate cache behavior from rendering. This gate
does not replace the single application rendering path or the CAC-31 harness.
Requests are sequential; generation is one token at temperature 0, ignoring
EOS. No health/readiness request populates the evaluated prefixes.

| Case | Input | Expected hit-counter increase |
| --- | --- | --- |
| Cold long | 65 copies of token 42, suffix 43 | 0 |
| Shared long | Same 65-token prefix, suffix 44 | 64 |
| Cold short | 30 copies of token 46, suffix 47 | 0 |
| Shared short | Same 30-token prefix, suffix 48 | 0 |

The long case demonstrates full-block rounding; the short case demonstrates
that a partial block is not reusable. Each request must increment query tokens
by its prompt length and the engine TTFT histogram count by one. Client TTFT
is measured to the first nonempty SSE text, in seconds. Raw before/after
metrics retain the engine TTFT histogram too. Metric publication is polled for
up to 30 seconds; absent metrics, resets, or nonfinite values cannot pass.
Streamed completions use a 300-second socket timeout. The CI job allows 45 minutes for PR/nightly runs and 75 for manual dispatch;
timeout errors still produce no cache verdict.

## Reproduce and inspect

Use the Docker command and readiness loop in
[the workflow](../../.github/workflows/verify-gate.yml), then run:

```sh
uv run python -m scripts.verify_gate --block-size 32 --output gate-artifacts/gate-result.json
```

The `vllm-cpu-gate` workflow artifact retains the JSON result, raw metrics,
CPU description, and server log for 30 days. The JSON records the image/model
identity, configured block size, per-case observed deltas, client TTFT, and
`pass`, `fail`, or `error`. A pass retains vLLM CPU. A measured capability
failure selects **llama.cpp** as the next fallback investigation. A startup,
runner, or transport error leaves the backend choice undecided; it must not be
reported as evidence that vLLM caching fails. No fallback is implemented here.

The measured query deltas were **66/66/31/31** tokens; hit deltas were
**0/64/0/0**. Engine TTFT histogram counts increased by one for each request.
Raw metrics were checked against the JSON result. This proves the pinned CPU
configuration's required observability and block behavior; it is not a
multi-trial latency benchmark or a test of recommendation equivalence.

## Initial startup correction

[Run 40609478127](https://github.com/dsanh14/CacheLens/actions/runs/40609478127)
reached the real CPU engine but rejected block size 16:
`No common block size for 16 (CPU_ATTN: [MultipleOf(32)])`.
The workflow/probe now request 32, matching the pinned backend's supported
kernel alignment. This failed startup is not a prefix-cache capability verdict.
Future simulator comparisons must use the replay's actual block size rather
than assuming the simulator default of 16.

## Cold-request workload correction

[Run 40610651457](https://github.com/dsanh14/CacheLens/actions/runs/40610651457)
started the same engine successfully but exceeded the 120-second request
timeout before completing any case. It correctly recorded `error`, no measured
provenance, and no new backend verdict. The runner had two vCPUs with one
selected physical core. Earlier long-prompt TTFT was 61.6/50.0 seconds, so this
16-block workload was unnecessarily expensive for a capability check.

The current 65-token prefix covers **two complete 32-token blocks plus one
partial-block token**; expected reuse is 64. That workload change preserved the multi-block and rounding checks and the
separate below-block control, retaining the original timeout at that stage.


## Request timeout budget — Oct 28, 2026

[Run 40629651137](https://github.com/dsanh14/CacheLens/actions/runs/40629651137)
timed out on its first streamed request after the engine started and accepted
the request. No completed measurement was recorded. At Marc's request, increase
the inference socket timeout from 120 to 300 seconds to allow more time on the
shared CPU runner. Metrics polling, model/image pins, expected cache deltas,
error classification and the then-25-minute CI limit were unchanged by that correction.
This budget increase does not establish the cause of the worker stall or stable
latency; another timeout must still be reported as an error.

## Replay step (CAC-31)

After the gate, the same job replays `tests/fixtures/replay-trace.jsonl` through
`cachelens.vllm.VllmEngine` for two trials and uploads `replay-result.json`: the
Contract-2 result plus every trial's raw rows and the counter names/unit. Each
trial runs `docker restart` and waits for `/health`, warms up with a prompt
shorter than one block, then replays the rendered token ids in order. The two
requests share 37 rendered tokens, so the second should reuse 32 in every trial;
the step fails unless every trial caches the same tokens and the second request
reuses at least one block. The tokenizer revision is not yet pinned
([request](../requests/renderer-revision.md)).
The job limit rises from 25 to 45 minutes to cover the restarts; the gate's
own pass criteria are unchanged.

## Verify step (CAC-49)

A manual run (`workflow_dispatch`) also runs `cachelens verify` after the
replay step, on the same engine, and adds `verified.json` (the `AnalysisResult`
with its `verification` block) and `verify-evidence.json` (every trial's raw
measurements) to the `vllm-cpu-gate` artifact. Pull-request runs skip it.
This answers the [workflow request](../requests/verify-workflow.md).

```sh
gh workflow run verify-gate.yml --ref <branch> -f trace=tests/fixtures/verify-trace.jsonl -f trials=2
```

Inputs: `trace` (a Contract-1 log in the repo, default
`tests/fixtures/verify-trace.jsonl`) and `trials` (replays per variant, default
2). The step passes the gate's pins: tokenizer `Qwen/Qwen2.5-0.5B-Instruct` at
revision `7ae5576`, block size 32. The command restarts `cachelens-gate` before
every trial, so a run is 2 × `trials` restarts; a dispatch's job limit is 75
minutes instead of 45. The step fails when no recommendation applies a step,
when the engine differs from the analysis, or when the replay fails; the
command writes nothing then. It runs only after the gate and the replay pass.
Keep the trace small: the engine's max model length is 1,024 tokens and
`verify` asks for 32 generated tokens per request.

### First run — Nov 29, 2026

[Run 46349345192](https://github.com/dsanh14/CacheLens/actions/runs/46349345192),
dispatched on this branch with the defaults (`verify-trace.jsonl`, 2 trials).
Verify took 251 seconds of the 11-minute job. All numbers are **measured on
vLLM CPU** unless labeled simulated.

| Metric | Original | Recommended |
| --- | --- | --- |
| Cached tokens | 0 / 959 (0.0%) | 640 / 959 (66.7%) |
| Hit rate | 0 / 6 | 5 / 6 |
| Median TTFT (2 trials, shared runner) | 0.64 s | 0.20 s |
| Simulated cached tokens | 0 / 959 | 640 / 959 |
| Requests flagged by the simulation gap | 0 | 0 |

Behavior agreement was 4 of 6 (0.67) against a 0.95 threshold, so
`harbor-support` is **not a win**. Each variant's output was identical across
both trials, so the two disagreements come from the reordered prompt, not from
run-to-run noise. One is a paraphrase ("typically takes" became "takes"); the
other changes the answer about gift cards. The cache gain is real; the
recommendation still changes behavior on this model.

## Nightly run (CAC-34)

The workflow also runs every night at 09:17 UTC on `main`: the gate and the
`replay-trace.jsonl` replay, with the 45-minute limit. It skips the verify
step, which stays manual to bound nightly runtime: a verify run adds
2 × `trials` engine restarts. Completed measurement steps write
`gate-result.json` and `replay-result.json`; diagnostics and available results
are uploaded to that run's `vllm-cpu-gate` artifact for 30 days even on failure.
If the gate fails, the fixture replay is skipped and `replay-result.json` is
absent; a failure must not be read as a complete replay. GitHub emails a failed
scheduled run to the person who last changed the `cron` line.

Scheduled, manual and pull-request runs use separate concurrency groups, so a
nightly run can't cancel a manual verify run on `main`, or the reverse.
