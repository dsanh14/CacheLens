"""``tests/fixtures/verify-trace.jsonl`` (CAC-53): the trace for the first real ``verify`` run.

It has to stay tiny (the CPU runner is slow) and has to give ``verify`` something to
do: exactly one fixable fault. These tests use the tiny tokenizer; the numbers for
the real tokenizer are in docs/requests/verify-workflow.md.
"""

from pathlib import Path

import pytest
from conftest import TINY_TOKENIZER
from test_verify import BLOCK, Scripted, _replay

from cachelens.analyze import AnalysisConfig, run_analysis
from cachelens.records import read_jsonl
from cachelens.verify import verify

TRACE = Path(__file__).parent / "fixtures" / "verify-trace.jsonl"
MAX_MODEL_LEN = 1024  # the gate container's --max-model-len


@pytest.fixture(scope="module")
def records():
    return read_jsonl(TRACE)


def test_trace_is_tiny(records, renderer):
    assert len(records) == 6
    assert {r.model for r in records} == {"Qwen/Qwen2.5-0.5B-Instruct"}
    # The tiny tokenizer splits finer than Qwen's, so this bound is the safe side.
    assert max(len(renderer.render(r).token_ids) for r in records) + 32 <= MAX_MODEL_LEN


@pytest.mark.parametrize("block_size", [16, 32])
def test_trace_has_exactly_one_fixable_fault(records, renderer, block_size):
    config = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=block_size)
    result = run_analysis(records, config, renderer).result
    (rec,) = result.recommendations
    assert [(s.rule, s.applied) for s in rec.steps] == [("move_dynamic_field_late", True)]
    assert {m.cause.label for m in result.misses} == {"cold_start", "dynamic_field"}
    gain = result.overall_after.cached_token_share - result.overall.cached_token_share
    assert gain >= 0.5


@pytest.mark.parametrize("block_size", [BLOCK, 32])  # 32 is the gate container's block size
def test_trace_verifies_end_to_end_on_a_scripted_engine(records, renderer, block_size):
    config = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=block_size)
    run = run_analysis(records, config, renderer)
    engine = Scripted({
        "original": _replay([a.record for a in run.analyzed], renderer, "original",
                            block=block_size),
        "recommended": _replay(run.restructured, renderer, "recommended", block=block_size),
    })  # fmt: skip
    v = verify(records, engine, config=config, renderer=renderer, trials=2).result.verification
    (template,) = v.agreement.templates
    assert v.engine.block_size == block_size
    assert template.template_id == "harbor-support" and template.win
    assert v.recommended.stats.cached_token_share > v.original.stats.cached_token_share
