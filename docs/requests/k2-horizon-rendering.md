# K2-Horizon rendering compatibility request

Owner: Diego (rendering/tokenization). Requested by Marc for the optional K2
experiment. Qwen defaults and published measurements remain the baseline.

The published CacheLens 0.0.1 CLI can analyze and render the 24-request seed-7
sample using IFM/K2-Horizon-0.9B tokenizer data at revision
`6b4f28e81b8a77c8b44465a93a452eea198d4ceb`, without loading model weights or
remote Python code. However, `metadata.unmapped_segment_rate` is **0.5**, versus
**0.0** with the original Qwen tokenizer on the same `docs/sample/trace.jsonl`.
The experimental simulated cache share is 57.18% → 78.10%; these are not engine
measurements or evidence of a behavioral win. A follow-up pinned-tokenizer
inspection mapped all 24 system and 24 user messages; all 48 tool definitions
were unmapped. K2 defaults to Markdown tool definitions (`tool_presentation_format`),
while its separate generated tool-call format defaults to XML. The renderer's tool
locator looks for complete `json.dumps(tool, ensure_ascii=False)` strings in
scaffolding. Changing only `tool_presentation_format` from `markdown` to `json`
in a local diagnostic rendered all 96 segments with zero unmapped segments.
Any application setting for that option must also be applied to the real engine;
passing the mapping probe alone does not establish simulator/engine fidelity.

Before a model migration, inspect the K2 chat template against the renderer's
placeholder/scaffolding alignment and establish which transformed or tool
segments are unmapped. Preserve the current rule that uncertain positions stay
unmapped; do not guess positions or normalize input ordering to hide the issue.
Regression coverage should include the same sample, user/system content, tools,
and repeated text that could otherwise match a role header or earlier content.
No rendering or shared-contract change is made by this experiment.

Actual CPU model compatibility is tested separately in the branch-only workflow
`k2-cpu-compatibility.yml`. It builds the linked vLLM support fork at
`6a2961faaeb62a3adb95eee636a4c5d5e2b3865f`; the model-card commit `d9fd5f11`
could not be resolved. Its raw-token cache gate establishes neither message
attribution nor answer agreement. Replay currently limits generation to 32
tokens; a reasoning-model evaluation also needs an adequate output budget and
an explicit policy for truncated answers before any old Qwen evidence is replaced.
