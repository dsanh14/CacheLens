import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cachelens.cli import app

RUNNER = CliRunner()
EXAMPLE = Path(__file__).parent / "fixtures/analysis-result.example.json"


@pytest.fixture
def analysis_file(tmp_path):
    path = tmp_path / "analysis.json"
    path.write_bytes(EXAMPLE.read_bytes())
    return path


def test_report_command_renders_existing_analysis_offline(analysis_file, tmp_path):
    # Reporting consumes saved analysis and preserves its bytes without tokenizing again.
    output = tmp_path / "report.html"
    before = analysis_file.read_bytes()
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output)])
    assert result.exit_code == 0, result.output
    assert "Prefix reuse report" in output.read_text()
    assert "support-bot" in output.read_text()
    assert analysis_file.read_bytes() == before


@pytest.mark.parametrize("kind", ["same", "symlink", "hardlink", "existing"])
def test_report_refuses_existing_outputs_and_input_aliases(analysis_file, tmp_path, kind):
    # Existing files and input aliases cannot be overwritten by the HTML exporter.
    output = tmp_path / "output.html"
    if kind == "same":
        output = analysis_file
    elif kind == "symlink":
        output.symlink_to(analysis_file)
    elif kind == "hardlink":
        os.link(analysis_file, output)
    else:
        output.write_bytes(b"unrelated user file")
    source_before, output_before = analysis_file.read_bytes(), output.read_bytes()
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output)])
    assert result.exit_code != 0
    message = " ".join(result.output.replace("│", " ").split())
    assert "'--output': output.html already exists; pass --force to replace it" in message or (
        kind == "same" and "analysis.json already exists; pass --force" in message
    )
    assert analysis_file.read_bytes() == source_before
    assert output.read_bytes() == output_before


@pytest.mark.parametrize("kind", ["same", "symlink", "hardlink"])
def test_report_force_still_refuses_input_aliases(analysis_file, tmp_path, kind):
    # --force replaces old reports, never the analysis it is reading.
    output = tmp_path / "output.html"
    if kind == "same":
        output = analysis_file
    elif kind == "symlink":
        output.symlink_to(analysis_file)
    else:
        os.link(analysis_file, output)
    before = analysis_file.read_bytes()
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output), "--force"])
    assert result.exit_code == 2
    assert "input analysis" in " ".join(result.output.replace("│", " ").split())
    assert analysis_file.read_bytes() == before


def test_report_force_replaces_an_existing_report(analysis_file, tmp_path):
    # Re-running with --force regenerates the report in place.
    output = tmp_path / "report.html"
    output.write_text("old report")
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output), "--force"])
    assert result.exit_code == 0, result.output
    assert "Prefix reuse report" in output.read_text()
    assert {p.name for p in tmp_path.iterdir()} == {"analysis.json", "report.html"}


def test_report_force_keeps_previous_report_on_write_failure(analysis_file, tmp_path, monkeypatch):
    # A failed forced write leaves the previous report intact and no temp file behind.
    output = tmp_path / "report.html"
    output.write_text("old report")

    def failed_replace(*args):
        raise OSError("test disk full")

    monkeypatch.setattr(os, "replace", failed_replace)
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output), "--force"])
    assert result.exit_code == 2
    assert "test disk full" in result.output
    assert output.read_text() == "old report"
    assert {p.name for p in tmp_path.iterdir()} == {"analysis.json", "report.html"}


def test_report_force_keeps_permissions_and_ignores_planted_staging_links(analysis_file, tmp_path):
    # The staging file is fresh and private, so a link at the old fixed path is never written.
    output = tmp_path / "report.html"
    output.write_text("old report")
    output.chmod(0o600)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    (tmp_path / ".report.html.tmp").symlink_to(victim)
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output), "--force"])
    assert result.exit_code == 0, result.output
    assert output.stat().st_mode & 0o777 == 0o600
    assert victim.read_text() == "keep me"


@pytest.mark.parametrize("content", ["{broken", '{"metadata":{"schema_version":"999"}}'])
def test_report_rejects_invalid_analysis_before_creating_output(tmp_path, content):
    # Malformed or unsupported analysis produces a CLI error without an output artifact.
    source, output = tmp_path / "bad.json", tmp_path / "report.html"
    source.write_text(content)
    result = RUNNER.invoke(app, ["report", str(source), "-o", str(output)])
    assert result.exit_code == 2
    assert "Invalid value" in result.output
    assert not output.exists()


def test_report_rejects_a_review_bound_to_different_result_bytes(tmp_path):
    # Even semantically similar JSON cannot receive measurements from an unrelated attachment.
    from test_review import review_bundle

    _, data, review = review_bundle()
    source, attachment, output = [tmp_path / name for name in ["v.json", "review.json", "out.html"]]
    source.write_bytes(data + b"\n")
    attachment.write_text(review.model_dump_json())
    run = RUNNER.invoke(
        app, ["report", str(source), "--review", str(attachment), "-o", str(output)]
    )
    assert run.exit_code == 2 and "digest" in run.output
    assert not output.exists()


def test_report_force_cannot_replace_the_review_attachment(tmp_path):
    # Both analysis and attached evidence are input files protected from --force.
    from test_review import review_bundle

    _, data, review = review_bundle()
    source, attachment = tmp_path / "v.json", tmp_path / "review.json"
    source.write_bytes(data)
    attachment.write_text(review.model_dump_json())
    before = attachment.read_bytes()
    run = RUNNER.invoke(
        app, ["report", str(source), "--review", str(attachment), "-o", str(attachment), "--force"]
    )
    assert run.exit_code == 2 and "input" in run.output
    assert attachment.read_bytes() == before


def test_report_missing_input_or_output_parent_is_a_cli_error(analysis_file, tmp_path):
    # Missing input and unwritable output locations have visible errors instead of success.
    output = tmp_path / "missing" / "report.html"
    for source in [tmp_path / "missing.json", analysis_file]:
        result = RUNNER.invoke(app, ["report", str(source), "-o", str(output)])
        assert result.exit_code == 2
        assert "Invalid value" in result.output
    assert not output.exists()


def test_report_rejects_unencodable_text_before_creating_output(analysis_file, tmp_path):
    # Invalid Unicode cannot leave an empty file that looks like a successful report.
    payload = json.loads(analysis_file.read_text())
    payload["metadata"]["tokenizer_id"] = "\ud800"
    analysis_file.write_text(json.dumps(payload))
    output = tmp_path / "report.html"
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output)])
    assert result.exit_code == 2
    assert "Invalid value" in result.output
    assert not output.exists()


def test_report_removes_only_its_new_partial_output_on_write_failure(
    analysis_file, tmp_path, monkeypatch
):
    # A failed filesystem write reports failure and removes its newly created partial report.
    output = tmp_path / "report.html"
    original_open = Path.open

    class FailedWrite:
        def __enter__(self):
            self.stream = original_open(output, "xb")
            return self

        def write(self, data):
            self.stream.write(data[:20])
            raise OSError("test disk full")

        def __exit__(self, *args):
            self.stream.close()

    def open_file(path, mode="r", *args, **kwargs):
        if path == output and mode == "xb":
            return FailedWrite()
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_file)
    result = RUNNER.invoke(app, ["report", str(analysis_file), "-o", str(output)])
    assert result.exit_code == 2
    assert "Invalid value" in result.output
    assert "test disk full" in result.output
    assert not output.exists()
