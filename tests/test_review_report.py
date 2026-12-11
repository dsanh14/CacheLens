from test_report import HTMLView
from test_review import review_bundle

from cachelens.report import render_report
from cachelens.review import digest, validate_review


def test_accepted_paraphrases_are_review_candidates_not_automatic_wins():
    # Different accepted answers show both task scores and preserve the recorded No win.
    result, data, attachment = review_bundle(paraphrase=True)
    summary = validate_review(attachment, result, data)
    doc = HTMLView(render_report(result, review=summary))
    assert "Task checks passed — human review required" in doc.block("verification-review-state")
    assert "2 of 2" in doc.block("task-original")
    assert "2 of 2" in doc.block("task-recommended")
    assert "6 of 6" in doc.block("task-recommended")
    assert "No win" in doc.block("verification-template-1")
    assert "Strict output agreement" in doc.block("verification-agreement")
    assert "okay" in doc.block("review-request-1")
    assert "finish reason: stop" in doc.block("review-request-1")
    assert "12 evaluated outputs completed" in doc.block("verification-completion")


def test_task_failure_stays_prominent_despite_a_recorded_strict_win():
    # A failure in any trial must remain visible even when first-trial strict agreement passed.
    result, data, attachment = review_bundle()
    attachment.evidence[1].trials[2].requests[1].output_text = "wrong fact"
    summary = validate_review(attachment, result, data)
    doc = HTMLView(render_report(result, review=summary))
    assert "Task check failed" in doc.block("verification-review-state")
    assert "1 of 2" in doc.block("task-recommended")
    assert "wrong fact" in doc.block("review-request-2")
    assert "not one of the explicitly accepted answers" in doc.block("review-request-2")
    assert "Win" in doc.block("verification-template-1")
    assert "Strict comparison verdict" in doc.block("verification-agreement")


def test_legacy_reports_do_not_invent_completion_or_task_evidence():
    # Saved results without an attachment remain readable without acquiring new guarantees.
    result, _, _ = review_bundle()
    doc = HTMLView(render_report(result))
    assert "Completion status not recorded" in doc.block("verification-completion")
    assert "Task checks not evaluated" in doc.block("verification-review-state")
    assert "shared CPU runner" not in doc.block("verification-ttft-note")


def test_report_shows_requested_model_separately_from_a_local_tokenizer():
    # A local non-thinking tokenizer directory must not obscure which model was requested.
    result, data, attachment = review_bundle()
    attachment.configuration.model = "Qwen/Qwen3-0.6B"
    doc = HTMLView(render_report(result, review=validate_review(attachment, result, data)))
    assert "Requested model: Qwen/Qwen3-0.6B" in doc.block("verification-completion")


def test_a_complete_run_without_checks_has_no_zero_percent_task_score():
    # Missing expectations mean not evaluated, not a measured zero or an inferred pass.
    result, data, attachment = review_bundle()
    attachment.checks_json = attachment.checks_sha256 = None
    doc = HTMLView(render_report(result, review=validate_review(attachment, result, data)))
    assert "Task checks not evaluated" in doc.block("verification-review-state")
    assert "0.0%" not in doc.block("verification-task-checks")


def test_untrusted_review_text_is_escaped_and_report_stays_self_contained():
    # Model outputs and caller-supplied expectations cannot inject active report markup.
    result, data, attachment = review_bundle()
    malicious = '<script>alert("output")</script><img src=x onerror=alert(1)>'
    for variant in attachment.evidence:
        for trial in variant.trials:
            for row in trial.requests:
                row.output_text = malicious
    attachment.checks_json = attachment.checks_json.replace("ok", malicious.replace('"', '\\"'))
    attachment.checks_sha256 = digest(attachment.checks_json.encode())
    doc = HTMLView(render_report(result, review=validate_review(attachment, result, data)))
    assert malicious in doc.text
    assert not any(tag in {"script", "img", "iframe"} for tag, _ in doc.tags)
    assert not any(attrs.get("src", "").startswith("http") for _, attrs in doc.tags)
