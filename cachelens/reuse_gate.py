"""Fail a CI job when the projected cached-token share is below a threshold (CAC-35)."""

import argparse
import sys
from pathlib import Path

from cachelens.result import AnalysisResult


def check(res: AnalysisResult, threshold: float) -> tuple[bool, str]:
    """Compare the projected share with ``threshold``; return (passed, markdown summary)."""
    current = res.overall.cached_token_share
    if res.overall_after is None:
        stats, basis = res.overall, "current prompts"
    else:
        stats, basis = res.overall_after, f"after recommendations; current {current:.1%}"
    passed = stats.cached_token_share >= threshold
    summary = (
        f"### CacheLens reuse check {'passed' if passed else 'failed'}\n\n"
        f"Projected cached-token share: **{stats.cached_token_share:.1%}** "
        f"({stats.provenance}, {basis}). Threshold: {threshold:.1%}.\n"
    )
    return passed, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="AnalysisResult JSON from `cachelens analyze`.")
    parser.add_argument("--threshold", type=float, required=True, help="Minimum share, 0 to 1.")
    args = parser.parse_args(argv)
    res = AnalysisResult.model_validate_json(args.result.read_text())
    passed, summary = check(res, args.threshold)
    print(summary, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
