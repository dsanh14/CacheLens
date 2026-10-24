# Analysis benchmark

Target (MVP-0 acceptance): 10k synthetic requests analyzed in under 60 s on a laptop CPU, after the tokenizer is loaded.

Command: `PYTHONPATH=. uv run python scripts/benchmark.py --requests 10000 --templates 20 --seed 0`

| Date | Commit stage | Machine | Requests | Prompt tokens | Tokenizer | Render only | Full analyze |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-24 | PR 6 (render + group + simulate) | Apple Silicon (arm64), macOS, Python 3.12.13 | 10,000 | 7,668,500 | Qwen/Qwen2.5-0.5B-Instruct | 9.3 s | 10.8 s |
| 2026-10-24 | PR 8 (+ divergence + classifier) | same | 10,000 | 7,660,051 | Qwen/Qwen2.5-0.5B-Instruct | 8.0 s | 9.9 s |

Rendering (chat template + tokenization) dominates; grouping and the block-hash simulation take under 1 s. Divergence finding and classification add about 1-2 s.
