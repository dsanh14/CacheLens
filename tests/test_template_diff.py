"""CAC-28: map the plan's moves onto a Jinja template and propose a reordered copy."""

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import TINY_TOKENIZER
from jinja2 import Environment
from typer.testing import CliRunner

from cachelens import template_diff
from cachelens.analyze import AnalysisConfig, analyze
from cachelens.cli import app
from cachelens.records import RequestRecord, write_jsonl
from cachelens.template_diff import TemplateDiff, diff_template

TEMPLATES = Path(__file__).parent / "fixtures" / "templates"
CONFIG = AnalysisConfig(tokenizer_id=TINY_TOKENIZER, block_size=16)
POLICY = "Follow the support policy carefully and answer politely. " * 6
DOCS = [f"[Doc {i}] Document {i} explains topic {i} in depth. " * 8 for i in range(6)]
runner = CliRunner()


def render(template: str, **values) -> str:
    return Environment().from_string(template).render(**values)


NOW = "2026-10-24T10:{:02d}:00Z"  # the shape the classifier reads as a dynamic field


def rec(i, system, *, user=None, final_role="user", model="m", template="t"):
    return RequestRecord(
        request_id=f"r{i}", timestamp=None, provider="vllm", model=model,
        messages=[{"role": "system", "content": system},
                  {"role": final_role, "content": user or f"Question number {i}?"}],
        tools=None, template_id=template,
    )  # fmt: skip


def run(source: str, records, renderer, **kwargs) -> TemplateDiff:
    result = analyze(records, CONFIG, renderer)
    by_id = {r.request_id: r for r in records}
    ordered = [by_id[o.request_id] for o in result.requests]
    templates = [o.template_id for o in result.requests]
    return diff_template(source, ordered, templates, result.recommendations, **kwargs)


def lines(text: str) -> list[str]:
    return sorted(ln for ln in text.split("\n") if ln)


@pytest.fixture(scope="module")
def support():
    return (TEMPLATES / "support.j2").read_text()


@pytest.fixture(scope="module")
def rag():
    return (TEMPLATES / "rag.j2").read_text()


def support_records(n=3):
    source = (TEMPLATES / "support.j2").read_text()
    return [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(n)]


# --- The fixture templates ------------------------------------------------------


def test_dynamic_line_moves_to_the_end_of_the_template(support, renderer):
    out = run(support, support_records(), renderer, name="support.j2",
              proposed_name="support.recommended.j2")  # fmt: skip
    [step] = out.outcomes
    assert (step.template_id, step.message_index, step.rule) == ("t", 0, "move_dynamic_field_late")
    assert step.variable == "now"
    assert step.lines == (2, 2)
    assert step.reason is None
    assert out.proposed == "Header.\n\n{{ policy }}\n\nNow: {{ now }}\n"
    assert out.diff.startswith("--- support.j2\n+++ support.recommended.j2\n")
    assert "-Now: {{ now }}" in out.diff and "+Now: {{ now }}" in out.diff


def test_retrieved_block_moves_with_its_heading(rag, renderer):
    records = [rec(i, render(rag, documents=f"{DOCS[i]}\n{DOCS[i + 1]}", instructions=POLICY))
               for i in range(5)]  # fmt: skip
    out = run(rag, records, renderer)
    [step] = out.outcomes
    assert (step.rule, step.variable, step.lines) == (
        "move_retrieved_content_late",
        "documents",
        (3, 4),
    )
    assert out.proposed == "Header.\n\n{{ instructions }}\n\nRelevant documents:\n{{ documents }}\n"


def test_proposed_template_renders_the_same_lines_in_a_new_order(support, renderer):
    out = run(support, support_records(), renderer)
    now, policy = "2026-10-24T10:01:00Z", POLICY
    before = render(support, now=now, policy=policy)
    after = render(out.proposed, now=now, policy=policy)
    assert after != before
    assert lines(after) == lines(before)
    assert after.rstrip("\n").endswith(f"Now: {now}")


def test_names_are_used_in_the_diff_headers(support, renderer):
    out = run(support, support_records(), renderer, name="prompts/sys.j2",
              proposed_name="prompts/sys.new.j2")  # fmt: skip
    assert out.diff.startswith("--- prompts/sys.j2\n+++ prompts/sys.new.j2\n")


def test_source_is_returned_untouched_and_nothing_is_written(support, renderer):
    before = sorted(p.name for p in TEMPLATES.iterdir())
    out = run(support, support_records(), renderer)
    assert out.source == support
    assert sorted(p.name for p in TEMPLATES.iterdir()) == before


# --- Fallbacks: the plan stands, with a reason ----------------------------------


def fallback(out: TemplateDiff) -> str:
    assert out.proposed is None and out.diff == ""
    [step] = out.outcomes
    assert step.variable is None and step.lines is None
    assert step.reason
    return step.reason


def test_template_that_does_not_produce_the_message_falls_back(renderer):
    source = "Header.\nToday is a good day.\n\n{{ policy }}\n"
    reason = fallback(run(source, support_records(), renderer))
    assert "not found" in reason and "r0" in reason


def test_varying_text_across_two_variables_falls_back(renderer):
    source = "Header.\nNow: {{ now }} ({{ zone }})\n\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), zone=f"UTC+{i}", policy=POLICY))
               for i in range(3)]  # fmt: skip
    reason = fallback(run(source, records, renderer))
    assert "inside one" in reason


def test_literal_that_also_occurs_in_a_value_is_ambiguous(renderer):
    source = "Header.\nTicket: {{ ticket }}\n---\n{{ policy }}\n"
    records = [rec(i, render(source, ticket=f"{NOW.format(i)}\n---\nnote", policy=POLICY))
               for i in range(3)]  # fmt: skip
    reason = fallback(run(source, records, renderer))
    assert "more than once" in reason


def test_control_blocks_are_unsupported(renderer):
    source = (TEMPLATES / "loop.j2").read_text()
    records = [rec(i, render(source, lines=[f"Now: {NOW.format(i)}"], policy=POLICY))
               for i in range(3)]  # fmt: skip
    reason = fallback(run(source, records, renderer))
    assert "for" in reason and "line 2" in reason


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("Header.\nNow: {{ now }}\n{{ now }}\n\n{{ policy }}\n", "more than once"),
        ("Header.\nNow: {{ now }}{{ policy }}\n", "adjacent"),
        ("Header.\nNow: {{ now | upper }}\n\n{{ policy }}\n", "only {{ variable }}"),
        ("Header.\nNow: {{ clock.now }}\n\n{{ policy }}\n", "only {{ variable }}"),
        ("Header.\nNow: {{ now }\n\n{{ policy }}\n", "does not parse"),
    ],
)
def test_templates_outside_the_simple_subset_fall_back(source, expected, renderer):
    reason = fallback(run(source, support_records(), renderer))
    assert expected in reason


def test_variable_spanning_lines_falls_back(renderer):
    source = "Header.\nNow: {{\n now }}\n\n{{ policy }}\n"
    reason = fallback(run(source, support_records(), renderer))
    assert "several lines" in reason


def test_unapplied_step_falls_back(support, renderer):
    records = [rec(i, render(support, now=NOW.format(i), policy=POLICY), final_role="tool")
               for i in range(3)]  # fmt: skip
    reason = fallback(run(support, records, renderer))
    assert "did not apply" in reason


def test_no_steps_means_no_outcomes(support, renderer):
    records = [rec(i, render(support, now="fixed", policy=POLICY)) for i in range(3)]
    out = run(support, records, renderer)
    assert out.outcomes == () and out.proposed is None and out.diff == ""


def test_trailing_newline_kept_by_the_app_is_matched(support, renderer):
    """Jinja drops one trailing newline unless keep_trailing_newline is set; accept both."""
    env = Environment(keep_trailing_newline=True)
    records = [rec(i, env.from_string(support).render(now=NOW.format(i), policy=POLICY))
               for i in range(3)]  # fmt: skip
    assert all(r.messages[0]["content"].endswith("\n") for r in records)
    out = run(support, records, renderer)
    assert out.outcomes[0].variable == "now"
    assert out.proposed == "Header.\n\n{{ policy }}\n\nNow: {{ now }}\n"


def test_trailing_newline_after_a_closing_literal_is_matched(renderer):
    source = "Header.\nNow: {{ now }}\n\nBe polite.\n"
    env = Environment(keep_trailing_newline=True)
    records = [rec(i, env.from_string(source).render(now=NOW.format(i))) for i in range(3)]
    out = run(source, records, renderer)
    assert out.outcomes[0].variable == "now"
    assert out.proposed == "Header.\n\nBe polite.\n\nNow: {{ now }}\n"


def test_lone_literal_shorter_than_the_message_falls_back(renderer):
    reason = fallback(run("Header.\n", support_records(), renderer))
    assert "continues past" in reason


def test_whitespace_control_that_joins_lines_falls_back(renderer):
    source = "Header.\nNow: {{ now -}}\n\nPolicy:\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    assert "00ZPolicy:" in records[0].messages[0]["content"]
    reason = fallback(run(source, records, renderer))
    assert "whitespace control" in reason


def test_two_templates_from_one_file_move_two_blocks_in_source_order(renderer):
    """One app template, two logged templates: one varies the date, one the documents."""
    source = "Header.\nNow: {{ now }}\n\nRelevant documents:\n{{ documents }}\n\n{{ policy }}\n"
    docs = f"{DOCS[0]}\n{DOCS[1]}"
    records = [rec(i, render(source, now=NOW.format(i), documents=docs, policy=POLICY),
                   template="dates") for i in range(3)]  # fmt: skip
    records += [rec(i, render(source, now=NOW.format(0), documents=f"{DOCS[i - 3]}\n{DOCS[i - 2]}",
                              policy=POLICY), template="docs") for i in range(3, 8)]  # fmt: skip
    out = run(source, records, renderer)
    mapped = {(o.template_id, o.variable): o.lines for o in out.outcomes if o.reason is None}
    assert mapped == {("dates", "now"): (2, 2), ("docs", "documents"): (4, 5)}
    assert out.proposed == (
        "Header.\n\n{{ policy }}\n\nNow: {{ now }}\nRelevant documents:\n{{ documents }}\n"
    )


def test_comments_and_a_missing_trailing_newline_are_handled(renderer):
    source = "Header.\n{# the clock #}\nNow: {{ now }}\n\n{{ policy }}"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    out = run(source, records, renderer)
    assert out.outcomes[0].lines == (3, 3)
    assert out.proposed == "Header.\n{# the clock #}\n\n{{ policy }}\n\nNow: {{ now }}"


def test_dynamic_first_line_leaves_no_leading_blank(renderer):
    source = "Now: {{ now }}\n\nHeader.\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    out = run(source, records, renderer)
    assert out.proposed == "Header.\n{{ policy }}\n\nNow: {{ now }}\n"


def test_heading_that_introduces_more_than_the_variable_falls_back(renderer):
    # "Answer in this format:" also governs "JSON only."; moving it would change the prompt.
    source = "Answer strictly in this format:\nNow: {{ now }}\nJSON only.\n\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    out = run(source, records, renderer)
    [step] = out.outcomes
    assert out.proposed is None and step.lines is None
    assert "heading" in step.reason and "line 1" in step.reason


@pytest.mark.parametrize("separator", ["\n\n", "\n"])
def test_line_already_at_the_end_falls_back(separator, renderer):
    """Spacing alone must not count as a move (Devin on #35)."""
    source = f"Header.\n{{{{ policy }}}}{separator}Now: {{{{ now }}}}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    reason = fallback(run(source, records, renderer))
    assert "already at the end" in reason


def test_moved_line_that_opens_a_multiline_comment_falls_back(renderer):
    """Greptile and Devin on #35: the proposal must never crash the analysis."""
    source = "Header.\nNow: {{ now }} {# note\ncontinued #}\n\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    reason = fallback(run(source, records, renderer))
    assert "does not parse" in reason and "comment" in reason


# Marc on #35: a move can leave a comment's body behind as live template code. Jinja
# accepts an unclosed ``{#`` when only whitespace follows it, so the moved opener is
# legal at the end of the file and the lines it used to hide are code again.
REVIVED = "{{ '' if range(3)|list else '' }}"  # renders "", so the line check alone passes


def rendered_sources(monkeypatch) -> list[str]:
    """Every template source handed to ``_render`` from here on."""
    seen: list[str] = []
    original = template_diff._render

    def spy(source, values, **kwargs):
        seen.append(source)
        return original(source, values, **kwargs)

    monkeypatch.setattr(template_diff, "_render", spy)
    return seen


def assert_only_the_subset_was_rendered(seen: list[str]) -> None:
    """Nothing but literal text and ``{{ variable }}`` reached the renderer."""
    for source in seen:
        template_diff._segments(source, keep_trailing_newline=False)  # raises if not


def test_moved_comment_opener_does_not_revive_commented_out_code(renderer, monkeypatch):
    source = f"Header.\n{{{{ policy }}}}\nNow: {{{{ now }}}} {{#\n{REVIVED}\n{{#\n#}}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    seen = rendered_sources(monkeypatch)
    reason = fallback(run(source, records, renderer))
    assert "only {{ variable }}" in reason and "comment" in reason
    assert_only_the_subset_was_rendered(seen)


def test_revived_expression_that_would_raise_falls_back(renderer):
    """An ordinary commented-out ``{{ user.name }}`` must not crash the analysis."""
    source = "Header.\nNow: {{ now }} {#\n{{ user.name }}\n#}\n\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    reason = fallback(run(source, records, renderer))
    assert "only {{ variable }}" in reason


def test_opener_and_closer_moved_by_two_blocks_do_not_revive_code(renderer, monkeypatch):
    source = (
        "{{ policy }}\nNow: {{ now }}\nRelevant documents: {{ documents }} {#\n"
        f"{REVIVED}\n{{#\n#}}\n"
    )
    docs = f"{DOCS[0]}\n{DOCS[1]}"
    records = [rec(i, render(source, now=NOW.format(i), documents=docs, policy=POLICY),
                   template="dates") for i in range(3)]  # fmt: skip
    records += [rec(i, render(source, now=NOW.format(0), documents=f"{DOCS[i - 3]}\n{DOCS[i - 2]}",
                              policy=POLICY), template="docs") for i in range(3, 8)]  # fmt: skip
    seen = rendered_sources(monkeypatch)
    out = run(source, records, renderer)
    by_template = {o.template_id: o for o in out.outcomes}
    assert by_template["dates"].variable == "now"  # this move alone is safe and stands
    assert "only {{ variable }}" in by_template["docs"].reason
    assert out.proposed == (
        f"{{{{ policy }}}}\nRelevant documents: {{{{ documents }}}} {{#\n{REVIVED}\n{{#\n#}}\n"
        "\nNow: {{ now }}\n"
    )
    assert_only_the_subset_was_rendered(seen)


def test_proposal_that_loses_a_variable_falls_back(renderer):
    """A kept opener that swallows a later variable changes the variable set."""
    source = "Header.\n{# note\n#} Now: {{ now }}\n\n{{ policy }}\n{# end #}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    reason = fallback(run(source, records, renderer))
    assert "same variables" in reason and "{{ policy }}" in reason


@pytest.mark.parametrize("revived", ["{{ user.name }}", "{{ ''.__class__.__mro__ }}"])
def test_render_backstop_falls_back_if_the_subset_check_is_bypassed(revived, renderer, monkeypatch):
    """Second line of defense: a sandboxed render whose errors are fallbacks, not crashes."""
    monkeypatch.setattr(template_diff, "_check_subset", lambda mapper, proposed: None)
    source = f"Header.\nNow: {{{{ now }}}} {{#\n{revived}\n#}}\n\n{{{{ policy }}}}\n"
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    reason = fallback(run(source, records, renderer))
    assert "does not render" in reason


def test_templates_render_in_a_sandbox():
    from jinja2.sandbox import SandboxedEnvironment

    assert isinstance(template_diff._environment(False), SandboxedEnvironment)


def apply_patch(tmp_path, name, source, diff):
    """Apply ``diff`` with GNU patch and return the resulting bytes."""
    if shutil.which("patch") is None:
        pytest.skip("GNU patch is not installed")
    (tmp_path / name).write_text(source)
    (tmp_path / "p.diff").write_text(diff)
    subprocess.run(["patch", "-p0", "-i", "p.diff"], cwd=tmp_path, check=True,
                   capture_output=True)  # fmt: skip
    return (tmp_path / name).read_text()


@pytest.mark.parametrize(
    "source",
    [
        "Header.\nNow: {{ now }}\n\n{{ policy }}",
        "Now: {{ now }}\n{{ policy }}",  # Devin's example: the moved line becomes the EOF line
        "Header.\nNow: {{ now }}\n\n{{ policy }}\n",
        "Header.\n-- {{ now }}\n\n{{ policy }}\n",  # a deleted line that looks like a header
        "Header.\n++ {{ now }}\n\n{{ policy }}",  # an added one, at the EOF of a file without LF
        "Header.\nNow: {{ now }}\f\n\n{{ policy }}\n",  # a form feed is not a line break
        "Header.\nNow: {{ now }}\u2029\n\n{{ policy }}\n",  # nor a paragraph separator
    ],
)
def test_diff_applies_as_a_patch_and_reproduces_the_proposal(source, renderer, tmp_path):
    """Greptile and Devin on #35: one line per line, EOF markers, and patch-exact output."""
    records = [rec(i, render(source, now=NOW.format(i), policy=POLICY)) for i in range(3)]
    out = run(source, records, renderer, name="a.j2", proposed_name="a.j2")
    assert out.proposed is not None and "{{ now }}" in out.proposed.rstrip("\n").split("\n")[-1]
    assert out.proposed.endswith("\n") == source.endswith("\n")
    lines = out.diff.split("\n")
    assert lines[:2] == ["--- a.j2", "+++ a.j2"] and lines[-1] == ""
    assert all(ln[:1] in {"@", " ", "-", "+", "\\"} for ln in lines[2:-1])
    assert out.diff.count("No newline at end of file") == (0 if source.endswith("\n") else 2)
    assert apply_patch(tmp_path, "a.j2", source, out.diff) == out.proposed


def test_diff_with_a_final_newline_has_no_marker(support, renderer):
    out = run(support, support_records(), renderer)
    assert "No newline" not in out.diff
    assert out.diff.endswith("+Now: {{ now }}\n")


def test_models_whose_varying_text_maps_to_different_variables_fall_back(renderer):
    source = "Header.\nNow: {{ now }} (updated {{ updated }})\n\n{{ policy }}\n"
    records = [rec(i, render(source, now=NOW.format(i), updated=NOW.format(0), policy=POLICY),
                   model="a") for i in range(3)]  # fmt: skip
    records += [rec(i, render(source, now=NOW.format(0), updated=NOW.format(i), policy=POLICY),
                    model="b") for i in range(3, 6)]  # fmt: skip
    out = run(source, records, renderer)  # the plan has one step per model; both fall back
    assert out.proposed is None
    assert [o.reason for o in out.outcomes] == [
        "the text that varies in message 0 maps to {{ now }} and {{ updated }}"
    ] * 2


def test_tool_and_advice_steps_are_not_template_steps(support, renderer):
    tools = [[{"type": "function", "function": {"name": n}} for n in order]
             for order in (("a", "b"), ("b", "a"), ("a", "b"))]  # fmt: skip
    records = [rec(i, render(support, now="fixed", policy=POLICY)) for i in range(3)]
    records = [replace(r, tools=t) for r, t in zip(records, tools, strict=True)]
    out = run(support, records, renderer)
    assert out.outcomes == ()


def test_mapper_needs_a_text_message_at_the_index():
    from cachelens.template_diff import _Fallback, _Mapper

    with pytest.raises(_Fallback, match="no request has a text message at index 9"):
        _Mapper("{{ x }}", support_records(), 9)


# --- CLI ------------------------------------------------------------------------


def write_trace(tmp_path, records):
    trace = tmp_path / "trace.jsonl"
    write_jsonl(records, trace)
    return trace


def analyze_args(tmp_path, trace, *extra):
    return ["analyze", str(trace), "-o", str(tmp_path / "result.json"),
            "--tokenizer", TINY_TOKENIZER, *extra]  # fmt: skip


def test_cli_writes_the_proposed_template_and_prints_the_diff(tmp_path):
    trace = write_trace(tmp_path, support_records())
    out = tmp_path / "support.recommended.j2"
    args = ["--template", str(TEMPLATES / "support.j2"), "--template-out", str(out)]
    result = runner.invoke(app, analyze_args(tmp_path, trace, *args))
    assert result.exit_code == 0, result.output
    assert out.read_text() == "Header.\n\n{{ policy }}\n\nNow: {{ now }}\n"
    assert "+Now: {{ now }}" in result.output
    assert "{{ now }}" in result.output and f"wrote {out}" in result.output
    assert (TEMPLATES / "support.j2").read_text() == "Header.\nNow: {{ now }}\n\n{{ policy }}\n"


def test_cli_falls_back_without_writing(tmp_path):
    trace = write_trace(tmp_path, support_records())
    template = tmp_path / "other.j2"
    template.write_text("Header.\nToday is a good day.\n\n{{ policy }}\n")
    out = tmp_path / "other.recommended.j2"
    result = runner.invoke(app, analyze_args(
        tmp_path, trace, "--template", str(template), "--template-out", str(out)))  # fmt: skip
    assert result.exit_code == 0, result.output
    assert not out.exists()
    assert "not found" in result.output and "plan" in result.output


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (("--template", "support.j2"), "--template-out"),
        (("--template-out", "x.j2"), "--template"),
        (("--template", "support.j2", "--template-out", "support.j2"), "overwrite"),
        (("--template", "support.j2", "--template-out", "trace.jsonl"), "overwrite"),
        (("--template", "support.j2", "--template-out", "result.json"), "differ"),
        (("--template", "support.j2", "--template-out", "p.txt", "--plan", "p.txt"), "differ"),
    ],
)
def test_cli_rejects_bad_template_options(tmp_path, extra, message):
    trace = write_trace(tmp_path, support_records())
    (tmp_path / "support.j2").write_text((TEMPLATES / "support.j2").read_text())
    extra = [str(tmp_path / e) if e.endswith((".j2", ".jsonl", ".json", ".txt")) else e
             for e in extra]  # fmt: skip
    result = runner.invoke(app, analyze_args(tmp_path, trace, *extra))
    assert result.exit_code != 0
    assert message in result.output


def test_cli_rejects_an_unreadable_template_before_writing_anything(tmp_path):
    # A template that isn't UTF-8 is a --template error, not a traceback after result.json.
    trace = write_trace(tmp_path, support_records())
    template = tmp_path / "latin1.j2"
    template.write_bytes("Header \xe9.\nNow: {{ now }}\n".encode("latin-1"))
    args = ["--template", str(template), "--template-out", str(tmp_path / "o.j2")]
    result = runner.invoke(app, analyze_args(tmp_path, trace, *args))
    assert result.exit_code == 2, result.output
    assert "--template" in result.output and "UTF-8" in result.output
    assert not (tmp_path / "result.json").exists() and not (tmp_path / "o.j2").exists()


def test_cli_says_the_simulated_numbers_are_not_for_the_template(tmp_path):
    # Honest labels: the plan's simulated "after" is not a projection for the reordered template.
    trace = write_trace(tmp_path, support_records())
    args = ["--template", str(TEMPLATES / "support.j2"), "--template-out", str(tmp_path / "o.j2")]
    result = runner.invoke(app, analyze_args(tmp_path, trace, *args))
    assert result.exit_code == 0, result.output
    assert "not re-simulated" in result.output and "structural" in result.output
