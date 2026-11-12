from pathlib import Path

import pytest
from typer.testing import CliRunner

import cachelens
from cachelens.cli import app
from cachelens.ingest import ingest_jsonl
from cachelens.records import read_jsonl

RAW = Path(__file__).parent / "fixtures" / "raw-chat.jsonl"

runner = CliRunner()


def test_version_flag_prints_package_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"cachelens {cachelens.__version__}"


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Usage" in result.output


def test_schema_command_writes_the_committed_schema(tmp_path) -> None:
    from cachelens.result import schema_json

    out = tmp_path / "schema.json"
    assert runner.invoke(app, ["schema", "-o", str(out)]).exit_code == 0
    assert out.read_text() == schema_json()
    assert runner.invoke(app, ["schema"]).stdout == schema_json()


def test_synth_command_writes_trace_and_labels(tmp_path) -> None:
    out = tmp_path / "t.jsonl"
    args = ["synth", "-o", str(out), "-n", "20", "-t", "4", "--mix", "clean=1,dynamic_field=1"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert len(out.read_text().splitlines()) == 20
    assert len((tmp_path / "t.labels.jsonl").read_text().splitlines()) == 20


@pytest.mark.parametrize(
    "options", [["-t", "0"], ["--min-words", "0", "--max-words", "0"], ["--mix", "clean=0"]]
)
def test_synth_command_reports_invalid_options(tmp_path, options) -> None:
    out = tmp_path / "t.jsonl"
    result = runner.invoke(app, ["synth", "-o", str(out), *options])
    assert result.exit_code == 2, result.output
    assert "Invalid value" in result.output
    assert not out.exists()


def test_ingest_command_writes_a_contract_1_trace(tmp_path) -> None:
    out = tmp_path / "trace.jsonl"
    result = runner.invoke(app, ["ingest", str(RAW), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert result.stdout == f"wrote 3 requests to {out}\n"
    assert read_jsonl(out) == ingest_jsonl(RAW)


def test_ingest_command_refuses_to_overwrite_its_input(tmp_path) -> None:
    raw = tmp_path / "raw.jsonl"
    raw.write_text(RAW.read_text())
    result = runner.invoke(app, ["ingest", str(raw), "-o", str(raw)])
    assert result.exit_code == 2
    assert "refusing to overwrite the input log" in result.output
    assert raw.read_text() == RAW.read_text()
