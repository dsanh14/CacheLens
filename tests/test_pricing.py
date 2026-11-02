from datetime import date

import pytest
from conftest import TINY_TOKENIZER
from typer.testing import CliRunner

from cachelens.analyze import AnalysisConfig, analyze
from cachelens.cli import app
from cachelens.pricing import (
    DEFAULT_PRICING_PATH,
    Price,
    estimate_cost,
    input_cost_usd,
    load_pricing,
    with_cost,
)
from cachelens.result import AnalysisResult, CacheStats
from cachelens.synth import SynthConfig, generate, write_trace

PRICE = Price(key="test/model", uncached_input_usd_per_mtok=1.0, cached_input_usd_per_mtok=0.1,
              source_url="https://example.com/pricing", as_of=date(2026, 10, 28))  # fmt: skip


def stats(prompt, cached):
    return CacheStats.from_counts("simulated", request_count=1, prompt_tokens=prompt,
                                  cached_tokens=cached, hit_count=int(cached > 0))  # fmt: skip


def test_bundled_table_loads_with_sources_and_dates():
    prices = load_pricing(DEFAULT_PRICING_PATH)
    assert prices
    for key, price in prices.items():
        assert price.key == key
        assert price.source_url.startswith("https://")
        assert isinstance(price.as_of, date)
        assert 0 <= price.cached_input_usd_per_mtok <= price.uncached_input_usd_per_mtok


def test_input_cost_prices_cached_and_uncached_tokens_separately():
    assert input_cost_usd(stats(1_000_000, 400_000), PRICE) == pytest.approx(0.6 + 0.04)
    assert input_cost_usd(stats(0, 0), PRICE) == 0


def test_estimate_is_labeled_estimated_and_carries_its_source():
    cost = estimate_cost(PRICE, stats(1_000_000, 0), stats(1_000_000, 1_000_000))
    assert cost.provenance == "estimated"
    assert cost.source_url == PRICE.source_url and cost.as_of == PRICE.as_of
    assert cost.input_cost_before_usd == pytest.approx(1.0)
    assert cost.input_cost_after_usd == pytest.approx(0.1)
    assert estimate_cost(PRICE, stats(10, 0), None).input_cost_after_usd is None


def test_with_cost_adds_the_estimated_label(renderer):
    trace = generate(SynthConfig(n_requests=30, n_templates=3, seed=5, instruction_words=(40, 80)))
    result = analyze(trace.records, AnalysisConfig(tokenizer_id=TINY_TOKENIZER), renderer)
    costed = with_cost(result, PRICE)
    assert costed.metadata.provenance == ["simulated", "estimated"]
    assert costed.cost_estimate.input_cost_before_usd == pytest.approx(
        input_cost_usd(result.overall, PRICE)
    )
    assert costed.cost_estimate.input_cost_after_usd == pytest.approx(
        input_cost_usd(result.overall_after, PRICE)
    )
    AnalysisResult.model_validate_json(costed.model_dump_json())
    assert result.cost_estimate is None  # the input result is not modified


ENTRY = """
[prices."x/model"]
uncached_input_usd_per_mtok = 1.0
cached_input_usd_per_mtok = 0.1
source_url = "https://example.com/p"
as_of = 2026-10-28
"""


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("cached_input_usd_per_mtok = 0.1\n", "", "cached_input_usd_per_mtok"),
        ("= 0.1", "= -0.1", "cached_input_usd_per_mtok"),
        ("= 0.1", "= 2.0", "more than uncached"),
        ('"https://example.com/p"', '"example.com/p"', "source_url"),
        ("2026-10-28", '"last week"', "as_of"),
        ("as_of = 2026-10-28", "as_of = 2026-10-28\nnote = 'x'", "unknown"),
        ("= 1.0", "= nan", "uncached_input_usd_per_mtok"),
        ("= 1.0", "= inf", "uncached_input_usd_per_mtok"),
        ("= 0.1", "= nan", "cached_input_usd_per_mtok"),
        ("2026-10-28", "2026-10-28T12:00:00", "as_of"),
    ],
)
def test_load_pricing_rejects_bad_entries(tmp_path, old, new, error):
    path = tmp_path / "p.toml"
    path.write_text(ENTRY.replace(old, new, 1))
    with pytest.raises(ValueError, match=error) as exc:
        load_pricing(path)
    assert "x/model" in str(exc.value)


def test_cli_analyze_with_a_price(tmp_path):
    path = tmp_path / "t.jsonl"
    write_trace(generate(SynthConfig(n_requests=30, n_templates=3, seed=5,
                                     instruction_words=(40, 80))), path)  # fmt: skip
    table = tmp_path / "p.toml"
    table.write_text(ENTRY)
    out = tmp_path / "r.json"
    args = ["analyze", str(path), "-o", str(out), "--tokenizer", TINY_TOKENIZER,
            "--pricing", str(table), "--price", "x/model"]  # fmt: skip
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 0, run.output
    assert "estimated from published pricing" in run.output
    assert (
        AnalysisResult.model_validate_json(out.read_text()).cost_estimate.pricing_key == "x/model"
    )

    bad = CliRunner().invoke(app, [*args[:-1], "nope"])
    assert bad.exit_code == 2 and "x/model" in bad.output


@pytest.mark.parametrize("body", ["prices = []", 'prices = "x"', '[prices]\n"x/model" = 1'])
def test_load_pricing_rejects_a_misshapen_table(tmp_path, body):
    path = tmp_path / "p.toml"
    path.write_text(body + "\n")
    with pytest.raises(ValueError, match="table"):
        load_pricing(path)


def test_cli_reports_a_misshapen_pricing_table(tmp_path):
    path = tmp_path / "t.jsonl"
    write_trace(generate(SynthConfig(n_requests=4, n_templates=1, seed=5,
                                     instruction_words=(40, 80))), path)  # fmt: skip
    table = tmp_path / "p.toml"
    table.write_text("prices = []\n")
    args = ["analyze", str(path), "-o", str(tmp_path / "r.json"), "--tokenizer", TINY_TOKENIZER,
            "--pricing", str(table), "--price", "x/model"]  # fmt: skip
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 2, run.output
    assert "'--pricing'" in run.output


# --- Devin review ----------------------------------------------------------------


def _alias(link, table, target):
    """Make ``target`` another name for ``table``."""
    import os

    if link == "symlink":
        target.symlink_to(table)
    elif link == "hardlink":
        os.link(table, target)
    else:
        return table
    return target


@pytest.mark.parametrize("option", ["-o", "--plan"])
@pytest.mark.parametrize("link", ["same-path", "symlink", "hardlink"])
def test_cli_never_overwrites_the_pricing_table(tmp_path, option, link):
    path = tmp_path / "t.jsonl"
    write_trace(generate(SynthConfig(n_requests=6, n_templates=1, seed=5,
                                     instruction_words=(40, 80))), path)  # fmt: skip
    table = tmp_path / "p.toml"
    table.write_text(ENTRY)
    clash = _alias(link, table, tmp_path / "alias")
    other = (
        ["--plan", str(tmp_path / "plan.txt")]
        if option == "-o"
        else ["-o", str(tmp_path / "r.json")]
    )
    args = ["analyze", str(path), option, str(clash), *other, "--tokenizer", TINY_TOKENIZER,
            "--pricing", str(table), "--price", "x/model"]  # fmt: skip
    before = table.read_text()
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 2, run.output
    assert "pricing table" in run.output
    assert table.read_text() == before


def test_cli_never_overwrites_the_default_pricing_table(tmp_path, monkeypatch):
    path = tmp_path / "t.jsonl"
    write_trace(generate(SynthConfig(n_requests=6, n_templates=1, seed=5,
                                     instruction_words=(40, 80))), path)  # fmt: skip
    default = tmp_path / "default-pricing.toml"  # a copy, so a regression can't hurt the real one
    default.write_text(DEFAULT_PRICING_PATH.read_text())
    monkeypatch.setattr("cachelens.pricing.DEFAULT_PRICING_PATH", default)
    args = ["analyze", str(path), "-o", str(default), "--tokenizer", TINY_TOKENIZER,
            "--price", "openai/gpt-5-mini"]  # fmt: skip
    before = default.read_text()
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 2, run.output
    assert default.read_text() == before


@pytest.mark.parametrize("key", ["", "  "])
def test_load_pricing_rejects_an_empty_entry_name(tmp_path, key):
    path = tmp_path / "p.toml"
    path.write_text(ENTRY.replace("x/model", key))
    with pytest.raises(ValueError, match="empty"):
        load_pricing(path)


def test_cli_reports_an_empty_entry_name_instead_of_a_traceback(tmp_path):
    path = tmp_path / "t.jsonl"
    write_trace(generate(SynthConfig(n_requests=4, n_templates=1, seed=5,
                                     instruction_words=(40, 80))), path)  # fmt: skip
    table = tmp_path / "p.toml"
    table.write_text(ENTRY.replace("x/model", ""))
    args = ["analyze", str(path), "-o", str(tmp_path / "r.json"), "--tokenizer", TINY_TOKENIZER,
            "--pricing", str(table), "--price", ""]  # fmt: skip
    run = CliRunner().invoke(app, args)
    assert run.exit_code == 2, run.output
    assert "'--pricing'" in run.output
    assert "Traceback" not in run.output
