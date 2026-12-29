"""Shared optional-dependency launcher for the local API."""

from __future__ import annotations

import ipaddress
import json
import socket
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, NoReturn

from .config import (
    DEFAULT_MAX_IMPORT_STORAGE_BYTES,
    ServerMode,
    validate_external_configuration,
)


def _is_loopback_host(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _create_listener(host: str, port: int) -> socket.socket:
    if host.casefold() == "localhost":
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for family, _, _, _, address in addresses:
            if family not in {socket.AF_INET, socket.AF_INET6}:
                continue
            if ipaddress.ip_address(address[0]).is_loopback:
                return socket.create_server(address, family=family, backlog=2048)
        raise OSError("localhost did not resolve to a loopback address.")

    address = ipaddress.ip_address(host)
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    sockaddr = (host, port, 0, 0) if family == socket.AF_INET6 else (host, port)
    return socket.create_server(sockaddr, family=family, backlog=2048)


def run_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    token: str,
    state_dir: Path | None = None,
    log_level: Literal[
        "critical", "error", "warning", "info", "debug", "trace"
    ] = "info",
    debug: bool = False,
    allowed_origins: Sequence[str] = (),
    mode: ServerMode = "managed-local",
    allowed_hosts: Sequence[str] = (),
    trusted_proxies: Sequence[str] = (),
    allowed_roots: Sequence[Path] = (),
    allow_server_path_references: bool = False,
    max_import_storage_bytes: int = DEFAULT_MAX_IMPORT_STORAGE_BYTES,
    max_queued_jobs: int | None = None,
    max_transfer_storage_bytes: int | None = None,
) -> None:
    if mode == "managed-local":
        if not _is_loopback_host(host):
            _startup_error(
                ValueError("The local API can bind only to a loopback host."),
                debug=debug,
            )
    elif mode == "external":
        try:
            (
                allowed_origins,
                allowed_hosts,
                trusted_proxies,
                allowed_roots,
                state_dir,
            ) = validate_external_configuration(
                host=host,
                port=port,
                token=token,
                state_dir=state_dir,
                allowed_origins=allowed_origins,
                allowed_hosts=allowed_hosts,
                trusted_proxies=trusted_proxies,
                allowed_roots=allowed_roots,
            )
        except ValueError as error:
            _startup_error(error, debug=debug)
    else:
        _startup_error(ValueError("Unknown deployment mode."), debug=debug)

    try:
        import uvicorn

        from .app import _API_VERSION, create_app
    except ModuleNotFoundError as error:
        if error.name not in {
            "fastapi",
            "multipart",
            "pydantic",
            "starlette",
            "uvicorn",
        }:
            _startup_error(error, debug=debug)
        _dependency_error(error, debug=debug)

    listener: socket.socket | None = None
    try:
        app = create_app(
            token=token,
            state_dir=state_dir,
            allowed_origins=allowed_origins,
            debug=debug,
            mode=mode,
            allowed_hosts=allowed_hosts,
            trusted_proxies=trusted_proxies,
            allowed_roots=allowed_roots,
            allow_server_path_references=allow_server_path_references,
            max_import_storage_bytes=max_import_storage_bytes,
            max_queued_jobs=max_queued_jobs,
            max_transfer_storage_bytes=max_transfer_storage_bytes,
        )
        listener = _create_listener(host, port)
        ready = {
            "type": "server.ready",
            "host": host,
            "port": listener.getsockname()[1],
            "api_version": _API_VERSION,
        }
        proxy_options = (
            {
                "proxy_headers": True,
                "forwarded_allow_ips": ",".join(trusted_proxies),
            }
            if mode == "external"
            else {}
        )
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level=log_level,
            access_log=False,
            **proxy_options,
        )

        class ReadinessServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                if self.started:
                    print(json.dumps(ready, separators=(",", ":")), flush=True)

        ReadinessServer(config).run(sockets=[listener])
    except Exception as error:  # noqa: BLE001
        _startup_error(error, debug=debug)
    finally:
        if listener is not None:
            listener.close()


def _dependency_error(error: ModuleNotFoundError, *, debug: bool) -> NoReturn:
    print("The TTSForge server addon requires its HTTP dependencies.", file=sys.stderr)
    print('Install with: uv pip install "ttsforge-server"', file=sys.stderr)
    if debug:
        traceback.print_exception(error)
    raise SystemExit(1) from error


def _startup_error(error: Exception, *, debug: bool) -> NoReturn:
    print(
        f"Unable to start the TTSForge local API: {type(error).__name__}: {error}",
        file=sys.stderr,
    )
    if debug:
        traceback.print_exception(error)
    raise SystemExit(1) from error
