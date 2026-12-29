from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ttsforge_server.pronunciation_assets import PronunciationAssetStore
from ttsforge_server.storage_quota import (
    AggregateTransferQuota,
    TransferStorageLimitError,
)
from ttsforge_server.transfer_store import ProfileTransferStore


def test_profile_and_pronunciation_uploads_share_persistent_quota(
    tmp_path: Path,
) -> None:
    profiles_root = tmp_path / "profiles"
    pronunciation_root = tmp_path / "pronunciation-assets"
    quota = AggregateTransferQuota((profiles_root, pronunciation_root), max_bytes=8)
    profiles = ProfileTransferStore(profiles_root, quota=quota)
    pronunciation = PronunciationAssetStore(
        pronunciation_root,
        owner="test-owner",
        quota=quota,
    )

    profiles.create("speech.toml", b"1234", kind="speech", inspect=lambda _path: {})
    g2lex = b"5678"
    digest = hashlib.sha256(g2lex).hexdigest()
    asset = pronunciation.create(
        "terms.g2lex",
        g2lex,
        engine="test",
        inspect=lambda _path: {"valid": True, "compatible": True, "sha256": digest},
    )

    assert asset.size == 4
    restarted_quota = AggregateTransferQuota(
        (profiles_root, pronunciation_root), max_bytes=8
    )
    restarted_profiles = ProfileTransferStore(profiles_root, quota=restarted_quota)
    with pytest.raises(TransferStorageLimitError) as error:
        restarted_profiles.create(
            "extra.toml", b"x", kind="speech", inspect=lambda _path: {}
        )
    assert error.value.code == "transfer_storage_quota_exceeded"


def test_quota_reservation_is_released_when_profile_inspection_fails(
    tmp_path: Path,
) -> None:
    profiles_root = tmp_path / "profiles"
    pronunciation_root = tmp_path / "pronunciation-assets"
    quota = AggregateTransferQuota((profiles_root, pronunciation_root), max_bytes=4)
    profiles = ProfileTransferStore(profiles_root, quota=quota)

    with pytest.raises(RuntimeError, match="inspection failed"):
        profiles.create(
            "broken.toml",
            b"1234",
            kind="speech",
            inspect=lambda _path: (_ for _ in ()).throw(
                RuntimeError("inspection failed")
            ),
        )

    profiles.create("valid.toml", b"1234", kind="speech", inspect=lambda _path: {})
