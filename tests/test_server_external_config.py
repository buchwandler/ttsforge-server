from __future__ import annotations

import asyncio
import hashlib
import os
import socket
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ttsforge_server import app as server_app
from ttsforge_server import cli, launcher
from ttsforge_server.config import resolve_server_configuration
from ttsforge_server.pronunciation_assets import PronunciationAssetStore

_TOKEN = "external-test-token-with-sufficient-length"


def _external_environment(tmp_path: Path) -> dict[str, str]:
    root = tmp_path / "allowed"
    root.mkdir()
    token_file = tmp_path / "external-token"
    token_file.write_text(f"{_TOKEN}\n", encoding="utf-8")
    token_file.chmod(0o600)
    return {
        "TTSFORGE_MODE": "external",
        "TTSFORGE_TOKEN_FILE": str(token_file),
        "TTSFORGE_STATE_DIR": str(root / "state"),
        "TTSFORGE_ALLOWED_ORIGINS": "https://studio.example",
        "TTSFORGE_ALLOWED_HOSTS": "api.example",
        "TTSFORGE_TRUSTED_PROXIES": "127.0.0.1/32",
        "TTSFORGE_ALLOWED_ROOTS": str(root),
    }


def test_configuration_defaults_to_managed_local_and_accepts_cli_precedence(
    tmp_path: Path,
) -> None:
    local = resolve_server_configuration(token="local-token", environ={})
    assert (local.mode, local.host, local.port, local.token) == (
        "managed-local",
        "127.0.0.1",
        8765,
        "local-token",
    )
    assert local.allow_server_path_references is False

    assert local.max_queued_jobs is None
    assert local.max_transfer_storage_bytes is None
    environment = _external_environment(tmp_path)
    resolved = resolve_server_configuration(
        mode="external",
        host="127.0.0.1",
        port=8766,
        allowed_hosts=("alternate.example",),
        environ=environment,
    )
    assert resolved.mode == "external"
    assert resolved.host == "127.0.0.1"
    assert resolved.port == 8766
    assert resolved.allowed_hosts == ("alternate.example",)
    assert resolved.trusted_proxies == ("127.0.0.1/32",)
    assert resolved.allowed_roots == (tmp_path / "allowed",)
    assert resolved.state_dir == tmp_path / "allowed" / "state"

    assert resolved.max_import_storage_bytes == 8 * 1024 * 1024 * 1024
    assert resolved.max_queued_jobs == 100
    assert resolved.max_transfer_storage_bytes == 1024 * 1024 * 1024
    opted_in = resolve_server_configuration(
        environ={
            **environment,
            "TTSFORGE_ALLOW_SERVER_PATH_REFERENCES": "true",
        }
    )
    assert opted_in.allow_server_path_references is True


def test_import_storage_limit_uses_environment_and_rejects_invalid_values(
    tmp_path: Path,
) -> None:
    environment = _external_environment(tmp_path)
    configured = resolve_server_configuration(
        environ={
            **environment,
            "TTSFORGE_MAX_IMPORT_STORAGE_BYTES": "17",
            "TTSFORGE_MAX_QUEUED_JOBS": "23",
            "TTSFORGE_MAX_TRANSFER_STORAGE_BYTES": "29",
        }
    )
    assert configured.max_queued_jobs == 23
    assert configured.max_transfer_storage_bytes == 29
    assert configured.max_import_storage_bytes == 17

    with pytest.raises(ValueError, match="must be an integer"):
        resolve_server_configuration(
            environ={
                **environment,
                "TTSFORGE_MAX_IMPORT_STORAGE_BYTES": "unlimited",
            }
        )
    with pytest.raises(ValueError, match="must be positive"):
        resolve_server_configuration(
            environ={
                **environment,
                "TTSFORGE_MAX_IMPORT_STORAGE_BYTES": "0",
            }
        )

    with pytest.raises(ValueError, match="must be an integer"):
        resolve_server_configuration(
            environ={**environment, "TTSFORGE_MAX_QUEUED_JOBS": "unlimited"}
        )
    with pytest.raises(ValueError, match="maximum queued jobs must be positive"):
        resolve_server_configuration(
            environ={**environment, "TTSFORGE_MAX_QUEUED_JOBS": "0"}
        )

    with pytest.raises(ValueError, match="must be an integer"):
        resolve_server_configuration(
            environ={
                **environment,
                "TTSFORGE_MAX_TRANSFER_STORAGE_BYTES": "unlimited",
            }
        )
    with pytest.raises(ValueError, match="maximum transfer storage must be positive"):
        resolve_server_configuration(
            environ={**environment, "TTSFORGE_MAX_TRANSFER_STORAGE_BYTES": "0"}
        )


@pytest.mark.parametrize(
    "missing",
    [
        "TTSFORGE_TOKEN_FILE",
        "TTSFORGE_STATE_DIR",
        "TTSFORGE_ALLOWED_ORIGINS",
        "TTSFORGE_ALLOWED_HOSTS",
        "TTSFORGE_TRUSTED_PROXIES",
        "TTSFORGE_ALLOWED_ROOTS",
    ],
)
def test_external_configuration_requires_every_security_boundary(
    tmp_path: Path, missing: str
) -> None:
    environment = _external_environment(tmp_path)
    del environment[missing]
    with pytest.raises(ValueError):
        resolve_server_configuration(environ=environment)


def test_external_configuration_rejects_unsafe_values(tmp_path: Path) -> None:
    environment = _external_environment(tmp_path)
    cases = (
        {"TTSFORGE_ALLOWED_ORIGINS": "*"},
        {"TTSFORGE_ALLOWED_ORIGINS": "http://remote.example"},
        {"TTSFORGE_ALLOWED_HOSTS": "*"},
        {"TTSFORGE_TRUSTED_PROXIES": "*"},
        {"TTSFORGE_STATE_DIR": str(tmp_path / "outside" / "state")},
        {"TTSFORGE_ALLOW_SERVER_PATH_REFERENCES": "sometimes"},
    )
    for overrides in cases:
        with pytest.raises(ValueError):
            resolve_server_configuration(environ={**environment, **overrides})

    with pytest.raises(ValueError, match="fixed nonzero port"):
        resolve_server_configuration(port=0, environ=environment)
    with pytest.raises(ValueError, match="raw token"):
        resolve_server_configuration(token=_TOKEN, environ=environment)


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("short", "at least 32"),
        ("x" * 32 + " ", "at least 32"),
        ("x" * 4097, "too large"),
    ],
)
def test_external_token_file_rejects_invalid_contents(
    tmp_path: Path, contents: str, message: str
) -> None:
    environment = _external_environment(tmp_path)
    token_file = Path(environment["TTSFORGE_TOKEN_FILE"])
    token_file.write_text(contents, encoding="utf-8")
    token_file.chmod(0o600)

    with pytest.raises(ValueError, match=message):
        resolve_server_configuration(environ=environment)


def test_external_token_file_rejects_group_or_world_writes(tmp_path: Path) -> None:
    environment = _external_environment(tmp_path)
    token_file = Path(environment["TTSFORGE_TOKEN_FILE"])
    token_file.chmod(0o622)

    with pytest.raises(ValueError, match="non-writable"):
        resolve_server_configuration(environ=environment)


def test_external_cli_passes_resolved_settings_and_redacts_raw_tokens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = _external_environment(tmp_path)
    root = Path(environment["TTSFORGE_ALLOWED_ROOTS"])
    token_file = Path(environment["TTSFORGE_TOKEN_FILE"])
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(cli, "run_server", lambda **kwargs: calls.append(kwargs))
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        [
            "start",
            "--mode",
            "external",
            "--host",
            "127.0.0.1",
            "--port",
            "8765",
            "--token-file",
            str(token_file),
            "--state-dir",
            environment["TTSFORGE_STATE_DIR"],
            "--allow-origin",
            "https://studio.example",
            "--allowed-host",
            "api.example",
            "--trusted-proxy",
            "127.0.0.1",
            "--allowed-root",
            str(root),
            "--allow-server-path-references",
            "--max-import-storage-bytes",
            "17",
        ],
    )
    assert result.exit_code == 0, result.output
    assert calls[0]["mode"] == "external"
    assert calls[0]["token"] == _TOKEN
    assert calls[0]["trusted_proxies"] == ("127.0.0.1/32",)
    assert calls[0]["allow_server_path_references"] is True
    assert calls[0]["max_import_storage_bytes"] == 17
    assert calls[0]["max_queued_jobs"] == 100
    assert calls[0]["max_transfer_storage_bytes"] == 1024 * 1024 * 1024

    secret = "do-not-print-this-external-secret-value"
    rejected = runner.invoke(
        cli.app, ["start", "--mode", "external", "--token", secret]
    )
    assert rejected.exit_code == 2
    assert secret not in rejected.output


def test_external_app_rejects_insecure_schemes_hosts_and_unlisted_origins(
    tmp_path: Path,
) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    app = server_app.create_app(
        token=_TOKEN,
        state_dir=root / "state",
        services=SimpleNamespace(audiobook=None, catalog=None, conversion=None),
        mode="external",
        allowed_origins=("https://studio.example",),
        allowed_hosts=("api.example",),
        trusted_proxies=("127.0.0.1/32",),
        allowed_roots=(root,),
    )

    if os.name == "posix":
        assert stat.S_IMODE((root / "state").stat().st_mode) == 0o700

    with TestClient(app, base_url="https://api.example") as client:
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/system").status_code == 401
        authorized = client.get(
            "/api/v1/system", headers={"Authorization": f"Bearer {_TOKEN}"}
        )
        assert authorized.status_code == 200
        assert (
            client.get(
                "/api/v1/health", headers={"Origin": "https://studio.example"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/health", headers={"Origin": "tauri://localhost"}
            ).status_code
            == 403
        )
        assert (
            client.get("/api/v1/health", headers={"Host": "other.example"}).status_code
            == 400
        )
        assert (
            client.get(
                "/api/v1/health", headers={"Host": "user@api.example"}
            ).status_code
            == 400
        )

        assert client.get("http://api.example/api/v1/health").status_code == 400


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory modes are required")
def test_external_app_rejects_shared_state_directory(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    state.mkdir(mode=0o755)
    state.chmod(0o755)

    with pytest.raises(ValueError, match="owner-only permissions"):
        server_app.create_app(
            token=_TOKEN,
            state_dir=state,
            services=SimpleNamespace(audiobook=None, catalog=None, conversion=None),
            mode="external",
            allowed_origins=("https://studio.example",),
            allowed_hosts=("api.example",),
            trusted_proxies=("127.0.0.1/32",),
            allowed_roots=(root,),
        )


def test_external_proxy_trust_is_narrow_and_readiness_omits_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    config_values: dict[str, object] = {}

    class FakeConfig:
        def __init__(self, _app: object, **kwargs: object) -> None:
            config_values.update(kwargs)

    class FakeServer:
        def __init__(self, _config: FakeConfig) -> None:
            self.started = False

        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            self.started = True

        def run(self, sockets: list[socket.socket]) -> None:
            asyncio.run(self.startup(sockets))

    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        SimpleNamespace(Config=FakeConfig, Server=FakeServer),
    )
    monkeypatch.setattr(server_app, "create_app", lambda **_kwargs: object())
    launcher.run_server(
        mode="external",
        host="127.0.0.1",
        port=port,
        token=_TOKEN,
        state_dir=root / "state",
        allowed_origins=("https://studio.example",),
        allowed_hosts=("api.example",),
        trusted_proxies=("127.0.0.1/32",),
        allowed_roots=(root,),
    )

    assert config_values["proxy_headers"] is True
    assert config_values["forwarded_allow_ips"] == "127.0.0.1/32"
    assert _TOKEN not in capsys.readouterr().out


def test_external_asset_owner_rejects_symbolic_links(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    target = tmp_path / "owner"
    target.write_text("123e4567-e89b-12d3-a456-426614174000\n", encoding="utf-8")
    owner_file = state_dir / "external-owner-id"
    try:
        owner_file.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are unavailable")

    with pytest.raises(ValueError):
        PronunciationAssetStore.persistent_owner_id(state_dir)


def test_external_asset_owner_is_stable_across_token_rotation(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    legacy_store = PronunciationAssetStore(
        state_dir / "pronunciation-assets", owner="prior-local-token"
    )
    content = b"dictionary bytes"
    digest = hashlib.sha256(content).hexdigest()
    asset = legacy_store.create(
        "terms.g2lex",
        content,
        engine="test",
        inspect=lambda _path: {"valid": True, "compatible": True, "sha256": digest},
    )

    owner = PronunciationAssetStore.persistent_owner_id(state_dir)
    restarted_store = PronunciationAssetStore(
        state_dir / "pronunciation-assets", owner=owner
    )
    restarted_store.adopt_existing_assets()

    assert restarted_store.get(asset.asset_id).sha256 == digest
    assert PronunciationAssetStore.persistent_owner_id(state_dir) == owner
