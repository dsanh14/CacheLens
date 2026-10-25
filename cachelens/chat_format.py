"""Whether a chat template reads message content as a string or as blocks.

vLLM's OpenAI-compatible server joins a message's text blocks into one string
before applying a chat template that expects strings, and passes the blocks
unchanged to a template that reads them itself. It decides which from the
template's Jinja AST (``--chat-template-content-format auto``). CacheLens renders
what vLLM renders, so this is a port of that detection, heuristics included:
a template that loops over a message's content, directly, through a filter, via
a variable named ``content``, or inside a macro it was passed to, reads blocks
("openai"); any other template, or one that doesn't parse, expects a string.

Adapted from vLLM, ``vllm/renderers/hf.py`` at commit 60a7d568 (2026-10-22),
https://github.com/vllm-project/vllm/blob/60a7d568f46851992a364074cbfd96e10ccd68a6/vllm/renderers/hf.py
Copyright contributors to the vLLM project, licensed under the Apache License 2.0
(https://www.apache.org/licenses/LICENSE-2.0). Changes: functions renamed, logging
removed (errors still mean "string", vLLM's default), and an unreachable branch for
attribute assignment targets dropped.
"""

from __future__ import annotations

import functools
from collections import deque
from collections.abc import Iterator
from typing import Literal

from jinja2 import nodes

ContentFormat = Literal["string", "openai"]


def _is_var_access(node: nodes.Node, varname: str) -> bool:
    if isinstance(node, nodes.Name):
        return node.ctx == "load" and node.name == varname
    # `ns.rest` matches the dotted alias "ns.rest".
    if isinstance(node, nodes.Getattr) and "." in varname:
        base, _, attr = varname.rpartition(".")
        return node.attr == attr and _is_var_access(node.node, base)
    return False


def _is_attr_access(node: nodes.Node, varname: str, key: str) -> bool:
    if isinstance(node, nodes.Getitem):
        return (
            _is_var_access(node.node, varname)
            and isinstance(node.arg, nodes.Const)
            and node.arg.value == key
        )
    if isinstance(node, nodes.Getattr):
        return _is_var_access(node.node, varname) and node.attr == key
    return False


def _is_var_or_elems_access(node: nodes.Node, varname: str, key: str | None = None) -> bool:
    """``varname`` (or ``varname[key]``), possibly filtered, tested or sliced."""
    if isinstance(node, nodes.Filter):
        return node.node is not None and _is_var_or_elems_access(node.node, varname, key)
    if isinstance(node, nodes.Test):
        return _is_var_or_elems_access(node.node, varname, key)
    if isinstance(node, nodes.Getitem) and isinstance(node.arg, nodes.Slice):
        return _is_var_or_elems_access(node.node, varname, key)
    return _is_attr_access(node, varname, key) if key else _is_var_access(node, varname)


def _names_for(root: nodes.Template, varname: str) -> Iterator[str]:
    """``varname`` and every variable assigned from it, transitively (breadth first)."""
    yield varname
    seen = {varname}
    pending = deque([varname])
    while pending:
        related = pending.popleft()
        for assign in root.find_all(nodes.Assign):
            lhs, rhs = assign.target, assign.node
            aliases: list[str] = []
            if isinstance(lhs, nodes.Name) and _is_var_or_elems_access(rhs, related):
                aliases.append(lhs.name)
            # Namespace aliases: `namespace(rest=messages)` or `ns.rest = messages`.
            if (
                isinstance(lhs, nodes.Name)
                and isinstance(rhs, nodes.Call)
                and isinstance(rhs.node, nodes.Name)
                and rhs.node.name == "namespace"
            ):
                aliases += [
                    f"{lhs.name}.{kwarg.key}"
                    for kwarg in rhs.kwargs
                    if _is_var_or_elems_access(kwarg.value, related)
                ]
            # vLLM also accepts a Getattr target, but Jinja's parser only produces
            # Name, NSRef or Tuple targets for {% set %}, so NSRef is the only case.
            elif isinstance(lhs, nodes.NSRef) and _is_var_or_elems_access(rhs, related):
                aliases.append(f"{lhs.name}.{lhs.attr}")
            for alias in aliases:
                yield alias
                if alias not in seen:
                    seen.add(alias)
                    pending.append(alias)


def _loop_target(loop: nodes.For) -> str:
    if not isinstance(loop.target, nodes.Name):  # vLLM asserts this
        raise ValueError("unsupported loop target")
    return loop.target.name


def _message_names(root: nodes.Template) -> list[str]:
    """Loop variables of ``{% for message in messages %}`` and its aliases."""
    messages = list(_names_for(root, "messages"))
    return [
        _loop_target(loop)
        for loop in root.find_all(nodes.For)
        if any(_is_var_or_elems_access(loop.iter, name) for name in messages)
    ]


def _macro_content_params(
    root: nodes.Template, message_names: list[str]
) -> tuple[dict[int, set[str]], set[int]]:
    """Macro parameters passed a message's content, by loop id; and all loops in macros."""
    by_loop: dict[int, set[str]] = {}
    in_macros: set[int] = set()

    def is_content(arg: nodes.Node) -> bool:
        return any(_is_var_or_elems_access(arg, name, "content") for name in message_names)

    for macro in root.find_all(nodes.Macro):
        param_names = {arg.name for arg in macro.args}
        params: set[str] = set()
        for call in root.find_all(nodes.Call):
            if not (isinstance(call.node, nodes.Name) and call.node.name == macro.name):
                continue
            params |= {
                macro.args[i].name
                for i, arg in enumerate(call.args)
                if i < len(macro.args) and is_content(arg)
            }
            params |= {
                kwarg.key
                for kwarg in call.kwargs
                if kwarg.key in param_names and is_content(kwarg.value)
            }
        for loop in macro.find_all(nodes.For):
            in_macros.add(id(loop))
            if params:  # an inner macro's empty set doesn't replace an outer one's
                by_loop[id(loop)] = params
    return by_loop, in_macros


def _reads_blocks(root: nodes.Template) -> bool:
    message_names = _message_names(root)
    by_loop, in_macros = _macro_content_params(root, message_names)
    for loop in root.find_all(nodes.For):
        if any(_is_var_or_elems_access(loop.iter, name, "content") for name in message_names):
            _loop_target(loop)
            return True
        if not isinstance(loop.iter, nodes.Name):
            continue
        # Inside a macro, only parameters passed content count; outside one, a
        # variable literally named `content` does (e.g. `set content = message.content`).
        if loop.iter.name in by_loop.get(id(loop), ()) or (
            id(loop) not in in_macros and loop.iter.name == "content"
        ):
            _loop_target(loop)
            return True
    return False


@functools.lru_cache(maxsize=32)
def content_format(chat_template: str | None) -> ContentFormat:
    """ "openai" if the template reads content blocks itself, else "string"."""
    if not chat_template:
        return "string"
    from transformers.utils import chat_template_utils

    try:
        # Hugging Face's environment, so its tags ({% generation %}) parse, as in vLLM.
        env = chat_template_utils._compile_jinja_template(chat_template).environment
        root = env.parse(chat_template)
        return "openai" if _reads_blocks(root) else "string"
    except Exception:  # as vLLM does: any parse or detection failure means "string"
        return "string"
