"""Request-scoped confinement for external server path references."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path

from starlette.types import ASGIApp, Receive, Scope, Send
from ttsforge.application.errors import InputValidationError

from .archive_policy import validate_source_archive

_allowed_roots: ContextVar[tuple[Path, ...] | None] = ContextVar(
    "ttsforge_server_allowed_path_roots", default=None
)
_path_references_enabled: ContextVar[bool] = ContextVar(
    "ttsforge_server_path_references_enabled", default=False
)
_managed_path_access: ContextVar[bool] = ContextVar(
    "ttsforge_server_managed_path_access", default=False
)


class PathReferenceError(InputValidationError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class PathReferenceMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_roots: Sequence[Path],
        enabled: bool,
    ) -> None:
        self.app = app
        self.allowed_roots = tuple(root.resolve(strict=True) for root in allowed_roots)
        self.enabled = enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        roots_token = _allowed_roots.set(self.allowed_roots)
        enabled_token = _path_references_enabled.set(self.enabled)
        try:
            await self.app(scope, receive, send)
        finally:
            _path_references_enabled.reset(enabled_token)
            _allowed_roots.reset(roots_token)


def request_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if _managed_path_access.get() or _allowed_roots.get() is None:
        return path
    if not _path_references_enabled.get():
        raise PathReferenceError(
            "Server path references are disabled. Use a portable resource ID.",
            code="path_reference_disabled",
        )
    if not path.is_absolute():
        raise PathReferenceError(
            "Server path references must be absolute paths.",
            code="path_reference_not_absolute",
        )
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError) as error:
        raise PathReferenceError(
            "Server path reference cannot be resolved.",
            code="path_reference_unresolvable",
        ) from error
    roots = _allowed_roots.get() or ()
    if not any(_is_within(resolved, root) for root in roots):
        raise PathReferenceError(
            "Server path reference is outside the configured roots.",
            code="path_reference_outside_allowed_roots",
        )
    validate_source_archive(resolved)
    return resolved


@contextmanager
def confined_path_references(allowed_roots: Sequence[Path]) -> Iterator[None]:
    roots_token = _allowed_roots.set(
        tuple(root.resolve(strict=True) for root in allowed_roots)
    )
    enabled_token = _path_references_enabled.set(True)
    managed_token = _managed_path_access.set(False)
    try:
        yield
    finally:
        _managed_path_access.reset(managed_token)
        _path_references_enabled.reset(enabled_token)
        _allowed_roots.reset(roots_token)


@contextmanager
def server_managed_paths() -> Iterator[None]:
    token: Token[bool] = _managed_path_access.set(True)
    try:
        yield
    finally:
        _managed_path_access.reset(token)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
