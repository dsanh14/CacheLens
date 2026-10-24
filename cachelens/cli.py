"""Command-line entry point. Subcommands are added as the analysis core lands."""

from pathlib import Path
from typing import Annotated

import typer

import cachelens
from cachelens import result

app = typer.Typer(no_args_is_help=True, help=__doc__)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"cachelens {cachelens.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the CacheLens version and exit.",
        ),
    ] = False,
) -> None:
    """CacheLens: diagnose and fix prefix-cache misses in LLM request logs."""


@app.command()
def schema(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write here, not stdout.")
    ] = None,
) -> None:
    """Print the AnalysisResult JSON schema (Contract 3)."""
    text = result.schema_json()
    if output is None:
        typer.echo(text, nl=False)
    else:
        output.write_text(text)


@app.command()
def synth(
    output: Annotated[Path, typer.Option("--output", "-o", help="Trace JSONL to write.")],
    requests: Annotated[int, typer.Option("--requests", "-n")] = 500,
    templates: Annotated[int, typer.Option("--templates", "-t")] = 10,
    seed: Annotated[int, typer.Option()] = 0,
    mix: Annotated[
        str | None, typer.Option(help="Fault weights, e.g. 'clean=1,dynamic_field=3'.")
    ] = None,
    min_words: Annotated[
        int, typer.Option(help="Min instruction words per template (plus a one-line sign-off).")
    ] = 150,
    max_words: Annotated[
        int, typer.Option(help="Max instruction words per template (plus a one-line sign-off).")
    ] = 400,
    template_ids: Annotated[
        bool, typer.Option(help="Include template_id in records (labels always keep it).")
    ] = True,
) -> None:
    """Write a synthetic trace with ground-truth fault labels (``*.labels.jsonl``)."""
    from cachelens import synth as synth_mod

    try:
        config = synth_mod.SynthConfig(
            n_requests=requests,
            n_templates=templates,
            seed=seed,
            instruction_words=(min_words, max_words),
            include_template_id=template_ids,
            **({"fault_mix": synth_mod.parse_mix(mix)} if mix else {}),
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    labels = synth_mod.write_trace(synth_mod.generate(config), output)
    typer.echo(f"wrote {requests} requests to {output} and labels to {labels}")
