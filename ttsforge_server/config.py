"""Server startup configuration and fail-closed external-mode validation."""

from __future__ import annotations

import ipaddress
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit

ServerMode = Literal["managed-local", "external"]

DEFAULT_MAX_IMPORT_STORAGE_BYTES = 8 * 1024 * 1024 * 1024
DEFAULT_MAX_QUEUED_JOBS = 100
DEFAULT_MAX_TRANSFER_STORAGE_BYTES = 1024 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ServerConfiguration:
    mode: ServerMode
    host: str
    port: int
    token: str
    state_dir: Path | None
    allowed_origins: tuple[str, ...]
    allowed_hosts: tuple[str, ...]
    trusted_proxies: tuple[str, ...]
    allowed_roots: tuple[Path, ...]
    allow_server_path_references: bool
    max_import_storage_bytes: int
    max_queued_jobs: int | None
    max_transfer_storage_bytes: int | None


def resolve_server_configuration(
    *,
    mode: str | None = None,
    host: str | None = None,
    port: int | None = None,
    token: str | None = None,
    token_file: Path | None = None,
    state_dir: Path | None = None,
    allowed_origins: Sequence[str] | None = None,
    allowed_hosts: Sequence[str] | None = None,
    trusted_proxies: Sequence[str] | None = None,
    allowed_roots: Sequence[Path] | None = None,
    allow_server_path_references: bool | None = None,
    max_import_storage_bytes: int | None = None,
    max_queued_jobs: int | None = None,
    max_transfer_storage_bytes: int | None = None,
    environ: Mapping[str, str] | None = None,
) -> ServerConfiguration:
    environment = os.environ if environ is None else environ
    selected_mode = mode or environment.get("TTSFORGE_MODE") or "managed-local"
    if selected_mode not in {"managed-local", "external"}:
        raise ValueError("mode must be managed-local or external")
    selected_mode = cast(ServerMode, selected_mode)

    selected_host = host or environment.get("TTSFORGE_HOST")
    if not selected_host:
        selected_host = "0.0.0.0" if selected_mode == "external" else "127.0.0.1"

    selected_port = port
    if selected_port is None:
        raw_port = environment.get("TTSFORGE_PORT")
        try:
            selected_port = int(raw_port) if raw_port else 8765
        except ValueError as error:
            raise ValueError("TTSFORGE_PORT must be an integer") from error
    if not 0 <= selected_port <= 65535:
        raise ValueError("port must be between 0 and 65535")

    selected_state_dir = state_dir
    if selected_state_dir is None and environment.get("TTSFORGE_STATE_DIR"):
        selected_state_dir = Path(environment["TTSFORGE_STATE_DIR"])

    origins, origins_configured = _select_values(
        allowed_origins, environment, "TTSFORGE_ALLOWED_ORIGINS", separator=","
    )
    hosts, _ = _select_values(
        allowed_hosts, environment, "TTSFORGE_ALLOWED_HOSTS", separator=","
    )
    proxies, _ = _select_values(
        trusted_proxies, environment, "TTSFORGE_TRUSTED_PROXIES", separator=","
    )
    roots, _ = _select_values(
        allowed_roots,
        environment,
        "TTSFORGE_ALLOWED_ROOTS",
        separator=os.pathsep,
    )
    allow_path_references = (
        allow_server_path_references
        if allow_server_path_references is not None
        else _parse_bool(
            environment.get("TTSFORGE_ALLOW_SERVER_PATH_REFERENCES", "false"),
            "TTSFORGE_ALLOW_SERVER_PATH_REFERENCES",
        )
    )

    selected_max_import_storage_bytes = max_import_storage_bytes
    if selected_max_import_storage_bytes is None:
        raw_storage_limit = environment.get("TTSFORGE_MAX_IMPORT_STORAGE_BYTES")
        try:
            selected_max_import_storage_bytes = (
                DEFAULT_MAX_IMPORT_STORAGE_BYTES
                if raw_storage_limit is None
                else int(raw_storage_limit)
            )
        except ValueError as error:
            raise ValueError(
                "TTSFORGE_MAX_IMPORT_STORAGE_BYTES must be an integer"
            ) from error
    if selected_max_import_storage_bytes <= 0:
        raise ValueError("maximum imported source storage must be positive")
    selected_max_queued_jobs = max_queued_jobs
    if selected_max_queued_jobs is None:
        raw_queue_limit = environment.get("TTSFORGE_MAX_QUEUED_JOBS")
        if raw_queue_limit is None:
            selected_max_queued_jobs = (
                DEFAULT_MAX_QUEUED_JOBS if selected_mode == "external" else None
            )
        else:
            try:
                selected_max_queued_jobs = int(raw_queue_limit)
            except ValueError as error:
                raise ValueError(
                    "TTSFORGE_MAX_QUEUED_JOBS must be an integer"
                ) from error
    if selected_max_queued_jobs is not None and selected_max_queued_jobs < 1:
        raise ValueError("maximum queued jobs must be positive")
    selected_max_transfer_storage_bytes = max_transfer_storage_bytes
    if selected_max_transfer_storage_bytes is None:
        raw_transfer_limit = environment.get("TTSFORGE_MAX_TRANSFER_STORAGE_BYTES")
        if raw_transfer_limit is None:
            selected_max_transfer_storage_bytes = (
                DEFAULT_MAX_TRANSFER_STORAGE_BYTES
                if selected_mode == "external"
                else None
            )
        else:
            try:
                selected_max_transfer_storage_bytes = int(raw_transfer_limit)
            except ValueError as error:
                raise ValueError(
                    "TTSFORGE_MAX_TRANSFER_STORAGE_BYTES must be an integer"
                ) from error
    if (
        selected_max_transfer_storage_bytes is not None
        and selected_max_transfer_storage_bytes < 1
    ):
        raise ValueError("maximum transfer storage must be positive")
    if selected_mode == "managed-local":
        if token_file is not None or environment.get("TTSFORGE_TOKEN_FILE"):
            raise ValueError("token files are only supported in external mode")
        if allow_path_references:
            raise ValueError("server path references require external mode")
        if hosts or proxies or roots:
            raise ValueError("host, proxy, and root restrictions require external mode")
        selected_token = (
            token if token is not None else environment.get("TTSFORGE_TOKEN")
        )
        if not selected_token:
            raise ValueError("a bearer token is required")
        return ServerConfiguration(
            mode="managed-local",
            host=selected_host,
            port=selected_port,
            token=selected_token,
            state_dir=selected_state_dir,
            allowed_origins=origins,
            allowed_hosts=(),
            trusted_proxies=(),
            allowed_roots=(),
            allow_server_path_references=False,
            max_import_storage_bytes=selected_max_import_storage_bytes,
            max_queued_jobs=selected_max_queued_jobs,
            max_transfer_storage_bytes=selected_max_transfer_storage_bytes,
        )

    if selected_port == 0:
        raise ValueError("external mode requires a fixed nonzero port")
    if token is not None or environment.get("TTSFORGE_TOKEN"):
        raise ValueError("external mode requires a token file, not a raw token")
    selected_token_file = token_file
    if selected_token_file is None and environment.get("TTSFORGE_TOKEN_FILE"):
        selected_token_file = Path(environment["TTSFORGE_TOKEN_FILE"])
    if selected_token_file is None:
        raise ValueError("external mode requires a token file")
    selected_token = _read_external_token(selected_token_file)
    if not origins_configured or not origins:
        raise ValueError("external mode requires an explicit allowed-origin list")
    normalized_origins = tuple(_normalize_origin(origin) for origin in origins)

    if not hosts:
        raise ValueError("external mode requires at least one allowed host")
    normalized_hosts = tuple(_normalize_host(allowed_host) for allowed_host in hosts)
    if not proxies:
        raise ValueError("external mode requires trusted proxy addresses")
    normalized_proxies = tuple(_normalize_network(proxy) for proxy in proxies)
    if not roots:
        raise ValueError("external mode requires at least one allowed root")
    normalized_roots = tuple(_resolve_root(root) for root in roots)
    if selected_state_dir is None:
        raise ValueError("external mode requires an explicit state directory")
    expanded_state_dir = selected_state_dir.expanduser()
    if not expanded_state_dir.is_absolute():
        raise ValueError("external state directory must be an absolute path")
    normalized_state_dir = expanded_state_dir.resolve(strict=False)
    if not any(_is_within(normalized_state_dir, root) for root in normalized_roots):
        raise ValueError("state directory must be inside an allowed root")
    _validate_external_host(selected_host)
    return ServerConfiguration(
        mode="external",
        host=selected_host,
        port=selected_port,
        token=selected_token,
        state_dir=normalized_state_dir,
        allowed_origins=normalized_origins,
        allowed_hosts=normalized_hosts,
        trusted_proxies=normalized_proxies,
        allowed_roots=normalized_roots,
        allow_server_path_references=allow_path_references,
        max_import_storage_bytes=selected_max_import_storage_bytes,
        max_queued_jobs=selected_max_queued_jobs,
        max_transfer_storage_bytes=selected_max_transfer_storage_bytes,
    )


def validate_external_configuration(
    *,
    host: str,
    port: int,
    token: str,
    state_dir: Path | None,
    allowed_origins: Sequence[str],
    allowed_hosts: Sequence[str],
    trusted_proxies: Sequence[str],
    allowed_roots: Sequence[Path],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[Path, ...], Path]:
    if (
        not token
        or len(token.encode("utf-8")) < 32
        or len(token.encode("utf-8")) > 4096
        or any(character.isspace() for character in token)
    ):
        raise ValueError(
            "external mode requires a bearer token between 32 and 4096 bytes"
        )
    if not 1 <= port <= 65535:
        raise ValueError("external mode requires a fixed nonzero port")
    _validate_external_host(host)
    if not allowed_origins:
        raise ValueError("external mode requires an explicit allowed-origin list")
    normalized_origins = tuple(_normalize_origin(value) for value in allowed_origins)
    if not allowed_hosts:
        raise ValueError("external mode requires at least one allowed host")
    normalized_hosts = tuple(_normalize_host(value) for value in allowed_hosts)
    if not trusted_proxies:
        raise ValueError("external mode requires trusted proxy addresses")
    normalized_proxies = tuple(_normalize_network(value) for value in trusted_proxies)
    if not allowed_roots:
        raise ValueError("external mode requires at least one allowed root")
    normalized_roots = tuple(_resolve_root(root) for root in allowed_roots)
    if state_dir is None:
        raise ValueError("external mode requires an explicit state directory")
    expanded_state_dir = state_dir.expanduser()
    if not expanded_state_dir.is_absolute():
        raise ValueError("external state directory must be an absolute path")
    normalized_state_dir = expanded_state_dir.resolve(strict=False)
    if not any(_is_within(normalized_state_dir, root) for root in normalized_roots):
        raise ValueError("state directory must be inside an allowed root")
    return (
        normalized_origins,
        normalized_hosts,
        normalized_proxies,
        normalized_roots,
        normalized_state_dir,
    )


def _parse_bool(value: str, name: str) -> bool:
    normalized = value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{name} must be true or false")


def _select_values(
    command_values: Sequence[str] | Sequence[Path] | None,
    environ: Mapping[str, str],
    variable: str,
    *,
    separator: str,
) -> tuple[tuple[str, ...], bool]:
    if command_values is not None:
        values = tuple(str(value).strip() for value in command_values)
        if any(not value for value in values):
            raise ValueError(f"{variable} contains an empty value")
        return values, True
    if variable not in environ:
        return (), False
    raw = environ[variable]
    if not raw.strip():
        return (), True
    values = tuple(value.strip() for value in raw.split(separator))
    if any(not value for value in values):
        raise ValueError(f"{variable} contains an empty value")
    return values, True


def _read_external_token(path: Path) -> str:
    selected = path.expanduser()
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    if not no_follow and selected.is_symlink():
        raise ValueError("external token file must not be a symbolic link")
    try:
        descriptor = os.open(selected, os.O_RDONLY | no_follow)
    except OSError as error:
        raise ValueError("external token file is not readable") from error
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & (
            stat.S_IWGRP | stat.S_IWOTH
        ):
            raise ValueError("external token file must be a regular, non-writable file")
        raw = handle.read(4097)
    if len(raw) > 4096:
        raise ValueError("external token file is too large")
    try:
        token = raw.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as error:
        raise ValueError("external token file must contain UTF-8 text") from error
    if len(token.encode("utf-8")) < 32 or any(
        character.isspace() for character in token
    ):
        raise ValueError("external token must contain at least 32 non-whitespace bytes")
    return token


def _normalize_origin(value: str) -> str:
    if value == "*":
        raise ValueError("wildcard origins are not supported")
    parsed = urlsplit(value)
    if (
        parsed.scheme.casefold() not in {"http", "https", "tauri"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("allowed origins must be absolute origins without paths")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("allowed origin has an invalid port") from error
    host = _normalize_host(parsed.hostname)
    if parsed.scheme.casefold() == "http":
        try:
            loopback_origin = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback_origin = parsed.hostname.casefold() == "localhost"
        if not loopback_origin:
            raise ValueError("non-loopback external origins must use HTTPS")
    if ":" in host:
        host = f"[{host}]"
    port_text = f":{port}" if port is not None else ""
    return f"{parsed.scheme.casefold()}://{host}{port_text}"


def _normalize_host(value: str) -> str:
    host = value.strip()
    if not host or host != value or "*" in host or "/" in host or "@" in host:
        raise ValueError("allowed hosts must be exact hostnames or IP addresses")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        return ipaddress.ip_address(host).compressed.casefold()
    except ValueError:
        pass
    if ":" in host:
        raise ValueError("allowed IPv6 hosts must be valid IP addresses")
    try:
        hostname = host.rstrip(".").encode("idna").decode("ascii").casefold()
    except UnicodeError as error:
        raise ValueError(
            "allowed hosts must be exact hostnames or IP addresses"
        ) from error
    if (
        not hostname
        or len(hostname) > 253
        or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in hostname.split(".")
        )
    ):
        raise ValueError("allowed hosts must be exact hostnames or IP addresses")
    return hostname


def _normalize_network(value: str) -> str:
    try:
        return ipaddress.ip_network(value, strict=False).with_prefixlen
    except ValueError as error:
        raise ValueError(
            "trusted proxies must be IP addresses or CIDR networks"
        ) from error


def _resolve_root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("allowed roots must be absolute paths")
    try:
        root = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("allowed root is unavailable") from error
    if not root.is_dir() or not os.access(root, os.R_OK | os.W_OK | os.X_OK):
        raise ValueError("allowed root must be a readable and writable directory")
    return root


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _validate_external_host(host: str) -> None:
    if host.casefold() == "localhost":
        return
    try:
        ipaddress.ip_address(host)
    except ValueError as error:
        raise ValueError(
            "external bind host must be an IP address or localhost"
        ) from error
