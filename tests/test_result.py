import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cachelens.result import SCHEMA_PATH, AnalysisResult, CacheStats, schema_json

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
STRUCTURAL_MODELS = {"RunMetadata", "Divergence", "EvidenceSpan"}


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
