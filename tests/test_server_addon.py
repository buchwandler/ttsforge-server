from __future__ import annotations

from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

import pytest
from ttsforge.addons import ADDON_API_VERSION
from typer.testing import CliRunner

from ttsforge_server import cli
from ttsforge_server.plugin import register


def test_package_metadata_declares_standalone_and_addon_entry_points() -> None:
    project = tomllib.loads(
        (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    )

    assert project["project"]["name"] == "ttsforge-server"
    assert (
        project["project"]["scripts"]["ttsforge-server"] == "ttsforge_server.cli:main"
    )
    assert project["project"]["entry-points"]["ttsforge.addons"]["server"] == (
        "ttsforge_server.plugin:register"
    )


def test_addon_registration_is_side_effect_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TTSFORGE_TOKEN", raising=False)

    registration = register()

    assert registration.api_version == ADDON_API_VERSION
    assert registration.app is cli.app
    assert list(tmp_path.iterdir()) == []


def test_start_requires_a_token_without_starting_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TTSFORGE_TOKEN", raising=False)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(cli, "run_server", lambda **kwargs: calls.append(kwargs))

    result = CliRunner().invoke(cli.app, ["start"])

    assert result.exit_code == 2
    assert "Invalid server configuration: a bearer token is required" in result.output
    assert calls == []
