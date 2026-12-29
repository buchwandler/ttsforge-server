"""System and runtime routes for the local API."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter
from ttsforge.application.serialization import json_value

from ..config import ServerMode
from ..models import (
    RuntimeStatusResponseModel,
    ServerCapabilitiesResponseModel,
    SystemResponseModel,
    TransferLimitsResponseModel,
)


def create_system_router(
    *,
    api_version: int,
    ttsforge_version: str | None,
    python_version: str,
    capabilities: dict[str, bool],
    audiobook_capabilities: Callable[[], object],
    runtime_status: Callable[[], dict[str, object]],
    path_reference_mode: Literal["local-paths", "ids-only", "authorized-paths-and-ids"],
    mode: ServerMode,
    transfer_capabilities: dict[str, bool],
    limits: TransferLimitsResponseModel,
) -> APIRouter:
    router = APIRouter()

    @router.get("/system", response_model=SystemResponseModel)
    def system() -> dict[str, object]:
        return {
            "api_version": api_version,
            "ttsforge_version": ttsforge_version,
            "python_version": python_version,
            "capabilities": capabilities,
        }

    @router.get("/system/capabilities", response_model=ServerCapabilitiesResponseModel)
    def system_capabilities() -> dict[str, object]:
        capabilities_value = json_value(audiobook_capabilities())
        if not isinstance(capabilities_value, dict):
            raise TypeError("Audiobook capabilities must serialize to an object.")
        return {
            **capabilities_value,
            "mode": mode,
            "path_reference_mode": path_reference_mode,
            "transfers": transfer_capabilities,
            "limits": limits,
        }

    @router.get("/system/runtime", response_model=RuntimeStatusResponseModel)
    def system_runtime() -> dict[str, object]:
        return runtime_status()

    return router
