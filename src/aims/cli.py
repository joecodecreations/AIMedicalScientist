"""Typer + Rich command-line interface for A.I. Medical Scientist (AIMS)."""

from __future__ import annotations

import asyncio
import shutil
import sys
import threading
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from aims import __version__
from aims.config import DEFAULT_CATEGORIES, ReportOptions, Settings
from aims.llm.cli_provider import CLI_TOOLS
from aims.llm.factory import VALID_PROVIDERS, create_provider, detect_provider_info
from aims.models import Mode, Report
from aims.pipeline import ProgressEvent, run_report, slugify
from aims.render import FORMATS, write_outputs
from aims.sections import all_section_keys, get_sections_for_mode
from aims.sources.base import HTTPClient
from aims.sources.clinicaltrials import ClinicalTrialsClient
from aims.sources.openfda import OpenFDAClient
from aims.sources.pubchem import PubChemClient
from aims.sources.pubmed import PubMedClient

app = typer.Typer(
    name="aims",
    help="A.I. Medical Scientist — evidence-grounded biomedical research and report generator.",
    no_args_is_help=True,
    add_completion=False,
)

console = Console()
err_console = Console(stderr=True)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"aims {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool | None,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the AIMS version and exit.",
        ),
    ] = None,
) -> None:
    """A.I. Medical Scientist CLI."""
    _ = version


def _parse_csv(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    return items


def _validate_names(
    values: Sequence[str],
    allowed: Sequence[str],
    label: str,
) -> list[str]:
    allowed_set = set(allowed)
    unknown = [val for val in values if val not in allowed_set]
    if unknown:
        err_console.print(
            f"[red]Error:[/red] Unknown {label}: {', '.join(unknown)}. "
            f"Valid {label}s: {', '.join(allowed)}."
        )
        raise typer.Exit(code=2)
    return list(dict.fromkeys(values))


def _load_report_options(config_path: Path | None) -> ReportOptions:
    if config_path is not None:
        if not config_path.is_file():
            err_console.print(f"[red]Error:[/red] Config file not found: {config_path}")
            raise typer.Exit(code=2)
        try:
            return ReportOptions.from_toml(config_path)
        except Exception as exc:
            err_console.print(f"[red]Error:[/red] Failed to parse config {config_path}: {exc}")
            raise typer.Exit(code=2) from exc

    default_toml = Path("aims.toml")
    if default_toml.is_file():
        try:
            return ReportOptions.from_toml(default_toml)
        except Exception as exc:
            err_console.print(f"[red]Error:[/red] Failed to parse {default_toml}: {exc}")
            raise typer.Exit(code=2) from exc

    return ReportOptions()


def _parse_formats(raw: str | None, fallback: Sequence[str]) -> list[str]:
    if raw is None:
        return _validate_names(fallback, FORMATS, "format")
    parsed = _parse_csv(raw)
    if not parsed:
        err_console.print(
            "[red]Error:[/red] At least one output format is required. "
            f"Valid formats: {', '.join(FORMATS)}."
        )
        raise typer.Exit(code=2)
    if "all" in parsed:
        return list(FORMATS)
    return _validate_names(parsed, FORMATS, "format")


@app.command()
def research(
    topic: Annotated[str, typer.Argument(help="Disease, condition, drug, molecule, or biomarker.")],
    mode: Annotated[
        Mode | None,
        typer.Option("--mode", "-m", help="Report mode: medical or research."),
    ] = None,
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            "-p",
            help=(
                "LLM provider: auto, anthropic, openai, grok-cli, claude-cli, "
                "gemini-cli, chatgpt-cli, mock, or none."
            ),
        ),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option("--model", help="Override the LLM model identifier."),
    ] = None,
    format_: Annotated[
        str | None,
        typer.Option(
            "--format",
            "-f",
            help="Comma-separated output formats: pdf,html,md,json (default: all).",
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Output directory for rendered report files."),
    ] = None,
    sections: Annotated[
        str | None,
        typer.Option("--sections", help="Comma-separated section keys to include."),
    ] = None,
    skip: Annotated[
        str | None,
        typer.Option("--skip", help="Comma-separated section keys to skip."),
    ] = None,
    categories: Annotated[
        str | None,
        typer.Option(
            "--categories",
            help=(
                "Comma-separated treatment categories for medical mode (e.g. rx,vitamins,surgery)."
            ),
        ),
    ] = None,
    max_sources: Annotated[
        int | None,
        typer.Option("--max-sources", min=1, max=50, help="Maximum sources retrieved per section."),
    ] = None,
    depth: Annotated[
        str | None,
        typer.Option(
            "--depth",
            help="Research depth: standard or deep (2x section retmax up to 20, 2x pipeline/funding limits).",
        ),
    ] = None,
    no_llm: Annotated[
        bool,
        typer.Option("--no-llm", help="Disable LLM synthesis and produce an evidence-only report."),
    ] = False,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Bypass the local HTTP disk cache."),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            help="Path to a TOML configuration file (default: aims.toml if present).",
        ),
    ] = None,
) -> None:
    """Generate an evidence-grounded biomedical research report."""
    clean_topic = topic.strip()
    if not clean_topic:
        err_console.print("[red]Error:[/red] Topic must not be empty.")
        raise typer.Exit(code=2)

    settings = Settings()
    options = _load_report_options(config)

    effective_mode = mode or options.mode
    valid_section_keys = all_section_keys(effective_mode)

    parsed_sections = _parse_csv(sections)
    if parsed_sections is not None:
        if not parsed_sections:
            err_console.print("[red]Error:[/red] --sections cannot be empty.")
            raise typer.Exit(code=2)
        options.sections = _validate_names(parsed_sections, valid_section_keys, "section")

    parsed_skip = _parse_csv(skip)
    if parsed_skip is not None:
        options.skip_sections = _validate_names(parsed_skip, valid_section_keys, "section")

    parsed_categories = _parse_csv(categories)
    if parsed_categories is not None:
        options.categories = _validate_names(parsed_categories, DEFAULT_CATEGORIES, "category")

    effective_formats = _parse_formats(format_, options.formats)
    options.formats = effective_formats
    options.mode = effective_mode
    options.topic = clean_topic

    if out is not None:
        options.out_dir = out
    if max_sources is not None:
        options.max_sources = max_sources
    if depth is not None:
        norm_depth = depth.strip().lower()
        if norm_depth not in {"standard", "deep"}:
            err_console.print(
                f"[red]Error:[/red] Unknown --depth value '{depth}'. Allowed: standard, deep."
            )
            raise typer.Exit(code=2)
        options.depth = norm_depth  # type: ignore[assignment]
    if no_cache:
        options.use_cache = False

    selected_specs = get_sections_for_mode(
        effective_mode,
        include=options.sections,
        skip=options.skip_sections,
    )
    if not selected_specs:
        err_console.print("[red]Error:[/red] No sections remain after applying --sections/--skip.")
        raise typer.Exit(code=2)

    override_provider = "none" if no_llm else (provider or options.provider)
    if override_provider is not None:
        norm_provider = override_provider.strip().lower()
        if norm_provider not in VALID_PROVIDERS:
            err_console.print(
                f"[red]Error:[/red] Unknown provider '{override_provider}'. "
                f"Valid providers: {', '.join(sorted(VALID_PROVIDERS))}."
            )
            raise typer.Exit(code=2)
        override_provider = norm_provider

    override_model = model or options.model

    try:
        llm_provider = create_provider(
            settings,
            override_provider=override_provider,
            override_model=override_model,
        )
    except ValueError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    provider_label = (
        f"{llm_provider.name} ({llm_provider.model})" if llm_provider else "none (evidence-only)"
    )
    console.print(
        f"[bold cyan]AIMS[/bold cyan] · Topic: [bold]{clean_topic}[/bold] · "
        f"Mode: [bold]{effective_mode.value}[/bold] · Provider: [bold]{provider_label}[/bold]"
    )

    async def _execute() -> Report:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task_id: TaskID = progress.add_task(
                f"Preparing {len(selected_specs)} section(s)...",
                total=len(selected_specs),
            )

            def _on_event(event: ProgressEvent) -> None:
                if event.type == "report_started":
                    progress.update(
                        task_id,
                        total=max(event.total, 1),
                        completed=event.completed,
                        description=event.message,
                    )
                elif event.type in {
                    "context_fetched",
                    "section_started",
                    "sources_fetched",
                    "section_done",
                    "section_failed",
                }:
                    progress.update(task_id, completed=event.completed, description=event.message)
                elif event.type == "report_done":
                    progress.update(
                        task_id,
                        completed=max(event.total, 1),
                        description=event.message,
                    )

            return await run_report(
                clean_topic,
                effective_mode,
                options,
                llm_provider,
                settings=settings,
                on_event=_on_event,
            )

    report = asyncio.run(_execute())
    report_dir = settings.data_dir / report.mode.value / slugify(report.topic)
    written = write_outputs(
        report, options.out_dir, formats=effective_formats, report_dir=report_dir
    )

    stats = report.stats
    summary_table = Table(title="Report Summary", show_header=True, header_style="bold cyan")
    summary_table.add_column("Metric", style="bold")
    summary_table.add_column("Value", justify="right")
    summary_table.add_row("Sections OK", str(stats.sections_ok))
    summary_table.add_row("Sections Evidence-Only", str(stats.sections_evidence_only))
    if stats.sections_refused:
        summary_table.add_row("Sections Refused", str(stats.sections_refused))
    summary_table.add_row("Sections Failed", str(stats.sections_error))
    summary_table.add_row("Unique Sources", str(stats.sources_count))
    summary_table.add_row("Clinical Trials", str(stats.trials_count))
    summary_table.add_row("Elapsed", f"{stats.elapsed_seconds:.2f}s")
    console.print(summary_table)

    files_table = Table(title="Written Files", show_header=True, header_style="bold green")
    files_table.add_column("Format", style="bold")
    files_table.add_column("Path")
    for fmt, path in written.items():
        files_table.add_row(fmt.upper(), str(path))
    console.print(files_table)

    if stats.sections_total > 0 and stats.sections_error == stats.sections_total:
        err_console.print("[red]All sections failed during report generation.[/red]")
        raise typer.Exit(code=1)


@app.command()
def sections(
    mode: Annotated[
        Mode | None,
        typer.Option("--mode", "-m", help="Filter sections by mode (medical or research)."),
    ] = None,
) -> None:
    """List available report sections and descriptions."""
    modes_to_show = [mode] if mode is not None else [Mode.medical, Mode.research]
    for current_mode in modes_to_show:
        specs = get_sections_for_mode(current_mode)
        table = Table(
            title=f"{current_mode.value.capitalize()} Mode Sections ({len(specs)})",
            show_header=True,
            header_style="bold cyan",
        )
        table.add_column("Key", style="bold green", no_wrap=True)
        table.add_column("Title", style="bold")
        table.add_column("Description")
        for spec in specs:
            table.add_row(spec.key, spec.title, spec.description)
        console.print(table)


@app.command()
def doctor() -> None:
    """Check environment configuration, provider detection, and live data-source connectivity."""
    settings = Settings()
    try:
        provider_name, model_name, provider_label = detect_provider_info(settings)
    except ValueError as exc:
        provider_name, model_name, provider_label = f"invalid ({exc})", None, "Invalid"

    env_table = Table(title="AIMS Environment", show_header=True, header_style="bold cyan")
    env_table.add_column("Check", style="bold")
    env_table.add_column("Value")
    env_table.add_row("AIMS Version", __version__)
    env_table.add_row("Python Version", sys.version.split()[0])
    env_table.add_row(
        "Detected Provider",
        f"{provider_label} ({provider_name})"
        if provider_name != "none"
        else "none (Evidence-only)",
    )
    env_table.add_row("Detected Model", model_name or "none")
    env_table.add_row(
        "ANTHROPIC_API_KEY",
        "set" if bool((settings.anthropic_api_key or "").strip()) else "not set",
    )
    env_table.add_row(
        "ANTHROPIC_AUTH_TOKEN",
        "set" if bool((settings.anthropic_auth_token or "").strip()) else "not set",
    )
    env_table.add_row(
        "OPENAI_API_KEY",
        "set" if bool((settings.openai_api_key or "").strip()) else "not set",
    )
    env_table.add_row(
        "AIMS_NCBI_API_KEY",
        "set" if bool((settings.ncbi_api_key or "").strip()) else "not set",
    )
    env_table.add_row("Cache Directory", str(settings.cache_dir.resolve()))
    env_table.add_row("Data Directory", str(settings.data_dir.resolve()))
    console.print(env_table)

    cli_table = Table(title="Subscription CLIs", show_header=True, header_style="bold cyan")
    cli_table.add_column("Tool", style="bold")
    cli_table.add_column("Subscription")
    cli_table.add_column("Installed")
    cli_table.add_column("Path")
    cli_table.add_column("AIMS_PROVIDER", style="bold green")
    for tool in CLI_TOOLS.values():
        binary_path = shutil.which(tool.binary)
        installed_cell = "[green]yes[/green]" if binary_path else "[dim]no[/dim]"
        cli_table.add_row(
            tool.binary,
            tool.subscription,
            installed_cell,
            binary_path or "—",
            tool.provider_name,
        )
    console.print(cli_table)

    async def _ping_sources() -> list[tuple[str, bool, float, str]]:
        async with HTTPClient(use_cache=False, timeout=15.0) as http:
            clients = [
                (
                    "PubMed (NCBI E-utilities)",
                    PubMedClient(http, api_key=settings.ncbi_api_key, email=settings.ncbi_email),
                ),
                ("ClinicalTrials.gov v2", ClinicalTrialsClient(http)),
                ("openFDA Drug Labels", OpenFDAClient(http)),
                ("PubChem PUG REST", PubChemClient(http)),
            ]

            async def _check(name: str, client: object) -> tuple[str, bool, float, str]:
                t0 = time.monotonic()
                try:
                    ok = bool(await client.ping())  # type: ignore[attr-defined]
                    ms = (time.monotonic() - t0) * 1000.0
                    return name, ok, ms, "ok" if ok else "unexpected response"
                except Exception as exc:
                    ms = (time.monotonic() - t0) * 1000.0
                    return name, False, ms, str(exc)

            return list(await asyncio.gather(*(_check(n, c) for n, c in clients)))

    results = asyncio.run(_ping_sources())

    src_table = Table(title="Data Source Connectivity", show_header=True, header_style="bold cyan")
    src_table.add_column("Source", style="bold")
    src_table.add_column("Status")
    src_table.add_column("Latency", justify="right")
    src_table.add_column("Details")
    for name, ok, latency_ms, detail in results:
        status_cell = "[green]OK[/green]" if ok else "[red]FAIL[/red]"
        src_table.add_row(name, status_cell, f"{latency_ms:.0f} ms", detail)
    console.print(src_table)


@app.command()
def render(
    report_json: Annotated[Path, typer.Argument(help="Path to a saved report.json file.")],
    format_: Annotated[
        str | None,
        typer.Option(
            "--format",
            "-f",
            help="Comma-separated output formats: pdf,html,md,json (default: all).",
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            "-o",
            help="Output directory (defaults to report.json's parent directory).",
        ),
    ] = None,
) -> None:
    """Re-render a saved report.json into PDF, HTML, Markdown, and/or JSON."""
    if not report_json.is_file():
        err_console.print(f"[red]Error:[/red] Report file not found: {report_json}")
        raise typer.Exit(code=2)

    effective_formats = _parse_formats(format_, FORMATS)

    try:
        report = Report.model_validate_json(report_json.read_text(encoding="utf-8"))
    except Exception as exc:
        err_console.print(f"[red]Error:[/red] Invalid report JSON ({report_json}): {exc}")
        raise typer.Exit(code=2) from exc

    out_dir = out or report_json.parent
    written = write_outputs(
        report, out_dir, formats=effective_formats, report_dir=report_json.parent
    )

    table = Table(title="Rendered Files", show_header=True, header_style="bold green")
    table.add_column("Format", style="bold")
    table.add_column("Path")
    for fmt, path in written.items():
        table.add_row(fmt.upper(), str(path))
    console.print(table)


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind host address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="Bind port number.")] = 8787,
    open_browser: Annotated[
        bool,
        typer.Option("--open", help="Open the AIMS web UI in your default browser."),
    ] = False,
) -> None:
    """Launch the local AIMS web application."""
    url = f"http://{host}:{port}"
    console.print(f"[bold cyan]AIMS Web UI[/bold cyan] starting at [link={url}]{url}[/link]")

    if open_browser:
        timer = threading.Timer(0.8, webbrowser.open, args=(url,))
        timer.daemon = True
        timer.start()

    uvicorn.run("aims.web.app:app", host=host, port=port)


@app.command()
def mcp(
    http: Annotated[
        bool,
        typer.Option(
            "--http/--no-http",
            help="Serve over Streamable HTTP instead of stdio.",
        ),
    ] = False,
    port: Annotated[
        int,
        typer.Option("--port", min=1, max=65535, help="Bind port for HTTP mode."),
    ] = 8790,
) -> None:
    """Run the AIMS MCP server so other AI tools can use it."""
    from aims.mcp_server import run_server

    run_server(http=http, port=port)


@app.command(name="app")
def desktop_app(
    debug: Annotated[
        bool,
        typer.Option("--debug", help="Enable WebView developer tools for debugging."),
    ] = False,
) -> None:
    """Launch AIMS as a native desktop application."""
    from aims.desktop import run_desktop

    code = run_desktop(debug=debug)
    if code:
        raise typer.Exit(code=code)


if __name__ == "__main__":
    app()
