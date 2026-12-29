"""Standalone command line interface for the TTSForge HTTP server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

import typer

from .config import resolve_server_configuration
from .diagnostics import check_health, doctor_checks, doctor_result, health_url
from .launcher import run_server

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Run the TTSForge server in managed-local or external mode.",
)


@app.callback()
def root() -> None:
    """Manage TTSForge server commands."""


@app.command()
def start(
    mode: Annotated[
        Literal["managed-local", "external"] | None,
        typer.Option("--mode", envvar="TTSFORGE_MODE", help="Deployment mode."),
    ] = None,
    host: Annotated[
        str | None,
        typer.Option(envvar="TTSFORGE_HOST", help="Bind address."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option(min=0, max=65535, envvar="TTSFORGE_PORT"),
    ] = None,
    token: Annotated[
        str | None, typer.Option(help="Managed-local bearer token.")
    ] = None,
    token_file: Annotated[
        Path | None,
        typer.Option(envvar="TTSFORGE_TOKEN_FILE", help="External-mode secret file."),
    ] = None,
    state_dir: Annotated[
        Path | None,
        typer.Option(
            envvar="TTSFORGE_STATE_DIR", help="Persistent server state directory."
        ),
    ] = None,
    allow_origin: Annotated[
        list[str] | None,
        typer.Option(help="Allow this browser origin. Repeat as needed."),
    ] = None,
    allowed_host: Annotated[
        list[str] | None,
        typer.Option(
            "--allowed-host", help="External-mode Host value. Repeat as needed."
        ),
    ] = None,
    trusted_proxy: Annotated[
        list[str] | None,
        typer.Option(
            "--trusted-proxy", help="Trusted proxy IP or CIDR. Repeat as needed."
        ),
    ] = None,
    allowed_root: Annotated[
        list[Path] | None,
        typer.Option(
            "--allowed-root", help="External-mode filesystem root. Repeat as needed."
        ),
    ] = None,
    allow_server_path_references: Annotated[
        bool,
        typer.Option(
            envvar="TTSFORGE_ALLOW_SERVER_PATH_REFERENCES",
            help="Allow absolute paths inside configured external roots.",
        ),
    ] = False,
    max_import_storage_bytes: Annotated[
        int | None,
        typer.Option(
            min=1,
            envvar="TTSFORGE_MAX_IMPORT_STORAGE_BYTES",
            help="Maximum total stored source-upload bytes.",
        ),
    ] = None,
    max_queued_jobs: Annotated[
        int | None,
        typer.Option(
            min=1,
            envvar="TTSFORGE_MAX_QUEUED_JOBS",
            help="Maximum queued render jobs.",
        ),
    ] = None,
    max_transfer_storage_bytes: Annotated[
        int | None,
        typer.Option(
            min=1,
            envvar="TTSFORGE_MAX_TRANSFER_STORAGE_BYTES",
            help="Maximum aggregate profile and pronunciation payload bytes.",
        ),
    ] = None,
    log_level: Annotated[
        Literal["critical", "error", "warning", "info", "debug", "trace"],
        typer.Option(),
    ] = "info",
    debug: Annotated[bool, typer.Option()] = False,
) -> None:
    """Start the foreground HTTP server."""
    try:
        configuration = resolve_server_configuration(
            mode=mode,
            host=host,
            port=port,
            token=token,
            token_file=token_file,
            state_dir=state_dir,
            allowed_origins=allow_origin,
            allowed_hosts=allowed_host,
            trusted_proxies=trusted_proxy,
            allowed_roots=allowed_root,
            allow_server_path_references=allow_server_path_references,
            max_import_storage_bytes=max_import_storage_bytes,
            max_queued_jobs=max_queued_jobs,
            max_transfer_storage_bytes=max_transfer_storage_bytes,
        )
    except ValueError as error:
        typer.echo(f"Invalid server configuration: {error}", err=True)
        raise typer.Exit(2) from error
    run_server(
        mode=configuration.mode,
        host=configuration.host,
        port=configuration.port,
        token=configuration.token,
        state_dir=configuration.state_dir,
        allowed_origins=configuration.allowed_origins,
        allowed_hosts=configuration.allowed_hosts,
        trusted_proxies=configuration.trusted_proxies,
        allowed_roots=configuration.allowed_roots,
        allow_server_path_references=configuration.allow_server_path_references,
        max_import_storage_bytes=configuration.max_import_storage_bytes,
        max_queued_jobs=configuration.max_queued_jobs,
        max_transfer_storage_bytes=configuration.max_transfer_storage_bytes,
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
