import ast
import random
from pathlib import Path

import pytest
from conftest import TINY_TOKENIZER

from cachelens.eval.classifier import (
    EVAL_SEED_RANGE,
    EVAL_SEEDS,
    Condition,
    metrics,
    render_markdown,
    run_condition,
    truth_labels,
)
from cachelens.synth import SynthConfig, generate

PACKAGE = Path(__file__).resolve().parents[1] / "cachelens"
ANALYSIS_MODULES = ["analyze", "classify", "divergence", "grouping", "render", "simulator",
                    "volatile", "records", "result"]  # fmt: skip


def test_metrics_per_class():
    pairs = [("a", "a"), ("a", "a"), ("a", "b"), ("b", "b"), ("c", "b")]
    m = metrics(pairs)
    assert m["a"].precision == 1.0 and m["a"].recall == 2 / 3 and m["a"].support == 3
    assert m["b"].precision == 1 / 3 and m["b"].recall == 1.0
    assert m["c"].precision is None and m["c"].recall == 0.0 and m["c"].f1 == 0.0


def test_truth_is_cold_start_for_each_templates_first_request():
    trace = generate(SynthConfig(n_requests=30, n_templates=3, seed=1))
    firsts = {}
    for label in trace.labels:
        firsts.setdefault(label.template_id, label.request_id)
    for bounded, clean_miss in ((False, "unknown"), (True, "evicted")):
        truth = truth_labels(trace, bounded_cache=bounded)
        for label in trace.labels:
            expected = {"clean": clean_miss}.get(label.fault, label.fault)
            if firsts[label.template_id] == label.request_id:
                expected = "cold_start"
            assert truth[label.request_id] == expected


def test_small_eval_runs_and_renders(renderer):
    condition = Condition("tiny", "smoke test", n_requests=60, n_templates=5,
                          instruction_words=(40, 80))  # fmt: skip
    result = run_condition(condition, seeds=(7,), tokenizer_id=TINY_TOKENIZER,
                           renderer=renderer)  # fmt: skip
    assert result.pairs
    text = render_markdown([result], seeds=(7,), tokenizer_id=TINY_TOKENIZER)
    assert "| class |" in text and "Confusion matrix" in text and "seeds: 7 " in text


# Leakage checks: the classifier can't see the generator or the labels.


def _imports(module: str) -> set[str]:
    tree = ast.parse((PACKAGE / f"{module}.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_analysis_modules_never_import_the_generator_or_eval():
    for module in ANALYSIS_MODULES:
        imported = _imports(module)
        assert not any(name.startswith(("cachelens.synth", "cachelens.eval")) for name in imported)


# Runtime guard (tests/conftest.py): no test may seed the generator or a
# random.Random with a reserved evaluation seed, however the seed is computed.


def test_eval_seeds_are_reserved():
    assert all(seed in EVAL_SEED_RANGE for seed in EVAL_SEEDS)


@pytest.mark.parametrize("seed", [EVAL_SEED_RANGE.start, EVAL_SEED_RANGE.stop - 1])
def test_tests_cannot_use_an_evaluation_seed(seed):
    with pytest.raises(pytest.fail.Exception, match="reserved"):
        random.Random(seed)
    with pytest.raises(pytest.fail.Exception, match="reserved"):
        SynthConfig(seed=seed)


def test_tests_can_use_seeds_outside_the_reserved_range():
    for seed in (0, EVAL_SEED_RANGE.start - 1, EVAL_SEED_RANGE.stop):
        random.Random(seed)
        SynthConfig(seed=seed)
