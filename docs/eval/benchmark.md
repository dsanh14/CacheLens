# Analysis benchmark

Target (MVP-0 acceptance): 10k synthetic requests analyzed in under 60 s on a laptop CPU, after the tokenizer is loaded.

Command: `PYTHONPATH=. uv run python scripts/benchmark.py --requests 10000 --templates 20 --seed 0`

| Date | Commit stage | Machine | Requests | Prompt tokens | Tokenizer | Render only | Full analyze |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-10-24 | PR 6 (render + group + simulate) | Apple Silicon (arm64), macOS, Python 3.12.13 | 10,000 | 7,668,500 | Qwen/Qwen2.5-0.5B-Instruct | 9.3 s | 10.8 s |
| 2026-10-24 | PR 8 (+ divergence + classifier) | same | 10,000 | 7,668,500 | Qwen/Qwen2.5-0.5B-Instruct | 9.1 s | 11.6 s |
| 2026-10-28 | CAC-27 (+ restructurer + re-simulation) | same | 10,000 | 7,668,500 | Qwen/Qwen2.5-0.5B-Instruct | 9.0 s | 17.5 s |

Rendering (chat template + tokenization) dominates at about 9 s. Grouping and the block-hash simulation take about 1.5 s, and divergence finding plus classification add about 1 s more. Timings vary by up to about a second between runs (three runs of the classifier stage gave 11.5–12.6 s).

Re-simulation renders only the requests the restructurer changed (here, the templates with dynamic-field, retrieval, or tool-order faults) and reuses the token ids of the rest, which accounts for most of the 6 s it adds. That run projects the overall simulated cached-token share from 53.6% to 93.5%.
