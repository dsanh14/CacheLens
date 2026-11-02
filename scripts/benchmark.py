"""Time the analysis pipeline on a synthetic trace (tokenizer load excluded).

Usage: uv run python scripts/benchmark.py [--requests 10000] [--seed 0]
"""

import argparse
import platform
import time

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.render import Renderer
from cachelens.synth import SynthConfig, generate


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=10_000)
    parser.add_argument("--templates", type=int, default=20)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--tokenizer", default=AnalysisConfig().tokenizer_id)
    args = parser.parse_args()

    trace = generate(SynthConfig(n_requests=args.requests, n_templates=args.templates,
                                 seed=args.seed))  # fmt: skip
    renderer = Renderer(args.tokenizer)
    config = AnalysisConfig(tokenizer_id=args.tokenizer)

    start = time.perf_counter()
    rendered = [renderer.render(r) for r in trace.records]
    render_s = time.perf_counter() - start

    start = time.perf_counter()
    result = analyze(trace.records, config, renderer)
    total_s = time.perf_counter() - start

    tokens = sum(len(r.token_ids) for r in rendered)
    print(f"machine: {platform.machine()} {platform.system()} {platform.release()}, "
          f"python {platform.python_version()}")  # fmt: skip
    print(f"trace: {args.requests} requests, {args.templates} templates, seed {args.seed}, "
          f"{tokens:,} prompt tokens, tokenizer {args.tokenizer}")  # fmt: skip
    print(f"render only: {render_s:.1f} s")
    print(f"full analyze (render + group + simulate + diagnose + re-simulate): {total_s:.1f} s")
    print(f"overall simulated cached-token share: {result.overall.cached_token_share:.1%}")
    if result.overall_after is None:  # no step was applied, so there is nothing to project
        print("after recommendations: none (no step applied)")
    else:
        print(f"after recommendations (simulated): {result.overall_after.cached_token_share:.1%}")


if __name__ == "__main__":
    main()
