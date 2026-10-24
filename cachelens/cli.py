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
