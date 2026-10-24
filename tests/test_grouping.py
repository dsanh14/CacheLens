from collections import defaultdict

import pytest

from cachelens.grouping import _system_text, assign_templates
from cachelens.records import RequestRecord
from cachelens.synth import SynthConfig, generate
from cachelens.volatile import find_volatile, mask_volatile


@pytest.mark.parametrize(
    ("text", "pattern"),
    [
        ("Current time: 2026-10-24T10:31:05Z", "iso_timestamp"),
        ("at 2026-10-24 10:31", "iso_timestamp"),
        ("Request ID: 3f2a9c1e-0b5d-4e8f-9a7b-6c5d4e3f2a1b", "uuid"),
        ("mail ana@example.com now", "email"),
        ("ts=1792834265", "long_digits"),
        ("commit 9fceb02d0ae598e95dc970b74767f19372d61af8", "hex_id"),
    ],
)
def test_volatile_patterns(text, pattern):
    assert pattern in {m.pattern for m in find_volatile(text)}


def test_mask_replaces_volatile_spans_only():
    masked = mask_volatile("Hi ana@example.com, now is 2026-10-24T10:31:05Z. Be brief.")
    assert masked == "Hi <email>, now is <iso_timestamp>. Be brief."
    assert mask_volatile("Plain words and 12345.") == "Plain words and 12345."


def record(i, system, tools=("a",), template_id=None, model="m"):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": f"q{i}"}],
        tools=[{"type": "function", "function": {"name": n}} for n in tools],
        template_id=template_id,
    )  # fmt: skip


def test_provided_template_ids_win():
    groups = assign_templates([record(0, "x", template_id="t1"), record(1, "x", template_id="t2")])
    assert [(g.template_id, g.source) for g in groups] == [("t1", "provided"), ("t2", "provided")]


def test_inference_masks_volatile_fields_and_ignores_tool_order():
    a = record(0, "Time 2026-10-24T10:00:00Z. Be brief.", tools=("a", "b"))
    b = record(1, "Time 2026-10-25T11:00:00Z. Be brief.", tools=("b", "a"))
    c = record(2, "Totally different prompt.", tools=("a", "b"))
    d = record(3, "Time 2026-10-24T10:00:00Z. Be brief.", tools=("a", "b"), model="other")
    ga, gb, gc, gd = assign_templates([a, b, c, d])
    assert ga.template_id == gb.template_id and ga.source == "inferred"
    assert gc.template_id != ga.template_id
    assert gd.template_id != ga.template_id


def test_inference_is_deterministic():
    records = [record(i, f"Prompt {i % 3}") for i in range(9)]
    assert assign_templates(records) == assign_templates(records)


def partition(keys):
    groups = defaultdict(set)
    for i, key in enumerate(keys):
        groups[key].add(i)
    return sorted(map(sorted, groups.values()))


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_inferred_groups_match_synthetic_templates(seed):
    trace = generate(SynthConfig(n_requests=200, n_templates=10, seed=seed,
                                 include_template_id=False))  # fmt: skip
    inferred = [g.template_id for g in assign_templates(trace.records)]
    truth = [label.template_id for label in trace.labels]
    assert partition(inferred) == partition(truth)


def blocks(text):
    return [{"type": "text", "text": text}]


def test_system_prompts_written_as_content_blocks_group_by_their_text():
    a = record(0, blocks("You are a billing assistant. Be brief."))
    b = record(1, blocks("You are a billing assistant. Be brief."))
    c = record(2, blocks("Completely different travel instructions here."))
    d = record(3, [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}])
    e = record(4, [{"type": "image_url", "image_url": {"url": "https://example.com/b.png"}}])
    ga, gb, gc, gd, ge = assign_templates([a, b, c, d, e])
    assert ga.template_id == gb.template_id
    assert gc.template_id != ga.template_id  # different text, not one "empty" template
    assert gd.template_id != ge.template_id  # non-text blocks don't collapse either


def test_system_text_without_a_system_message_or_with_odd_content():
    no_system = RequestRecord("r", None, "vllm", "m", [{"role": "user", "content": "hi"}])
    odd = RequestRecord("r", None, "vllm", "m", [{"role": "system", "content": {"k": "v"}}])
    assert _system_text(no_system) == ""
    assert _system_text(odd) == '{"k": "v"}'
