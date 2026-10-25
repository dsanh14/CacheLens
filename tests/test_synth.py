import json
import random
from collections import defaultdict

import pytest

from cachelens.records import read_jsonl
from cachelens.synth import (
    FAULTS,
    SynthConfig,
    _make_template,
    _replacement,
    generate,
    parse_mix,
    read_labels,
    write_trace,
)


def canonical(tools):
    return json.dumps(sorted(tools, key=lambda t: t["function"]["name"]), sort_keys=True)


def by_template(trace):
    groups = defaultdict(list)
    for record, label in zip(trace.records, trace.labels, strict=True):
        groups[label.template_id].append((record, label))
    return groups


def one_fault(fault, **kw):
    return generate(SynthConfig(n_requests=60, n_templates=2, fault_mix={fault: 1.0}, **kw))


def test_same_seed_same_trace_and_different_seed_differs():
    config = SynthConfig(n_requests=50, n_templates=5, seed=7)
    assert generate(config) == generate(config)
    assert generate(SynthConfig(n_requests=50, n_templates=5, seed=8)) != generate(config)


def test_sizes_and_every_template_used():
    trace = generate(SynthConfig(n_requests=40, n_templates=8, seed=1))
    assert len(trace.records) == len(trace.labels) == 40
    assert len({label.template_id for label in trace.labels}) == 8
    assert len({r.request_id for r in trace.records}) == 40


def test_default_mix_covers_every_fault():
    trace = generate(SynthConfig(n_requests=100, n_templates=10, seed=0))
    assert {label.fault for label in trace.labels} == set(FAULTS)


def test_timestamps_increase_and_are_seeded_not_wall_clock():
    trace = generate(SynthConfig(n_requests=20, n_templates=2, seed=3))
    stamps = [r.timestamp for r in trace.records]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)
    assert stamps[0].year == 2026


def test_clean_baseline_has_no_faults():
    for _, rows in by_template(one_fault("clean")).items():
        prefixes = {(r.messages[0]["content"], json.dumps(r.tools)) for r, _ in rows}
        assert len(prefixes) == 1
        assert all(label.fault == "clean" and not label.injected for _, label in rows)


def test_dynamic_field_label_marks_a_varying_span_near_the_top():
    for _, rows in by_template(one_fault("dynamic_field")).items():
        values = []
        for record, label in rows:
            (span,) = label.injected
            system = record.messages[0]["content"]
            values.append(system[span["char_start"] : span["char_end"]])
            assert span["message_index"] == 0 and span["char_start"] < 120
        assert len(set(values)) >= 0.9 * len(values)


def test_retrieval_documents_precede_static_instructions():
    for _, rows in by_template(one_fault("retrieval_placement")).items():
        tails = set()
        for record, label in rows:
            (span,) = label.injected
            system = record.messages[0]["content"]
            tails.add(system[span["char_end"] :])
            assert span["char_end"] - span["char_start"] > 200
            assert len(system) - span["char_end"] > 200  # static text follows the docs
        assert len(tails) == 1


def test_schema_ordering_only_changes_order():
    for _, rows in by_template(one_fault("schema_ordering")).items():
        assert len({canonical(r.tools) for r, _ in rows}) == 1
        assert len({json.dumps(r.tools) for r, _ in rows}) > 1
        assert len({r.messages[0]["content"] for r, _ in rows}) == 1


def test_template_variant_rotates_two_or_three_system_prompts():
    for _, rows in by_template(one_fault("template_variant")).items():
        systems = {r.messages[0]["content"] for r, _ in rows}
        assert 2 <= len(systems) <= 3
        variants = {label.variant for _, label in rows}
        assert len(variants) == len(systems)


def test_template_id_can_be_withheld_but_labels_keep_it():
    trace = generate(SynthConfig(n_requests=10, n_templates=2, include_template_id=False))
    assert all(r.template_id is None for r in trace.records)
    assert all(label.template_id for label in trace.labels)


def test_prompt_length_knob():
    short = generate(SynthConfig(n_requests=10, n_templates=2, instruction_words=(40, 60)))
    long = generate(SynthConfig(n_requests=10, n_templates=2, instruction_words=(400, 500)))
    length = lambda t: sum(len(r.messages[0]["content"]) for r in t.records)  # noqa: E731
    assert length(long) > 3 * length(short)


def test_write_trace_round_trips(tmp_path):
    trace = generate(SynthConfig(n_requests=12, n_templates=3, seed=2))
    path = tmp_path / "trace.jsonl"
    labels_path = write_trace(trace, path)
    assert labels_path == tmp_path / "trace.labels.jsonl"
    assert read_jsonl(path) == list(trace.records)
    assert read_labels(labels_path) == list(trace.labels)


def test_parse_mix():
    assert parse_mix("clean=1,dynamic_field=3") == {"clean": 0.25, "dynamic_field": 0.75}
    with pytest.raises(ValueError, match="bogus"):
        parse_mix("bogus=1")


def instruction_body(record):
    """The instruction paragraph: after the last blank line, before the sign-off."""
    return record.messages[0]["content"].rsplit("\n\n", 1)[1].split("\nAlways sign off as ")[0]


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("bounds", [(1, 1), (5, 9), (40, 60)])
def test_instruction_body_stays_within_word_bounds(fault, bounds):
    for record in one_fault(fault, instruction_words=bounds).records:
        assert bounds[0] <= len(instruction_body(record).split()) <= bounds[1]


def test_more_templates_than_base_names():
    trace = generate(SynthConfig(n_requests=60, n_templates=30))
    assert len({label.template_id for label in trace.labels}) == 30
    headers = {r.messages[0]["content"].split(",")[0] for r in trace.records}  # "You are <name>"
    assert len(headers) == 30


@pytest.mark.parametrize(
    "kwargs, field_name",
    [
        ({"n_templates": 0}, "n_templates"),
        ({"n_requests": -1}, "n_requests"),
        ({"instruction_words": (0, 0)}, "instruction_words"),
        ({"instruction_words": (10, 5)}, "instruction_words"),
        ({"fault_mix": {"clean": 0.0}}, "fault_mix"),
        ({"fault_mix": {"clean": -1.0, "dynamic_field": 2.0}}, "fault_mix"),
        ({"fault_mix": {"clean": float("nan")}}, "fault_mix"),
        ({"fault_mix": {"bogus": 1.0}}, "fault_mix"),
    ],
)
def test_invalid_config_is_rejected(kwargs, field_name):
    with pytest.raises(ValueError, match=field_name):
        SynthConfig(**kwargs)


@pytest.mark.parametrize("text", ["clean=0", "clean=-1,dynamic_field=2", "clean=abc", "clean=inf"])
def test_parse_mix_rejects_bad_weights(text):
    with pytest.raises(ValueError, match="clean"):
        parse_mix(text)


def test_variant_replacement_retries_until_the_sentence_differs():
    class ScriptedRng:  # first draw reproduces the original sentence, second doesn't
        def __init__(self):
            self.draws = iter([["same", "same"], ["other", "words"]])

        def choices(self, population, k):
            return next(self.draws)

    assert _replacement(ScriptedRng(), "Same same.") == "Other words."


def test_variant_prompts_are_distinct_even_with_one_word_instructions():
    # With one-word bodies, two replacements can draw the same word; every variant
    # label must still point at a different prompt.
    config = SynthConfig(instruction_words=(1, 1))
    # 1-word collisions happen ~1 in 200 seeds (17 here without the retry, first at
    # 2035). Seeds 1000-1999 are reserved for the classifier evaluation.
    for seed in range(2000, 5000):
        template = _make_template(0, "template_variant", "Atlas", config, random.Random(seed))
        assert len(set(template.instructions)) == len(template.instructions), seed
