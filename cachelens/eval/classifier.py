"""Evaluate the miss classifier against synthetic ground truth on held-out seeds.

Ground truth for a missed request: ``cold_start`` if it is the first request of its
(true) template, otherwise the fault injected into that template. A later miss in
a clean template has no injected cause: it is scored against ``evicted`` when the
cache is bounded (the only way it can happen) and ``unknown`` otherwise.

Leakage guards: seeds in ``EVAL_SEED_RANGE`` are reserved for this evaluation, and
a runtime check in ``tests/conftest.py`` fails any test that seeds the generator
or a ``random.Random`` with one; the analysis modules never import the generator
or this module, and receive only the records, never the labels.
Classifier thresholds are fixed constants in ``classify.py``, not fit here.

Stress conditions change what the generator controls (template ids withheld,
short prompts, a different block size, a bounded cache) and are reported in
their own rows so the headline number can't hide them.

Usage: uv run python -m cachelens.eval.classifier --out docs/eval/classifier.md
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cachelens
from cachelens.analyze import AnalysisConfig, analyze
from cachelens.render import DEFAULT_TOKENIZER_ID, Renderer
from cachelens.synth import SynthConfig, SynthTrace, generate

EVAL_SEED_RANGE = range(1000, 2000)  # reserved: no test or development run uses these
EVAL_SEEDS = (1000, 1001, 1002, 1003, 1004)
MAIN_CAUSES = ("schema_ordering", "dynamic_field", "retrieval_placement", "template_variant")
LABELS = (*MAIN_CAUSES, "cold_start", "below_block", "evicted", "unknown")
PRECISION_TARGET = 0.9


@dataclass(frozen=True)
class Condition:
    name: str
    description: str
    n_requests: int = 1000
    n_templates: int = 10
    instruction_words: tuple[int, int] = (150, 400)
    include_template_id: bool = True
    block_size: int = 16
    capacity_blocks: int | None = None


CONDITIONS = (
    Condition("default", "Default synthetic mix, template ids provided."),
    Condition(
        "inferred-groups", "Template ids withheld; groups inferred.", include_template_id=False
    ),
    Condition("short-prompts", "Instructions of 20-40 words.", instruction_words=(20, 40)),
    Condition("block-32", "Block size 32 instead of 16.", block_size=32),
    Condition(
        "bounded-cache", "Cache capacity 2,000 blocks (eviction pressure).", capacity_blocks=2000
    ),
)


@dataclass(frozen=True)
class ClassMetrics:
    precision: float | None  # None when the class was never predicted
    recall: float | None  # None when the class never occurs in the truth
    f1: float | None
    support: int  # true instances
    predicted: int


@dataclass
class ConditionResult:
    condition: Condition
    pairs: list[tuple[str, str]] = field(default_factory=list)  # (truth, predicted)


def metrics(pairs: Sequence[tuple[str, str]]) -> dict[str, ClassMetrics]:
    truth = Counter(t for t, _ in pairs)
    predicted = Counter(p for _, p in pairs)
    correct = Counter(t for t, p in pairs if t == p)
    out = {}
    for label in sorted(set(truth) | set(predicted)):
        tp = correct[label]
        precision = tp / predicted[label] if predicted[label] else None
        recall = tp / truth[label] if truth[label] else None
        if precision and recall:
            f1 = 2 * precision * recall / (precision + recall)
        else:
            f1 = 0.0 if (precision is not None or recall is not None) else None
        out[label] = ClassMetrics(precision, recall, f1, truth[label], predicted[label])
    return out


def truth_labels(trace: SynthTrace, bounded_cache: bool = False) -> dict[str, str]:
    clean_miss = "evicted" if bounded_cache else "unknown"
    seen: set[str] = set()
    truth = {}
    for label in trace.labels:  # synthetic traces are already in timestamp order
        if label.template_id not in seen:
            seen.add(label.template_id)
            truth[label.request_id] = "cold_start"
        else:
            truth[label.request_id] = label.fault if label.fault != "clean" else clean_miss
    return truth


def run_condition(
    condition: Condition,
    seeds: Sequence[int] = EVAL_SEEDS,
    tokenizer_id: str = DEFAULT_TOKENIZER_ID,
    renderer: Renderer | None = None,
) -> ConditionResult:
    renderer = renderer or Renderer(tokenizer_id)
    config = AnalysisConfig(
        tokenizer_id=tokenizer_id,
        block_size=condition.block_size,
        capacity_blocks=condition.capacity_blocks,
    )
    result = ConditionResult(condition)
    for seed in seeds:
        trace = generate(
            SynthConfig(
                n_requests=condition.n_requests,
                n_templates=condition.n_templates,
                instruction_words=condition.instruction_words,
                include_template_id=condition.include_template_id,
                seed=seed,
            )
        )
        truth = truth_labels(trace, bounded_cache=condition.capacity_blocks is not None)
        analysis = analyze(trace.records, config, renderer)
        result.pairs.extend((truth[m.request_id], m.cause.label) for m in analysis.misses)
    return result


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _class_table(m: dict[str, ClassMetrics]) -> list[str]:
    lines = [
        "| class | precision | recall | F1 | support | predicted | precision ≥ 0.9 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label in [lab for lab in LABELS if lab in m]:
        c = m[label]
        target = ""
        if label in MAIN_CAUSES:
            target = "n/a" if c.precision is None else ("yes" if c.precision >= 0.9 else "**no**")
        lines.append(
            f"| {label} | {_fmt(c.precision)} | {_fmt(c.recall)} | {_fmt(c.f1)} | "
            f"{c.support} | {c.predicted} | {target} |"
        )
    return lines


def _confusion(pairs: Sequence[tuple[str, str]]) -> list[str]:
    counts = Counter(pairs)
    rows = [lab for lab in LABELS if any(t == lab for t, _ in pairs)]
    cols = [lab for lab in LABELS if any(p == lab for _, p in pairs)]
    lines = [
        "| truth \\ predicted | " + " | ".join(cols) + " |",
        "| --- | " + " | ".join("---" for _ in cols) + " |",
    ]
    for r in rows:
        lines.append(f"| {r} | " + " | ".join(str(counts[(r, c)]) for c in cols) + " |")
    return lines


def render_markdown(
    results: Sequence[ConditionResult], seeds: Sequence[int], tokenizer_id: str
) -> str:
    main = results[0]
    out = [
        "# Miss classifier evaluation",
        "",
        "Generated by `uv run python -m cachelens.eval.classifier --out docs/eval/classifier.md`.",
        "",
        f"- CacheLens {cachelens.__version__}; tokenizer `{tokenizer_id}`.",
        f"- Held-out evaluation seeds: {', '.join(map(str, seeds))} "
        f"(seeds {EVAL_SEED_RANGE.start}-{EVAL_SEED_RANGE.stop - 1} are reserved for "
        "evaluation; tests can't use them).",
        "- Each condition: per seed, a synthetic trace with the default fault mix "
        "(equal weights over clean and the four faults), analyzed with the vLLM rule set.",
        "- Only simulated misses are scored. Truth is `cold_start` for each template's first "
        "request, otherwise the template's injected fault.",
        "",
        "**Read this as consistency with the generator's fault model, not real-world "
        "accuracy.** Each synthetic template carries exactly one clean fault, which is the case "
        "the rules were designed for; real logs mix causes. The stress rows show how much the "
        "score depends on that.",
        "",
        f"## Main condition: {main.condition.name}",
        "",
        main.condition.description,
        f" {main.condition.n_requests} requests and {main.condition.n_templates} templates per "
        f"seed; block size {main.condition.block_size}; {len(main.pairs)} misses scored.",
        "",
        *_class_table(metrics(main.pairs)),
        "",
        "### Confusion matrix",
        "",
        *_confusion(main.pairs),
        "",
        "## Stress conditions",
        "",
        "| condition | description | misses | "
        + " | ".join(f"{c} P / R" for c in MAIN_CAUSES)
        + " | cold_start P / R | evicted P / R |",
        "| --- | --- | --- | " + " | ".join("---" for _ in MAIN_CAUSES) + " | --- | --- |",
    ]
    for res in results:
        m = metrics(res.pairs)

        def pr(label: str, m: dict[str, ClassMetrics] = m) -> str:
            c = m.get(label)
            return "-" if c is None else f"{_fmt(c.precision)} / {_fmt(c.recall)}"

        out.append(
            f"| {res.condition.name} | {res.condition.description} | {len(res.pairs)} | "
            + " | ".join(pr(c) for c in MAIN_CAUSES)
            + f" | {pr('cold_start')} | {pr('evicted')} |"
        )
    out += [
        "",
        "Under `bounded-cache`, a request in a faulted template can miss only because its "
        "earlier copy was evicted; the classifier then says `evicted` while the truth says the "
        "template's fault. Those recall losses are ambiguity in the ground truth, not "
        "necessarily classifier errors.",
    ]
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=Path("docs/eval/classifier.md"))
    parser.add_argument("--tokenizer", default=DEFAULT_TOKENIZER_ID)
    parser.add_argument("--seeds", type=int, nargs="+", default=list(EVAL_SEEDS))
    args = parser.parse_args()
    if any(seed not in EVAL_SEED_RANGE for seed in args.seeds):
        parser.error(
            f"evaluation seeds must be in {EVAL_SEED_RANGE.start}-{EVAL_SEED_RANGE.stop - 1}, "
            "the range reserved for evaluation"
        )
    renderer = Renderer(args.tokenizer)
    results = [run_condition(c, args.seeds, args.tokenizer, renderer) for c in CONDITIONS]
    args.out.write_text(render_markdown(results, args.seeds, args.tokenizer))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
