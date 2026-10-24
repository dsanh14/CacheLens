import pytest
from conftest import TINY_TOKENIZER

from cachelens.analyze import AnalysisConfig, simulate
from cachelens.divergence import find_divergences
from cachelens.records import RequestRecord
from cachelens.synth import SynthConfig, generate

B = 16
CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=B)


def run(records, renderer, **kw):
    analyzed = simulate(records, CONFIG, renderer)
    return analyzed, find_divergences(analyzed, B, **kw)


def rec(i, system, user="Hello there, how are you?", template="t", tools=None, model="m"):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        tools=tools, template_id=template,
    )  # fmt: skip


STATIC = "Follow the policy. " * 10


def test_first_request_in_a_template_has_no_reference(renderer):
    _, found = run([rec(0, "A " + STATIC)], renderer)
    assert found == [None]


def test_divergence_points_at_first_differing_char(renderer):
    a = rec(0, "Intro text that is long enough. Time 10:31. " + STATIC)
    b = rec(1, "Intro text that is long enough. Time 10:47. " + STATIC)
    analyzed, found = run([a, b], renderer)
    d = found[1]
    text = analyzed[1].rendered.text
    assert d.reference == 0
    assert text[: d.char_index] == analyzed[0].rendered.text[: d.char_index]
    assert text[d.char_index] == "4"
    assert d.segment.kind == "message" and d.segment.role == "system"
    assert d.token_index == analyzed[1].rendered.token_at_char(d.char_index)


def test_divergence_inside_first_block_uses_recent_window(renderer):
    # The system prompt starts with the varying value, so no full block is shared.
    a = rec(0, "7 " + STATIC)
    b = rec(1, "9 " + STATIC)
    _, found = run([a, b], renderer)
    assert found[1] is not None and found[1].reference == 0
    assert found[1].token_index < B


def test_first_block_divergence_searches_every_earlier_request(renderer):
    # The closest match is older than any fixed window of recent requests.
    records = [rec(0, "Zebra alpha " + STATIC)]
    records += [rec(i, f"Q{i} " + STATIC) for i in range(1, 21)]
    records.append(rec(21, "Zebra beta " + STATIC))
    analyzed, found = run(records, renderer)
    assert found[21].reference == 0
    assert analyzed[21].rendered.text[found[21].char_index :].startswith("beta")


def test_closest_request_is_found_however_many_share_its_prefix(renderer):
    # Ten requests share the first block; the oldest matches furthest into the next.
    opening = "Policy: "  # header + opening fill block one exactly with the tiny tokenizer
    records = [rec(0, opening + "Zebra alpha " + STATIC)]
    records += [rec(i, opening + f"Q{i} " + STATIC) for i in range(1, 10)]
    records.append(rec(10, opening + "Zebra beta " + STATIC))
    analyzed, found = run(records, renderer)
    assert found[10].reference == 0
    assert analyzed[10].rendered.text[found[10].char_index :].startswith("beta")


def test_references_stay_within_the_same_model(renderer):
    # The cache keys blocks by model, so another model's request can't explain a miss.
    a = rec(0, "Shared " + STATIC, model="m1")
    b = rec(1, "Shared " + STATIC, user="Another question here?", model="m2")
    c = rec(2, "Shared " + STATIC, user="A third question?", model="m1")
    _, found = run([a, b, c], renderer)
    assert found[1] is None  # nothing earlier for m2
    assert found[2].reference == 0  # not b, though b is newer and shares as much


def test_reference_comes_from_the_same_template(renderer):
    a = rec(0, "Shared opening paragraph for everyone here. " + STATIC, template="t1")
    b = rec(1, "Shared opening paragraph for everyone here. X" + STATIC, template="t2")
    _, found = run([a, b], renderer)
    assert found[1] is None


def test_longest_prefix_wins_and_ties_go_to_most_recent(renderer):
    base = "Opening line for the assistant prompt, fairly long. "
    a = rec(0, base + "Alpha " + STATIC)
    b = rec(1, base + "Alpine " + STATIC)
    c = rec(2, base + "Alpha " + STATIC, user="different user turn")
    d = rec(3, base + "Alpha " + STATIC, user="different user turn!")
    _, found = run([a, b, c, d], renderer)
    assert found[3].reference == 2  # c shares the most, and is newer than a


def test_tool_divergence_is_flagged(renderer):
    t1 = [
        {"type": "function", "function": {"name": "a"}},
        {"type": "function", "function": {"name": "b"}},
    ]
    t2 = list(reversed(t1))
    _, found = run([rec(0, STATIC, tools=t1), rec(1, STATIC, tools=t2)], renderer)
    assert found[1].segment.kind == "tool" and found[1].segment.index == 0
    assert found[1].in_tool_schema


def test_divergence_char_is_refined_past_a_multi_char_token(renderer):
    # <|im_end|> is one token; the reference spells out "<|imx" as characters, so the
    # first differing *token* starts four characters before the first differing char.
    a = rec(0, STATIC + "A<|imx")
    b = rec(1, STATIC + "A")
    analyzed, found = run([a, b], renderer)
    d = found[1]
    text = analyzed[1].rendered.text
    assert text[analyzed[1].rendered.token_spans[d.token_index][0] :].startswith("<|im_end|>")
    assert text[d.char_index :].startswith("_end|>")


def test_exact_repeat_matches_its_whole_prompt(renderer):
    # Ten identical requests: the chain is shared widely enough to use the trie.
    records = [rec(i, STATIC) for i in range(10)]
    analyzed, found = run(records, renderer)
    assert found[9].reference == 8
    assert found[9].token_index == len(analyzed[9].rendered.token_ids)


def _system_offset(a):
    seg = a.rendered.segments[0]
    assert seg.kind == "message" and seg.index == 0
    return seg.char_start


@pytest.mark.parametrize("fault", ["dynamic_field", "retrieval_placement"])
def test_golden_positions_on_synthetic_faults(renderer, fault):
    trace = generate(SynthConfig(n_requests=40, n_templates=2, fault_mix={fault: 1.0},
                                 instruction_words=(40, 80), seed=5))  # fmt: skip
    analyzed, found = run(trace.records, renderer)
    labels = {label.request_id: label for label in trace.labels}
    checked = 0
    for a, d in zip(analyzed, found, strict=True):
        if d is None:
            continue
        (span,) = labels[a.record.request_id].injected
        offset = _system_offset(a)
        assert offset + span["char_start"] <= d.char_index < offset + span["char_end"]
        checked += 1
    assert checked >= 30


def test_schema_ordering_divergence_lands_in_tools(renderer):
    trace = generate(SynthConfig(n_requests=40, n_templates=2, seed=6,
                                 fault_mix={"schema_ordering": 1.0},
                                 instruction_words=(40, 80)))  # fmt: skip
    analyzed, found = run(trace.records, renderer)
    misses = [d for a, d in zip(analyzed, found, strict=True) if d and a.is_miss]
    assert misses and all(d.segment is not None and d.segment.kind == "tool" for d in misses)
