"""Explicit, deterministic acceptance checks; these do not infer semantic equivalence."""

import json
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator


def strict_json(text: str) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"non-finite JSON number: {value}")

    return json.loads(text, object_pairs_hook=pairs, parse_float=Decimal, parse_constant=constant)


def json_text(value: Any) -> str:
    """Display exact JSON numbers without rounding Decimal values through floats."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("non-finite JSON number")
        return str(value)
    if isinstance(value, dict):
        return "{" + ", ".join(json.dumps(k) + ": " + json_text(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(json_text, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class TextCheck(_Model):
    kind: Literal["text_one_of"]
    answers: list[str] = Field(min_length=1)


class JsonCheck(_Model):
    kind: Literal["json_exact"]
    expected: Any

    @field_validator("expected")
    @classmethod
    def container(cls, value):
        if not isinstance(value, dict | list):
            raise ValueError("expected must be a JSON object or array")
        return value


class ToolCall(_Model):
    name: str = Field(min_length=1)
    arguments: dict[str, Any]


class ToolCheck(_Model):
    kind: Literal["tool_call_exact"]
    expected: ToolCall


Expectation = Annotated[TextCheck | JsonCheck | ToolCheck, Field(discriminator="kind")]


class TaskChecks(_Model):
    version: Literal["1.0.0"]
    description: str = Field(min_length=1)
    requests: dict[str, Expectation]
    _source: str = PrivateAttr(default="")

    @property
    def source_json(self) -> str:
        return self._source


def parse_checks(text: str, request_ids: list[str]) -> TaskChecks:
    result = TaskChecks.model_validate(strict_json(text))
    if set(result.requests) != set(request_ids) or len(set(request_ids)) != len(request_ids):
        raise ValueError("task-check coverage must exactly match the trace request IDs")
    result._source = text
    return result


def load_checks(path: Path, request_ids: list[str]) -> TaskChecks:
    return parse_checks(path.read_bytes().decode("utf-8"), request_ids)


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b, strict=True))
    return not isinstance(a, dict | list) and not isinstance(b, dict | list) and a == b


def check_output(text: str, expectation: Expectation) -> str | None:
    """Return None only when the complete output satisfies the supplied expectation."""
    if isinstance(expectation, TextCheck):

        def normalize(s):
            return " ".join(unicodedata.normalize("NFC", s).split())

        if normalize(text) in [normalize(answer) for answer in expectation.answers]:
            return None
        return "output is not one of the explicitly accepted answers"
    try:
        if isinstance(expectation, ToolCheck):
            text = text.strip()
            if text.startswith("<tool_call>") and text.endswith("</tool_call>"):
                text = text[len("<tool_call>") : -len("</tool_call>")].strip()
            actual = ToolCall.model_validate(strict_json(text))
            if actual.name != expectation.expected.name:
                return f"wrong tool: expected {expectation.expected.name}, got {actual.name}"
            if not _equal(actual.arguments, expectation.expected.arguments):
                return "tool arguments differ from the complete expected argument object"
            return None
        actual = strict_json(text)
        return (
            None if _equal(actual, expectation.expected) else "JSON value differs from expectation"
        )
    except (ValueError, TypeError) as exc:
        return f"invalid complete output: {exc}"


def describe_check(expectation: Expectation) -> str:
    if isinstance(expectation, TextCheck):
        return json_text(expectation.answers)
    if isinstance(expectation, ToolCheck):
        return json_text(expectation.expected.model_dump())
    return json_text(expectation.expected)
