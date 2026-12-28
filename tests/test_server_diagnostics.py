from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar
from urllib.error import HTTPError, URLError

import pytest
from ttsforge.addons import AddonCompatibilityError
from typer.testing import CliRunner

from ttsforge_server import cli, diagnostics
from ttsforge_server.diagnostics import DoctorCheck, HealthResult


class _Response:
    status = 200

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.read_size: int | None = None

    def __enter__(self) -> _Response:  # noqa: PYI034
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, size: int) -> bytes:
        self.read_size = size
        return self.body


def _mock_doctor_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Distribution:
        requires: ClassVar[list[str]] = ["ttsforge>=0.5.5,<0.6"]

    monkeypatch.setattr(
        diagnostics,
        "version",
        lambda name: {"ttsforge": "0.5.6", "ttsforge-server": "0.1.0"}[name],
    )
    monkeypatch.setattr(diagnostics, "distribution", lambda name: _Distribution())
    monkeypatch.setattr(diagnostics, "find_spec", lambda name: object())
    monkeypatch.setattr(diagnostics, "load_addon", lambda command: object())


def test_health_url_supports_ipv6_and_base_paths() -> None:
    assert diagnostics.health_url(endpoint=None, host="::1", port=8765) == (
        "http://[::1]:8765/api/v1/health"
    )
    assert (
        diagnostics.health_url(
            endpoint="https://studio.example/ttsforge/", host="ignored", port=8765
        )
        == "https://studio.example/ttsforge/api/v1/health"
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://localhost:8765",
        "http://user:password@localhost:8765",
        "http://localhost:8765?token=secret",
        "http://[broken",
    ],
)
def test_health_url_rejects_invalid_endpoints(endpoint: str) -> None:
    with pytest.raises(ValueError):
        diagnostics.health_url(endpoint=endpoint, host="127.0.0.1", port=8765)


def test_health_check_is_bounded_and_validates_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _Response(b'{"ok":true}')
    calls: list[tuple[str, float]] = []

    def open_url(url: str, *, timeout: float) -> _Response:
        calls.append((url, timeout))
        return response

    monkeypatch.setattr(diagnostics, "urlopen", open_url)
    result = diagnostics.check_health(
        "http://127.0.0.1:8765/api/v1/health", timeout=1.5
    )

    assert result == HealthResult("healthy", "health endpoint returned the v1 response")
    assert calls == [("http://127.0.0.1:8765/api/v1/health", 1.5)]
    assert response.read_size == 4097


def test_health_check_reports_unreachable_and_incompatible_responses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_unreachable(*args: object, **kwargs: object) -> None:
        raise URLError("down")

    monkeypatch.setattr(diagnostics, "urlopen", raise_unreachable)
    unreachable = diagnostics.check_health("http://localhost/api/v1/health", timeout=1)
    assert unreachable.state == "unreachable"

    response = _Response(b'{"ok":false}')
    monkeypatch.setattr(diagnostics, "urlopen", lambda *args, **kwargs: response)
    incompatible = diagnostics.check_health("http://localhost/api/v1/health", timeout=1)
    assert incompatible.state == "incompatible"


def test_health_check_reports_http_errors_and_oversized_bodies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unauthorized(*args: object, **kwargs: object) -> None:
        raise HTTPError(
            "http://localhost/api/v1/health", 401, "Unauthorized", None, None
        )

    monkeypatch.setattr(diagnostics, "urlopen", unauthorized)
    result = diagnostics.check_health("http://localhost/api/v1/health", timeout=1)
    assert result == HealthResult("unhealthy", "HTTP 401")

    response = _Response(b"x" * 4097)
    monkeypatch.setattr(diagnostics, "urlopen", lambda *args, **kwargs: response)
    oversized = diagnostics.check_health("http://localhost/api/v1/health", timeout=1)
    assert oversized.state == "incompatible"
    assert "size limit" in oversized.detail


def test_status_cli_returns_two_for_invalid_configuration() -> None:
    result = CliRunner().invoke(cli.app, ["status", "--endpoint", "ftp://localhost"])

    assert result.exit_code == 2
    assert "Invalid status configuration" in result.output


def test_status_cli_returns_one_for_unreachable_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cli,
        "check_health",
        lambda url, timeout: HealthResult("unreachable", "TimeoutError"),
    )

    result = CliRunner().invoke(
        cli.app, ["status", "--endpoint", "http://localhost:8765"]
    )

    assert result.exit_code == 1
    assert "unreachable" in result.output


def test_doctor_is_read_only_and_redacts_environment_secrets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _mock_doctor_dependencies(monkeypatch)
    state_dir = tmp_path / "not-created"
    monkeypatch.setenv("TTSFORGE_TOKEN", "doctor-secret-value")

    result = CliRunner().invoke(
        cli.app, ["doctor", "--state-dir", str(state_dir), "--json"]
    )

    payload = json.loads(result.output)
    assert result.exit_code == 0
    assert not state_dir.exists()
    assert payload["ok"] is True
    assert {check["name"] for check in payload["checks"]} == {
        "python",
        "package versions",
        "addon compatibility",
        "required imports",
        "state directory",
        "worker entrypoint",
    }
    assert "warning" in {check["status"] for check in payload["checks"]}
    assert "doctor-secret-value" not in result.output


def test_doctor_returns_nonzero_for_required_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _mock_doctor_dependencies(monkeypatch)

    def load_incompatible_addon(command: str) -> object:
        raise AddonCompatibilityError("incompatible")

    monkeypatch.setattr(diagnostics, "load_addon", load_incompatible_addon)
    monkeypatch.setattr(
        diagnostics,
        "find_spec",
        lambda name: None if name == "uvicorn" else object(),
    )
    state_file = tmp_path / "not-a-directory"
    state_file.write_text("unchanged", encoding="utf-8")

    checks = diagnostics.doctor_checks(state_file)
    report = diagnostics.doctor_result(checks)

    assert report["ok"] is False
    assert {check.name for check in checks if check.status == "error"} == {
        "addon compatibility",
        "required imports",
        "state directory",
    }
    assert state_file.read_text(encoding="utf-8") == "unchanged"


def test_doctor_cli_returns_one_for_failed_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        cli,
        "doctor_checks",
        lambda state_dir: (
            DoctorCheck("required imports", "error", "missing: uvicorn"),
        ),
    )

    result = CliRunner().invoke(cli.app, ["doctor", "--state-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "[error] required imports: missing: uvicorn" in result.output
