"""Fail a CI job when the prompts' simulated cached-token share is below a threshold."""

import argparse
import sys
from pathlib import Path

from cachelens.result import AnalysisResult


def check(res: AnalysisResult, threshold: float) -> tuple[bool, str]:
    """Gate the prompts as they are; recommendations are reported, never credited."""
    share = res.overall.cached_token_share
    after = res.overall_after
    note = "" if after is None else f"; after recommendations {after.cached_token_share:.1%}"
    passed = share >= threshold
    summary = (
        f"### CacheLens reuse check {'passed' if passed else 'failed'}\n\n"
        f"Cached-token share: **{share:.1%}** ({res.overall.provenance}{note}). "
        f"Threshold: {threshold:.1%}.\n"
    )
    return passed, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="AnalysisResult JSON from `cachelens analyze`.")
    parser.add_argument("--threshold", type=float, required=True, help="Minimum share, 0 to 1.")
    args = parser.parse_args(argv)
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    res = AnalysisResult.model_validate_json(args.result.read_text())
    passed, summary = check(res, args.threshold)
    print(summary, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
