from dataclasses import replace

import pytest
from conftest import TINY_TOKENIZER

from cachelens.analyze import AnalysisConfig, analyze, simulate
from cachelens.classify import MissClassifier
from cachelens.divergence import find_divergences
from cachelens.records import RequestRecord

B = 16
STATIC = "Follow the support policy carefully and answer politely. " * 6
DOCS = [f"[Doc {i}] " + f"Document {i} explains topic {i} in depth. " * 6 for i in range(12)]


def rec(i, system, *, tools=None, user=None, template="t", model="m"):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model=model,
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": user or f"Question number {i}?"}],
        tools=tools, template_id=template,
    )  # fmt: skip


def labels(records, renderer, **config):
    result = analyze(records, AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=B, **config),
                     renderer)  # fmt: skip
    return {m.request_id: m.cause for m in result.misses}, result


def tool(name, **params):
    return {"type": "function", "function": {"name": name, "parameters": params}}


# One test per rule.


def test_cold_start(renderer):
    causes, _ = labels([rec(0, "Header line. " + STATIC)], renderer)
    assert causes["r0"].label == "cold_start"
    assert causes["r0"].evidence.rule == "cold_start.no_prior_request"


def test_schema_ordering_tool_order(renderer):
    a, b = tool("alpha", x=1), tool("beta", y=2)
    causes, _ = labels([rec(0, STATIC, tools=[a, b]), rec(1, STATIC, tools=[b, a])], renderer)
    assert causes["r1"].label == "schema_ordering"
    assert causes["r1"].evidence.facts["order_changed"] is True


def test_schema_ordering_key_order(renderer):
    a1 = {"type": "function", "function": {"name": "alpha", "parameters": {"x": 1, "y": 2}}}
    a2 = {"function": {"parameters": {"y": 2, "x": 1}, "name": "alpha"}, "type": "function"}
    causes, _ = labels([rec(0, STATIC, tools=[a1]), rec(1, STATIC, tools=[a2])], renderer)
    assert causes["r1"].label == "schema_ordering"
    assert causes["r1"].evidence.facts["keys_changed"] is True


def test_changed_tool_content_is_not_schema_ordering(renderer):
    causes, _ = labels(
        [rec(0, STATIC, tools=[tool("alpha", x=1)]), rec(1, STATIC, tools=[tool("alpha", x=2)])],
        renderer,
    )
    assert causes["r1"].label != "schema_ordering"


def test_dynamic_field_by_pattern(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n{STATIC}") for i in range(3)]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "dynamic_field"
    assert causes["r1"].evidence.rule == "dynamic_field.volatile_pattern"
    assert causes["r1"].evidence.facts["pattern"] == "iso_timestamp"
    assert "2026-10-24T10:01:00Z" in causes["r1"].evidence.spans[0].excerpt


def test_dynamic_field_by_variability(renderer):
    words = ["apple", "brick", "cloud", "delta", "ember", "frost", "grape", "heron"]
    records = [rec(i, f"Header.\nSession tag {w}\n{STATIC}") for i, w in enumerate(words)]
    causes, _ = labels(records, renderer)
    assert {causes[f"r{i}"].label for i in range(1, 8)} == {"dynamic_field"}
    assert causes["r3"].evidence.rule == "dynamic_field.varies_every_request"


def test_retrieval_placement(renderer):
    records = [rec(i, f"Header.\n{DOCS[i]}\n{DOCS[i + 1]}\n{STATIC}") for i in range(8)]
    causes, _ = labels(records, renderer)
    assert {causes[f"r{i}"].label for i in range(1, 8)} == {"retrieval_placement"}
    facts = causes["r2"].evidence.facts
    assert facts["varying_chars"] > 160 and facts["stable_tokens_after"] >= B


def conversation(i, system, assistant):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
        messages=[{"role": "system", "content": system},
                  {"role": "assistant", "content": assistant},
                  {"role": "user", "content": f"Question number {i}?"}],
        template_id="t",
    )  # fmt: skip


def docs_system(i):
    # Varying documents at the end of the system message (no shared suffix).
    return f"Header.\n{DOCS[i]}\n{DOCS[i + 1]}\nRef {i}{i}"


def test_retrieval_needs_stable_text_after_the_span_not_just_later_messages(renderer):
    # The next message varies too, so nothing stable follows the documents: moving
    # them would not unlock reuse.
    records = [conversation(i, docs_system(i), f"{i} earlier answer. " * 12) for i in range(8)]
    causes, _ = labels(records, renderer)
    assert all(causes[f"r{i}"].label != "retrieval_placement" for i in range(1, 8))


def test_retrieval_counts_later_messages_that_are_stable(renderer):
    stable = "Standing instructions apply to every answer. " * 6
    records = [conversation(i, docs_system(i), stable) for i in range(8)]
    causes, _ = labels(records, renderer)
    assert {causes[f"r{i}"].label for i in range(1, 8)} == {"retrieval_placement"}
    assert causes["r2"].evidence.facts["stable_tokens_after"] >= B


def test_stable_text_stops_at_a_message_that_cannot_be_located(renderer):
    # A later message the offset map couldn't place isn't confirmed stable, even if
    # it never changes: counting stops before it.
    stable = "Standing instructions apply to every answer. " * 6
    records = [conversation(i, docs_system(i), stable) for i in range(4)]
    analyzed = simulate(
        records, AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=B), renderer
    )
    classifier = MissClassifier(analyzed, find_divergences(analyzed, B), B)
    req = analyzed[1]
    system = next(s for s in req.rendered.segments if s.index == 0)
    assert classifier._stable_tokens_after(req, system, system.char_end) > B
    hidden = tuple(
        replace(s, char_start=None, char_end=None) if s.index == 1 else s
        for s in req.rendered.segments
    )
    blind = replace(req, rendered=replace(req.rendered, segments=hidden))
    assert classifier._stable_tokens_after(blind, system, system.char_end) == 0


def test_template_variant(renderer):
    variants = ["Header.\nBe concise.\n" + STATIC, "Header.\nBe thorough.\n" + STATIC]
    records = [rec(i, variants[i % 2]) for i in range(8)]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "template_variant"
    assert causes["r1"].evidence.facts["variant_count"] == 2
    assert all(f"r{i}" not in causes for i in range(2, 8))  # later variants hit


def test_other_models_do_not_change_a_models_causes(renderer):
    # m1 rotates two system prompts. m2 shares the template_id but sends many distinct
    # prompts; the cache keys blocks by model, so m2 must not drown out m1's versions.
    variants = ["Header.\nBe concise.\n" + STATIC, "Header.\nBe thorough.\n" + STATIC]
    m1 = [rec(i, variants[i % 2], model="m1") for i in range(6)]
    m2 = [rec(10 + i, f"Header.\nStyle {i} of many.\n" + STATIC, model="m2") for i in range(8)]
    causes, _ = labels(m1 + m2, renderer)
    assert causes["r1"].label == "template_variant"
    assert causes["r1"].evidence.facts["variant_count"] == 2


def test_below_block(renderer):
    # Two unrelated prompts in one group share only the chat-template opening (< 1 block).
    records = [rec(0, "Alpha. " + STATIC), rec(1, "Beta. " + STATIC.upper())]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "below_block"


def test_evicted(renderer):
    records = [rec(0, STATIC, user="Hi?"), rec(1, "Other " + STATIC, template="u"),
               rec(2, STATIC, user="Hi?")]  # fmt: skip
    causes, result = labels(records, renderer, capacity_blocks=20)
    assert causes["r2"].label == "evicted"
    assert result.metadata.cache_capacity_blocks == 20


def test_unknown(renderer):
    # Divergence in an earlier user turn of a multi-turn request: no rule explains it.
    def conv(i, history):
        return RequestRecord(
            request_id=f"r{i}", timestamp=None, provider="vllm", model="m",
            messages=[{"role": "system", "content": STATIC},
                      {"role": "user", "content": history},
                      {"role": "assistant", "content": "Sure. " * 20},
                      {"role": "user", "content": "And then?"}],
            template_id="t",
        )  # fmt: skip

    records = [conv(0, "First question " * 4), conv(1, "First questioning " * 4)]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "unknown"


# Priority conflicts.


def test_volatile_pattern_beats_template_variant(renderer):
    # Only two timestamps alternate, which also looks like two variants; dynamic_field wins.
    stamps = ["2026-10-24T10:00:00Z", "2026-10-25T11:00:00Z"]
    records = [rec(i, f"Header.\nNow: {stamps[i % 2]}\n{STATIC}") for i in range(6)]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "dynamic_field"


def test_large_span_with_few_repeated_values_is_variant_not_retrieval(renderer):
    blocks = [DOCS[0], DOCS[1]]
    records = [rec(i, f"Header.\n{blocks[i % 2]}\n{STATIC}") for i in range(6)]
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "template_variant"


def test_dates_inside_retrieved_docs_do_not_make_it_dynamic(renderer):
    dated = [d + f" Updated 2026-0{1 + i % 9}-1{i % 9}." for i, d in enumerate(DOCS)]
    records = [rec(i, f"Header.\n{dated[i]}\n{dated[i + 1]}\n{STATIC}") for i in range(8)]
    causes, _ = labels(records, renderer)
    assert causes["r3"].label == "retrieval_placement"


def test_schema_ordering_needs_divergence_in_tools(renderer):
    # The system prompt diverges before the tools do, so the first cause is the timestamp.
    a, b = tool("alpha"), tool("beta")
    records = [rec(0, f"H.\nNow: 2026-10-24T10:00:00Z\n{STATIC}", tools=[a, b]),
               rec(1, f"H.\nNow: 2026-10-24T10:05:00Z\n{STATIC}", tools=[b, a])]  # fmt: skip
    causes, _ = labels(records, renderer)
    assert causes["r1"].label == "dynamic_field"


# Result integration.


def test_misses_carry_divergence_and_tokens_lost(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n{STATIC}") for i in range(4)]
    _, result = labels(records, renderer)
    miss = next(m for m in result.misses if m.request_id == "r2")
    assert miss.provenance == "simulated"
    assert miss.reusable_prefix_tokens >= miss.cached_tokens  # ideal reuse >= actual
    assert miss.tokens_lost == miss.reusable_prefix_tokens - miss.cached_tokens
    assert miss.divergence.reference_request_id == "r1"
    assert (miss.divergence.segment_kind, miss.divergence.role) == ("message", "system")


def test_top_causes_ranked_by_tokens_lost(renderer):
    records = [rec(i, f"Header.\nNow: 2026-10-24T10:{i:02d}:00Z\n{STATIC}") for i in range(4)]
    _, result = labels(records, renderer)
    (template,) = result.templates
    lost = [c.tokens_lost for c in template.top_causes]
    assert lost == sorted(lost, reverse=True)
    assert {c.label for c in template.top_causes} == {"dynamic_field", "cold_start"}
    assert sum(c.miss_count for c in template.top_causes) == len(result.misses)


@pytest.mark.parametrize("seed", [0, 1])
def test_every_synthetic_miss_gets_exactly_one_label(renderer, seed):
    from cachelens.synth import SynthConfig, generate

    trace = generate(SynthConfig(n_requests=60, n_templates=5, seed=seed,
                                 instruction_words=(40, 80)))  # fmt: skip
    _, result = labels(list(trace.records), renderer)
    missed = {r.request_id for r in result.requests
              if r.cached_tokens < r.reusable_prefix_tokens}  # fmt: skip
    assert {m.request_id for m in result.misses} == missed
