"""Bound and confine uploaded ZIP-based sources before parser inspection."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from ttsforge.application import InputValidationError

MAX_ARCHIVE_MEMBERS = 10_000
MAX_ARCHIVE_EXPANDED_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 256 * 1024 * 1024


class UnsafeArchiveError(InputValidationError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def validate_source_archive(path: Path) -> None:
    if not path.is_file() or not zipfile.is_zipfile(path):
        return
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise UnsafeArchiveError(
                    "Source archive contains too many entries.",
                    code="archive_member_limit_exceeded",
                )
            seen: set[str] = set()
            expanded_bytes = 0
            for member in members:
                name = member.filename
                posix_name = PurePosixPath(name)
                windows_name = PureWindowsPath(name)
                if (
                    not name
                    or "\\" in name
                    or "\x00" in name
                    or posix_name.is_absolute()
                    or windows_name.is_absolute()
                    or windows_name.drive
                    or ".." in posix_name.parts
                ):
                    raise UnsafeArchiveError(
                        "Source archive contains an unsafe member path.",
                        code="unsafe_archive_member_path",
                    )
                if name in seen:
                    raise UnsafeArchiveError(
                        "Source archive contains duplicate member paths.",
                        code="duplicate_archive_member",
                    )
                seen.add(name)
                mode = (member.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise UnsafeArchiveError(
                        "Source archive symlink entries are not supported.",
                        code="archive_symlink_not_supported",
                    )
                if member.flag_bits & 0x1:
                    raise UnsafeArchiveError(
                        "Encrypted source archive entries are not supported.",
                        code="archive_encryption_not_supported",
                    )
                if member.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                    raise UnsafeArchiveError(
                        "Source archive member exceeds the expanded size limit.",
                        code="archive_member_size_limit_exceeded",
                    )
                expanded_bytes += member.file_size
                if expanded_bytes > MAX_ARCHIVE_EXPANDED_BYTES:
                    raise UnsafeArchiveError(
                        "Source archive exceeds the expanded size limit.",
                        code="archive_expansion_limit_exceeded",
                    )
    except (OSError, EOFError, zipfile.BadZipFile) as error:
        raise UnsafeArchiveError(
            "Source archive is not readable.", code="invalid_source_archive"
        ) from error
