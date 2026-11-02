"""Behavior agreement: do the original and recommended prompts get equivalent answers?

The restructurer's property test shows a recommendation keeps the prompt's
content; that is structural only. This check is the behavioral one: it compares
the outputs of a replay of both variants (Contract 2), request by request.

Two outputs agree when

1. both parse as a JSON object or array and the parsed values are equal (key order
   and whitespace don't matter; ``true`` is not ``1``, though ``1`` is ``1.0``; numbers
   compare exactly, not as floats, so ``1e400`` is not ``1e401``), or
2. otherwise, their text is equal after normalization: Unicode NFC, runs of
   whitespace collapsed to one space, ends stripped. Case and punctuation count.

When neither holds, an ``AgreementJudge`` gets the final word. The default,
``NoJudge``, abstains, so a mismatch stays a disagreement; an LLM judge is a
stretch goal and would plug in here. Nothing in this module calls a model.

Exact comparison is only meaningful for deterministic outputs; Contract 2 replays
at temperature 0. A template's recommendation counts as a **win** only when its
agreement rate is at least ``threshold`` *and* the replay measured more cached
tokens for the recommended prompts. A cache gain alone never counts, and neither does
a fixture replay: only two ``measured`` replays can report a win (Contract 2).
"""

from __future__ import annotations

import json
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from cachelens.replay import ReplayResult

DEFAULT_THRESHOLD = 0.95  # the project's behavior-agreement target
Method = Literal["json", "text", "judge"]


class AgreementJudge(Protocol):
    name: str

    def judge(self, original: str, recommended: str) -> bool | None:
        """True or False to decide a mismatch; None to abstain."""


class NoJudge:
    name = "none"

    def judge(self, original: str, recommended: str) -> bool | None:
        return None


@dataclass(frozen=True)
class RequestAgreement:
    request_id: str
    template_id: str
    agree: bool
    method: Method


@dataclass(frozen=True)
class TemplateAgreement:
    template_id: str
    request_count: int
    agreed: int
    rate: float
    cached_tokens_original: int
    cached_tokens_recommended: int
    win: bool


@dataclass(frozen=True)
class AgreementReport:
    provenance: Literal["measured", "fixture"]
    threshold: float
    judge: str
    overall_rate: float | None  # None when no requests were replayed: 0 of 0 isn't 0%
    templates: tuple[TemplateAgreement, ...]  # sorted by template id
    requests: tuple[RequestAgreement, ...]  # in replay order


def _reject_constant(name: str) -> object:
    raise ValueError(f"{name} is not standard JSON")


def _json(text: str) -> object | None:
    """Parsed JSON object or array; None for scalars and for NaN or Infinity, which
    aren't JSON (and NaN never equals itself), so those compare as text."""
    try:
        value = json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)
    except ValueError:
        return None
    return value if isinstance(value, dict | list) else None


def _json_equal(a: object, b: object) -> bool:
    """JSON equality. Unlike Python's ``==``, booleans never equal numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_json_equal, a, b))
    if isinstance(a, dict | list) or isinstance(b, dict | list):
        return False
    return a == b


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def compare_outputs(original: str, recommended: str, judge: AgreementJudge) -> tuple[bool, Method]:
    a, b = _json(original), _json(recommended)
    if a is not None and b is not None:
        agree, method = _json_equal(a, b), "json"
    else:
        agree, method = _normalize(original) == _normalize(recommended), "text"
    if not agree and (verdict := judge.judge(original, recommended)) is not None:
        return verdict, "judge"
    return agree, method


def measure_agreement(
    original: ReplayResult,
    recommended: ReplayResult,
    template_of: Mapping[str, str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    judge: AgreementJudge | None = None,
) -> AgreementReport:
    """Agreement per request and per template between two replays of the same requests."""
    if not 0 <= threshold <= 1:
        raise ValueError(f"threshold must be between 0 and 1, got {threshold}")
    if (original.variant, recommended.variant) != ("original", "recommended"):
        raise ValueError(
            "expected the 'original' then the 'recommended' replay, got variants "
            f"{original.variant!r} and {recommended.variant!r}"
        )
    if original.engine_info != recommended.engine_info:
        raise ValueError("the two replays ran on different engines; outputs aren't comparable")
    if original.provenance != recommended.provenance:
        raise ValueError(
            f"the replays have different provenance ({original.provenance!r} and "
            f"{recommended.provenance!r}); a real run can't be compared with a fixture"
        )
    ids = [r.request_id for r in original.requests]
    if ids != [r.request_id for r in recommended.requests]:
        raise ValueError("the two replays must cover the same request IDs in the same order")
    if missing := [i for i in ids if i not in template_of]:
        raise ValueError(f"no template for request(s): {', '.join(missing)}")
    judge = judge or NoJudge()
    measured = original.provenance == recommended.provenance == "measured"

    rows = []
    by_template: dict[str, list[tuple[bool, int, int]]] = defaultdict(list)
    for before, after in zip(original.requests, recommended.requests, strict=True):
        agree, method = compare_outputs(before.output_text, after.output_text, judge)
        tid = template_of[before.request_id]
        rows.append(RequestAgreement(before.request_id, tid, agree, method))
        by_template[tid].append((agree, before.cached_tokens, after.cached_tokens))

    templates = []
    for tid, group in sorted(by_template.items()):
        agreed = sum(a for a, _, _ in group)
        rate = agreed / len(group)
        cached_before = sum(c for _, c, _ in group)
        cached_after = sum(c for _, _, c in group)
        templates.append(TemplateAgreement(
            template_id=tid, request_count=len(group), agreed=agreed, rate=rate,
            cached_tokens_original=cached_before, cached_tokens_recommended=cached_after,
            win=measured and rate >= threshold and cached_after > cached_before,
        ))  # fmt: skip
    return AgreementReport(
        provenance="measured" if measured else "fixture",
        threshold=threshold,
        judge=judge.name,
        overall_rate=sum(r.agree for r in rows) / len(rows) if rows else None,
        templates=tuple(templates),
        requests=tuple(rows),
    )
