import itertools
import json

import pytest
from conftest import TINY_TOKENIZER
from hypothesis import given, settings
from hypothesis import strategies as st

from cachelens.chat_format import content_format
from cachelens.records import RequestRecord
from cachelens.render import Renderer, content_placeholder, locate_segments

TOOLS = [
    {"type": "function", "function": {"name": "search", "parameters": {"q": "str"}}},
    {"type": "function", "function": {"name": "lookup", "parameters": {"id": "int"}}},
]


def make_record(messages, tools=None, request_id="r1"):
    return RequestRecord(
        request_id=request_id, timestamp=None, provider="vllm", model="m",
        messages=messages, tools=tools,
    )  # fmt: skip


CHAT = make_record(
    [
        {"role": "system", "content": "You are terse."},
        {"role": "user", "content": "Find the café hours."},
    ],
    tools=TOOLS,
)


def test_render_is_deterministic(renderer):
    assert renderer.render(CHAT) == renderer.render(CHAT)
    assert Renderer(TINY_TOKENIZER).render(CHAT) == renderer.render(CHAT)


def test_token_ids_are_the_tokenized_chat_template(renderer):
    rendered = renderer.render(CHAT)
    tok = renderer.tokenizer
    expected_text = tok.apply_chat_template(
        CHAT.messages, tools=CHAT.tools, tokenize=False, add_generation_prompt=True
    )
    assert rendered.text == expected_text
    assert list(rendered.token_ids) == tok(expected_text, add_special_tokens=False)["input_ids"]


def test_token_spans_cover_text_contiguously(renderer):
    rendered = renderer.render(CHAT)
    spans = rendered.token_spans
    assert len(spans) == len(rendered.token_ids)
    assert spans[0][0] == 0 and spans[-1][1] == len(rendered.text)
    assert all(a[1] == b[0] for a, b in itertools.pairwise(spans))
    assert "".join(rendered.text[s:e] for s, e in spans) == rendered.text


def test_message_segments_locate_content_with_roles(renderer):
    rendered = renderer.render(CHAT)
    messages = [s for s in rendered.segments if s.kind == "message"]
    assert [(s.index, s.role) for s in messages] == [(0, "system"), (1, "user")]
    for seg in messages:
        assert rendered.text[seg.char_start : seg.char_end] == CHAT.messages[seg.index]["content"]


def test_tool_segments_are_marked_and_located(renderer):
    rendered = renderer.render(CHAT)
    tools = [s for s in rendered.segments if s.kind == "tool"]
    assert [s.index for s in tools] == [0, 1]
    for seg in tools:
        assert rendered.text[seg.char_start : seg.char_end] == json.dumps(TOOLS[seg.index])
    char = rendered.text.index('"search"')
    location = rendered.locate(rendered.token_at_char(char))
    assert location.segment is not None and location.segment.kind == "tool"
    assert location.in_tool_schema


def test_locate_maps_tokens_to_message_and_template(renderer):
    rendered = renderer.render(CHAT)
    user_char = rendered.text.index("café")
    loc = rendered.locate(rendered.token_at_char(user_char))
    assert (loc.segment.kind, loc.segment.index, loc.segment.role) == ("message", 1, "user")
    assert not loc.in_tool_schema
    assert rendered.locate(0).segment is None  # <|im_start|> is template scaffolding


def test_final_message_start_points_at_last_message(renderer):
    rendered = renderer.render(CHAT)
    start = rendered.final_message_token_start
    char = rendered.token_spans[start][0]
    assert rendered.text[char:].startswith("Find the café hours.")


USER_HEADER = "<|im_start|>user\n"


@pytest.mark.parametrize(
    "messages, tools",
    [
        # Content that also appears in the role header.
        ([{"role": "user", "content": "user"}], None),
        # Content that also appears earlier, inside the tool JSON.
        ([{"role": "system", "content": "S."}, {"role": "user", "content": "search"}], TOOLS),
        # A first character the byte-level tokenizer splits into two tokens.
        ([{"role": "user", "content": "é is first"}], None),
    ],
    ids=["matches-role-header", "matches-tool-json", "multibyte-first-char"],
)
def test_final_message_is_located_in_its_own_slot(renderer, messages, tools):
    rendered = renderer.render(make_record(messages, tools=tools))
    content = messages[-1]["content"]
    seg = [s for s in rendered.segments if s.kind == "message"][-1]
    assert seg.char_start == rendered.text.rindex(USER_HEADER) + len(USER_HEADER)
    assert rendered.text[seg.char_start : seg.char_end] == content
    start = rendered.final_message_token_start
    decode = renderer.tokenizer.decode
    assert decode(rendered.token_ids[:start]).endswith(USER_HEADER)
    assert decode(rendered.token_ids[start:]).startswith(content)


def test_token_at_char_picks_the_earliest_token_starting_there(renderer):
    rendered = renderer.render(make_record([{"role": "user", "content": "é"}]))
    char = rendered.text.index("é")
    starting_there = [i for i, (s, _) in enumerate(rendered.token_spans) if s == char]
    assert len(starting_there) == 2  # the fixture splits é into two byte tokens
    assert rendered.token_at_char(char) == starting_there[0]


def test_tool_json_quoted_in_an_earlier_message_is_not_mistaken_for_the_tool(renderer):
    quoted = json.dumps(TOOLS[0])
    record = make_record(
        [{"role": "system", "content": f"Schema: {quoted}"}, {"role": "user", "content": "Go."}],
        tools=TOOLS,
    )
    rendered = renderer.render(record)
    system = next(s for s in rendered.segments if s.kind == "message" and s.index == 0)
    tool = next(s for s in rendered.segments if s.kind == "tool" and s.index == 0)
    assert rendered.text[system.char_start : system.char_end] == f"Schema: {quoted}"
    assert rendered.text[tool.char_start : tool.char_end] == quoted
    assert tool.char_start == rendered.text.index("<tools>\n") + len("<tools>\n")


def test_tools_after_a_misaligned_message_are_unmapped(renderer):
    # The template trims the system message, which precedes the tools; positions
    # after it are uncertain, so the tools are unmapped rather than guessed.
    trimming = Renderer(TINY_TOKENIZER)
    trimming.tokenizer.chat_template = renderer.tokenizer.chat_template.replace(
        "{{- messages[0].content }}", "{{- messages[0].content | trim }}"
    )
    record = make_record(
        [{"role": "system", "content": "  padded  "}, {"role": "user", "content": "Hi"}],
        tools=TOOLS,
    )
    rendered = trimming.render(record)
    assert [s.mapped for s in rendered.segments] == [False, False, False, False]


def test_unlocatable_content_is_marked_unmapped(renderer):
    tok = renderer.tokenizer
    trimming = Renderer(TINY_TOKENIZER)
    trimming.tokenizer.chat_template = tok.chat_template.replace(
        "message.content +", "message.content | trim +"
    )
    record = make_record(
        [{"role": "system", "content": "Static."}, {"role": "user", "content": "  padded  "}]
    )
    rendered = trimming.render(record)
    user = next(s for s in rendered.segments if s.index == 1)
    assert not user.mapped and user.char_start is None
    assert rendered.unmapped_segment_count == 1
    assert rendered.final_message_token_start == len(rendered.token_ids)


def test_non_string_content_is_unmapped_not_guessed():
    text = "<|im_start|>user\n[]<|im_end|>"
    segments = locate_segments(text, [{"role": "user", "content": []}], tools=None)
    assert segments[0].mapped is False


def test_chat_template_hash_is_stable_and_sensitive():
    a, b = Renderer(TINY_TOKENIZER), Renderer(TINY_TOKENIZER)
    assert a.chat_template_hash == b.chat_template_hash
    assert a.chat_template_hash.startswith("sha256:")
    b.tokenizer.chat_template += " "
    assert b.chat_template_hash != a.chat_template_hash


@pytest.mark.parametrize(
    "skeleton",
    [
        "<b>" + content_placeholder(0) + "</b>",  # scaffolding differs (template branched)
        "<a></a>",  # the template dropped the message
    ],
    ids=["scaffold-differs", "message-dropped"],
)
def test_message_that_does_not_line_up_with_the_skeleton_is_unmapped(skeleton):
    text = "<a>hi</a>"
    segments = locate_segments(text, [{"role": "user", "content": "hi"}], None, skeleton)
    assert segments[0].mapped is False


def test_missing_tool_json_is_unmapped():
    segments = locate_segments("no tools here", [], tools=[{"name": "x"}])
    assert segments == (segments[0],) and not segments[0].mapped and segments[0].kind == "tool"


@settings(max_examples=50, deadline=None)
@given(
    system=st.text(st.characters(blacklist_categories=("Cs",)), max_size=60),
    user=st.text(st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=60),
)
def test_offset_map_round_trips_for_arbitrary_text(renderer, system, user):
    rendered = renderer.render(
        make_record([{"role": "system", "content": system}, {"role": "user", "content": user}])
    )
    assert "".join(rendered.text[s:e] for s, e in rendered.token_spans) == rendered.text
    assert renderer.tokenizer.decode(rendered.token_ids) == rendered.text
    for seg in rendered.segments:
        content = [system, user][seg.index]
        if content:
            assert seg.mapped and rendered.text[seg.char_start : seg.char_end] == content
        else:  # empty content has nothing to locate (and templates may skip it)
            assert not seg.mapped


# Like Qwen's template, this writes a message's content only when it's non-empty.
SKIPS_EMPTY = (
    "{%- for message in messages %}{{- '<|im_start|>' + message.role }}"
    "{%- if message.content %}{{- '\\n' + message.content }}{%- endif %}"
    "{{- '<|im_end|>\\n' }}{%- endfor %}"
    "{%- if add_generation_prompt %}{{- '<|im_start|>assistant\\n' }}{%- endif %}"
)


def test_empty_content_keeps_later_messages_located(renderer):
    skipping = Renderer(TINY_TOKENIZER)
    skipping.tokenizer.chat_template = SKIPS_EMPTY
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Run the tests."},
        {"role": "assistant", "content": ""},  # a pure tool call: no text
        {"role": "user", "content": "They passed."},
    ]
    rendered = skipping.render(make_record(messages))
    segs = [s for s in rendered.segments if s.kind == "message"]
    assert [s.mapped for s in segs] == [True, True, False, True]  # empty can't be located
    last = segs[-1]
    assert rendered.text[last.char_start : last.char_end] == "They passed."
    start = rendered.final_message_token_start
    assert skipping.tokenizer.decode(rendered.token_ids[start:]).startswith("They passed.")


def test_text_block_content_renders_like_vllm(renderer):
    blocks = [{"type": "text", "text": "Hello"}, {"type": "text", "text": "world"}]
    rendered = renderer.render(make_record([{"role": "user", "content": blocks}]))
    seg = next(s for s in rendered.segments if s.kind == "message")
    assert rendered.text[seg.char_start : seg.char_end] == "Hello\nworld"


def test_content_the_template_cannot_render_raises_a_clear_error(renderer):
    image = [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]
    record = make_record([{"role": "user", "content": image}], request_id="img-1")
    with pytest.raises(ValueError, match=r"img-1.*chat template"):
        renderer.render(record)


# Reads content blocks itself, like multimodal templates; vLLM passes such a
# template the blocks unchanged instead of joining them.
READS_BLOCKS = (
    "{%- for message in messages %}{{- '<|im_start|>' + message.role + '\\n' }}"
    "{%- if message.content is string %}{{- message.content }}"
    "{%- else %}{%- for block in message['content'] %}{{- '[' + block.text + ']' }}"
    "{%- endfor %}{%- endif %}{{- '<|im_end|>\\n' }}{%- endfor %}"
)


def test_template_that_reads_blocks_gets_them_unjoined(renderer):
    reading = Renderer(TINY_TOKENIZER)
    reading.tokenizer.chat_template = READS_BLOCKS
    blocks = [{"type": "text", "text": "Hello"}, {"type": "text", "text": "world"}]
    rendered = reading.render(make_record([{"role": "user", "content": blocks}]))
    assert "[Hello][world]" in rendered.text
    assert not rendered.segments[0].mapped  # block content isn't located


# Passes content to a macro whose parameter has another name, then loops over it.
MACRO_READS_BLOCKS = (
    "{%- macro render_parts(parts) %}{%- for block in parts %}{{- '[' + block.text + ']' }}"
    "{%- endfor %}{%- endmacro %}"
    "{%- for message in messages %}{{- '<|im_start|>' + message.role + '\\n' }}"
    "{%- if message.content is string %}{{- message.content }}"
    "{%- else %}{{- render_parts(message.content) }}{%- endif %}"
    "{{- '<|im_end|>\\n' }}{%- endfor %}"
)


def test_macro_that_reads_blocks_gets_them_unjoined(renderer):
    reading = Renderer(TINY_TOKENIZER)
    reading.tokenizer.chat_template = MACRO_READS_BLOCKS
    blocks = [{"type": "text", "text": "Hello"}, {"type": "text", "text": "world"}]
    rendered = reading.render(make_record([{"role": "user", "content": blocks}]))
    assert "[Hello][world]" in rendered.text


# Expected formats are what vLLM's detection gives (vllm/renderers/hf.py), including
# where it is a heuristic: CacheLens should render what vLLM renders.
@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (SKIPS_EMPTY, "string"),
        (READS_BLOCKS, "openai"),
        (MACRO_READS_BLOCKS, "openai"),
        (
            "{% for m in messages %}{% for b in m.content %}{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (
            "{% for m in messages %}{% for b in m.content %}{% break %}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # a filter on the loop, like Llama 3.2 Vision's
            "{% for m in messages %}{% for b in m['content'] | selectattr('type', 'equalto',"
            " 'text') %}{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # messages through an alias, like Llama's loop_messages
            "{% set loop_messages = messages[1:] %}{% for m in loop_messages %}"
            "{% for b in m.content %}{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # messages reassigned to itself
            "{% set messages = messages[1:] %}{% for m in messages %}"
            "{% for b in m.content %}{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # messages through a namespace, by keyword and by attribute assignment
            "{% set ns = namespace(msgs=messages, rest=none) %}{% set ns.rest = ns.msgs %}"
            "{% for m in ns.rest %}{% for b in m.content %}{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # a loop over messages that unpacks: vLLM gives up and assumes strings
            "{% for a, m in messages %}{% for b in m.content %}{% endfor %}{% endfor %}",
            "string",
        ),
        (  # content passed to a macro by keyword
            "{% macro r(prefix, parts) %}{% for b in parts %}{{ b.text }}{% endfor %}"
            "{% endmacro %}{% for m in messages %}{{ r('', parts=m['content']) }}{% endfor %}",
            "openai",
        ),
        (  # a macro loop over something other than content
            "{% macro r(items) %}{% for i in items %}{{ i }}{% endfor %}{% endmacro %}"
            "{% for m in messages %}{{ r(m.tool_calls) }}{{ m.content.strip() }}{% endfor %}",
            "string",
        ),
        (  # a variable named content, set from the message
            "{% for m in messages %}{% set content = m.content %}{% for b in content %}"
            "{{ b.text }}{% endfor %}{% endfor %}",
            "openai",
        ),
        (  # vLLM doesn't follow other alias names, so it joins blocks here too
            "{% for m in messages %}{% set parts = m.content %}{% for b in parts %}"
            "{{ b.text }}{% endfor %}{% endfor %}",
            "string",
        ),
        (  # a loop over content that isn't a message's
            "{% for t in tools %}{% for x in t.content %}{% endfor %}{% endfor %}"
            "{% for m in messages %}{{ m.content }}{% endfor %}",
            "string",
        ),
        (  # {% generation %} is a Hugging Face template tag; it must still parse
            "{% for m in messages %}{% generation %}{% for b in m.content %}{{ b.text }}"
            "{% endfor %}{% endgeneration %}{% endfor %}",
            "openai",
        ),
        ("{% for m in messages %}{{ m.content", "string"),  # doesn't parse
        (None, "string"),
    ],
)
def test_content_format_matches_vllm_detection(template, expected):
    assert content_format(template) == expected
