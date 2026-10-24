"""Render a ``RequestRecord`` into exactly the token sequence a serving engine caches.

This is the single rendering path for CacheLens: the simulator, the divergence
finder, and (via ``chat_template_hash``) the vLLM replay must all agree on it.

Rendering follows what vLLM's chat endpoint does for Qwen-style models: apply the
model's chat template with Hugging Face ``apply_chat_template(..., tokenize=False,
add_generation_prompt=True)``, then tokenize the text without adding special
tokens (https://huggingface.co/docs/transformers/main/en/chat_templating).

The offset map ties each token back to the message or tool schema it came from.
Each message is pinned to its own slot in the template (see ``locate_segments``),
and tool JSON is located in order; a segment that can't be placed with certainty
is marked unmapped rather than guessed, and its tokens are attributed to template
scaffolding.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from cachelens.records import RequestRecord

DEFAULT_TOKENIZER_ID = "Qwen/Qwen2.5-0.5B-Instruct"  # pending Marc's replay model choice


@dataclass(frozen=True)
class Segment:
    """A message's content or a tool's JSON, located in the rendered text."""

    kind: Literal["message", "tool"]
    index: int
    role: str | None  # message role; None for tools
    char_start: int | None  # None when unmapped
    char_end: int | None

    @property
    def mapped(self) -> bool:
        return self.char_start is not None


@dataclass(frozen=True)
class TokenLocation:
    token_index: int
    char_start: int
    char_end: int
    segment: Segment | None  # None: chat-template scaffolding or unmapped content

    @property
    def in_tool_schema(self) -> bool:
        return self.segment is not None and self.segment.kind == "tool"


@dataclass(frozen=True)
class RenderedPrompt:
    text: str
    token_ids: tuple[int, ...]
    token_spans: tuple[tuple[int, int], ...]  # contiguous char spans covering ``text``
    segments: tuple[Segment, ...]

    @property
    def unmapped_segment_count(self) -> int:
        return sum(not s.mapped for s in self.segments)

    def token_at_char(self, char: int) -> int:
        """Index of the first token covering ``char`` (len(tokens) past the end).

        Byte-level tokenizers can split one character into several tokens that all
        start at the same char; the earliest of them is the one that covers it.
        """
        if char >= len(self.text):
            return len(self.token_ids)
        starts = self._token_starts
        i = bisect.bisect_left(starts, char)
        return i if i < len(starts) and starts[i] == char else i - 1

    @functools.cached_property
    def _token_starts(self) -> list[int]:
        return [start for start, _ in self.token_spans]

    def segment_at_char(self, char: int) -> Segment | None:
        for seg in self.segments:
            if seg.mapped and seg.char_start <= char < seg.char_end:
                return seg
        return None

    def locate(self, token_index: int) -> TokenLocation:
        start, end = self.token_spans[token_index]
        return TokenLocation(token_index, start, end, self.segment_at_char(start))

    @property
    def final_message_token_start(self) -> int:
        """First token of the last message's content: the end of the reusable prefix.

        When that message is unmapped, the whole prompt counts as prefix.
        """
        messages = [s for s in self.segments if s.kind == "message"]
        if not messages or not messages[-1].mapped:
            return len(self.token_ids)
        return self.token_at_char(messages[-1].char_start)


def content_placeholder(index: int) -> str:
    """Stands in for message ``index``'s content when rendering the skeleton."""
    return f"\ue000cachelens-message-{index}\ue001"


def skeleton_messages(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """``messages`` with each string content replaced by its placeholder."""
    return [
        {**m, "content": content_placeholder(i)} if isinstance(m.get("content"), str) else m
        for i, m in enumerate(messages)
    ]


def locate_segments(
    text: str,
    messages: Sequence[dict[str, Any]],
    tools: Sequence[dict[str, Any]] | None,
    skeleton: str | None = None,
) -> tuple[Segment, ...]:
    """Place each message's content, then find each tool's JSON in order.

    ``skeleton`` is the same chat template rendered over ``skeleton_messages``. The
    text between placeholders is template scaffolding, so walking ``text`` against
    it pins each message to its own slot. A plain substring search could instead
    match a role header (content ``"user"``) or earlier tool JSON. If a message
    doesn't line up (the template transformed its content, dropped it, or branched
    on it), that message and every later one are unmapped: positions after it are
    no longer certain. Without a skeleton, messages are unmapped.

    Tools are searched as ``json.dumps(tool, ensure_ascii=False)``, which is what
    the ``tojson`` filter in Hugging Face chat templates emits.
    """
    segments: list[Segment] = []
    aligned = skeleton is not None
    pos = skel_pos = 0  # matching positions in text and skeleton
    for i, message in enumerate(messages):
        content = message.get("content")
        role = message.get("role")
        if not aligned or not isinstance(content, str):
            segments.append(Segment("message", i, role, None, None))
            continue
        marker = skeleton.find(content_placeholder(i), skel_pos)
        scaffold = skeleton[skel_pos:marker]
        start = pos + len(scaffold)
        if marker < 0 or not text.startswith(scaffold, pos) or not text.startswith(content, start):
            aligned = False
            segments.append(Segment("message", i, role, None, None))
            continue
        pos = start + len(content)
        skel_pos = marker + len(content_placeholder(i))
        segments.append(Segment("message", i, role, start, pos))
    cursor = 0
    for i, tool in enumerate(tools or ()):
        dumped = json.dumps(tool, ensure_ascii=False)
        pos = text.find(dumped, cursor)
        if pos < 0:
            segments.append(Segment("tool", i, None, None, None))
            continue
        cursor = pos + len(dumped)
        segments.append(Segment("tool", i, None, pos, cursor))
    return tuple(segments)


def _contiguous_spans(
    offsets: Sequence[tuple[int, int]], length: int
) -> tuple[tuple[int, int], ...]:
    """Turn tokenizer offsets into spans that tile the text with no gaps or overlaps."""
    starts = [0, *(start for start, _ in offsets[1:])]
    ends = [*starts[1:], length]
    return tuple(zip(starts, ends, strict=True))


class Renderer:
    """Loads a Hugging Face tokenizer once and renders records with its chat template."""

    def __init__(self, tokenizer_id: str = DEFAULT_TOKENIZER_ID) -> None:
        os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
        from transformers import AutoTokenizer

        self.tokenizer_id = tokenizer_id
        self.tokenizer = AutoTokenizer.from_pretrained(tokenizer_id)

    @property
    def chat_template_hash(self) -> str:
        """Compare with the replay's ``engine_info`` to confirm both render alike."""
        template = self.tokenizer.chat_template or ""
        return "sha256:" + hashlib.sha256(template.encode("utf-8")).hexdigest()

    def _apply_template(
        self, messages: Sequence[dict[str, Any]], tools: list[dict[str, Any]] | None
    ) -> str:
        return self.tokenizer.apply_chat_template(
            messages, tools=tools, tokenize=False, add_generation_prompt=True
        )

    def render(self, record: RequestRecord) -> RenderedPrompt:
        text = self._apply_template(record.messages, record.tools)
        skeleton = self._apply_template(skeleton_messages(record.messages), record.tools)
        encoded = self.tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
        token_ids = tuple(encoded["input_ids"])
        return RenderedPrompt(
            text=text,
            token_ids=token_ids,
            token_spans=_contiguous_spans(encoded["offset_mapping"], len(text))
            if token_ids
            else (),
            segments=locate_segments(text, record.messages, record.tools, skeleton),
        )
