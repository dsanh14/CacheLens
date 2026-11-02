import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cachelens.result import (
    SCHEMA_PATH,
    SCHEMA_VERSION,
    AnalysisResult,
    CacheStats,
    CostEstimate,
    PlanStep,
    Recommendation,
    schema_json,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = REPO_ROOT / "tests" / "fixtures" / "analysis-result.example.json"


def test_committed_schema_matches_model():
    """Fails when AnalysisResult changes without regenerating the schema.

    Regenerate with: uv run cachelens schema -o schemas/analysis-result.schema.json
    """
    assert SCHEMA_PATH.read_text() == schema_json()


def test_schema_path_is_in_repo():
    assert SCHEMA_PATH == REPO_ROOT / "schemas" / "analysis-result.schema.json"


# Models whose numbers are configuration or positions in a prompt, not measurements.
STRUCTURAL_MODELS = {"RunMetadata", "Divergence", "EvidenceSpan", "PlanStep"}


def _numeric_stat_models(schema: dict) -> dict[str, dict]:
    """Every definition with an int/float field, except the structural ones."""
    return {
        name: d
        for name, d in schema["$defs"].items()
        if name not in STRUCTURAL_MODELS
        and any(p.get("type") in ("integer", "number") for p in d.get("properties", {}).values())
    }


def test_every_stats_block_requires_a_provenance_label():
    schema = json.loads(schema_json())
    stats = schema["$defs"]["CacheStats"]
    assert "provenance" in stats["required"]
    assert set(stats["properties"]["provenance"]["enum"]) == {"simulated", "measured", "estimated"}
    # Models that carry token or rate numbers either are CacheStats or declare provenance.
    for name, d in _numeric_stat_models(schema).items():
        assert "provenance" in d.get("properties", {}), f"{name} has numbers but no provenance"


def test_cache_stats_requires_provenance():
    with pytest.raises(ValidationError):
        CacheStats(
            request_count=1, prompt_tokens=1, cached_tokens=0,
            hit_count=0, hit_rate=0.0, cached_token_share=0.0,
        )  # fmt: skip


def test_cache_stats_from_counts_computes_rates():
    stats = CacheStats.from_counts("simulated", request_count=4, prompt_tokens=200,
                                   cached_tokens=50, hit_count=1)  # fmt: skip
    assert stats.hit_rate == 0.25
    assert stats.cached_token_share == 0.25
    empty = CacheStats.from_counts("simulated", request_count=0, prompt_tokens=0,
                                   cached_tokens=0, hit_count=0)  # fmt: skip
    assert empty.hit_rate == 0.0
    assert empty.cached_token_share == 0.0


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        CacheStats.model_validate({
            "provenance": "simulated", "request_count": 0, "prompt_tokens": 0,
            "cached_tokens": 0, "hit_count": 0, "hit_rate": 0.0,
            "cached_token_share": 0.0, "bonus": 1,
        })  # fmt: skip


def test_example_result_round_trips():
    example = json.loads(EXAMPLE_PATH.read_text())
    result = AnalysisResult.model_validate(example)
    assert json.loads(result.model_dump_json()) == example


VALID_STATS = {
    "provenance": "simulated", "request_count": 2, "prompt_tokens": 200, "cached_tokens": 16,
    "hit_count": 1, "hit_rate": 0.5, "cached_token_share": 0.08,
}  # fmt: skip


@pytest.mark.parametrize("field", ["request_count", "prompt_tokens", "cached_tokens", "hit_count"])
def test_cache_stats_rejects_negative_counts(field):
    with pytest.raises(ValidationError, match=field):
        CacheStats.model_validate({**VALID_STATS, field: -1})


@pytest.mark.parametrize("field", ["hit_rate", "cached_token_share"])
@pytest.mark.parametrize("value", [-0.1, 1.5])
def test_cache_stats_rejects_rates_outside_zero_to_one(field, value):
    with pytest.raises(ValidationError, match=field):
        CacheStats.model_validate({**VALID_STATS, field: value})


def test_from_counts_rejects_impossible_counts():
    # More hits than requests: the derived hit_rate of 2.0 is out of range.
    with pytest.raises(ValidationError):
        CacheStats.from_counts("simulated", request_count=1, prompt_tokens=10,
                               cached_tokens=0, hit_count=2)  # fmt: skip


def test_cache_stats_rejects_more_hits_than_requests():
    # Rates in range, counts inconsistent: only the cross-field check catches it.
    with pytest.raises(ValidationError, match="hit_count"):
        CacheStats.model_validate({**VALID_STATS, "request_count": 1, "hit_count": 2})


def test_cache_stats_rejects_more_cached_than_prompt_tokens():
    with pytest.raises(ValidationError, match="cached_tokens"):
        CacheStats.model_validate({**VALID_STATS, "prompt_tokens": 10, "cached_tokens": 16})


def test_unsupported_schema_version_is_rejected():
    example = json.loads(EXAMPLE_PATH.read_text())
    example["metadata"]["schema_version"] = "9.9.9"
    with pytest.raises(ValidationError, match="schema_version"):
        AnalysisResult.model_validate(example)


def test_example_top_causes_are_ranked_by_tokens_lost():
    result = AnalysisResult.model_validate(json.loads(EXAMPLE_PATH.read_text()))
    for template in result.templates:
        lost = [c.tokens_lost for c in template.top_causes]
        assert lost == sorted(lost, reverse=True), template.template_id


# --- v0.2.0: recommendations, projected stats, cost estimate --------------------


def _example() -> dict:
    return json.loads(EXAMPLE_PATH.read_text())


def test_schema_version_is_0_2_0():
    assert SCHEMA_VERSION == "0.2.0"
    assert _example()["metadata"]["schema_version"] == "0.2.0"


def test_example_exercises_every_v0_2_field():
    result = AnalysisResult.model_validate(_example())
    assert result.recommendations
    assert result.overall_after is not None
    assert result.cost_estimate is not None


def test_v0_2_fields_are_optional():
    example = _example()
    for field in ("recommendations", "overall_after", "cost_estimate"):
        del example[field]
    result = AnalysisResult.model_validate(example)
    assert result.recommendations == []
    assert result.overall_after is None
    assert result.cost_estimate is None


def _recommendation(**overrides) -> dict:
    rec = _example()["recommendations"][0]
    return {**rec, **overrides}


def test_recommendation_needs_at_least_one_step():
    with pytest.raises(ValidationError, match="steps"):
        Recommendation.model_validate(_recommendation(steps=[]))


def test_advice_only_recommendation_cannot_report_after_stats():
    advice = {
        "rule": "consolidate_template_variants", "cause": "template_variant", "applied": False,
        "message_index": 0, "detail": "Consolidate on one version.",
    }  # fmt: skip
    with pytest.raises(ValidationError, match="after"):
        Recommendation.model_validate(_recommendation(steps=[advice]))
    ok = Recommendation.model_validate(
        _recommendation(steps=[advice], after=None, example_request_id=None, prompt_diff=None)
    )
    assert ok.after is None


def test_recommendation_must_name_a_known_template():
    example = _example()
    example["recommendations"][0]["template_id"] = "nope"
    with pytest.raises(ValidationError, match="nope"):
        AnalysisResult.model_validate(example)


def test_cost_estimate_is_always_labeled_estimated():
    cost = _example()["cost_estimate"]
    with pytest.raises(ValidationError, match="provenance"):
        CostEstimate.model_validate({**cost, "provenance": "simulated"})


@pytest.mark.parametrize(
    "field",
    ["uncached_input_usd_per_mtok", "cached_input_usd_per_mtok", "input_cost_before_usd",
     "input_cost_after_usd"],
)  # fmt: skip
def test_cost_estimate_rejects_negative_amounts(field):
    cost = _example()["cost_estimate"]
    with pytest.raises(ValidationError, match=field):
        CostEstimate.model_validate({**cost, field: -0.01})


def test_cost_estimate_requires_a_source():
    cost = _example()["cost_estimate"]
    with pytest.raises(ValidationError, match="source_url"):
        CostEstimate.model_validate({**cost, "source_url": ""})


def test_metadata_lists_estimated_when_a_cost_is_present():
    example = _example()
    example["metadata"]["provenance"] = ["simulated"]
    with pytest.raises(ValidationError, match="estimated"):
        AnalysisResult.model_validate(example)


def test_example_prompt_diff_hunk_headers_match_their_lines():
    """Each hunk's header counts must match its lines, so diff tools can read it."""
    import re

    diff = _example()["recommendations"][0]["prompt_diff"]
    hunks = re.split(r"^(@@ .* @@)$", diff, flags=re.M)[1:]
    shift = 0
    for header, body in zip(hunks[::2], hunks[1::2], strict=True):
        old_start, old_n, new_start, new_n = map(int, re.findall(r"\d+", header))
        lines = body.strip("\n").split("\n")
        assert old_n == sum(not ln.startswith("+") for ln in lines), header
        assert new_n == sum(not ln.startswith("-") for ln in lines), header
        assert new_start == old_start + shift, header
        shift += new_n - old_n


# --- review follow-ups: stricter v0.2.0 validation (frozen with the version) -----


def _step(**overrides) -> dict:
    step = _example()["recommendations"][0]["steps"][0]
    return {**step, **overrides}


def test_consolidation_is_advice_and_can_never_be_applied():
    with pytest.raises(ValidationError, match="never applied"):
        PlanStep.model_validate(
            _step(rule="consolidate_template_variants", cause="template_variant", applied=True)
        )


@pytest.mark.parametrize(
    ("rule", "cause"),
    [
        ("move_dynamic_field_late", "cold_start"),
        ("move_retrieved_content_late", "dynamic_field"),
        ("canonical_tool_order", "dynamic_field"),
        ("consolidate_template_variants", "dynamic_field"),
    ],
)
def test_plan_step_cause_must_match_its_rule(rule, cause):
    index = None if rule == "canonical_tool_order" else 0
    applied = rule not in ("consolidate_template_variants",)
    with pytest.raises(ValidationError, match="cause"):
        PlanStep.model_validate(_step(rule=rule, cause=cause, applied=applied, message_index=index))


def test_tool_steps_have_no_message_index_and_message_steps_have_one():
    with pytest.raises(ValidationError, match="message_index"):
        PlanStep.model_validate(
            _step(rule="canonical_tool_order", cause="schema_ordering", message_index=0)
        )
    with pytest.raises(ValidationError, match="message_index"):
        PlanStep.model_validate(_step(message_index=None))


def test_every_rule_accepts_its_own_cause():
    PlanStep.model_validate(_step())
    PlanStep.model_validate(_step(rule="move_retrieved_content_late", cause="retrieval_placement"))
    PlanStep.model_validate(
        _step(rule="canonical_tool_order", cause="schema_ordering", message_index=None)
    )
    PlanStep.model_validate(
        _step(rule="consolidate_template_variants", cause="template_variant", applied=False)
    )


def test_cost_after_and_overall_after_come_together():
    no_projection = _example()
    no_projection["overall_after"] = None
    with pytest.raises(ValidationError, match="overall_after"):
        AnalysisResult.model_validate(no_projection)
    no_cost = _example()
    no_cost["cost_estimate"]["input_cost_after_usd"] = None
    with pytest.raises(ValidationError, match="input_cost_after_usd"):
        AnalysisResult.model_validate(no_cost)
    neither = _example()
    neither["recommendations"] = []  # nothing applied, so nothing to project
    neither["overall_after"] = None
    neither["cost_estimate"]["input_cost_after_usd"] = None
    AnalysisResult.model_validate(neither)


def test_projected_stats_are_simulated_never_measured():
    rec = _recommendation()
    for key in ("before", "after"):
        with pytest.raises(ValidationError, match="simulated"):
            Recommendation.model_validate({**rec, key: {**rec[key], "provenance": "measured"}})
    example = _example()
    example["overall_after"]["provenance"] = "measured"
    with pytest.raises(ValidationError, match="simulated"):
        AnalysisResult.model_validate(example)


def test_recommendation_template_ids_are_unique():
    example = _example()
    example["recommendations"].append(example["recommendations"][0])
    with pytest.raises(ValidationError, match="duplicate"):
        AnalysisResult.model_validate(example)


def test_example_request_must_be_a_logged_request():
    example = _example()
    example["recommendations"][0]["example_request_id"] = "ghost"
    with pytest.raises(ValidationError, match="ghost"):
        AnalysisResult.model_validate(example)


# --- Devin review: the other direction of each rule ---------------------------------


def test_example_request_must_belong_to_the_recommendations_template():
    example = _example()
    other = json.loads(json.dumps(example["templates"][0]))
    other["template_id"] = "other"
    example["templates"].append(other)
    example["requests"][0]["template_id"] = "other"  # r1 now belongs to another template
    example["recommendations"][0]["example_request_id"] = "r1"
    with pytest.raises(ValidationError, match="template"):
        AnalysisResult.model_validate(example)


def test_an_applied_step_needs_after_stats():
    rec = _recommendation(after=None, example_request_id=None, prompt_diff=None)
    with pytest.raises(ValidationError, match="exactly when"):
        Recommendation.model_validate(rec)


def test_overall_after_exists_exactly_when_a_step_was_applied():
    advice = {
        "rule": "consolidate_template_variants", "cause": "template_variant", "applied": False,
        "message_index": 0, "detail": "Consolidate on one version.",
    }  # fmt: skip
    nothing_applied = _example()
    nothing_applied["recommendations"] = [
        _recommendation(steps=[advice], after=None, example_request_id=None, prompt_diff=None)
    ]
    with pytest.raises(ValidationError, match="overall_after"):
        AnalysisResult.model_validate(nothing_applied)  # a projection with no applied step
    nothing_applied["overall_after"] = None
    nothing_applied["cost_estimate"]["input_cost_after_usd"] = None
    AnalysisResult.model_validate(nothing_applied)
    no_projection = _example()
    no_projection["overall_after"] = None
    no_projection["cost_estimate"]["input_cost_after_usd"] = None
    with pytest.raises(ValidationError, match="overall_after"):
        AnalysisResult.model_validate(no_projection)  # a step was applied but nothing projected
