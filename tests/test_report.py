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
