import copy
import json

import pytest
from conftest import TINY_TOKENIZER

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.records import RequestRecord
from cachelens.restructure import _collapse_history, format_plan, restructure
from cachelens.result import AnalysisResult, Evidence, Miss, MissCause, PlanStep
from cachelens.synth import SynthConfig, generate

B = 16
CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=B)
STATIC = "Follow the support policy carefully and answer politely. " * 6
FAULT_RULES = {
    "dynamic_field": ("move_dynamic_field_late", True),
    "retrieval_placement": ("move_retrieved_content_late", True),
    "schema_ordering": ("canonical_tool_order", True),
    "template_variant": ("consolidate_template_variants", False),
}


def rec(i, system, *, tools=None, user=None, final_role="user", template="t", model="m"):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model=model,
        messages=[{"role": "system", "content": system},
                  {"role": final_role, "content": user or f"Question number {i}?"}],
        tools=tools, template_id=template,
    )  # fmt: skip


def tool(name, **params):
    return {"type": "function", "function": {"name": name, "parameters": params}}


def same(a: RequestRecord, b: RequestRecord) -> bool:
    """Equal including JSON key order, which == on dicts ignores."""
    return json.dumps(a.to_dict()) == json.dumps(b.to_dict())


def run(records, renderer):
    result = analyze(records, CONFIG, renderer)
    order = {r.request_id: r for r in records}
    ordered = [order[o.request_id] for o in result.requests]
    templates = [o.template_id for o in result.requests]
    return result, restructure(ordered, templates, result.misses)


# --- On synthetic traces: one rule per injected fault --------------------------


@pytest.fixture(scope="module")
def trace():
    return generate(SynthConfig(n_requests=100, n_templates=5, seed=7,
                                instruction_words=(40, 80)))  # fmt: skip


@pytest.fixture(scope="module")
def synth_run(trace, renderer):
    return run(list(trace.records), renderer)


def test_each_fault_gets_its_rule(trace, synth_run):
    result, _ = synth_run
    fault_of = {lab.template_id: lab.fault for lab in trace.labels}
    recs = {r.template_id: r for r in result.recommendations}
    for template_id, fault in fault_of.items():
        if fault == "clean":
            assert template_id not in recs
            continue
        rule, applied = FAULT_RULES[fault]
        assert [(s.rule, s.applied) for s in recs[template_id].steps] == [(rule, applied)]


def test_clean_and_advice_only_templates_are_left_unchanged(trace, synth_run):
    _, restructuring = synth_run
    fault_of = {lab.request_id: lab.fault for lab in trace.labels}
    by_id = {r.request_id: r for r in trace.records}
    for new in restructuring.records:
        if fault_of[new.request_id] in ("clean", "template_variant"):
            assert same(new, by_id[new.request_id])


def test_result_carries_the_plan(synth_run):
    result, _ = synth_run
    AnalysisResult.model_validate_json(result.model_dump_json())
    stats = {t.template_id: t.stats for t in result.templates}
    for recommendation in result.recommendations:
        assert recommendation.before == stats[recommendation.template_id]


def test_human_readable_plan_names_every_step(synth_run):
    result, _ = synth_run
    text = format_plan(result.recommendations)
    for recommendation in result.recommendations:
        assert recommendation.template_id in text
        for step in recommendation.steps:
            assert step.detail in text
    assert "not applied" in text.lower()


def test_no_recommendations_means_an_explicit_plan():
    assert "No restructuring" in format_plan([])


# --- Transformations -----------------------------------------------------------


def test_dynamic_field_line_moves_to_the_final_user_message(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}") for i in range(3)]
    _, restructuring = run(records, renderer)
    new = restructuring.records[1]
    assert new.messages[0]["content"] == f"Header.\n\n{STATIC}"
    assert new.messages[1]["content"] == "Now: 2026-10-24T10:01:00Z\n\nQuestion number 1?"
    assert {r.messages[0]["content"] for r in restructuring.records} == {f"Header.\n\n{STATIC}"}


def test_retrieved_block_moves_with_its_heading(renderer):
    docs = [f"[Doc {i}] Document {i} explains topic {i} in depth. " * 8 for i in range(6)]
    records = [rec(i, f"Header.\n\nRelevant documents:\n{docs[i]}\n{docs[i + 1]}\n\n{STATIC}")
               for i in range(5)]  # fmt: skip
    _, restructuring = run(records, renderer)
    steps = restructuring.steps["t"]
    assert [s.rule for s in steps] == ["move_retrieved_content_late"]
    new = restructuring.records[2]
    assert new.messages[0]["content"] == f"Header.\n\n{STATIC}"
    assert new.messages[1]["content"] == (
        f"Relevant documents:\n{docs[2]}\n{docs[3]}\n\nQuestion number 2?"
    )


def test_tools_get_one_canonical_serialization(renderer):
    a = tool("alpha", x=1, y=2)
    b = {"function": {"parameters": {"z": 3}, "name": "beta"}, "type": "function"}
    records = [rec(0, STATIC, tools=[a, b]), rec(1, STATIC, tools=[b, a]),
               rec(2, STATIC, tools=[a, b])]  # fmt: skip
    _, restructuring = run(records, renderer)
    assert [s.rule for s in restructuring.steps["t"]] == ["canonical_tool_order"]
    serialized = {json.dumps(r.tools) for r in restructuring.records}
    assert len(serialized) == 1
    assert [t["function"]["name"] for t in restructuring.records[0].tools] == ["alpha", "beta"]
    assert list(restructuring.records[0].tools[1]) == ["function", "type"]


def test_move_without_a_user_final_message_is_not_applied(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}", final_role="tool")
               for i in range(3)]  # fmt: skip
    _, restructuring = run(records, renderer)
    [step] = restructuring.steps["t"]
    assert step.rule == "move_dynamic_field_late"
    assert not step.applied
    assert "not applied" in step.detail.lower()
    assert all(same(a, b) for a, b in zip(restructuring.records, records, strict=True))


def test_input_records_are_never_modified(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}",
                   tools=[tool("b"), tool("a")] if i % 2 else [tool("a"), tool("b")])
               for i in range(4)]  # fmt: skip
    snapshot = copy.deepcopy(records)
    _, restructuring = run(records, renderer)
    assert all(same(a, b) for a, b in zip(records, snapshot, strict=True))
    assert not all(same(a, b) for a, b in zip(restructuring.records, records, strict=True))


def test_plan_is_deterministic(trace, renderer, synth_run):
    _, first = synth_run
    _, second = run(list(trace.records), renderer)
    assert first == second


def test_models_sharing_a_template_are_planned_separately(renderer):
    """Like the classifier, the varying span is found per (template, model)."""
    other = "Answer in French, briefly, and cite the order number every time. " * 6
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}", model="a")
               for i in range(3)]  # fmt: skip
    records += [rec(i, f"Header.\n\n{other}", model="b") for i in range(3, 6)]
    _, restructuring = run(records, renderer)
    assert [(s.rule, s.applied) for s in restructuring.steps["t"]] == [
        ("move_dynamic_field_late", True)
    ]
    by_id = {r.request_id: r for r in records}
    for new in restructuring.records:
        if new.model == "b":
            assert same(new, by_id[new.request_id])
        else:
            assert new.messages[0]["content"] == f"Header.\n\n{STATIC}"


# --- Review follow-ups ---------------------------------------------------------


def chat(i, system, replies, final):
    """A multi-turn request: system, then (user, assistant) pairs, then the final user turn."""
    messages = [{"role": "system", "content": system}]
    for n, reply in enumerate(replies):
        messages.append({"role": "user", "content": f"Earlier question {n}?"})
        messages.append({"role": "assistant", "content": reply})
    messages.append({"role": "user", "content": final})
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
        messages=messages, tools=None, template_id="t",
    )  # fmt: skip


def test_a_prior_assistant_reply_is_never_moved(renderer):
    replies = [f"Reply {i}: order {i}{i} ships on day {i} from warehouse {i}. " * 3
               for i in range(5)]  # fmt: skip
    records = [chat(i, STATIC, [replies[i]], f"Next question {i}?") for i in range(5)]
    result, restructuring = run(records, renderer)
    assert {m.cause.label for m in result.misses} >= {"dynamic_field"}  # the bug's trigger
    assert all(same(a, b) for a, b in zip(restructuring.records, records, strict=True))
    [step] = restructuring.steps["t"]
    assert (step.rule, step.message_index, step.applied) == ("move_dynamic_field_late", 2, False)
    assert "assistant" in step.detail


def test_messages_before_the_first_assistant_turn_still_move(renderer):
    records = [
        chat(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}", ["Same reply."],
             f"Next question {i}?")
        for i in range(3)
    ]  # fmt: skip
    _, restructuring = run(records, renderer)
    new = restructuring.records[1]
    assert new.messages[0]["content"] == f"Header.\n\n{STATIC}"
    assert new.messages[2] == records[1].messages[2]  # the assistant turn is untouched
    assert new.messages[-1]["content"].startswith("Now: 2026-10-24T10:01:00Z")


def test_the_gap_left_by_a_moved_block_ignores_its_trailing_newline(renderer):
    """The varying line may or may not end in a newline; the shared text must still match."""
    gaps = ["\n\n", "\n", "\n\n\n", "\n\n"]
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z{gap}{STATIC}")
               for i, gap in enumerate(gaps)]  # fmt: skip
    _, restructuring = run(records, renderer)
    assert len({r.messages[0]["content"] for r in restructuring.records}) == 1


def test_a_template_over_several_models_reports_variants_per_model(renderer):
    def variant(i, text, model):
        return rec(i, text * 6, model=model)

    a = ["Answer in English politely. ", "Answer in French politely. "]
    records = [variant(i, a[i % 2], "alpha") for i in range(4)]
    records += [variant(i + 4, a[i % 2], "beta") for i in range(4)]
    _, restructuring = run(records, renderer)
    advice = [s for s in restructuring.steps["t"] if s.rule == "consolidate_template_variants"]
    assert len(advice) == 2
    assert any("alpha" in s.detail for s in advice)
    assert any("beta" in s.detail for s in advice)


# --- Devin review ---------------------------------------------------------------


def test_a_block_at_the_start_of_a_message_leaves_the_shared_blank_lines(renderer):
    records = [rec(i, f"Now: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}") for i in range(3)]
    _, restructuring = run(records, renderer)
    assert {r.messages[0]["content"] for r in restructuring.records} == {f"\n\n{STATIC}"}


def test_a_block_at_the_end_of_a_message_leaves_the_shared_blank_lines(renderer):
    records = [rec(i, f"{STATIC}\n\nNow: 2026-10-24T10:{i:02d}:00Z") for i in range(3)]
    _, restructuring = run(records, renderer)
    assert {r.messages[0]["content"] for r in restructuring.records} == {f"{STATIC}\n\n"}


def test_models_that_differ_in_what_applies_get_their_own_labeled_step(renderer):
    def system(i):
        return f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n\n{STATIC}"

    records = [rec(i, system(i), model="a") for i in range(3)]
    records += [rec(i, system(i), model="b", final_role="tool") for i in range(3, 6)]
    _, restructuring = run(records, renderer)
    steps = restructuring.steps["t"]
    assert [s.applied for s in steps] == [True, False]  # a's step moved text, b's could not
    assert "model a" in steps[0].detail and "model b" in steps[1].detail


# --- Plans for conversations that grow ---------------------------------------------


def growing_conversations(count=4, turns=5):
    """Agent-style logs: each request resends its history plus one more assistant turn."""
    records = []
    for c in range(count):
        task = f"Task {c}: fix the bug in module {c} please."
        messages = [{"role": "system", "content": STATIC}, {"role": "user", "content": task}]
        for k in range(turns):
            records.append(RequestRecord(
                request_id=f"c{c}-{k}", timestamp=None, provider="vllm", model="m",
                messages=[dict(m) for m in messages], tools=None, template_id="t",
            ))  # fmt: skip
            messages.append({"role": "assistant", "content": f"Step {k} of {c}: I will inspect "
                             f"file {c}{k} and run the tests now. " * 3})  # fmt: skip
            messages.append({"role": "user", "content": f"Observation {k} for {c}: line {c}{k}."})
    return records


def test_a_growing_conversation_gets_one_note_not_one_per_assistant_turn(renderer):
    records = growing_conversations()
    result, restructuring = run(records, renderer)
    assert (
        len(
            {
                m.cause.evidence.facts.get("message_index")
                for m in result.misses
                if m.cause.label == "template_variant"
            }
        )
        > 1
    )  # the noise this guards against
    steps = restructuring.steps["t"]
    assert len(steps) == 1
    [step] = steps
    assert (step.rule, step.applied) == ("consolidate_template_variants", False)
    assert step.message_index == 2
    assert "2, 4, 6" in step.detail and "3 in all" in step.detail
    assert "assistant" in step.detail


def _advice(index, rule="consolidate_template_variants", cause="template_variant"):
    return PlanStep(rule=rule, cause=cause, applied=False, message_index=index,
                    detail=f"Message {index} comes in 3 versions.")  # fmt: skip


def test_collapse_merges_history_steps_per_rule_and_keeps_the_rest():
    steps = [_advice(0), _advice(2), _advice(4),
             _advice(6, "move_retrieved_content_late", "retrieval_placement"),
             _advice(8, "move_retrieved_content_late", "retrieval_placement")]  # fmt: skip
    out = _collapse_history(steps, history={2, 4, 6, 8})
    assert [(s.rule, s.message_index) for s in out] == [
        ("consolidate_template_variants", 0),  # before any assistant turn: kept as it was
        ("consolidate_template_variants", 2),
        ("move_retrieved_content_late", 6),
    ]
    assert out[0] == steps[0]
    assert "2, 4" in out[1].detail and "2 in all" in out[1].detail
    assert "6, 8" in out[2].detail
    assert not any(s.applied for s in out)


def test_collapse_leaves_a_lone_history_step_and_applied_steps_alone():
    lone = _advice(2)
    applied = PlanStep(rule="move_dynamic_field_late", cause="dynamic_field", applied=True,
                       message_index=4, detail="Moved.")  # fmt: skip
    assert _collapse_history([lone, applied], history={2, 4}) == [lone, applied]


# --- Only real history growth is collapsed -----------------------------------------


def _variant_miss(label="template_variant", index=3):
    return Miss(
        provenance="simulated", request_id="r0", template_id="t", cached_tokens=0,
        reusable_prefix_tokens=16, tokens_lost=16, divergence=None,
        cause=MissCause(label=label, evidence=Evidence(
            rule="test", detail="", facts={"message_index": index})),
    )  # fmt: skip


def _steps_for(records, misses):
    return restructure(records, ["t"] * len(records), misses).steps["t"]


def _few_shot(i, *, turns=3, instruction_at=(3, 5)):
    """A fixed example assistant turn at index 2, then versioned user instructions."""
    messages = [{"role": "system", "content": STATIC}, {"role": "user", "content": "Task."}]
    for k in range(turns - 1):
        messages += [{"role": "assistant", "content": "Fixed example answer."},
                     {"role": "user", "content": f"Instruction {(i + k) % 3}."}]  # fmt: skip
    return RequestRecord(request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
                         messages=messages, tools=None, template_id="t")  # fmt: skip


def test_versioned_instructions_after_a_fixed_assistant_turn_keep_their_advice():
    records = [_few_shot(i) for i in range(6)]
    steps = _steps_for(records, [_variant_miss(index=3), _variant_miss(index=5)])
    assert [(s.rule, s.message_index) for s in steps] == [
        ("consolidate_template_variants", 3),
        ("consolidate_template_variants", 5),
    ]
    assert all("Consolidate on one" in s.detail for s in steps)


def test_variants_that_are_not_assistant_messages_in_every_record_are_not_history():
    # Nine requests with no assistant turn at all, and one follow-up that has one.
    def make(i, roles):
        messages = [{"role": r, "content": f"{r} {i} {k}"} for k, r in enumerate(roles)]
        return RequestRecord(request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
                             messages=messages, tools=None, template_id="t")  # fmt: skip

    records = [make(i, ["system", "user", "user", "user", "user"]) for i in range(9)]
    records.append(make(9, ["system", "user", "assistant", "user", "user"]))
    steps = _steps_for(records, [_variant_miss(index=3), _variant_miss(index=4)])
    assert [s.message_index for s in steps] == [3, 4]
    assert all("Consolidate on one" in s.detail for s in steps)
