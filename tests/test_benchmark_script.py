import os
import subprocess
import sys
from pathlib import Path

from conftest import TINY_TOKENIZER

ROOT = Path(__file__).resolve().parents[1]


def run_benchmark(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/benchmark.py", "--tokenizer", TINY_TOKENIZER, *args],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip


def test_benchmark_reports_the_projection():
    done = run_benchmark("--requests", "60", "--templates", "5", "--seed", "0")
    assert done.returncode == 0, done.stderr
    assert "after recommendations (simulated):" in done.stdout


def test_benchmark_survives_a_trace_with_nothing_to_project():
    """One request has no applied step, so there is no projection to print."""
    done = run_benchmark("--requests", "1", "--templates", "1", "--seed", "0")
    assert done.returncode == 0, done.stderr
    assert "after recommendations: none" in done.stdout
