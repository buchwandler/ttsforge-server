from __future__ import annotations

import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from ttsforge.application.models import (
    AudiobookCapabilitiesView,
    AudiobookRequest,
    BookChapterView,
    BookInspectionView,
    ProjectPaths,
    SetupOrigins,
)

from ttsforge_server.app import create_app
from ttsforge_server.jobs import JobState

_TOKEN = "external-transfer-token-with-at-least-32-bytes"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


class _Audiobook:
    def __init__(self) -> None:
        self.prepared_request: AudiobookRequest | None = None

    def inspect_book(self, path: Path) -> BookInspectionView:
        return BookInspectionView(
            source=path,
            kind="book",
            title="Portable book",
            author=None,
            language="en-US",
            chapters=(BookChapterView(1, "Chapter one"),),
        )

    def capabilities(self) -> AudiobookCapabilitiesView:
        return AudiobookCapabilitiesView(
            source_inspection=True,
            synthesis_preview=True,
            m4b_export=False,
            persistent_workspace=True,
            available_engines=("kokoro",),
            warnings=(),
        )

    def prepare_setup(
        self, request: AudiobookRequest, overrides: object, *, interactive: bool
    ):
        del overrides, interactive
        self.prepared_request = request
        paths = ProjectPaths.for_source(request.source, request.project)
        return SimpleNamespace(
            paths=paths,
            reused=False,
            inspection=self.inspect_book(request.source),
            request=request,
            origins=SetupOrigins(
                explicit=frozenset(), project=frozenset(), derived=frozenset()
            ),
        )


class _Readio:
    def __init__(self) -> None:
        self.workflow_requests: list[object] = []

    def inspect_voice_profile(self, path: Path) -> object:
        assert path.is_file()
        return object()

    def inspect_speech_replacement_profile(self, path: Path) -> object:
        assert path.is_file()
        return object()

    def inspect(self, request: object) -> object:
        self.workflow_requests.append(request)
        output = getattr(request, "output", None) or "/unused/document.m4b"
        return SimpleNamespace(output=str(output), executable=True)


class _Preview:
    def __init__(self) -> None:
        self.request: object | None = None

    def new_cancellation_token(self) -> object:
        return SimpleNamespace(cancel=lambda: None)

    def preview(self, request: object, *, cancellation: object) -> object:
        del cancellation
        self.request = request
        return SimpleNamespace(
            narration_id="narration-id",
            audio=SimpleNamespace(
                wav=b"preview-audio",
                sample_rate=24000,
                channels=1,
                duration_seconds=1.0,
            ),
        )


class _JobManager:
    def __init__(self, artifact: Path) -> None:
        self.submitted_document = None
        self.job_id = "portable-artifact-id"
        self.record = SimpleNamespace(
            id=self.job_id,
            state=JobState.COMPLETED,
            output=artifact,
            created_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )

    def submit_document(self, request: object) -> object:
        self.submitted_document = request
        return SimpleNamespace(id=self.job_id, state=JobState.QUEUED)

    def get(self, job_id: str) -> object:
        if job_id != self.job_id:
            raise KeyError(job_id)
        return self.record

    def shutdown(self) -> None:
        return None


def _external_client(
    state: Path,
    *,
    audiobook: _Audiobook,
    readio: _Readio,
    preview: _Preview,
    jobs: _JobManager,
) -> TestClient:
    root = state.parent.resolve()
    app = create_app(
        token=_TOKEN,
        state_dir=state,
        services=SimpleNamespace(
            audiobook=audiobook,
            catalog=None,
            conversion=None,
            preview=preview,
            readio=readio,
        ),
        job_manager=jobs,
        mode="external",
        allowed_hosts=("api.example",),
        trusted_proxies=("127.0.0.1/32",),
        allowed_origins=("https://studio.example",),
        allowed_roots=(root,),
    )
    return TestClient(app, base_url="https://api.example")


def test_external_transfer_ids_persist_and_drive_document_audiobook_preview_and_downloads(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    server_mount = Path("/dev/shm")
    if (
        not server_mount.is_dir()
        or os.stat(server_mount).st_dev == os.stat(tmp_path).st_dev
    ):
        pytest.skip("a separate server filesystem is unavailable")
    state = server_mount / f"ttsforge-transfer-{uuid.uuid4().hex}"
    request.addfinalizer(lambda: shutil.rmtree(state, ignore_errors=True))
    source_payload = b"book-bytes"
    source_file = tmp_path / "book.epub"
    source_file.write_bytes(source_payload)
    profile_payload = b"voice = 'test'"
    profile_file = tmp_path / "voice.toml"
    profile_file.write_bytes(profile_payload)
    audiobook = _Audiobook()
    readio = _Readio()
    preview = _Preview()
    artifact = state / "outputs" / "strange\nname.m4b"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"0123456789")
    jobs = _JobManager(artifact)
    client = _external_client(
        state, audiobook=audiobook, readio=readio, preview=preview, jobs=jobs
    )

    denied = client.post(
        "/api/v1/transfers/sources",
        files={"file": ("book.epub", b"book-bytes", "application/epub+zip")},
    )
    assert denied.status_code == 401

    with source_file.open("rb") as handle:
        source_upload = client.post(
            "/api/v1/transfers/sources",
            headers=_AUTH,
            files={"file": ("../../book.epub", handle, "application/epub+zip")},
        )
    assert source_upload.status_code == 201, source_upload.text
    source = source_upload.json()
    source_id = source["source_id"]
    assert source["project_id"] == source_id
    assert source["filename"] == "book.epub"
    assert source["size"] == len(source_payload)
    stored_source = state / "imports" / source_id / "book.epub"
    assert stored_source.stat().st_dev != source_file.stat().st_dev
    assert "path" not in source
    assert "source" not in source["inspection"]
    assert str(state) not in source_upload.text

    with profile_file.open("rb") as handle:
        profile_upload = client.post(
            "/api/v1/transfers/profiles?kind=voice",
            headers=_AUTH,
            files={"file": ("../../voice.toml", handle, "text/plain")},
        )
    assert profile_upload.status_code == 201, profile_upload.text
    profile = profile_upload.json()
    assert profile["filename"] == "voice.toml"
    assert profile["kind"] == "voice"
    stored_profile = state / "profiles" / profile["profile_id"] / "voice.toml"
    assert stored_profile.stat().st_dev != profile_file.stat().st_dev
    assert str(state) not in profile_upload.text

    setup = client.post(
        "/api/v1/setup/resolve",
        headers=_AUTH,
        json={"request": {"source_id": source_id}},
    )
    assert setup.status_code == 200, setup.text
    assert str(state) not in setup.text
    assert audiobook.prepared_request is not None
    assert (
        audiobook.prepared_request.source == state / "imports" / source_id / "book.epub"
    )

    document = client.post(
        "/api/v1/document-jobs",
        headers=_AUTH,
        json={
            "request": {
                "source_id": source_id,
                "profile_id": profile["profile_id"],
                "language": "en-US",
            }
        },
    )
    assert document.status_code == 202, document.text
    assert jobs.submitted_document is not None
    assert Path(jobs.submitted_document.source) == (
        state / "imports" / source_id / "book.epub"
    )
    assert Path(jobs.submitted_document.profile) == (
        state / "profiles" / profile["profile_id"] / "voice.toml"
    )
    assert Path(jobs.submitted_document.output) == (
        state / "outputs" / source_id / "document.m4b"
    )
    assert readio.workflow_requests

    source_content = client.get(
        f"/api/v1/transfers/sources/{source_id}/content",
        headers={**_AUTH, "Range": "bytes=1-4"},
    )
    assert source_content.status_code == 206
    assert source_content.content == b"ook-"
    assert source_content.headers["content-range"].startswith("bytes 1-4/")

    profile_content = client.get(
        f"/api/v1/transfers/profiles/{profile['profile_id']}/content",
        headers={**_AUTH, "Range": "bytes=0-4"},
    )
    assert profile_content.status_code == 206
    assert profile_content.content == b"voice"

    preview_response = client.post(
        "/api/v1/previews",
        headers=_AUTH,
        json={"project_id": source_id, "text": "Preview text"},
    )
    assert preview_response.status_code == 200, preview_response.text
    assert preview_response.content == b"preview-audio"
    assert preview.request is not None
    assert preview.request.project == state / "projects" / source_id

    artifact_metadata = client.get(f"/api/v1/artifacts/{jobs.job_id}", headers=_AUTH)
    assert artifact_metadata.status_code == 200
    assert artifact_metadata.json()["artifact_id"] == jobs.job_id
    assert artifact_metadata.json()["filename"] == "strange_name.m4b"
    assert str(state) not in artifact_metadata.text
    artifact_content = client.get(
        f"/api/v1/artifacts/{jobs.job_id}/content",
        headers={**_AUTH, "Range": "bytes=3-5"},
    )
    assert artifact_content.status_code == 206
    assert artifact_content.content == b"345"
    assert client.get(f"/api/v1/artifacts/{jobs.job_id}/content").status_code == 401

    capabilities = client.get("/api/v1/system/capabilities", headers=_AUTH)
    assert capabilities.status_code == 200
    assert capabilities.json()["mode"] == "external"
    assert capabilities.json()["transfers"]["source_upload"] is True
    assert capabilities.json()["transfers"]["artifact_download"] is True
    assert str(state) not in capabilities.text

    client.close()
    restarted = _external_client(
        state, audiobook=audiobook, readio=readio, preview=preview, jobs=jobs
    )
    source_status = restarted.get(
        f"/api/v1/transfers/sources/{source_id}", headers=_AUTH
    )
    profile_status = restarted.get(
        f"/api/v1/transfers/profiles/{profile['profile_id']}", headers=_AUTH
    )
    assert source_status.status_code == 200
    assert source_status.json()["sha256"] == source["sha256"]
    assert profile_status.status_code == 200
    assert profile_status.json()["sha256"] == profile["sha256"]
    assert (
        restarted.get(f"/api/v1/artifacts/{jobs.job_id}", headers=_AUTH).status_code
        == 200
    )
    restarted.close()
