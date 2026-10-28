# vLLM CPU gate: measured results

**PASS — Oct 27, 2026 (Pacific).**
[Hosted run 40609979260](https://github.com/dsanh14/CacheLens/actions/runs/40609979260)
tested commit `631f4f2bfce13a8c6ea272c705418b1104059296`.
The [gate spec](../specs/verify-gate.md) records the immutable image/model pins
and reproduction workflow. This is measured engine evidence, not a replay fake.

Configuration: vLLM **0.32.0 CPU**, Qwen2.5-0.5B-Instruct, float32, **32-token
blocks**, 1 GiB KV cache, max length 1024, one sequential request at a time.
Engine seed **0**, temperature **0**, one generated token, fixed raw token-ID
prompts. No random trace generator, GPU, paid model API, or app chat rendering.

| Case | Prompt tokens / query delta | Hit delta (tokens) | Client TTFT (s) | Engine TTFT (s) |
| --- | --- | --- | --- | --- |
| Cold long | 514 / 514 | 0 | 61.613 | 61.603 |
| Shared 513-token prefix | 514 / 514 | 512 | 49.985 | 49.981 |
| Cold short | 31 / 31 | 0 | 0.188 | 0.186 |
| Shared 30-token prefix | 31 / 31 | 0 | 0.183 | 0.181 |

Query/hit values are before/after differences of the exported counters in
tokens. Engine TTFT is the difference of the histogram sum; its count increased
by exactly one per request. Client TTFT is wall time to the first nonempty SSE
text. Raw before/after samples independently matched every JSON case.

The `vllm-cpu-gate` artifact contains the JSON, raw Prometheus samples, CPU
description, and server log (30-day retention). These rounded tables preserve
the measured outcome after the hosted artifact expires; download the artifact
within that window for the complete raw record.

**Decision:** retain vLLM CPU for Verify and use the actual **32-token** block
size in comparisons. No SGLang/llama.cpp fallback is needed for this pinned
configuration. The initial 16-token startup failed because CPU_ATTN requires
multiples of 32; it was a configuration error, not a cache capability failure.

This is a single capability run without warmup or repeated timing trials.
The large long-prompt timings are recorded as observed; they are not a stable
speedup estimate. The gate proves counter/TTFT exposure and full-block reuse,
not real-traffic recommendation quality or output equivalence. CAC-31 still
needs the repeated-trial replay harness and renderer/engine identity checks.

Follow-up [run 40610651457](https://github.com/dsanh14/CacheLens/actions/runs/40610651457)
timed out on its first cold long request and produced no measurement. This
table remains evidence of the original successful run, not a claim of stable
CI latency. The probe is being reduced to a 65-token shared prefix (two blocks
plus one token) to preserve the capability checks with less cold-prefill work;
new results must be recorded separately after that version runs.
