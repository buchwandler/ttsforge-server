"""Bounded, read-only diagnostics for the server addon."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from http.client import HTTPException as HTTPClientError
from importlib.metadata import PackageNotFoundError, distribution, version
from importlib.util import find_spec
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version
from ttsforge.addons import AddonError, load_addon

HealthState = Literal["healthy", "unreachable", "unhealthy", "incompatible"]
CheckState = Literal["ok", "warning", "error"]
_MAX_HEALTH_RESPONSE_BYTES = 4096
_MAX_STATUS_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class HealthResult:
    state: HealthState
    detail: str


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    name: str
    status: CheckState
    detail: str


def health_url(*, endpoint: str | None, host: str, port: int) -> str:
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    if endpoint is None:
        if not host or any(character.isspace() for character in host):
            raise ValueError("host must be a non-empty hostname or IP address")
        if any(character in host for character in "/?#@"):
            raise ValueError("host must not contain URL credentials or path components")
        authority_host = host
        if ":" in host and not (host.startswith("[") and host.endswith("]")):
            authority_host = f"[{host}]"
        endpoint = f"http://{authority_host}:{port}"

    try:
        parsed = urlsplit(endpoint)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as error:
        raise ValueError("endpoint must be a valid HTTP or HTTPS base URL") from error
    if (
        parsed.scheme not in {"http", "https"}
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "endpoint must be an HTTP or HTTPS base URL without credentials, query, or fragment"
        )
    path = f"{parsed.path.rstrip('/')}/api/v1/health"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def check_health(url: str, *, timeout: float) -> HealthResult:
    if not 0 < timeout <= _MAX_STATUS_TIMEOUT_SECONDS:
        raise ValueError(
            f"timeout must be greater than 0 and no more than {_MAX_STATUS_TIMEOUT_SECONDS:g} seconds"
        )
    try:
        with urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                return HealthResult("unhealthy", f"HTTP {response.status}")
            body = response.read(_MAX_HEALTH_RESPONSE_BYTES + 1)
    except HTTPError as error:
        return HealthResult("unhealthy", f"HTTP {error.code}")
    except (HTTPClientError, TimeoutError, URLError, OSError) as error:
        return HealthResult("unreachable", type(error).__name__)

    if len(body) > _MAX_HEALTH_RESPONSE_BYTES:
        return HealthResult("incompatible", "health response exceeds the size limit")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HealthResult("incompatible", "health response is not valid JSON")
    if payload != {"ok": True}:
        return HealthResult(
            "incompatible", "health response does not match the v1 contract"
        )
    return HealthResult("healthy", "health endpoint returned the v1 response")


def doctor_checks(state_dir: Path | None = None) -> tuple[DoctorCheck, ...]:
    checks = [
        _python_check(),
        _package_versions_check(),
        _addon_check(),
        _imports_check(),
        _state_dir_check(state_dir),
        _worker_check(),
    ]
    return tuple(checks)


def doctor_result(checks: tuple[DoctorCheck, ...]) -> dict[str, object]:
    return {
        "ok": not any(check.status == "error" for check in checks),
        "checks": [asdict(check) for check in checks],
    }


def _python_check() -> DoctorCheck:
    version_text = (
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    )
    if sys.version_info < (3, 10):  # noqa: UP036
        return DoctorCheck(
            "python", "error", f"Python {version_text}; 3.10 or newer is required"
        )
    return DoctorCheck("python", "ok", version_text)


def _package_versions_check() -> DoctorCheck:
    try:
        server_version = version("ttsforge-server")
        core_version = version("ttsforge")
        server_distribution = distribution("ttsforge-server")
        requirements = [
            Requirement(raw)
            for raw in server_distribution.requires or ()
            if Requirement(raw).name.casefold() == "ttsforge"
        ]
        if not requirements:
            return DoctorCheck(
                "package versions",
                "error",
                "server distribution has no TTSForge core requirement",
            )
        parsed_core_version = Version(core_version)
    except (InvalidRequirement, InvalidVersion, PackageNotFoundError) as error:
        return DoctorCheck("package versions", "error", type(error).__name__)

    if not any(
        parsed_core_version in requirement.specifier for requirement in requirements
    ):
        required = ", ".join(str(requirement.specifier) for requirement in requirements)
        return DoctorCheck(
            "package versions",
            "error",
            f"ttsforge {core_version} is outside the server requirement {required}",
        )
    return DoctorCheck(
        "package versions",
        "ok",
        f"ttsforge {core_version}; ttsforge-server {server_version}",
    )


def _addon_check() -> DoctorCheck:
    try:
        load_addon("server")
    except AddonError as error:
        return DoctorCheck("addon compatibility", "error", str(error))
    return DoctorCheck(
        "addon compatibility", "ok", "server addon API registration is compatible"
    )


def _imports_check() -> DoctorCheck:
    modules = (
        "fastapi",
        "pydantic",
        "uvicorn",
        "multipart",
        "readio",
        "ttsforge.application",
    )
    missing: list[str] = []
    for module in modules:
        try:
            if find_spec(module) is None:
                missing.append(module)
        except (ImportError, ModuleNotFoundError, ValueError):
            missing.append(module)
    if missing:
        return DoctorCheck(
            "required imports", "error", f"missing: {', '.join(missing)}"
        )
    return DoctorCheck("required imports", "ok", "HTTP and core modules are available")


def _state_dir_check(state_dir: Path | None) -> DoctorCheck:
    selected = state_dir or Path.home() / ".local" / "state" / "ttsforge"
    try:
        resolved = selected.expanduser().resolve(strict=False)
    except (OSError, RuntimeError) as error:
        return DoctorCheck("state directory", "error", type(error).__name__)
    if not resolved.exists():
        return DoctorCheck(
            "state directory",
            "warning",
            f"{resolved} does not exist; startup may create it",
        )
    if not resolved.is_dir():
        return DoctorCheck("state directory", "error", f"{resolved} is not a directory")
    if not os.access(resolved, os.R_OK | os.W_OK | os.X_OK):
        return DoctorCheck(
            "state directory", "error", f"{resolved} is not readable and writable"
        )
    return DoctorCheck("state directory", "ok", f"{resolved} is accessible")


def _worker_check() -> DoctorCheck:
    try:
        available = find_spec("ttsforge_server.worker") is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        available = False
    if not available:
        return DoctorCheck(
            "worker entrypoint", "error", "ttsforge_server.worker is unavailable"
        )
    return DoctorCheck("worker entrypoint", "ok", "ttsforge_server.worker is available")
