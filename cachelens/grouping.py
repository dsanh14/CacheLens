"""Assign each request to a template group.

``template_id`` is used when the record has one. Otherwise the group is inferred
with a heuristic, which is exposed in the output (``template_id_source``):

1. Mask volatile spans (timestamps, UUIDs, emails, hex ids, long digit runs) in
   the system message.
2. Requests are candidates for the same group only if they share the model and
   the *set* of tool names (tool order is ignored; reordering is a fault we detect).
3. Within that, two requests join a group if their masked system messages share
   the first or the last ``EDGE_CHARS`` characters (union-find, so it's transitive).
   Matching on either edge keeps a template together when one end varies, e.g.
   retrieved documents or an unmasked dynamic field at the top, or a variant
   sentence near either end.

Known limits: two templates with the same model and tools that open or close with
the same boilerplate are merged; a template whose head and tail both vary is split.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from cachelens.records import RequestRecord
from cachelens.volatile import mask_volatile

EDGE_CHARS = 200


@dataclass(frozen=True)
class TemplateAssignment:
    template_id: str
    source: Literal["provided", "inferred"]


def _system_text(record: RequestRecord) -> str:
    """The system message as text; empty only when there is no system message.

    String content is used as is. For content blocks, text blocks contribute their
    text and any other block its JSON, so two different prompts never collapse to
    the same (empty) key.
    """
    first = record.messages[0] if record.messages else {}
    if first.get("role") not in ("system", "developer"):
        return ""
    content = first.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"]
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
            else json.dumps(block, ensure_ascii=False)
            for block in content
        )
    return json.dumps(content, ensure_ascii=False)


def _tool_names(record: RequestRecord) -> tuple[str, ...]:
    names = []
    for tool in record.tools or ():
        fn = tool.get("function", tool)
        names.append(str(fn.get("name", "")))
    return tuple(sorted(names))


def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def assign_templates(records: Sequence[RequestRecord]) -> list[TemplateAssignment]:
    parent = list(range(len(records)))
    masked: dict[int, str] = {}
    first_seen: dict[tuple, int] = {}
    for i, record in enumerate(records):
        if record.template_id is not None:
            continue
        text = mask_volatile(_system_text(record))
        masked[i] = text
        base = (record.model, _tool_names(record))
        for key in ((*base, "head", text[:EDGE_CHARS]), (*base, "tail", text[-EDGE_CHARS:])):
            if key in first_seen:
                a, b = _find(parent, i), _find(parent, first_seen[key])
                parent[max(a, b)] = min(a, b)  # root is the group's earliest request
            else:
                first_seen[key] = i

    assignments = []
    for i, record in enumerate(records):
        if record.template_id is not None:
            assignments.append(TemplateAssignment(record.template_id, "provided"))
            continue
        root = _find(parent, i)
        key = repr((records[root].model, _tool_names(records[root]), masked[root]))
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
        assignments.append(TemplateAssignment(f"auto-{digest}", "inferred"))
    return assignments
