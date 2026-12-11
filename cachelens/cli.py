"""Command-line entry point. Subcommands are added as the analysis core lands."""

import http.client
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

import cachelens
from cachelens import result
from cachelens.artifacts import preflight_destinations, publish_new, write_diagnostics
from cachelens.render import DEFAULT_TOKENIZER_ID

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
def report(
    analysis: Annotated[
        Path, typer.Argument(help="Saved AnalysisResult JSON.", exists=True, dir_okay=False)
    ],
    output: Annotated[
        Path,
        typer.Option(
            "--output", "-o", help="New offline HTML file ('-' is treated as a file name)."
        ),
    ],
    force: Annotated[bool, typer.Option("--force", help="Replace an existing report.")] = False,
    review: Annotated[
        Path | None,
        typer.Option(
            help="Review JSON bound to this exact analysis file.", exists=True, dir_okay=False
        ),
    ] = None,
) -> None:
    """Render saved analysis as an offline HTML report; existing files are protected."""
    from cachelens.report import render_report

    # --force stages a fresh private sibling file and swaps it in, so a failed write keeps the
    # old report.
    target = output
    created = False
    try:
        raw = analysis.read_bytes()
        data = result.AnalysisResult.model_validate_json(raw)
        attachment = None
        if review is not None:
            from cachelens.review import ReviewFile, validate_review

            attachment = validate_review(
                ReviewFile.model_validate_json(review.read_bytes()), data, raw
            )
            if _same_file(output, review):
                raise typer.BadParameter("output is an input review file", param_hint="'--output'")
        content = render_report(data, review=attachment).encode("utf-8")
        if force and output.exists() and output.samefile(analysis):
            raise typer.BadParameter(
                f"{output} is the input analysis file", param_hint="'--output'"
            )
        if force:
            fd, name = tempfile.mkstemp(dir=output.parent, prefix=f".{output.name}.")
            target, destination = Path(name), os.fdopen(fd, "wb")
        else:
            destination = output.open("xb")
        with destination:
            created = True
            destination.write(content)
        if force:
            if output.exists():
                shutil.copymode(output, target)
            os.replace(target, output)
    except FileExistsError:
        raise typer.BadParameter(
            f"{output.name} already exists; pass --force to replace it", param_hint="'--output'"
        ) from None
    except (OSError, ValueError) as exc:
        if created:
            target.unlink(missing_ok=True)
        raise typer.BadParameter(str(exc)) from None
    typer.echo(f"wrote HTML report to {output}")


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


@app.command()
def ingest(
    raw: Annotated[
        Path,
        typer.Argument(
            help="Raw chat-completions request JSONL.", exists=True, dir_okay=False, readable=True
        ),
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="Contract-1 JSONL to write.")],
) -> None:
    """Normalize a raw request log into Contract-1 JSONL, keeping its order."""
    from cachelens.ingest import ingest_jsonl
    from cachelens.records import write_jsonl

    if _same_file(output, raw):
        raise typer.BadParameter("refusing to overwrite the input log", param_hint="'--output'")
    try:
        records = ingest_jsonl(raw)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="'RAW'") from None
    write_jsonl(records, output)
    typer.echo(f"wrote {len(records)} requests to {output}")


@app.command()
def analyze(
    trace: Annotated[
        Path,
        typer.Argument(
            help="Contract-1 JSONL request log.", exists=True, dir_okay=False, readable=True
        ),
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="AnalysisResult JSON.")],
    tokenizer: Annotated[
        str, typer.Option(help="HF tokenizer id or path; must match the serving model.")
    ] = DEFAULT_TOKENIZER_ID,
    block_size: Annotated[
        int, typer.Option(min=1, help="Use the replay engine's block size.")
    ] = 16,
    capacity_blocks: Annotated[
        int | None,
        typer.Option(min=1, help="Simulated cache capacity in blocks (default unbounded)."),
    ] = None,
    plan: Annotated[
        Path | None, typer.Option(help="Also write the restructuring plan as text here.")
    ] = None,
    price: Annotated[
        str | None,
        typer.Option(
            help="Estimate input cost at this pricing entry, e.g. openai/gpt-5-mini. "
            "Every request is priced at this one rate, whatever its model."
        ),
    ] = None,
    pricing: Annotated[
        Path | None,
        typer.Option(
            help="Pricing table (TOML) to read --price from; default: the bundled one.",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    template: Annotated[
        Path | None,
        typer.Option(
            help="Jinja template that renders one of the logged messages; the plan's moves "
            "are mapped onto it and a reordered copy is proposed (CAC-28).",
            exists=True,
            dir_okay=False,
            readable=True,
        ),
    ] = None,
    template_out: Annotated[
        Path | None,
        typer.Option(
            help="Write the proposed template here (never over --template). Required with "
            "--template; nothing is written when no step could be mapped."
        ),
    ] = None,
) -> None:
    """Simulate prefix caching over a request log and write an AnalysisResult."""
    from cachelens.analyze import AnalysisConfig
    from cachelens.analyze import analyze as run_analysis
    from cachelens.pricing import DEFAULT_PRICING_PATH, load_pricing, with_cost
    from cachelens.records import read_jsonl
    from cachelens.render import Renderer
    from cachelens.restructure import format_plan

    # Cheap checks first, so a bad option fails before the tokenizer loads.
    if (template is None) != (template_out is None):
        missing, given = ("--template-out", "--template") if template_out is None else (
            "--template", "--template-out")  # fmt: skip
        raise typer.BadParameter(f"{missing} is required with {given}", param_hint=f"'{missing}'")
    template_text = None
    if template is not None:
        try:
            template_text = template.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise typer.BadParameter(
                f"can't read the template as UTF-8 text: {exc}", param_hint="'--template'"
            ) from None
    outputs = ((output, "'--output'"), (plan, "'--plan'"), (template_out, "'--template-out'"))
    for path, hint in outputs:
        if path is not None and _same_file(path, trace):
            raise typer.BadParameter("refusing to overwrite the input log", param_hint=hint)
        if path is not None and template is not None and _same_file(path, template):
            raise typer.BadParameter("refusing to overwrite the input template", param_hint=hint)
    for path, hint in outputs[1:]:
        if path is not None and _same_file(path, output):
            raise typer.BadParameter("must differ from --output", param_hint=hint)
    if plan is not None and template_out is not None and _same_file(plan, template_out):
        raise typer.BadParameter("must differ from --plan", param_hint="'--template-out'")
    table = pricing or (DEFAULT_PRICING_PATH if price is not None else None)
    for path, hint in outputs:
        if path is not None and table is not None and _same_file(path, table):
            raise typer.BadParameter("refusing to overwrite the pricing table", param_hint=hint)
    chosen = None
    if price is not None:
        try:
            prices = load_pricing(table)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="'--pricing'") from None
        if price not in prices:
            known = ", ".join(sorted(prices)) or "none"
            raise typer.BadParameter(
                f"no pricing entry {price!r}; known: {known}", param_hint="'--price'"
            )
        chosen = prices[price]
    try:
        records = read_jsonl(trace)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="'TRACE'") from None
    try:
        renderer = Renderer(tokenizer)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(
            f"can't load tokenizer {tokenizer!r}: {exc}", param_hint="'--tokenizer'"
        ) from None
    config = AnalysisConfig(
        tokenizer_id=tokenizer, block_size=block_size, capacity_blocks=capacity_blocks
    )
    try:
        res = run_analysis(records, config, renderer)
    except ValueError as exc:  # e.g. a request the chat template can't render
        raise typer.BadParameter(str(exc), param_hint="'TRACE'") from None
    if chosen is not None:
        res = with_cost(res, chosen)
    output.write_text(res.model_dump_json(indent=2) + "\n")
    typer.echo(_summary(res))
    typer.echo(f"wrote {output}")
    if plan is not None:
        plan.write_text(format_plan(res.recommendations))
        typer.echo(f"wrote {plan}")
    if template is not None and template_out is not None and template_text is not None:
        from cachelens.template_diff import describe, diff_template

        by_id = {r.request_id: r for r in records}
        ordered = [by_id[o.request_id] for o in res.requests]
        template_ids = [o.template_id for o in res.requests]
        proposal = diff_template(
            template_text, ordered, template_ids, res.recommendations,
            name=str(template), proposed_name=str(template_out),
        )  # fmt: skip
        for line in describe(proposal.outcomes, str(template)):
            typer.echo(line)
        if proposal.proposed is None:
            typer.echo("no template change could be mapped; the plan stands, nothing written")
        else:
            typer.echo(proposal.diff, nl=False)
            template_out.write_text(proposal.proposed, encoding="utf-8")
            typer.echo(f"wrote {template_out}")
            typer.echo(
                "note: the template proposal passed structural checks only and was not "
                "re-simulated; the simulated numbers above are for the plan's move, not "
                "for this reordered template."
            )


@app.command()
def verify(
    trace: Annotated[
        Path,
        typer.Argument(
            help="Contract-1 JSONL request log.", exists=True, dir_okay=False, readable=True
        ),
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="AnalysisResult JSON.")],
    vllm_url: Annotated[
        str, typer.Option(help="Base URL of a vLLM server started with --enable-prefix-caching.")
    ],
    revision: Annotated[str, typer.Option(help="Model revision the server was started with.")],
    block_size: Annotated[
        int, typer.Option(min=1, help="The server's --block-size; the analysis uses it too.")
    ],
    restart_command: Annotated[
        str,
        typer.Option(
            help="Command that restarts the server, e.g. 'docker restart NAME'. It runs before "
            "every trial, without a shell, so no replay starts with a warm cache."
        ),
    ],
    tokenizer: Annotated[
        str, typer.Option(help="HF tokenizer id or path; must match the serving model.")
    ] = DEFAULT_TOKENIZER_ID,
    model: Annotated[
        str | None, typer.Option(help="Model name the server serves (default: --tokenizer).")
    ] = None,
    trials: Annotated[int, typer.Option(min=1, help="Replays per variant.")] = 3,
    threshold: Annotated[
        float, typer.Option(min=0, max=1, help="Agreement rate a template needs to win.")
    ] = 0.95,
    capacity_blocks: Annotated[
        int | None,
        typer.Option(min=1, help="Simulated cache capacity in blocks (default unbounded)."),
    ] = None,
    restart_timeout: Annotated[
        float, typer.Option(min=0, help="Seconds to wait for /health after a restart.")
    ] = 600,
    evidence: Annotated[
        Path | None, typer.Option(help="Also write every trial's raw measurements here (JSON).")
    ] = None,
    max_output_tokens: Annotated[
        int, typer.Option(min=1, help="Output budget for each evaluated completion.")
    ] = 256,
    checks: Annotated[
        Path | None,
        typer.Option(
            help="Explicit task expectations, one per request.", exists=True, dir_okay=False
        ),
    ] = None,
    review_output: Annotated[
        Path | None, typer.Option(help="Review JSON; defaults to OUTPUT.review.json.")
    ] = None,
) -> None:
    """Replay the original and recommended prompts on vLLM and record what was measured.

    Sends the log's prompts to the server at --vllm-url and restarts it before each trial.
    """
    from cachelens.analyze import AnalysisConfig
    from cachelens.records import read_jsonl_bytes
    from cachelens.render import Renderer
    from cachelens.review import build_review, digest, validate_review
    from cachelens.task_checks import load_checks
    from cachelens.verify import verify as run_verify
    from cachelens.vllm import VllmEngine

    if not vllm_url.startswith(("http://", "https://")):
        raise typer.BadParameter("must start with http:// or https://", param_hint="'--vllm-url'")
    if not shlex.split(restart_command):
        raise typer.BadParameter("must name a command", param_hint="'--restart-command'")
    review_output = (
        review_output if review_output is not None else output.with_suffix(".review.json")
    )
    destinations = {"--output": output, "--review-output": review_output}
    if evidence is not None:
        destinations["--evidence"] = evidence
    try:
        preflight_destinations(destinations, [trace, *([checks] if checks is not None else [])])
        trace_bytes = trace.read_bytes()
        records = read_jsonl_bytes(trace_bytes, trace)
        expectations = load_checks(checks, [r.request_id for r in records]) if checks else None
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="'TRACE'") from None
    try:
        renderer = Renderer(tokenizer)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(
            f"can't load tokenizer {tokenizer!r}: {exc}", param_hint="'--tokenizer'"
        ) from None
    url = vllm_url.rstrip("/")
    engine = VllmEngine(
        renderer,
        model=model or tokenizer,
        revision=revision,
        block_size=block_size,
        restart=_restarter(restart_command, url, restart_timeout),
        url=url,
        max_output_tokens=max_output_tokens,
    )
    review_config = {
        "engine": {
            "tokenizer_id": renderer.tokenizer_id,
            "revision": revision,
            "block_size": block_size,
            "chat_template_hash": renderer.chat_template_hash,
        },
        "model": model or tokenizer,
        "server_url": url,
        "trials": trials,
        "max_output_tokens": max_output_tokens,
        "temperature": 0,
    }
    config = AnalysisConfig(
        tokenizer_id=tokenizer, block_size=block_size, capacity_blocks=capacity_blocks
    )
    try:
        outcome = run_verify(
            records,
            _GuardedEngine(engine),
            config=config,
            renderer=renderer,
            trials=trials,
            threshold=threshold,
        )
    except _ReplayFailed as exc:
        typer.echo(f"replay failed: {exc}; no verified result was written", err=True)
        _save_diagnostics(
            output,
            {
                "version": "1.0.0",
                "state": "error",
                "result_sha256": None,
                "trace_sha256": digest(trace_bytes),
                "configuration": review_config,
                "checks_json": expectations.source_json if expectations else None,
                "evidence": engine.evidence,
                "error": str(exc),
            },
        )
        raise typer.Exit(1) from None
    except ValueError as exc:  # nothing to verify, or an engine that differs from the analysis
        typer.echo(f"verify stopped: {exc}", err=True)
        raise typer.Exit(1) from None
    res = outcome.result
    typer.echo(_summary(res))
    if res.verification is None:  # only a fixture engine gets here; never call it measured
        typer.echo("the replay was not a measurement, so no verification was written", err=True)
        raise typer.Exit(1)
    typer.echo(_verification_summary(res.verification))
    published = []

    def publish(path: Path, data: bytes) -> None:
        leftover = publish_new(path, data)
        published.append(str(path))
        if leftover is not None:
            typer.echo(f"published {path}; could not remove staging file {leftover}", err=True)

    try:
        serialized = (res.model_dump_json(indent=2) + "\n").encode()
        attachment = build_review(
            result_bytes=serialized,
            trace_bytes=trace_bytes,
            checks=expectations,
            configuration=review_config,
            evidence=engine.evidence,
        )
        task_summary = validate_review(attachment, res, serialized)
        typer.echo(f"Task checks: {task_summary.state.replace('_', ' ')}")
        if expectations is not None:
            for variant in ["original", "recommended"]:
                score = getattr(task_summary, variant)
                typer.echo(
                    f"  {variant}: {score.passed}/{score.total} requests; "
                    f"{score.trial_passed}/{score.trial_total} trial outputs passed"
                )
        if evidence is not None:
            publish(evidence, (json.dumps(engine.evidence, indent=2) + "\n").encode())
            typer.echo(f"wrote {evidence}")
        publish(review_output, (attachment.model_dump_json(indent=2) + "\n").encode())
        typer.echo(f"wrote review {review_output}")
        publish(output, serialized)
    except (OSError, ValueError) as exc:
        typer.echo(
            f"could not save the result: {exc}; no new verified result was published. "
            f"Evidence/review files already published: {published}",
            err=True,
        )
        _save_diagnostics(
            output,
            {
                "version": "1.0.0",
                "state": "error",
                "result_sha256": None,
                "error": str(exc),
                "configuration": review_config,
                "evidence": engine.evidence,
                "published": published,
            },
        )
        raise typer.Exit(1) from None
    typer.echo(f"wrote {output}")


def _save_diagnostics(output: Path, payload: dict) -> None:
    try:
        path = write_diagnostics(output, payload)
        typer.echo(f"saved failure diagnostics to {path}", err=True)
    except (OSError, ValueError) as exc:
        typer.echo(f"could not save failure diagnostics: {exc}", err=True)


class _ReplayFailed(Exception):
    """The engine failed mid-replay, as opposed to verify declining to run."""


class _GuardedEngine:
    """Turns whatever the engine raises (transport, bad stream, bad metric) into one error."""

    def __init__(self, engine) -> None:
        self.engine = engine

    def replay(self, requests, *, variant, trials):
        try:
            return self.engine.replay(requests, variant=variant, trials=trials)
        except (
            OSError,  # includes timeouts
            ValueError,  # incomplete SSE, a bad metric, a counter drop, an invalid result
            http.client.HTTPException,
            subprocess.CalledProcessError,
        ) as exc:
            raise _ReplayFailed(f"{type(exc).__name__}: {exc}") from exc


def _restarter(command: str, url: str, timeout_s: float) -> Callable[[], None]:
    """Run ``command`` (no shell), then wait until ``url``/health answers."""
    argv = shlex.split(command)

    def restart() -> None:
        subprocess.run(argv, check=True)
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                urllib.request.urlopen(url + "/health", timeout=5).close()
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"the engine was not healthy {timeout_s:g} s after its restart"
                    ) from None
                time.sleep(2)

    return restart


def _verification_summary(v: result.Verification) -> str:
    lines = [
        f"Verification (measured on vLLM CPU; {v.trials} trials, block size "
        f"{v.engine.block_size}, revision {v.engine.revision})",
    ]
    gaps = v.simulation_gap
    for name, m, gap in (
        ("original", v.original, gaps.original),
        ("recommended", v.recommended, gaps.recommended),
    ):
        lines.append(
            f"  {name:<12} cached-token share {m.stats.cached_token_share:.1%} (simulated "
            f"{gap.simulated.cached_token_share:.1%}), median TTFT {m.ttft_median_s:.2f} s; "
            f"{len(gap.flagged_request_ids)} requests over one block from the simulation, "
            f"{len(gap.prompt_mismatch_request_ids)} prompt-token mismatches"
        )
    a = v.agreement
    overall = "n/a" if a.overall_rate is None else f"{a.overall_rate:.1%}"
    lines.append(
        f"Behavior agreement: {overall} (measured; threshold {a.threshold:.0%}, judge {a.judge})"
    )
    for t in a.templates:
        lines.append(
            f"  {t.template_id}: {t.agreed}/{t.request_count} agree, cached tokens "
            f"{t.cached_tokens_original} -> {t.cached_tokens_recommended}: "
            f"{'win' if t.win else 'no win'}"
        )
    return "\n".join(lines)


def _same_file(a: Path, b: Path) -> bool:
    """True when ``a`` and ``b`` name one file: same path, symlink, or hard link."""
    if a.exists() and b.exists():
        return os.path.samefile(a, b)
    return a.resolve() == b.resolve()


def _summary(res: result.AnalysisResult) -> str:
    rows = [("template", "requests", "hit rate", "cached-token share")]
    for t in sorted(res.templates, key=lambda t: t.stats.cached_token_share):
        s = t.stats
        rows.append((t.template_id, str(s.request_count), f"{s.hit_rate:.0%}",
                     f"{s.cached_token_share:.1%}"))  # fmt: skip
    o = res.overall
    rows.append(("ALL", str(o.request_count), f"{o.hit_rate:.0%}", f"{o.cached_token_share:.1%}"))
    widths = [max(len(r[c]) for r in rows) for c in range(4)]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)) for r in rows]
    text = "Prefix reuse (simulated, vLLM rules)\n" + "\n".join(lines)
    if res.overall_after is not None:
        text += f"\nAfter recommendations: {res.overall_after.cached_token_share:.1%} (simulated)"
    if (cost := res.cost_estimate) is not None:
        after = (
            f" -> ${cost.input_cost_after_usd:,.4f}"
            if cost.input_cost_after_usd is not None
            else ""
        )
        text += (
            f"\nInput cost: ${cost.input_cost_before_usd:,.4f}{after} (estimated from published "
            f"pricing: {cost.pricing_key}, as of {cost.as_of})"
        )
    return text
