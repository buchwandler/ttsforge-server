"""TTSForge CLI addon entry point."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .cli import app

if TYPE_CHECKING:
    from ttsforge.addons import AddonRegistration


def register() -> AddonRegistration:
    """Register the server command with a compatible TTSForge host."""
    from ttsforge.addons import ADDON_API_VERSION, AddonRegistration

    return AddonRegistration(api_version=ADDON_API_VERSION, app=app)
