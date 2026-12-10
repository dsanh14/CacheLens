# Qwen3 non-thinking experiment configuration

Owner handoff: Diego (renderer). No analysis-core, shared-contract, default-model
or published-Qwen2.5-evidence changes are made by this experiment.

The pinned Qwen3-0.6B tokenizer at
`c1899de289a04d12100db370d81485cdf75e47ca` supports `enable_thinking=False`.
For this branch-only CPU experiment, a local copy of its template explicitly
sets that variable to false. The tokenizer and server both receive the same
file. Its changed contents produce a distinct `chat_template_hash`; request
messages are preserved. Local checks reproduced the official keyword-based
rendering for all 24 sample requests with zero unmapped segments.

The six-request verify fixture has 983 prompt tokens and a simulated 0→640
cached-token change at block size32. These are predictions until engine replay.
The real experiment uses the existing 32-token generation limit and two trials;
an evaluated completion ending on length or without a stop reason is rejected
before agreement. Warmup output is excluded from that quality requirement.

A general product interface for chat-template kwargs belongs with rendering
and must preserve simulator/engine identity. Qwen3's non-thinking generation
suffix can differ from rendering historical assistant turns; do not assume
append-only multi-turn tokens or reuse the old SWE-smith/Qwen2.5 metrics.
The nightly baseline remains Qwen2.5. This branch provides experimental results,
not a model migration or a claim about the model card's benchmark scores.
