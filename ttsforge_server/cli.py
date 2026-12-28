"""Standalone command line interface for the TTSForge HTTP server."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Literal

import typer

from .diagnostics import check_health, doctor_checks, doctor_result, health_url
from .launcher import run_server

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Run the TTSForge HTTP server.",
)


@app.callback()
def root() -> None:
    """Manage TTSForge server commands."""


@app.command()
def start(
    host: Annotated[str, typer.Option(help="Bind to a loopback host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=0, max=65535)] = 8765,
    token: Annotated[str | None, typer.Option(help="Bearer token.")] = None,
    state_dir: Annotated[
        Path | None, typer.Option(help="Persistent server state directory.")
    ] = None,
    allow_origin: Annotated[
        list[str] | None,
        typer.Option(help="Allow this browser origin. Repeat as needed."),
    ] = None,
    log_level: Annotated[
        Literal["critical", "error", "warning", "info", "debug", "trace"],
        typer.Option(),
    ] = "info",
    debug: Annotated[bool, typer.Option()] = False,
) -> None:
    """Start the foreground HTTP server."""
    resolved_token = token or os.environ.get("TTSFORGE_TOKEN")
    if not resolved_token:
        typer.echo(
            "A bearer token is required. Set TTSFORGE_TOKEN or pass --token.", err=True
        )
        raise typer.Exit(2)
    run_server(
        host=host,
        port=port,
        token=resolved_token,
        state_dir=state_dir,
        allowed_origins=allow_origin or (),
        log_level=log_level,
        debug=debug,
    )


@app.command()
def status(
    endpoint: Annotated[
        str | None,
        typer.Option(help="Server base URL, for example https://host:8765."),
    ] = None,
    host: Annotated[
        str, typer.Option(help="Server hostname or IP address.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8765,
    timeout: Annotated[float, typer.Option(min=0.1, max=10.0)] = 2.0,
) -> None:
    """Check the v1 health endpoint without starting or changing server state."""
    try:
        url = health_url(endpoint=endpoint, host=host, port=port)
    except ValueError as error:
        typer.echo(f"Invalid status configuration: {error}", err=True)
        raise typer.Exit(2) from error

    result = check_health(url, timeout=timeout)
    typer.echo(f"{result.state}: {url} ({result.detail})")
    if result.state != "healthy":
        raise typer.Exit(1)


@app.command()
def doctor(
    state_dir: Annotated[
        Path | None,
        typer.Option(help="Inspect this server state directory without changing it."),
    ] = None,
    json_mode: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect versions, imports, addon compatibility, and local prerequisites."""
    checks = doctor_checks(state_dir)
    report = doctor_result(checks)
    if json_mode:
        typer.echo(json.dumps(report, indent=2, sort_keys=True))
    else:
        typer.echo("TTSForge server doctor")
        for check in checks:
            typer.echo(f"[{check.status}] {check.name}: {check.detail}")
    if not report["ok"]:
        raise typer.Exit(1)


def main() -> None:
    app()
