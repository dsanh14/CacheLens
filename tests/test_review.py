import copy
import json
from pathlib import Path

import pytest

from cachelens import review, task_checks
from cachelens.result import AnalysisResult

EXAMPLE = Path(__file__).parent / "fixtures/analysis-result.verified.example.json"


def review_bundle(paraphrase=False):
    payload = json.loads(EXAMPLE.read_text())
    if paraphrase:
        agreement = payload["verification"]["agreement"]
        agreement["overall_rate"] = 0
        agreement["templates"][0].update(agreed=0, rate=0, win=False)
    result_bytes = json.dumps(payload).encode()
    result = AnalysisResult.model_validate_json(result_bytes)
    checks = task_checks.parse_checks(
        json.dumps(
            {
                "version": "1.0.0",
                "description": "Accepted support answers",
                "requests": {
                    r: {"kind": "text_one_of", "answers": ["ok", "okay"]} for r in ["r1", "r2"]
                },
            }
        ),
        ["r1", "r2"],
    )
    evidence = []
    for variant, cached, ttft in [("original", 16, 1.84), ("recommended", 80, 1.21)]:
        rows = [
            {
                "request_id": rid,
                "output_text": "okay" if paraphrase and cached == 80 else "ok",
                "prompt_tokens": 100,
                "cached_tokens": c,
                "ttft_s": ttft,
                "finish_reason": "stop",
                "completion_tokens": 2,
                "stream_complete": True,
                "stream_error": None,
            }
            for rid, c in [("r1", 0), ("r2", cached)]
        ]
        evidence.append(
            {
                "variant": variant,
                "trials": [
                    {"requests": copy.deepcopy(rows), "queries": 200, "hits": cached}
                    for _ in range(3)
                ],
            }
        )
    attachment = review.build_review(
        result_bytes=result_bytes,
        trace_bytes=b"trace fixture",
        checks=checks,
        configuration={
            "engine": result.verification.engine.model_dump(),
            "trials": 3,
            "max_output_tokens": 256,
            "temperature": 0,
            "model": "test",
            "server_url": "http://127.0.0.1:8000",
        },
        evidence=evidence,
    )
    return result, result_bytes, attachment


def test_accepted_different_outputs_require_review_without_promoting_a_win():
    # Task success cannot upgrade a strict No win or alter the existing result.
    result, data, attachment = review_bundle(paraphrase=True)
    before = result.model_dump_json()
    summary = review.validate_review(attachment, result, data)
    assert summary.state == "review_required"
    assert summary.original.passed == summary.recommended.passed == 2
    assert summary.recommended.trial_passed == 6
    assert not result.verification.agreement.templates[0].win
    assert result.model_dump_json() == before


def test_a_later_trial_failure_is_not_hidden_by_the_first_answer():
    # A later failed task check must be visible even when the recorded strict verdict is a win.
    result, data, attachment = review_bundle()
    attachment.evidence[1].trials[2].requests[1].output_text = "wrong answer"
    summary = review.validate_review(attachment, result, data)
    assert summary.state == "failed"
    assert summary.original.passed == 2
    assert summary.recommended.passed == 1
    assert summary.recommended.trial_passed == 5
    assert result.verification.agreement.templates[0].win
    assert summary.requests[1]["recommended"][2]["failure"]


@pytest.mark.parametrize(
    "change", ["digest", "engine", "ids", "trials", "tokens", "finish", "counters"]
)
def test_mismatched_or_incomplete_evidence_is_rejected(change):
    # A review cannot attach unrelated measurements or certify incomplete outputs.
    result, data, attachment = review_bundle()
    if change == "digest":
        data += b"\n"
    elif change == "engine":
        attachment.configuration.engine = attachment.configuration.engine.model_copy(
            update={"revision": "different"}
        )
    elif change == "ids":
        attachment.evidence[0].trials[0].requests.reverse()
    elif change == "trials":
        attachment.evidence[0].trials.pop()
    elif change == "tokens":
        attachment.evidence[0].trials[0].requests[0].cached_tokens = 32
    elif change == "finish":
        attachment.evidence[0].trials[0].requests[0].finish_reason = "length"
    else:
        attachment.evidence[0].trials[1].queries = 999
    with pytest.raises(ValueError):
        review.validate_review(attachment, result, data)


def test_no_checks_is_not_evaluated_rather_than_a_zero_score():
    # A complete replay without expectations makes no task-correctness claim.
    result, data, attachment = review_bundle()
    attachment.checks_json = attachment.checks_sha256 = None
    summary = review.validate_review(attachment, result, data)
    assert summary.state == "not_evaluated"
    assert summary.original.passed is None and summary.recommended.rate is None


def test_review_round_trip_keeps_the_copied_expectations_and_binding():
    # A saved attachment can be revalidated offline against exactly its original result.
    result, data, attachment = review_bundle()
    restored = review.ReviewFile.model_validate_json(attachment.model_dump_json())
    assert review.validate_review(restored, result, data).state == "passed"
    assert restored.checks_sha256 == attachment.checks_sha256


def test_missing_output_text_is_not_an_observed_empty_answer():
    # A later trial's missing answer invalidates the attachment instead of changing its score.
    _, _, attachment = review_bundle()
    payload = json.loads(attachment.model_dump_json())
    del payload["evidence"][1]["trials"][2]["requests"][0]["output_text"]
    with pytest.raises(ValueError, match="output_text"):
        review.ReviewFile.model_validate(payload)


def test_original_prompt_counts_must_agree_with_recorded_mismatch_ids():
    # Preserving aggregates cannot hide contradictory per-request prompt measurements.
    result, data, attachment = review_bundle()
    attachment.evidence[0].trials[0].requests[0].prompt_tokens = 90
    attachment.evidence[0].trials[0].requests[1].prompt_tokens = 110
    with pytest.raises(ValueError, match="mismatch"):
        review.validate_review(attachment, result, data)


def test_synchronized_accepted_trial_variation_is_disclosed_without_variant_regression():
    # Matching paired trials pass their task review while repeated-trial variation remains visible.
    result, data, attachment = review_bundle()
    for variant in attachment.evidence:
        variant.trials[1].requests[0].output_text = "okay"
    summary = review.validate_review(attachment, result, data)
    assert summary.state == "passed"
    assert summary.varying_request_ids == ["r1"]
