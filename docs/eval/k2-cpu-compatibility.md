# K2-Horizon CPU compatibility — December 10, 2026

Actual [run 48671665016](https://github.com/dsanh14/CacheLens/actions/runs/48671665016)
passed. The custom CPU runtime built in 35m18s, loaded K2 weights with the native
`K2HorizonForCausalLM` architecture and `device_config=cpu`, and completed the
four-case raw-token generation/cache probe. No GPU or paid model API was used.

## Exact configuration

- Model `IFM/K2-Horizon-0.9B`, revision `6b4f28e81b8a77c8b44465a93a452eea198d4ceb`.
- Support fork `tanyuqian/vllm`, commit `6a2961faaeb62a3adb95eee636a4c5d5e2b3865f`.
  The model card's `d9fd5f11` commit could not be resolved and was not tested.
- Source-built CPU image, float32, 1,024-token context, 32-token blocks,
  one sequence, 1 GiB KV cache, two OpenMP/Torch threads.
- Raw fixed token-ID inputs, temperature 0, one generated token, ignore EOS.
  No random trace seed or chat-template reasoning benchmark applies to this probe.

| Case | Prompt/query tokens | Measured cached tokens | Client TTFT |
| --- | --- | --- | --- |
| Cold long | 66 | 0 | 0.819s |
| Shared long | 66 | 64 | 0.246s |
| Cold short | 31 | 0 | 0.526s |
| Shared short | 31 | 0 | 0.509s |

This establishes generation, observable cache counters and full-block prefix
reuse for this CPU configuration. The timings are single-request capability
observations on a different runtime and runner, not a controlled comparison with
Qwen or a production benchmark. No recommendation replay or answer-agreement
claim is made. Existing Qwen2.5 defaults and published evidence remain unchanged.

The local tokenizer attribution probe separately found all 48 tool definitions
unmapped under default Markdown presentation, with all 96 segments mapped when
only `tool_presentation_format=json` was selected. Server/client configuration
must match before any migration. See the rendering-owner request. Reasoning-mode
output budgets and truncation policy still require validation for full replay.

The `k2-cpu-compatibility` artifact retains source pins, image metadata, CPU
information, build/server logs and the measured gate JSON.
