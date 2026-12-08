import json
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

import pytest

from cachelens.report import render_report
from cachelens.result import AnalysisResult


class HTMLView(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.stack = []
        self.parts = []
        self.blocks = defaultdict(list)
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag not in {"meta", "br", "hr", "img", "input", "link"}:
            self.stack.append((tag, attrs.get("id")))

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_data(self, data):
        if any(tag == "style" for tag, _ in self.stack):
            return
        self.parts.append(data)
        for _, id_ in self.stack:
            if id_:
                self.blocks[id_].append(data)

    @property
    def text(self):
        return " ".join("".join(self.parts).split())

    def block(self, id_):
        return " ".join("".join(self.blocks[id_]).split())


@pytest.fixture
def payload():
    return json.loads((Path(__file__).parent / "fixtures/analysis-result.example.json").read_text())


def test_report_identifies_the_unmapped_rate_as_a_rendering_diagnostic(payload):
    # Rendering quality is identified separately from simulation and pricing provenance.
    payload["metadata"]["unmapped_segment_rate"] = 0.25
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    diagnostic = doc.block("rendering-diagnostic")
    assert "25.0%" in diagnostic
    assert "rendering diagnostic" in diagnostic
    assert "estimated" not in diagnostic


def test_report_shows_source_stats_and_is_deterministic(payload):
    # Preserve the supplied metrics and cause order without modifying or recomputing analysis.
    result = AnalysisResult.model_validate(payload)
    before = result.model_dump_json()
    html = render_report(result)
    doc = HTMLView(html)
    assert "8.0%" in doc.block("overview")
    assert "50.0%" in doc.block("overview")
    assert "16 of 200 prompt tokens" in doc.block("overview")
    assert "support-bot" in doc.block("template-1")
    assert doc.block("template-1").index("cold_start") < doc.block("template-1").index(
        "dynamic_field"
    )
    assert "80 tokens" in doc.block("template-1")
    assert "Qwen/Qwen2.5-0.5B-Instruct" in doc.text
    assert render_report(result) == html
    assert result.model_dump_json() == before


def test_report_groups_token_count_digits(payload):
    # Large token counts are readable at a glance.
    payload["overall"].update(prompt_tokens=1916001, cached_tokens=940512)
    payload["templates"][0]["stats"].update(prompt_tokens=1916001, cached_tokens=940512)
    payload["templates"][0]["top_causes"][0]["tokens_lost"] = 12345
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "940,512 of 1,916,001 prompt tokens" in doc.block("overview")
    assert "940,512 / 1,916,001 tokens" in doc.block("template-1")
    assert "12,345 tokens" in doc.block("template-1")
    assert "940,512 / 1,916,001 prompt tokens" in doc.block("projection-before")


@pytest.mark.parametrize("provenance", ["measured", "estimated"])
def test_report_preserves_each_stats_blocks_provenance(payload, provenance):
    # A template's own provenance is visible even when the overall run is simulated.
    payload["templates"][0]["stats"]["provenance"] = provenance
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "simulated" in doc.block("overview")
    assert provenance in doc.block("template-1")


def test_report_handles_empty_results_and_zero_rates(payload):
    # A valid empty run displays zero rates and an explicit empty template state.
    payload.update(
        templates=[],
        requests=[],
        misses=[],
        recommendations=[],
        overall_after=None,
        cost_estimate=None,
    )
    payload["metadata"].update(request_count=0, provenance=["simulated"])
    payload["overall"].update(
        request_count=0,
        prompt_tokens=0,
        cached_tokens=0,
        hit_count=0,
        hit_rate=0,
        cached_token_share=0,
    )
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "0.0%" in doc.block("overview")
    assert "No templates were recorded" in doc.text
    assert "nan" not in doc.block("overview").lower()


def test_report_treats_untrusted_identifiers_as_text(payload):
    # Hostile IDs and template expressions are displayed literally without active markup.
    hostile = '支援 {{ 7 * 7 }} <script>alert("id")</script><img src=x onerror=alert(1)>'
    payload["metadata"]["tokenizer_id"] = hostile
    payload["templates"][0]["template_id"] = hostile
    for field in ["requests", "misses", "recommendations"]:
        for row in payload[field]:
            row["template_id"] = hostile
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert hostile in doc.text
    assert not any(tag in {"script", "img", "iframe", "object"} for tag, _ in doc.tags)
    assert not any(key.startswith("on") for _, attrs in doc.tags for key in attrs)


def test_report_explains_miss_location_and_evidence(payload):
    # Each miss retains its reference, rendered-prompt offsets, cause and supporting excerpt.
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "No reference divergence recorded" in doc.block("miss-1")
    second = doc.block("miss-2")
    for value in [
        "r2",
        "support-bot",
        "simulated",
        "dynamic_field",
        "r1",
        "Token offset 21",
        "Character offset 52",
        "Message index 0",
        "system",
        "dynamic_field.volatile_pattern",
        "iso_timestamp",
        "varying_chars: 20",
        "[45, 65)",
        "2026-10-24T10:31:07Z",
    ]:
        assert value in second


def test_report_preserves_zero_locations_and_tool_schema_flag(payload):
    # Zero positions and a tool index remain visible rather than disappearing as falsey values.
    d = payload["misses"][1]["divergence"]
    d.update(
        token_index=0,
        char_index=0,
        message_index=None,
        tool_index=0,
        role=None,
        segment_kind="tool",
        in_tool_schema=True,
    )
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    for value in ["Token offset 0", "Character offset 0", "Tool index 0", "Tool schema: yes"]:
        assert value in doc.block("miss-2")


def test_report_keeps_all_misses_and_escapes_evidence(payload):
    # Evidence is literal text, including hostile excerpts, facts and references to other requests.
    hostile = "<img src=x onerror=alert(1)>{{ 7 * 7 }}"
    evidence = payload["misses"][1]["cause"]["evidence"]
    evidence.update(detail=hostile, facts={hostile: hostile, "zero": 0, "flag": False})
    evidence["spans"][0].update(request_id="r1", excerpt=hostile)
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "r1" in doc.block("miss-1")
    assert "r2" in doc.block("miss-2")
    assert hostile in doc.block("miss-2")
    assert "Excerpt from r1" in doc.block("miss-2")
    assert "zero: 0" in doc.block("miss-2")
    assert "flag: False" in doc.block("miss-2")
    assert not any(tag in {"script", "img", "iframe", "object"} for tag, _ in doc.tags)


def test_report_states_when_no_miss_evidence_is_available(payload):
    # An empty miss vector is disclosed explicitly even when aggregate cause summaries exist.
    payload["misses"] = []
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "No miss evidence was recorded" in doc.block("evidence")


def test_report_recommendations_show_plan_diff_and_source_stats(payload):
    # The plan shows its original/projected statistics and preserves the complete unified diff.
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    plan = doc.block("recommendation-1")
    for value in [
        "support-bot",
        "8.0%",
        "40.0%",
        "simulated",
        "Applied in simulation",
        "move_dynamic_field_late",
        "Message index 0",
        "r2",
    ]:
        assert value in plan
    assert "".join(doc.blocks["diff-1"]) == payload["recommendations"][0]["prompt_diff"]
    assert "40.0%" in doc.block("projection")


def test_report_advice_has_no_invented_after_stats_or_diff(payload):
    # Non-applied advice discloses missing re-simulation and diff instead of claiming improvement.
    rec = payload["recommendations"][0]
    rec.update(after=None, prompt_diff=None, example_request_id=None)
    rec["steps"][0].update(
        rule="consolidate_template_variants",
        cause="template_variant",
        applied=False,
        detail="Consider consolidating template variants.",
    )
    payload["overall_after"] = None
    payload["cost_estimate"]["input_cost_after_usd"] = None
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    plan = doc.block("recommendation-1")
    assert "Not applied" in plan
    assert "No steps were applied in simulation" in plan
    assert "No prompt diff was recorded" in plan
    assert "No overall re-simulation was recorded" in doc.block("projection")
    assert "40.0%" not in plan
    assert "After: not available" in doc.block("cost")


def test_report_empty_recommendations_are_explicit(payload):
    # Missing recommendations are reported as absent rather than a finding that no fixes exist.
    payload.update(recommendations=[], overall_after=None, cost_estimate=None)
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "No recommendations were recorded" in doc.block("recommendations")
    assert "cost" not in doc.blocks


def test_report_escapes_recommendation_text_and_retains_diff_newlines(payload):
    # Diff and instruction markup stays literal, including a leading newline in the diff.
    hostile = '<script>alert("diff")</script>{{ 7 * 7 }}'
    rec = payload["recommendations"][0]
    rec["steps"][0]["detail"] = hostile
    rec["prompt_diff"] = "\n" + hostile
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert hostile in doc.block("recommendation-1")
    assert "".join(doc.blocks["diff-1"]) == "\n" + hostile
    assert not any(tag in {"script", "img", "iframe", "object"} for tag, _ in doc.tags)


@pytest.mark.parametrize("zero", [False, True])
def test_report_labels_optional_cost_scenarios_and_keeps_source_as_text(payload, zero):
    # Pricing scenarios retain zero values, provenance, source, date and rates without
    # executable URLs, and format amounts as `cachelens analyze` does.
    cost = payload["cost_estimate"]
    cost["source_url"] = "javascript:alert('price')"
    cost.update(input_cost_before_usd=0.2673851, input_cost_after_usd=12345.678)
    if zero:
        cost.update(input_cost_before_usd=0, input_cost_after_usd=0)
    payload["metadata"]["rule_set"] = "custom-rules"
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    section = doc.block("cost")
    for text in [
        "estimated from published pricing",
        "example-model",
        "2026-10-28",
        "javascript:alert('price')",
        "$0.4",
        "$0.1",
        "simulated custom-rules rules",
        "Before: $0.0000" if zero else "Before: $0.2674",
        "After: $0.0000" if zero else "After: $12,345.6780",
    ]:
        assert text in section
    assert "vLLM" not in section
    assert not any(attrs.get("href", "").startswith("javascript:") for _, attrs in doc.tags)


def test_report_puts_headline_results_before_miss_evidence(payload):
    # Projection, recommendations and cost come before the per-miss detail, and the nav
    # links every section in page order.
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    sections = [attrs["id"] for tag, attrs in doc.tags if tag == "section"]
    links = [attrs["href"] for tag, attrs in doc.tags if tag == "a" and "href" in attrs]
    assert sections == [
        "overview",
        "templates",
        "projection",
        "recommendations",
        "verification",
        "cost",
        "evidence",
        "metadata",
    ]
    assert links == [f"#{id_}" for id_ in sections]


def test_report_projection_labels_before_and_after_independently(payload):
    # A measured baseline must not inherit the simulated projection's provenance label.
    payload["overall"]["provenance"] = "measured"
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    assert "measured" in doc.block("projection-before")
    assert "8.0%" in doc.block("projection-before")
    assert "simulated" in doc.block("projection-after")
    assert "40.0%" in doc.block("projection-after")


def test_report_orders_misses_by_tokens_lost(payload):
    # Costliest misses come first, ties keep file order, and each summary shows tokens lost.
    base = payload["misses"][1]
    payload["misses"] = [
        {**base, "request_id": rid, "tokens_lost": lost}
        for rid, lost in [("a", 64), ("b", 1200), ("c", 64), ("d", 300)]
    ]
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    order = [doc.block(f"miss-{i}").split()[0] for i in range(1, 5)]
    assert order == ["b", "d", "a", "c"]
    assert "1,200 tokens lost" in doc.block("miss-1")


@pytest.fixture
def verified():
    path = Path(__file__).parent / "fixtures/analysis-result.verified.example.json"
    return json.loads(path.read_text())


def test_report_says_when_a_result_was_not_verified(payload):
    # An unverified result says so in one line and shows no measured numbers.
    doc = HTMLView(render_report(AnalysisResult.model_validate(payload)))
    block = doc.block("verification")
    assert "Not verified" in block
    assert "cachelens verify" in block
    assert "measured" not in block


def test_report_verification_shows_engine_and_measured_before_after(verified):
    # The replay's engine, trial count and both variants' measured stats are shown and labeled.
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    header = doc.block("verification-engine")
    assert "measured on vLLM CPU" in doc.block("verification")
    assert "Qwen/Qwen2.5-0.5B-Instruct" in header
    assert "7ae557604adf67be50417f59c2c2f167def9a775" in header
    assert "block size 16" in header
    assert "3 trials" in header
    original, recommended = (
        doc.block("verification-original"),
        doc.block("verification-recommended"),
    )
    assert "8.0%" in original and "16 / 200 tokens" in original and "50.0%" in original
    assert "40.0%" in recommended and "80 / 200 tokens" in recommended
    assert "1.84 s" in original and "1.21 s" in recommended


def test_report_verification_ttft_is_not_presented_as_a_benchmark(verified):
    # TTFT is wall-clock time on a shared runner, shown with its trial count.
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    note = doc.block("verification-ttft-note")
    assert "3 trials" in note
    assert "median across requests" in note
    assert "request's median" in note
    assert "not a benchmark" in note


@pytest.mark.parametrize(
    ("agreed", "win", "label", "rate"),
    [(2, True, "Win", "100.0%"), (1, False, "No win", "50.0%")],
)
def test_report_win_always_carries_its_agreement_rate_and_threshold(
    verified, agreed, win, label, rate
):
    # A per-template verdict never appears without the rate and the threshold it was judged by.
    agreement = verified["verification"]["agreement"]
    agreement["templates"][0].update(agreed=agreed, rate=agreed / 2, win=win)
    agreement["overall_rate"] = agreed / 2
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    row = doc.block("verification-template-1")
    assert row.split()[0] == "support-bot"
    assert label in row and rate in row and "95.0%" in row
    assert ("No win" in row) is not win
    assert "16 → 80 tokens" in row
    assert rate in doc.block("verification-agreement")
    assert "judge: none" in doc.block("verification-agreement")


def test_report_verification_handles_a_null_overall_rate(verified):
    # An empty verified run has no overall agreement rate: it is unavailable, not 0%.
    zero = dict(
        request_count=0,
        prompt_tokens=0,
        cached_tokens=0,
        hit_count=0,
        hit_rate=0,
        cached_token_share=0,
    )
    verified.update(
        templates=[],
        requests=[],
        misses=[],
        recommendations=[],
        overall_after=None,
        cost_estimate=None,
    )
    verified["metadata"].update(request_count=0, provenance=["simulated", "measured"])
    verified["overall"].update(zero)
    v = verified["verification"]
    v["agreement"].update(templates=[], overall_rate=None)
    for name in ("original", "recommended"):
        v[name]["stats"].update(zero)
        v["simulation_gap"][name]["simulated"].update(zero)
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    block = doc.block("verification-agreement")
    assert "not available" in block
    assert "0.0%" not in block
    assert "No templates were replayed" in block


def test_report_simulation_gap_puts_simulated_beside_measured_and_escapes_ids(verified):
    # Each variant's simulated share sits next to the measured one; ids are untrusted text.
    hostile = "<img src=x onerror=alert(1)>r2"
    verified = json.loads(json.dumps(verified).replace('"r2"', json.dumps(hostile)))
    gap = verified["verification"]["simulation_gap"]
    gap["recommended"]["flagged_request_ids"] = [hostile]
    gap["recommended"]["prompt_mismatch_request_ids"] = ["r1", hostile]
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    original, recommended = doc.block("gap-original"), doc.block("gap-recommended")
    assert "simulated 8.0%" in original and "measured 8.0%" in original
    assert "0 flagged" in original and "0 prompt mismatches" in original
    assert "simulated 40.0%" in recommended and "measured 40.0%" in recommended
    assert "1 flagged" in recommended and hostile in recommended
    assert "2 prompt mismatches" in recommended and f"r1, {hostile}" in recommended
    assert not any(tag == "img" for tag, _ in doc.tags)


@pytest.mark.parametrize(
    ("threshold", "win", "comparison"),
    [
        (0.5001, False, "below threshold"),
        (0.5, True, "meets threshold"),
        (0.4999, True, "meets threshold"),
    ],
)
def test_report_threshold_comparison_uses_unrounded_values(verified, threshold, win, comparison):
    # Identical rounded percentages still explain which side of the threshold earned the verdict.
    agreement = verified["verification"]["agreement"]
    agreement.update(threshold=threshold, overall_rate=0.5)
    agreement["templates"][0].update(agreed=1, rate=0.5, win=win)
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    row = doc.block("verification-template-1")
    assert "50.0% agreement, threshold 50.0%" in row
    assert f"{comparison} (unrounded)" in row
    assert ("No win" in row) is not win
    assert f"{comparison} (unrounded)" in doc.block("verification-overall-agreement")


def test_report_gap_explains_per_request_cached_token_counts(verified):
    # The flag's block-sized threshold applies to request token counts, not aggregate shares.
    doc = HTMLView(render_report(AnalysisResult.model_validate(verified)))
    note = doc.block("verification-gap-note")
    assert "aggregate" in note
    assert "per-request cached-token counts" in note
    assert "more than one block" in note
