"""Shared aggregate quota for portable profile and pronunciation payloads."""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

from ttsforge.application import InputValidationError


class TransferStorageLimitError(InputValidationError):
    def __init__(self) -> None:
        super().__init__("Aggregate profile and pronunciation storage quota exceeded.")
        self.code = "transfer_storage_quota_exceeded"


class AggregateTransferQuota:
    def __init__(self, roots: Sequence[Path], max_bytes: int | None) -> None:
        if max_bytes is not None and max_bytes < 1:
            raise ValueError("transfer storage limit must be positive")
        self.roots = tuple(root.expanduser().resolve(strict=False) for root in roots)
        self.max_bytes = max_bytes
        self._lock = Lock()
        self._reserved_bytes = 0

    @contextmanager
    def reserve(self, size: int) -> Iterator[None]:
        if self.max_bytes is None:
            yield
            return
        with self._lock:
            if self._used_bytes() + self._reserved_bytes + size > self.max_bytes:
                raise TransferStorageLimitError()
            self._reserved_bytes += size
        try:
            yield
        finally:
            with self._lock:
                self._reserved_bytes -= size

    def _used_bytes(self) -> int:
        total = 0
        for root in self.roots:
            if not root.is_dir():
                continue
            for directory, subdirectories, filenames in os.walk(
                root, followlinks=False
            ):
                base = Path(directory)
                subdirectories[:] = [
                    name for name in subdirectories if not (base / name).is_symlink()
                ]
                for name in filenames:
                    path = base / name
                    if path.is_symlink() or path.name in {"profile.json", "asset.json"}:
                        continue
                    total += path.stat().st_size
        return total
