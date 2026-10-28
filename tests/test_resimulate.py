"""Re-simulation of the restructured requests (CAC-27).

The property test at the bottom is a *structural* check: a restructured request
keeps its messages, roles, lines, and tools, only moved or reordered. It says
nothing about whether a model answers the same way; that is the Verify agreement
check's job.
"""

import json
from collections import Counter

import pytest
from conftest import TINY_TOKENIZER
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.records import RequestRecord
from cachelens.restructure import restructure
from cachelens.result import Evidence, Miss, MissCause
from cachelens.synth import SynthConfig, generate

CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=16)
MIN_GAIN = 0.2  # cached-token share, in absolute terms, for each applied fault type


def single_fault(fault, renderer):
    trace = generate(SynthConfig(n_requests=60, n_templates=2, seed=11,
                                 fault_mix={fault: 1.0}, instruction_words=(100, 200)))  # fmt: skip
    return analyze(trace.records, CONFIG, renderer)


@pytest.mark.parametrize("fault", ["dynamic_field", "retrieval_placement", "schema_ordering"])
def test_each_applied_fault_type_gains_cached_share(fault, renderer):
    result = single_fault(fault, renderer)
    assert len(result.recommendations) == 2
    for rec in result.recommendations:
        assert rec.after is not None and rec.after.provenance == "simulated"
        assert rec.after.request_count == rec.before.request_count
        assert rec.after.cached_token_share - rec.before.cached_token_share >= MIN_GAIN
    assert result.overall_after.cached_token_share >= result.overall.cached_token_share + MIN_GAIN


def test_advice_only_template_variants_have_no_after_stats(renderer):
    result = single_fault("template_variant", renderer)
    assert result.recommendations
    for rec in result.recommendations:
        assert rec.after is None and rec.prompt_diff is None
    assert result.overall_after == result.overall


def test_clean_trace_projects_no_change(renderer):
    result = single_fault("clean", renderer)
    assert result.recommendations == []
    assert result.overall_after == result.overall


def test_prompt_diff_shows_the_moved_line(renderer):
    result = single_fault("dynamic_field", renderer)
    for rec in result.recommendations:
        assert rec.example_request_id in {r.request_id for r in result.requests}
        removed = [ln[1:] for ln in rec.prompt_diff.splitlines() if ln.startswith("-") and
                   not ln.startswith("---")]  # fmt: skip
        added = [ln[1:] for ln in rec.prompt_diff.splitlines() if ln.startswith("+") and
                 not ln.startswith("+++")]  # fmt: skip
        assert rec.prompt_diff.startswith(f"--- {rec.example_request_id} (original)\n")
        assert set(removed) & set(added), "the dynamic line should move, not vanish"


def test_projection_is_deterministic(renderer):
    assert single_fault("retrieval_placement", renderer) == single_fault(
        "retrieval_placement", renderer
    )


# --- Structural invariant (structural only, not behavioral) --------------------

_word = st.sampled_from(
    ["alpha", "beta", "gamma", "delta", "policy", "order", "refund", "ticket", "status"]
)
_line = st.lists(_word, min_size=1, max_size=6).map(" ".join)


def _miss(request_id, label, message_index=0):
    facts = {} if message_index is None else {"message_index": message_index}
    return Miss(
        provenance="simulated", request_id=request_id, template_id="t", cached_tokens=0,
        reusable_prefix_tokens=16, tokens_lost=16, divergence=None,
        cause=MissCause(label=label, evidence=Evidence(rule="test", detail="", facts=facts)),
    )  # fmt: skip


@st.composite
def _template(draw):
    static = draw(st.lists(_line, min_size=2, max_size=6))
    at = draw(st.integers(0, len(static)))
    names = draw(st.lists(st.sampled_from("abcdef"), min_size=1, max_size=4, unique=True))
    tools = [{"type": "function", "function": {"name": n, "parameters": {"x": 1, "y": 2}}}
             for n in names]  # fmt: skip
    records = []
    for i in range(draw(st.integers(2, 5))):
        lines = [*static[:at], *draw(st.lists(_line, min_size=1, max_size=3)), *static[at:]]
        order = draw(st.permutations(tools))
        records.append(RequestRecord(
            request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
            messages=[{"role": "system", "content": "\n".join(lines)},
                      {"role": "user", "content": draw(_line)}],
            tools=[dict(reversed(t.items())) if draw(st.booleans()) else t for t in order],
            template_id="t",
        ))  # fmt: skip
    labels = draw(
        st.sets(
            st.sampled_from(
                ["dynamic_field", "retrieval_placement", "schema_ordering", "template_variant"]
            ),
            min_size=1,
        )
    )
    misses = [_miss("r1", label, None if label == "schema_ordering" else 0) for label in labels]
    return records, misses


def _lines(record):
    return Counter(ln for m in record.messages for ln in m["content"].splitlines() if ln.strip())


def _canonical(tools):
    return sorted(json.dumps(t, sort_keys=True) for t in tools or [])


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(_template())
def test_restructuring_moves_content_but_never_changes_it(case):
    records, misses = case
    out = restructure(records, ["t"] * len(records), misses).records
    for before, after in zip(records, out, strict=True):
        assert [m["role"] for m in after.messages] == [m["role"] for m in before.messages]
        assert _lines(after) == _lines(before)
        assert _canonical(after.tools) == _canonical(before.tools)
        assert after.request_id == before.request_id and after.model == before.model
