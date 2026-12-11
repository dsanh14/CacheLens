"""Versioned report attachments, separate from the shared analysis/replay contracts."""

import hashlib
from dataclasses import dataclass
from statistics import median
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cachelens.agreement import NoJudge, compare_outputs
from cachelens.replay import EngineInfo
from cachelens.result import AnalysisResult
from cachelens.task_checks import TaskChecks, check_output, describe_check, parse_checks


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class ReviewRow(_Model):
    request_id: str
    output_text: str
    prompt_tokens: int | None = Field(default=None, ge=1, strict=True)
    cached_tokens: int | None = Field(default=None, ge=0, strict=True)
    ttft_s: float | None = Field(default=None, ge=0)
    finish_reason: str | None = None
    completion_tokens: int | None = Field(default=None, ge=0, strict=True)
    stream_complete: bool = False
    stream_error: str | None = None


class ReviewTrial(_Model):
    requests: list[ReviewRow]
    queries: float = Field(default=0, ge=0)
    hits: float = Field(default=0, ge=0)
    error: str | None = None


class ReviewVariant(_Model):
    variant: Literal["original", "recommended"]
    counters: dict[str, str] = Field(default_factory=dict)
    trials: list[ReviewTrial]


class ReviewConfiguration(_Model):
    engine: EngineInfo
    trials: int = Field(gt=0, strict=True)
    max_output_tokens: int = Field(gt=0, strict=True)
    temperature: Literal[0] = 0
    model: str
    server_url: str
    runtime: dict[str, str] = Field(default_factory=dict)


class ReviewFile(_Model):
    version: Literal["1.0.0"] = "1.0.0"
    state: Literal["complete", "error"]
    result_sha256: str | None
    trace_sha256: str
    checks_sha256: str | None
    checks_json: str | None
    configuration: ReviewConfiguration
    evidence: list[ReviewVariant]
    error: str | None = None


@dataclass(frozen=True)
class CheckScore:
    passed: int | None
    total: int
    trial_passed: int | None
    trial_total: int

    @property
    def rate(self) -> float | None:
        return self.passed / self.total if self.passed is not None and self.total else None


@dataclass(frozen=True)
class ReviewSummary:
    state: str
    original: CheckScore
    recommended: CheckScore
    requests: list[dict[str, Any]]
    completion_total: int
    max_output_tokens: int
    varying_request_ids: list[str]
    description: str | None
    model: str


def build_review(
    *,
    result_bytes: bytes | None,
    trace_bytes: bytes,
    checks: TaskChecks | None,
    configuration: dict,
    evidence: list[dict],
    error: str | None = None,
) -> ReviewFile:
    source = checks.source_json if checks is not None else None
    return ReviewFile(
        state="error" if error is not None else "complete",
        result_sha256=digest(result_bytes) if result_bytes is not None else None,
        trace_sha256=digest(trace_bytes),
        checks_sha256=digest(source.encode()) if source else None,
        checks_json=source,
        configuration=configuration,
        evidence=evidence,
        error=error,
    )


def _validate_rows(review: ReviewFile, result: AnalysisResult) -> None:
    verification = result.verification
    config = review.configuration
    if verification is None or config.engine.model_dump() != verification.engine.model_dump():
        raise ValueError("review engine does not match measured verification")
    if config.trials != verification.trials:
        raise ValueError("review trial count does not match measured verification")
    if [v.variant for v in review.evidence] != ["original", "recommended"]:
        raise ValueError("review requires original and recommended evidence in order")
    ids = [r.request_id for r in result.requests]
    for variant in review.evidence:
        if len(variant.trials) != config.trials:
            raise ValueError("review is missing a trial")
        for trial in variant.trials:
            if trial.error or [r.request_id for r in trial.requests] != ids:
                raise ValueError("review trial failed or request IDs do not match")
            for row in trial.requests:
                if (
                    row.finish_reason != "stop"
                    or not row.stream_complete
                    or row.stream_error
                    or row.completion_tokens is None
                    or row.completion_tokens > config.max_output_tokens
                    or row.prompt_tokens is None
                    or row.cached_tokens is None
                    or row.ttft_s is None
                    or row.cached_tokens > row.prompt_tokens
                ):
                    raise ValueError(f"incomplete or invalid review output: {row.request_id}")
            if (
                sum(r.prompt_tokens for r in trial.requests) != trial.queries
                or sum(r.cached_tokens for r in trial.requests) != trial.hits
            ):
                raise ValueError("review trial counters do not match its request measurements")
        first = variant.trials[0].requests
        if variant.variant == "original":
            mismatches = {
                row.request_id
                for row, simulated in zip(first, result.requests, strict=True)
                if row.prompt_tokens != simulated.prompt_tokens
            }
            if mismatches != set(verification.simulation_gap.original.prompt_mismatch_request_ids):
                raise ValueError("review prompt counts contradict recorded prompt mismatches")
        measured = getattr(verification, variant.variant)
        if (
            sum(r.prompt_tokens for r in first) != measured.stats.prompt_tokens
            or sum(r.cached_tokens for r in first) != measured.stats.cached_tokens
            or sum(r.cached_tokens > 0 for r in first) != measured.stats.hit_count
            or median(median(t.requests[i].ttft_s for t in variant.trials) for i in range(len(ids)))
            != measured.ttft_median_s
        ):
            raise ValueError("review measurements do not match the verified result")
    if verification.agreement.judge != "none":
        raise ValueError("review attachments currently require strict agreement without a judge")
    for template in verification.agreement.templates:
        indices = [
            i for i, r in enumerate(result.requests) if r.template_id == template.template_id
        ]
        original, recommended = [v.trials[0].requests for v in review.evidence]
        agreed = sum(
            compare_outputs(original[i].output_text, recommended[i].output_text, NoJudge())[0]
            for i in indices
        )
        if (
            agreed != template.agreed
            or sum(original[i].cached_tokens for i in indices) != template.cached_tokens_original
            or sum(recommended[i].cached_tokens for i in indices)
            != template.cached_tokens_recommended
        ):
            raise ValueError("review strict agreement does not match the verified result")


def validate_review(
    review: ReviewFile, result: AnalysisResult, result_bytes: bytes
) -> ReviewSummary:
    """Bind the raw evidence to the result and derive all task-check summaries offline."""
    if review.state != "complete" or review.error or review.result_sha256 != digest(result_bytes):
        raise ValueError("review is incomplete or its verified-result digest does not match")
    if AnalysisResult.model_validate_json(result_bytes) != result:
        raise ValueError("supplied result differs from the bound verified JSON")
    _validate_rows(review, result)
    ids = [r.request_id for r in result.requests]
    checks = None
    if review.checks_json is not None:
        if review.checks_sha256 != digest(review.checks_json.encode()):
            raise ValueError("copied task-check digest does not match")
        checks = parse_checks(review.checks_json, ids)
    elif review.checks_sha256 is not None:
        raise ValueError("review has a task-check digest without checks")

    rows = []
    scores = {}
    for variant in review.evidence:
        passing = trials_passed = 0
        for i, record in enumerate(result.requests):
            if len(rows) <= i:
                expectation = checks.requests[record.request_id] if checks else None
                rows.append(
                    {
                        "request_id": record.request_id,
                        "template_id": record.template_id,
                        "expectation": describe_check(expectation) if expectation else None,
                        "checker": expectation.kind if expectation else None,
                    }
                )
            samples = []
            for trial in variant.trials:
                sample = trial.requests[i].model_dump()
                failure = (
                    check_output(sample["output_text"], checks.requests[record.request_id])
                    if checks
                    else None
                )
                sample.update(failure=failure, passed=failure is None if checks else None)
                samples.append(sample)
            rows[i][variant.variant] = samples
            passing += all(s["passed"] for s in samples)
            trials_passed += sum(s["passed"] is True for s in samples)
        scores[variant.variant] = CheckScore(
            passing if checks else None,
            len(ids),
            trials_passed if checks else None,
            len(ids) * review.configuration.trials,
        )
    varying = []
    differs = False
    for row in rows:
        for before, after in zip(row["original"], row["recommended"], strict=True):
            differs |= not compare_outputs(before["output_text"], after["output_text"], NoJudge())[
                0
            ]
        if any(
            not compare_outputs(samples[0]["output_text"], s["output_text"], NoJudge())[0]
            for samples in [row["original"], row["recommended"]]
            for s in samples[1:]
        ):
            varying.append(row["request_id"])
    if checks is None:
        state = "not_evaluated"
    elif any(s.passed != s.total for s in scores.values()):
        state = "failed"
    else:
        state = "review_required" if differs else "passed"
    return ReviewSummary(
        state,
        scores["original"],
        scores["recommended"],
        rows,
        len(ids) * review.configuration.trials * 2,
        review.configuration.max_output_tokens,
        varying,
        checks.description if checks else None,
        review.configuration.model,
    )
