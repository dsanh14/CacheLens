import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cachelens.result import (
    SCHEMA_PATH,
    SCHEMA_VERSION,
    AnalysisResult,
    BehaviorAgreement,
    CacheStats,
    CostEstimate,
    PlanStep,
    Recommendation,
    schema_json,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = REPO_ROOT / "tests" / "fixtures" / "analysis-result.example.json"
VERIFIED_PATH = EXAMPLE_PATH.with_name("analysis-result.verified.example.json")


def test_committed_schema_matches_model():
    """Fails when AnalysisResult changes without regenerating the schema.

    Regenerate with: uv run cachelens schema -o schemas/analysis-result.schema.json
    """
    assert SCHEMA_PATH.read_text() == schema_json()


def test_schema_path_is_in_repo():
    assert SCHEMA_PATH == REPO_ROOT / "schemas" / "analysis-result.schema.json"


# Models whose numbers are configuration or positions in a prompt, not measurements.
STRUCTURAL_MODELS = {"RunMetadata", "Divergence", "EvidenceSpan", "PlanStep", "EngineIdentity"}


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


@pytest.mark.parametrize("name", ["analysis-result.example", "analysis-result.verified.example"])
def test_example_result_round_trips(name):
    example = json.loads(EXAMPLE_PATH.with_name(f"{name}.json").read_text())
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


def test_schema_version_is_0_3_0():
    assert SCHEMA_VERSION == "0.3.0"
    assert _example()["metadata"]["schema_version"] == "0.3.0"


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


# --- v0.3.0: verification (measured replay, agreement, simulation gap) -----------


def _verified() -> dict:
    """The example plus a measured replay; the plain example stays unverified."""
    return json.loads(VERIFIED_PATH.read_text())


def _with_verification(mutate) -> dict:
    """The example, with ``mutate`` applied to its verification block."""
    example = _verified()
    mutate(example["verification"])
    return example


def test_example_exercises_verification():
    assert AnalysisResult.model_validate(_example()).verification is None
    v = AnalysisResult.model_validate(_verified()).verification
    assert v is not None
    assert v.provenance == v.original.provenance == v.agreement.provenance == "measured"
    assert v.original.stats.provenance == v.recommended.stats.provenance == "measured"
    assert v.simulation_gap.original.simulated.provenance == "simulated"
    assert v.agreement.templates[0].win


def test_verified_example_differs_only_by_its_replay():
    plain, verified = _example(), _verified()
    verified["verification"] = None
    verified["metadata"]["provenance"].remove("measured")
    verified["metadata"]["chat_template_hash"] = plain["metadata"]["chat_template_hash"]
    assert verified == plain


@pytest.mark.parametrize("label", ["fixture", "simulated", "estimated"])
def test_verification_is_only_ever_measured(label):
    """A fixture replay has no place in the contract; there is no label for it."""
    for path in ((), ("original",), ("agreement",), ("agreement", "templates", 0)):

        def relabel(v, path=path):
            for key in path:
                v = v[key]
            v["provenance"] = label

        with pytest.raises(ValidationError, match="provenance"):
            AnalysisResult.model_validate(_with_verification(relabel))
    schema = json.loads(schema_json())
    assert schema["$defs"]["Verification"]["properties"]["provenance"]["const"] == "measured"


def test_measured_stats_must_be_labeled_measured():
    def relabel(v):
        v["recommended"]["stats"]["provenance"] = "simulated"

    with pytest.raises(ValidationError, match="measured"):
        AnalysisResult.model_validate(_with_verification(relabel))


def test_gap_simulation_must_be_labeled_simulated():
    def relabel(v):
        v["simulation_gap"]["original"]["simulated"]["provenance"] = "measured"

    with pytest.raises(ValidationError, match="simulated"):
        AnalysisResult.model_validate(_with_verification(relabel))


def test_metadata_lists_measured_when_verification_is_present():
    example = _verified()
    example["metadata"]["provenance"].remove("measured")
    with pytest.raises(ValidationError, match="measured"):
        AnalysisResult.model_validate(example)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("block_size", 32),
        ("tokenizer_id", "other/tokenizer"),
        ("chat_template_hash", "sha256:" + "0" * 64),
    ],
)
def test_verification_engine_must_match_the_analysis(field, value):
    def change(v):
        v["engine"][field] = value

    with pytest.raises(ValidationError, match=field):
        AnalysisResult.model_validate(_with_verification(change))


def test_engine_hash_matches_whatever_the_case_of_its_hex_digits():
    def upper(v):
        v["engine"]["chat_template_hash"] = (
            "sha256:" + v["engine"]["chat_template_hash"][7:].upper()
        )

    assert AnalysisResult.model_validate(_with_verification(upper)).verification


def test_verification_covers_every_analyzed_request():
    def drop(v):
        v["original"]["stats"].update(request_count=1, hit_count=0, hit_rate=0.0)

    with pytest.raises(ValidationError, match="request"):
        AnalysisResult.model_validate(_with_verification(drop))


@pytest.mark.parametrize(
    "change",
    [
        {"rate": 0.5, "agreed": 1},  # below the threshold
        {"cached_tokens_recommended": 16},  # no measured cache gain
    ],
)
def test_win_needs_agreement_and_a_measured_cache_gain(change):
    def lose(v):
        v["agreement"]["templates"][0].update(change)
        v["agreement"]["overall_rate"] = v["agreement"]["templates"][0]["rate"]

    with pytest.raises(ValidationError, match="win"):
        AnalysisResult.model_validate(_with_verification(lose))


def test_a_qualifying_template_must_be_marked_a_win():
    def unmark(v):
        v["agreement"]["templates"][0]["win"] = False

    with pytest.raises(ValidationError, match="win"):
        AnalysisResult.model_validate(_with_verification(unmark))


def test_agreement_rate_must_match_its_counts():
    def skew(v):
        v["agreement"]["templates"][0]["rate"] = 0.99

    with pytest.raises(ValidationError, match="rate"):
        AnalysisResult.model_validate(_with_verification(skew))


def test_agreed_cannot_exceed_the_request_count():
    def inflate(v):
        v["agreement"]["templates"][0]["agreed"] = 3

    with pytest.raises(ValidationError, match="agreed"):
        AnalysisResult.model_validate(_with_verification(inflate))


def test_agreement_must_name_known_templates_once():
    def rename(v):
        v["agreement"]["templates"][0]["template_id"] = "nope"

    def repeat(v):
        v["agreement"]["templates"].append(v["agreement"]["templates"][0])

    for mutate in (rename, repeat):
        with pytest.raises(ValidationError, match="template"):
            AnalysisResult.model_validate(_with_verification(mutate))


@pytest.mark.parametrize("field", ["flagged_request_ids", "prompt_mismatch_request_ids"])
def test_gap_request_ids_must_be_analyzed_requests(field):
    def add(v):
        v["simulation_gap"]["recommended"][field] = ["ghost"]

    with pytest.raises(ValidationError, match="ghost"):
        AnalysisResult.model_validate(_with_verification(add))


def test_ttft_and_trials_are_bounded():
    def negative(v):
        v["original"]["ttft_median_s"] = -0.1

    def no_trials(v):
        v["trials"] = 0

    for mutate in (negative, no_trials):
        with pytest.raises(ValidationError):
            AnalysisResult.model_validate(_with_verification(mutate))


@pytest.mark.parametrize("overall", [0.0, None])
def test_overall_rate_must_match_the_templates(overall):
    def contradict(v):
        v["agreement"]["overall_rate"] = overall

    with pytest.raises(ValidationError, match="overall_rate"):
        AnalysisResult.model_validate(_with_verification(contradict))


def test_overall_rate_is_null_exactly_when_nothing_was_replayed():
    def empty(v):
        v["agreement"].update(templates=[], overall_rate=None)

    def empty_with_rate(v):
        v["agreement"].update(templates=[], overall_rate=1.0)

    assert BehaviorAgreement.model_validate(_with_verification(empty)["verification"]["agreement"])
    with pytest.raises(ValidationError, match="overall_rate"):
        BehaviorAgreement.model_validate(
            _with_verification(empty_with_rate)["verification"]["agreement"]
        )


@pytest.mark.parametrize("field", ["flagged_request_ids", "prompt_mismatch_request_ids"])
def test_gap_lists_name_each_request_once(field):
    def repeat(v):
        v["simulation_gap"]["original"][field] = ["r1", "r1"]

    with pytest.raises(ValidationError, match="at most once"):
        AnalysisResult.model_validate(_with_verification(repeat))


# --- Marc's review of #45: agreement and the gap cover every analyzed request ----


def test_agreement_cannot_leave_a_template_out():
    def drop(v):
        v["agreement"].update(templates=[], overall_rate=None)

    with pytest.raises(ValidationError, match="agreement must cover every analyzed request"):
        AnalysisResult.model_validate(_with_verification(drop))


def test_agreement_template_counts_must_match_its_requests():
    def shrink(v):
        v["agreement"]["templates"][0].update(request_count=1, agreed=1)

    with pytest.raises(ValidationError, match="agreement must cover every analyzed request"):
        AnalysisResult.model_validate(_with_verification(shrink))


@pytest.mark.parametrize("variant", ["original", "recommended"])
def test_gap_simulation_must_cover_every_analyzed_request(variant):
    def inflate(v):
        v["simulation_gap"][variant]["simulated"]["request_count"] = 7

    with pytest.raises(ValidationError, match=f"simulation_gap.{variant}"):
        AnalysisResult.model_validate(_with_verification(inflate))
