"""Command-line entry point. Subcommands are added as the analysis core lands."""

import typer

import cachelens

app = typer.Typer(no_args_is_help=True, help=__doc__)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"cachelens {cachelens.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_print_version,
        is_eager=True,
        help="Show the CacheLens version and exit.",
    ),
) -> None:
    """CacheLens: diagnose and fix prefix-cache misses in LLM request logs."""
