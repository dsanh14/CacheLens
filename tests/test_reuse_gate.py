from pathlib import Path

import pytest

from cachelens.result import AnalysisResult
from cachelens.reuse_gate import check, main

EXAMPLE = Path(__file__).parent / "fixtures" / "analysis-result.example.json"


@pytest.fixture
def example():
    return AnalysisResult.model_validate_json(EXAMPLE.read_text())


def test_gates_on_the_current_prompts(example):
    # Recommendations are context only: a PR that worsens prompts fails even if a fix exists.
    passed, summary = check(example, 0.08)
    assert passed
    assert "**8.0%** (simulated; after recommendations 40.0%)" in summary
    assert not check(example, 0.4)[0]


def test_summary_without_recommendations(example):
    passed, summary = check(example.model_copy(update={"overall_after": None}), 0.1)
    assert not passed
    assert "failed" in summary
    assert "**8.0%** (simulated). Threshold: 10.0%." in summary


def test_main_exit_code_follows_the_check(capsys):
    assert main([str(EXAMPLE), "--threshold", "0.08"]) == 0
    assert "passed" in capsys.readouterr().out
    assert main([str(EXAMPLE), "--threshold", "0.4"]) == 1


@pytest.mark.parametrize("threshold", ["-0.1", "1.1"])
def test_main_rejects_threshold_outside_unit_interval(threshold):
    with pytest.raises(SystemExit) as exc:
        main([str(EXAMPLE), "--threshold", threshold])
    assert exc.value.code == 2
