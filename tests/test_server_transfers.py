from __future__ import annotations

import hashlib
import io
import os
import shutil
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from ttsforge.application import AudiobookApplicationService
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


class _ApplicationBackend:
    def inspect_source(self, path: Path) -> BookInspectionView:
        return BookInspectionView(
            source=path,
            kind="book",
            title="Portable book",
            author="Application service author",
            language="en-US",
            chapters=(BookChapterView(1, "Chapter one"),),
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
        self.submitted_audiobook = None
        self.active_source_directories: set[Path] = set()
        self.job_id = "portable-artifact-id"
        self.record = SimpleNamespace(
            id=self.job_id,
            state=JobState.COMPLETED,
            output=artifact,
            created_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )

    def submit(self, request: object, _overrides: object) -> object:
        self.submitted_audiobook = request
        return SimpleNamespace(id=self.job_id, state=JobState.QUEUED)

    def submit_document(self, request: object) -> object:
        self.submitted_document = request
        return SimpleNamespace(id=self.job_id, state=JobState.QUEUED)

    def active_source_import_in_use(self, directory: Path) -> bool:
        return directory in self.active_source_directories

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
    catalog: object | None = None,
    resources: object | None = None,
    allow_server_path_references: bool = False,
    max_upload_bytes: int = 2 * 1024 * 1024 * 1024,
    max_import_storage_bytes: int = 8 * 1024 * 1024 * 1024,
    max_transfer_storage_bytes: int = 1024 * 1024 * 1024,
) -> TestClient:
    root = state.parent.resolve()
    app = create_app(
        token=_TOKEN,
        state_dir=state,
        services=SimpleNamespace(
            audiobook=audiobook,
            catalog=catalog,
            conversion=None,
            resources=resources,
            preview=preview,
            readio=readio,
        ),
        job_manager=jobs,
        mode="external",
        allowed_hosts=("api.example",),
        trusted_proxies=("127.0.0.1/32",),
        allowed_origins=("https://studio.example",),
        allowed_roots=(root,),
        allow_server_path_references=allow_server_path_references,
        max_upload_bytes=max_upload_bytes,
        max_import_storage_bytes=max_import_storage_bytes,
        max_transfer_storage_bytes=max_transfer_storage_bytes,
    )
    return TestClient(app, base_url="https://api.example")


def test_external_path_references_are_opt_in_and_confined(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    inside = root / "book.epub"
    inside.write_bytes(b"book")
    outside = tmp_path / "outside.epub"
    outside.write_bytes(b"outside")
    escape = root / "escape.epub"
    escape.symlink_to(outside)

    def client_for(*, allow_paths: bool) -> TestClient:
        return _external_client(
            state,
            audiobook=_Audiobook(),
            readio=_Readio(),
            preview=_Preview(),
            jobs=_JobManager(state / "unused.m4b"),
            allow_server_path_references=allow_paths,
        )

    disabled = client_for(allow_paths=False)
    denied = disabled.post(
        "/api/v1/sources/inspect", headers=_AUTH, json={"path": str(inside)}
    )
    capabilities = disabled.get("/api/v1/system/capabilities", headers=_AUTH)
    assert denied.status_code == 400
    assert capabilities.json()["path_reference_mode"] == "ids-only"

    enabled = client_for(allow_paths=True)
    capabilities = enabled.get("/api/v1/system/capabilities", headers=_AUTH)
    accepted = enabled.post(
        "/api/v1/sources/inspect", headers=_AUTH, json={"path": str(inside)}
    )
    outside_denied = enabled.post(
        "/api/v1/sources/inspect", headers=_AUTH, json={"path": str(outside)}
    )
    symlink_denied = enabled.post(
        "/api/v1/sources/inspect", headers=_AUTH, json={"path": str(escape)}
    )
    assert capabilities.json()["path_reference_mode"] == "authorized-paths-and-ids"
    assert accepted.status_code == 200
    assert str(root) not in accepted.text
    assert outside_denied.status_code == 400
    assert symlink_denied.status_code == 400
    assert (
        outside_denied.json()["error"]["code"] == "path_reference_outside_allowed_roots"
    )
    profile = root / "voice.toml"
    profile.write_text("voice = 'fixture'", encoding="utf-8")
    document_request = {
        "request": {
            "source": str(inside),
            "profile": str(profile),
            "output": str(root / "document.m4b"),
        }
    }
    denied_document_job = disabled.post(
        "/api/v1/document-jobs", headers=_AUTH, json=document_request
    )
    assert denied_document_job.status_code == 400
    assert denied_document_job.json()["error"]["code"] == "path_reference_disabled"
    disabled.close()

    jobs = _JobManager(root / "unused.m4b")
    allowed_documents = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=jobs,
        allow_server_path_references=True,
    )
    allowed_document_job = allowed_documents.post(
        "/api/v1/document-jobs", headers=_AUTH, json=document_request
    )
    assert allowed_document_job.status_code == 202, allowed_document_job.text
    outside_output_request = {
        "request": {
            **document_request["request"],
            "output": str(tmp_path / "outside.m4b"),
        }
    }
    outside_output_job = allowed_documents.post(
        "/api/v1/document-jobs", headers=_AUTH, json=outside_output_request
    )
    assert outside_output_job.status_code == 400
    assert (
        outside_output_job.json()["error"]["code"]
        == "path_reference_outside_allowed_roots"
    )
    allowed_documents.close()
    enabled.close()


def test_external_provider_and_model_mutations_fail_closed(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
        catalog=object(),
        resources=object(),
    )

    catalog = client.get("/api/v1/catalog/targets?engine=kokoro", headers=_AUTH)
    assert catalog.status_code == 422
    assert catalog.json()["error"]["code"] == "external_provider_fetch_disabled"

    job = client.post(
        "/api/v1/jobs",
        headers=_AUTH,
        json={"request": {"source_id": "unused", "offline": False}},
    )
    assert job.status_code == 422
    assert job.json()["error"]["code"] == "external_provider_fetch_disabled"

    speech = client.post(
        "/api/v1/speech/synthesize", headers=_AUTH, json={"text": "hello"}
    )
    assert speech.status_code == 422
    assert speech.json()["error"]["code"] == "external_provider_fetch_disabled"

    voice_profile = client.post(
        "/api/v1/profiles/voice",
        headers=_AUTH,
        json={
            "engine": "kokoro",
            "target": "en-us",
            "language": "en-US",
            "output": str(root / "voice.toml"),
        },
    )
    assert voice_profile.status_code == 422
    assert voice_profile.json()["error"]["code"] == "external_provider_fetch_disabled"

    install = client.post(
        "/api/v1/resources/model-operations",
        headers=_AUTH,
        json={"action": "install", "engine": "kokoro", "target": "v1.0"},
    )
    assert install.status_code == 422
    assert install.json()["error"]["code"] == "external_resource_mutation_disabled"

    custom_source = client.post(
        "/api/v1/resources/model-operations",
        headers=_AUTH,
        json={
            "action": "verify",
            "engine": "kokoro",
            "target": "v1.0",
            "source": "https://example.invalid/model.zip",
        },
    )
    assert custom_source.status_code == 422
    assert (
        custom_source.json()["error"]["code"] == "external_resource_source_not_allowed"
    )
    client.close()


@pytest.mark.integration
def test_external_source_storage_quota_and_concurrent_uploads_are_bounded(
    tmp_path: Path,
) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
        max_upload_bytes=8,
        max_import_storage_bytes=4,
    )

    capabilities = client.get("/api/v1/system/capabilities", headers=_AUTH)

    def upload(filename: str):
        return client.post(
            "/api/v1/transfers/sources",
            headers=_AUTH,
            files={"file": (filename, b"book", "application/epub+zip")},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(upload, ("book.epub", "second.epub")))

    assert capabilities.json()["limits"]["source_storage_bytes"] == 4
    assert capabilities.json()["limits"]["transfer_storage_bytes"] == 1024 * 1024 * 1024
    assert capabilities.json()["limits"]["source_archive_members"] == 10_000
    assert (
        capabilities.json()["limits"]["source_archive_expanded_bytes"]
        == 1024 * 1024 * 1024
    )
    assert (
        capabilities.json()["limits"]["source_archive_member_bytes"]
        == 256 * 1024 * 1024
    )
    assert sorted(response.status_code for response in responses) == [201, 413]
    rejected = next(response for response in responses if response.status_code == 413)
    assert rejected.json()["error"]["code"] == "upload_too_large"
    assert len(list((state / "imports").iterdir())) == 1
    client.close()

    restarted = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
        max_upload_bytes=8,
        max_import_storage_bytes=4,
    )
    rejected_after_restart = restarted.post(
        "/api/v1/transfers/sources",
        headers=_AUTH,
        files={"file": ("restart.epub", b"more", "application/epub+zip")},
    )
    assert rejected_after_restart.status_code == 413
    assert len(list((state / "imports").iterdir())) == 1
    restarted.close()


def test_external_voice_profile_local_dependency_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    reference = tmp_path / "client-reference.wav"

    class DependencyReadio(_Readio):
        def inspect_voice_profile(self, path: Path) -> object:
            assert path.is_file()
            return SimpleNamespace(
                roles=(
                    SimpleNamespace(
                        role="narrator",
                        options={},
                        binding_details={
                            "options": {
                                "voice_source": {
                                    "kind": "reference",
                                    "value": str(reference),
                                    "sha256": "a" * 64,
                                }
                            }
                        },
                    ),
                )
            )

    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=DependencyReadio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
    )
    response = client.post(
        "/api/v1/transfers/profiles?kind=voice",
        headers=_AUTH,
        files={"file": ("voice.toml", b"profile", "text/plain")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "profile_dependencies_not_supported"
    assert list((state / "profiles").iterdir()) == []
    client.close()


def test_external_profile_upload_obeys_aggregate_transfer_quota(tmp_path: Path) -> None:
    state = tmp_path / "state"
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
        max_transfer_storage_bytes=3,
    )

    response = client.post(
        "/api/v1/transfers/profiles?kind=speech",
        headers=_AUTH,
        files={"file": ("speech.toml", b"four", "text/plain")},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "transfer_storage_quota_exceeded"
    assert list((state / "profiles").iterdir()) == []
    client.close()


def test_external_source_upload_rejects_unsafe_archive_members(tmp_path: Path) -> None:
    archive_data = io.BytesIO()
    with zipfile.ZipFile(archive_data, "w") as archive:
        archive.writestr("../escape.txt", b"unsafe")
    state = tmp_path / "state"
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
    )

    response = client.post(
        "/api/v1/transfers/sources",
        headers=_AUTH,
        files={"file": ("book.epub", archive_data.getvalue(), "application/epub+zip")},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsafe_archive_member_path"
    assert list((state / "imports").iterdir()) == []
    client.close()


def test_external_source_delete_serializes_with_job_registration(
    tmp_path: Path,
) -> None:
    class BlockingJobManager(_JobManager):
        def __init__(self, artifact: Path) -> None:
            super().__init__(artifact)
            self.submit_started = Event()
            self.release_submit = Event()

        def submit(self, request: object, _overrides: object) -> object:
            self.submitted_audiobook = request
            self.submit_started.set()
            if not self.release_submit.wait(timeout=5):
                raise TimeoutError("job submission was not released")
            source = Path(request.source)
            self.active_source_directories.add(source.parent)
            return SimpleNamespace(id=self.job_id, state=JobState.QUEUED)

    state = tmp_path / "state"
    jobs = BlockingJobManager(state / "unused.m4b")
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=_Readio(),
        preview=_Preview(),
        jobs=jobs,
    )
    uploaded = client.post(
        "/api/v1/transfers/sources",
        headers=_AUTH,
        files={"file": ("book.epub", b"book-bytes", "application/epub+zip")},
    )
    assert uploaded.status_code == 201, uploaded.text
    source_id = uploaded.json()["source_id"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        job_future = executor.submit(
            client.post,
            "/api/v1/jobs",
            headers=_AUTH,
            json={"request": {"source_id": source_id, "offline": True}},
        )
        assert jobs.submit_started.wait(timeout=5)
        delete_future = executor.submit(
            client.delete,
            f"/api/v1/sources/imports/{source_id}",
            headers=_AUTH,
        )
        try:
            with pytest.raises(FuturesTimeoutError):
                delete_future.result(timeout=0.1)
        finally:
            jobs.release_submit.set()
        job_response = job_future.result(timeout=5)
        delete_response = delete_future.result(timeout=5)

    assert job_response.status_code == 202, job_response.text
    assert delete_response.status_code == 409, delete_response.text
    assert (state / "imports" / source_id / "book.epub").is_file()
    client.close()


def test_external_document_preflight_serializes_with_source_delete(
    tmp_path: Path,
) -> None:
    class BlockingReadio(_Readio):
        def __init__(self) -> None:
            super().__init__()
            self.inspect_started = Event()
            self.release_inspect = Event()

        def inspect(self, request: object) -> object:
            self.inspect_started.set()
            if not self.release_inspect.wait(timeout=5):
                raise TimeoutError("document preflight was not released")
            return super().inspect(request)

    class BlockingJobManager(_JobManager):
        def submit_document(self, request: object) -> object:
            self.submitted_document = request
            self.active_source_directories.add(Path(request.source).parent)
            return SimpleNamespace(id=self.job_id, state=JobState.QUEUED)

    state = tmp_path / "state"
    readio = BlockingReadio()
    jobs = BlockingJobManager(state / "unused.m4b")
    client = _external_client(
        state,
        audiobook=_Audiobook(),
        readio=readio,
        preview=_Preview(),
        jobs=jobs,
    )
    source_upload = client.post(
        "/api/v1/transfers/sources",
        headers=_AUTH,
        files={"file": ("book.epub", b"book-bytes", "application/epub+zip")},
    )
    profile_upload = client.post(
        "/api/v1/transfers/profiles?kind=voice",
        headers=_AUTH,
        files={"file": ("voice.toml", b"profile", "text/plain")},
    )
    assert source_upload.status_code == 201, source_upload.text
    assert profile_upload.status_code == 201, profile_upload.text
    source_id = source_upload.json()["source_id"]
    profile_id = profile_upload.json()["profile_id"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        job_future = executor.submit(
            client.post,
            "/api/v1/document-jobs",
            headers=_AUTH,
            json={
                "request": {
                    "source_id": source_id,
                    "profile_id": profile_id,
                    "language": "en-US",
                }
            },
        )
        assert readio.inspect_started.wait(timeout=5)
        delete_future = executor.submit(
            client.delete,
            f"/api/v1/sources/imports/{source_id}",
            headers=_AUTH,
        )
        try:
            with pytest.raises(FuturesTimeoutError):
                delete_future.result(timeout=0.1)
        finally:
            readio.release_inspect.set()
        job_response = job_future.result(timeout=5)
        delete_response = delete_future.result(timeout=5)

    assert job_response.status_code == 202, job_response.text
    assert delete_response.status_code == 409, delete_response.text
    assert (state / "imports" / source_id / "book.epub").is_file()
    client.close()


def test_external_source_id_setup_uses_real_application_service(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    state = root / "state"
    service = AudiobookApplicationService(_ApplicationBackend())
    client = _external_client(
        state,
        audiobook=service,
        readio=_Readio(),
        preview=_Preview(),
        jobs=_JobManager(state / "unused.m4b"),
    )

    uploaded = client.post(
        "/api/v1/transfers/sources",
        headers=_AUTH,
        files={"file": ("book.epub", b"book-bytes", "application/epub+zip")},
    )
    assert uploaded.status_code == 201, uploaded.text
    source_id = uploaded.json()["source_id"]
    resolved = client.post(
        "/api/v1/setup/resolve",
        headers=_AUTH,
        json={"request": {"source_id": source_id, "offline": True}},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["request"]["title"] == "Portable book"
    assert str(root) not in resolved.text
    client.close()


@pytest.mark.integration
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
    state.mkdir(mode=0o700)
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
    artifact = state / "outputs" / "strange\nname-章.m4b"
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
    legacy_status = client.get(f"/api/v1/sources/imports/{source_id}", headers=_AUTH)
    assert legacy_status.status_code == 200
    assert legacy_status.json()["path"] == "[server path omitted]"
    assert str(state) not in legacy_status.text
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

    speech_profile_payload = b"speech = 'test'"
    speech_profile_file = tmp_path / "speech.toml"
    speech_profile_file.write_bytes(speech_profile_payload)
    with speech_profile_file.open("rb") as handle:
        speech_upload = client.post(
            "/api/v1/transfers/profiles?kind=speech",
            headers=_AUTH,
            files={"file": ("speech.toml", handle, "text/plain")},
        )
    assert speech_upload.status_code == 201, speech_upload.text
    speech_profile = speech_upload.json()

    setup = client.post(
        "/api/v1/setup/resolve",
        headers=_AUTH,
        json={
            "request": {
                "source_id": source_id,
                "speech_profile_id": speech_profile["profile_id"],
                "offline": True,
            }
        },
    )
    assert setup.status_code == 200, setup.text
    assert str(state) not in setup.text
    assert audiobook.prepared_request is not None
    assert (
        audiobook.prepared_request.source == state / "imports" / source_id / "book.epub"
    )
    assert audiobook.prepared_request.speech_profile == (
        state / "profiles" / speech_profile["profile_id"] / "speech.toml"
    )

    audiobook_job = client.post(
        "/api/v1/jobs",
        headers=_AUTH,
        json={
            "request": {
                "source_id": source_id,
                "speech_profile_id": speech_profile["profile_id"],
                "offline": True,
            }
        },
    )
    assert audiobook_job.status_code == 202, audiobook_job.text
    assert jobs.submitted_audiobook is not None
    assert jobs.submitted_audiobook.speech_profile == (
        state / "profiles" / speech_profile["profile_id"] / "speech.toml"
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

    source_full = client.get(
        f"/api/v1/transfers/sources/{source_id}/content", headers=_AUTH
    )
    assert source_full.status_code == 200
    assert source_full.content == source_payload
    assert hashlib.sha256(source_full.content).hexdigest() == source["sha256"]

    profile_content = client.get(
        f"/api/v1/transfers/profiles/{profile['profile_id']}/content",
        headers={**_AUTH, "Range": "bytes=0-4"},
    )
    assert profile_content.status_code == 206
    assert profile_content.content == b"voice"

    profile_full = client.get(
        f"/api/v1/transfers/profiles/{profile['profile_id']}/content", headers=_AUTH
    )
    assert profile_full.status_code == 200
    assert profile_full.content == profile_payload
    assert hashlib.sha256(profile_full.content).hexdigest() == profile["sha256"]
    speech_full = client.get(
        f"/api/v1/transfers/profiles/{speech_profile['profile_id']}/content",
        headers=_AUTH,
    )
    assert speech_full.status_code == 200
    assert speech_full.content == speech_profile_payload
    assert hashlib.sha256(speech_full.content).hexdigest() == speech_profile["sha256"]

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
    assert artifact_metadata.json()["filename"] == "strange_name-章.m4b"
    assert (
        artifact_metadata.json()["sha256"] == hashlib.sha256(b"0123456789").hexdigest()
    )
    assert str(state) not in artifact_metadata.text
    artifact_content = client.get(
        f"/api/v1/artifacts/{jobs.job_id}/content",
        headers={**_AUTH, "Range": "bytes=3-5"},
    )
    assert artifact_content.status_code == 206
    assert artifact_content.content == b"345"
    artifact_full = client.get(
        f"/api/v1/artifacts/{jobs.job_id}/content", headers=_AUTH
    )
    assert artifact_full.status_code == 200
    assert artifact_full.content == b"0123456789"
    assert (
        artifact_metadata.json()["media_type"] == artifact_full.headers["content-type"]
    )
    assert "filename*=utf-8''" in artifact_full.headers["content-disposition"]
    assert "%E7%AB%A0" in artifact_full.headers["content-disposition"]
    assert client.get(f"/api/v1/artifacts/{jobs.job_id}/content").status_code == 401

    jobs.active_source_directories.add(stored_source.parent)
    source_delete = client.delete(f"/api/v1/sources/imports/{source_id}", headers=_AUTH)
    assert source_delete.status_code == 409
    jobs.active_source_directories.clear()

    capabilities = client.get("/api/v1/system/capabilities", headers=_AUTH)
    assert capabilities.status_code == 200
    assert capabilities.json()["mode"] == "external"
    assert capabilities.json()["transfers"]["source_upload"] is True
    assert capabilities.json()["transfers"]["artifact_download"] is True
    assert capabilities.json()["transfers"]["profile_dependencies"] is False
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
