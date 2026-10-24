from typer.testing import CliRunner

import cachelens
from cachelens.cli import app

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
