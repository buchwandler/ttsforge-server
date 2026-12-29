from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from ttsforge_server import archive_policy
from ttsforge_server.archive_policy import UnsafeArchiveError, validate_source_archive


def _archive(path: Path, name: str, content: bytes) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, content)


def test_source_archive_rejects_traversal_member(tmp_path: Path) -> None:
    source = tmp_path / "book.epub"
    _archive(source, "../escape.txt", b"unsafe")

    with pytest.raises(UnsafeArchiveError) as error:
        validate_source_archive(source)

    assert error.value.code == "unsafe_archive_member_path"


def test_source_archive_rejects_symlink_member(tmp_path: Path) -> None:
    source = tmp_path / "book.epub"
    link = zipfile.ZipInfo("link.txt")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(link, "../outside.txt")

    with pytest.raises(UnsafeArchiveError) as error:
        validate_source_archive(source)

    assert error.value.code == "archive_symlink_not_supported"


def test_source_archive_rejects_expansion_over_configured_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "book.epub"
    _archive(source, "chapter.txt", b"four")
    monkeypatch.setattr(archive_policy, "MAX_ARCHIVE_EXPANDED_BYTES", 3)

    with pytest.raises(UnsafeArchiveError) as error:
        validate_source_archive(source)

    assert error.value.code == "archive_expansion_limit_exceeded"
