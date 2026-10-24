"""Patterns for volatile values (timestamps, ids, ...) that break prefix reuse.

Used to mask system prompts when inferring template groups, and as one of the
two ``dynamic_field`` signals in the miss classifier (the other is variability
across a template group, which catches formats these patterns miss).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Order matters: earlier patterns win where matches overlap.
PATTERNS: dict[str, re.Pattern[str]] = {
    "iso_timestamp": re.compile(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
    ),
    "uuid": re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    "hex_id": re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{12,}\b"),
    "long_digits": re.compile(r"\d{6,}"),
}


@dataclass(frozen=True)
class VolatileMatch:
    pattern: str
    start: int
    end: int


def find_volatile(text: str) -> list[VolatileMatch]:
    """Non-overlapping matches, by position; earlier patterns win overlaps."""
    taken: list[VolatileMatch] = []
    for name, regex in PATTERNS.items():
        for m in regex.finditer(text):
            if all(m.end() <= t.start or m.start() >= t.end for t in taken):
                taken.append(VolatileMatch(name, m.start(), m.end()))
    return sorted(taken, key=lambda m: m.start)


def mask_volatile(text: str) -> str:
    out, pos = [], 0
    for m in find_volatile(text):
        out.append(text[pos : m.start])
        out.append(f"<{m.pattern}>")
        pos = m.end
    out.append(text[pos:])
    return "".join(out)
