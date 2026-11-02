"""Input-token cost of a log at a provider's published prices.

Prices live in a TOML table (``pricing.toml`` ships with CacheLens; ``--pricing``
points at another). Each entry names its source URL and the date the prices were
read there, and every cost carries ``provenance="estimated"``: these are
estimates from published pricing, never measurements.

Only prompt (input) tokens are priced, since prefix caching doesn't change output
tokens. The cached-token counts come from the simulator's vLLM rules, not the
provider's own caching rules, so a cost shows the size of a saving, not a quote.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from cachelens.result import AnalysisResult, CacheStats, CostEstimate

DEFAULT_PRICING_PATH = Path(__file__).with_name("pricing.toml")
_FIELDS = ("uncached_input_usd_per_mtok", "cached_input_usd_per_mtok", "source_url", "as_of")


@dataclass(frozen=True)
class Price:
    key: str
    uncached_input_usd_per_mtok: float
    cached_input_usd_per_mtok: float
    source_url: str
    as_of: date


def _price(key: str, entry: object) -> Price:
    def fail(problem: str) -> ValueError:
        return ValueError(f"pricing entry {key!r}: {problem}")

    if not key.strip():
        raise ValueError('a pricing entry has an empty name ([prices.""]); name it provider/model')

    if not isinstance(entry, dict):
        raise fail("must be a table")
    if unknown := sorted(set(entry) - set(_FIELDS)):
        raise fail(f"unknown field(s): {', '.join(unknown)}")
    if missing := [f for f in _FIELDS if f not in entry]:
        raise fail(f"missing field(s): {', '.join(missing)}")
    for field in _FIELDS[:2]:
        value = entry[field]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise fail(f"{field} must be a number >= 0, got {value!r}")
        if not math.isfinite(value) or value < 0:
            raise fail(f"{field} must be a finite number >= 0, got {value!r}")
    if entry["cached_input_usd_per_mtok"] > entry["uncached_input_usd_per_mtok"]:
        raise fail("cached input can't cost more than uncached input")
    url = entry["source_url"]
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise fail(f"source_url must be an http(s) URL, got {url!r}")
    if type(entry["as_of"]) is not date:  # a TOML datetime is a date subclass
        raise fail(f"as_of must be a TOML date such as 2026-10-28, got {entry['as_of']!r}")
    return Price(
        key=key,
        uncached_input_usd_per_mtok=float(entry["uncached_input_usd_per_mtok"]),
        cached_input_usd_per_mtok=float(entry["cached_input_usd_per_mtok"]),
        source_url=url,
        as_of=entry["as_of"],
    )


def load_pricing(path: str | Path = DEFAULT_PRICING_PATH) -> dict[str, Price]:
    """Prices by key, from the ``[prices."<key>"]`` tables of a TOML file."""
    with Path(path).open("rb") as fh:
        table = tomllib.load(fh).get("prices", {})
    if not isinstance(table, dict):
        raise ValueError(f'"prices" must be a table of [prices."<key>"] entries, got {table!r}')
    return {key: _price(key, entry) for key, entry in table.items()}


def input_cost_usd(stats: CacheStats, price: Price) -> float:
    uncached = stats.prompt_tokens - stats.cached_tokens
    return (
        uncached * price.uncached_input_usd_per_mtok
        + stats.cached_tokens * price.cached_input_usd_per_mtok
    ) / 1_000_000


def estimate_cost(price: Price, before: CacheStats, after: CacheStats | None) -> CostEstimate:
    return CostEstimate(
        provenance="estimated",
        pricing_key=price.key,
        source_url=price.source_url,
        as_of=price.as_of,
        uncached_input_usd_per_mtok=price.uncached_input_usd_per_mtok,
        cached_input_usd_per_mtok=price.cached_input_usd_per_mtok,
        input_cost_before_usd=input_cost_usd(before, price),
        input_cost_after_usd=input_cost_usd(after, price) if after is not None else None,
    )


def with_cost(result: AnalysisResult, price: Price) -> AnalysisResult:
    """A copy of ``result`` with a cost estimate, labeled ``estimated`` in its metadata."""
    provenance = [*result.metadata.provenance]
    if "estimated" not in provenance:
        provenance.append("estimated")
    data = result.model_dump()
    data["metadata"]["provenance"] = provenance
    data["cost_estimate"] = estimate_cost(price, result.overall, result.overall_after).model_dump()
    return AnalysisResult.model_validate(data)
