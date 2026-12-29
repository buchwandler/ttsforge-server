"""Persistent opaque profile IDs and immutable upload storage."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Literal

from ttsforge.application import InputValidationError, voice_profile_file_dependencies

from .storage_quota import AggregateTransferQuota

ProfileKind = Literal["voice", "speech"]


class ProfileDependencyTransferError(InputValidationError):
    def __init__(self) -> None:
        super().__init__(
            "Voice profiles with local companion files cannot be transferred yet."
        )
        self.code = "profile_dependencies_not_supported"


@dataclass(frozen=True, slots=True)
class ManagedProfile:
    profile_id: str
    kind: ProfileKind
    filename: str
    path: Path
    size: int
    sha256: str
    created_at: str


class ProfileTransferStore:
    def __init__(
        self, root: Path, *, quota: AggregateTransferQuota | None = None
    ) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.quota = quota

    def create(
        self,
        filename: str | None,
        content: bytes,
        *,
        kind: ProfileKind,
        inspect: Callable[[Path], object],
    ) -> ManagedProfile:
        if self.quota is None:
            return self._create(filename, content, kind=kind, inspect=inspect)
        with self.quota.reserve(len(content)):
            return self._create(filename, content, kind=kind, inspect=inspect)

    def _create(
        self,
        filename: str | None,
        content: bytes,
        *,
        kind: ProfileKind,
        inspect: Callable[[Path], object],
    ) -> ManagedProfile:
        profile_id = str(uuid.uuid4())
        directory = self.root / profile_id
        directory.mkdir(mode=0o700)
        safe_filename = _safe_filename(filename)
        path = directory / safe_filename
        digest = hashlib.sha256(content).hexdigest()
        try:
            _write_immutable(path, content)
            inspection = inspect(path)
            if kind == "voice" and voice_profile_file_dependencies(inspection):
                raise ProfileDependencyTransferError()
            created_at = datetime.now(timezone.utc).isoformat()
            metadata = {
                "profile_id": profile_id,
                "kind": kind,
                "filename": safe_filename,
                "size": len(content),
                "sha256": digest,
                "created_at": created_at,
            }
            _write_metadata(directory / "profile.json", metadata)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return ManagedProfile(
            profile_id=profile_id,
            kind=kind,
            filename=safe_filename,
            path=path,
            size=len(content),
            sha256=digest,
            created_at=created_at,
        )

    def get(self, profile_id: str) -> ManagedProfile | None:
        try:
            if str(uuid.UUID(profile_id)) != profile_id:
                return None
        except ValueError:
            return None
        directory = self.root / profile_id
        metadata_path = directory / "profile.json"
        if directory.is_symlink() or not directory.is_dir():
            return None
        if metadata_path.is_symlink() or not metadata_path.is_file():
            return None
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(metadata, dict) or metadata.get("profile_id") != profile_id:
            return None
        kind = metadata.get("kind")
        filename = metadata.get("filename")
        size = metadata.get("size")
        digest = metadata.get("sha256")
        created_at = metadata.get("created_at")
        if (
            kind not in {"voice", "speech"}
            or not isinstance(filename, str)
            or not filename
            or PurePosixPath(filename).name != filename
            or "\\" in filename
            or not isinstance(size, int)
            or size < 0
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not isinstance(created_at, str)
        ):
            return None
        path = directory / filename
        if path.is_symlink() or not path.is_file():
            return None
        try:
            resolved_path = path.resolve(strict=True)
            resolved_path.relative_to(self.root)
            content = resolved_path.read_bytes()
        except (OSError, ValueError):
            return None
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            return None
        return ManagedProfile(
            profile_id=profile_id,
            kind=kind,
            filename=filename,
            path=resolved_path,
            size=size,
            sha256=digest,
            created_at=created_at,
        )


def _safe_filename(filename: str | None) -> str:
    name = PurePosixPath((filename or "profile.toml").replace("\\", "/")).name
    name = re.sub(r"[^\w. -]", "_", name, flags=re.UNICODE).strip(" .")
    if name in {"", ".", ".."}:
        return "profile.toml"
    return name[:180]


def _write_immutable(path: Path, content: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _write_metadata(path: Path, metadata: dict[str, object]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
