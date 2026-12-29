"""Fail-closed provider access controls for external mode."""

from __future__ import annotations

from ttsforge.application import ResourceValidationError

from .config import ServerMode


def require_external_offline(
    mode: ServerMode, *, offline: bool, refresh: bool, available: bool = False
) -> None:
    if mode == "external" and (not offline or refresh or available):
        raise ResourceValidationError(
            "External provider access must be offline and cannot refresh or search providers.",
            code="external_provider_fetch_disabled",
        )


def require_external_resource_operation(
    mode: ServerMode, *, action: str, source: str | None
) -> None:
    if mode != "external":
        return
    if source is not None:
        raise ResourceValidationError(
            "External model operations cannot use a custom source.",
            code="external_resource_source_not_allowed",
        )
    if action in {"install", "update"}:
        raise ResourceValidationError(
            "External model installation and updates are disabled.",
            code="external_resource_mutation_disabled",
        )
