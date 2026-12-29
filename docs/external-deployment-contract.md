# External deployment and portable API contract

**Status:** External mode is implemented as a staged, single-operator deployment mode, but is not approved for network exposure or API v1 freeze. `review-0001` remains blocked. Profile dependency transfer, race-safe write/rename/delete confinement, complete provider isolation, whole-state quotas, container validation, desktop runtime integration, and TLS-proxy verification remain release gates.

This document describes the current implementation and its gaps. The generated OpenAPI 3.1 document at [`api/openapi-v1.json`](api/openapi-v1.json) is the source of truth for request and response schemas. Runtime metadata is available from `GET /openapi.json`.

## Decision boundary

Managed-local remains the default. It preserves the existing loopback server and path-based workflows. External mode is explicit and uses the same application services and job manager. It is for one trusted operator, not tenant isolation or untrusted public access. A bearer token grants broad operator authority.

No hub, distributed scheduler, multi-tenancy, alternate rendering backend, or duplicate core workflow is part of this contract. Core remains transport-independent. The server owns HTTP authentication, transfer storage, path-reference policy, and orchestration.

## Authentication and configuration

`GET /api/v1/health` and `GET /openapi.json` are public. Every other `/api/v1` operation requires `Authorization: Bearer <token>`. Bearer comparison is constant-time. External mode accepts its token only from a token file; it does not accept a raw token on the command line or through `TTSFORGE_TOKEN`.

External mode requires:

- `--mode external` or `TTSFORGE_MODE=external`.
- `--token-file` or `TTSFORGE_TOKEN_FILE`, pointing to a regular, non-group/world-writable file. The token must contain 32 to 4096 non-whitespace UTF-8 bytes.
- Explicit allowed origins, allowed hosts, trusted-proxy CIDRs, and allowed roots.
- An absolute state directory inside one of the allowed roots.
- A POSIX state directory with owner-only permissions; existing group/world-accessible state directories are rejected.
- A fixed nonzero port. External mode rejects port `0`.

CLI and environment settings are `--host` / `TTSFORGE_HOST`, `--port` / `TTSFORGE_PORT`, `--state-dir` / `TTSFORGE_STATE_DIR`, repeated `--allow-origin` / comma-separated `TTSFORGE_ALLOWED_ORIGINS`, repeated `--allowed-host` / comma-separated `TTSFORGE_ALLOWED_HOSTS`, repeated `--trusted-proxy` / comma-separated `TTSFORGE_TRUSTED_PROXIES`, and repeated `--allowed-root` / path-separated `TTSFORGE_ALLOWED_ROOTS`. `--allow-server-path-references` / `TTSFORGE_ALLOW_SERVER_PATH_REFERENCES` is an explicit opt-in and defaults to false. It is rejected in managed-local mode.

External mode validates the ordinary `Host` header and trusts forwarded scheme and client-address headers only from configured proxy CIDRs. Non-loopback traffic must arrive as HTTPS through the documented TLS boundary. CORS is not authentication. Wildcard origins are rejected, and the managed-local Tauri origin list is not inherited by external mode.

Example configuration, with values chosen by the operator:

```bash
export TTSFORGE_MODE=external
export TTSFORGE_TOKEN_FILE=/run/secrets/ttsforge-token
export TTSFORGE_STATE_DIR=/srv/ttsforge/state
export TTSFORGE_ALLOWED_ORIGINS=https://studio.example
export TTSFORGE_ALLOWED_HOSTS=api.example
export TTSFORGE_TRUSTED_PROXIES=10.10.0.2/32
export TTSFORGE_ALLOWED_ROOTS=/srv/ttsforge
# Only when client-supplied server paths are explicitly required:
# export TTSFORGE_ALLOW_SERVER_PATH_REFERENCES=true

ttsforge-server start --mode external --host 0.0.0.0 --port 8765
```

This configuration is not a deployment approval. Use the container and release gates below before exposing a service.

## Path-reference contract

`GET /api/v1/system/capabilities` reports `path_reference_mode` as:

- `local-paths` in managed-local mode.
- `ids-only` in external mode by default.
- `authorized-paths-and-ids` in external mode only after the explicit path-reference opt-in.

In `ids-only` mode, client filesystem paths are rejected. External source, voice-profile, and speech-profile workflows use `source_id`, `profile_id`, and `speech_profile_id`. Source imports also expose `project_id`, currently equal to `source_id`. Artifact IDs currently equal the producing job ID.

When authorized paths are enabled, a supplied path must be absolute and resolve inside a configured root. Mixed ID and path forms are rejected for the same request. Paths are rechecked through the request-scoped policy at server path resolution, and external JSON responses and errors redact absolute paths. Source-import creation, status, deletion, document preflight, and job registration are serialized within one server process. This does not make arbitrary open/rename/delete operations race-proof: filesystem mutation by another process or host administrator concurrent with a request is not covered, and multiple server processes are not coordinated. Keep the option disabled unless required by a trusted operator workflow.

## Capabilities and limits

`GET /api/v1/system/capabilities` adds `mode`, `path_reference_mode`, `transfers`, and `limits` to the existing audiobook capabilities. The `transfers` object reports supported operations. `profile_dependencies` is currently false. `limits.source_storage_bytes` caps aggregate source-upload payloads and is not a whole-state disk quota. `limits.transfer_storage_bytes` caps aggregate profile and pronunciation payloads. External mode also reports `source_archive_members`, `source_archive_expanded_bytes`, and `source_archive_member_bytes` for ZIP-based source protection; expanded-byte values are checked from the archive directory records. `limits.job_queue_size` reports the number of waiting jobs accepted by the configured manager.

Current default limits, also returned as effective values by capabilities, are:

| Limit | Default |
| --- | ---: |
| Source upload | 2,147,483,648 bytes (2 GiB) |
| Stored source uploads | 8,589,934,592 bytes (8 GiB) |
| Stored profiles and pronunciation assets | 1,073,741,824 bytes (1 GiB) |
| ZIP source archive members | 10,000 entries |
| ZIP source declared expanded payload | 1,073,741,824 bytes (1 GiB) |
| ZIP source member | 268,435,456 bytes (256 MiB) |
| Queued jobs | 100 jobs |
| Profile upload | 16,777,216 bytes (16 MiB) |
| G2Lex upload | 16,777,216 bytes (16 MiB) |
| Unclaimed source retention | 30 days |

Source and profile bytes are streamed or read in bounded chunks before being persisted. Source uploads are serialized within one server process and checked against the aggregate source-payload cap, including persisted imports after restart. Profile and pronunciation payloads share the aggregate `transfer_storage_bytes` cap, including persisted files after restart; reservations are synchronized within one server process. This does not cap other state, outputs, or artifacts, and it does not coordinate multiple server processes sharing a state directory. External ZIP-based sources are checked before parser use: member paths cannot traverse, symlink/encrypted/duplicate entries are rejected, and capabilities report the entry-count, declared expanded-total, and per-member byte limits. These structural checks do not bound parser CPU or time, non-ZIP parser resource use, or output/artifact storage. The queued-job limit defaults to 100 and is configurable with `--max-queued-jobs` or `TTSFORGE_MAX_QUEUED_JOBS`. The shared profile/pronunciation limit is configurable with `--max-transfer-storage-bytes` or `TTSFORGE_MAX_TRANSFER_STORAGE_BYTES`. The job manager defaults to one active worker, retains at most 100 terminal job records, and bounds per-job event history to 1,000 records.

## Transfer and job routes

All listed `/api/v1` routes require a bearer token. Response property names and nullability are defined in OpenAPI. Successful metadata responses are JSON. Content endpoints use authenticated `FileResponse` streaming and support byte ranges.

| Method and route | Success | Current behavior |
| --- | --- | --- |
| `POST /api/v1/transfers/sources` | `201` | Multipart field `file`; streams and validates a source, then returns `source_id`, `project_id`, safe filename, byte size, SHA-256, claim/retention state, timestamps, and path-free inspection when available. |
| `GET /api/v1/transfers/sources/{source_id}` | `200` | Returns the same path-free source metadata. |
| `GET /api/v1/transfers/sources/{source_id}/content` | `200`, `206` | Downloads the registered source by ID. |
| `POST /api/v1/transfers/profiles?kind=voice\|speech` | `201` | Multipart field `file`; validates and stores one profile file, returning opaque `profile_id`, kind, safe filename, size, SHA-256, and creation time. Companion-file dependency transfer is not implemented. |
| `GET /api/v1/transfers/profiles/{profile_id}` | `200` | Returns path-free profile metadata. |
| `GET /api/v1/transfers/profiles/{profile_id}/content` | `200`, `206` | Downloads the registered profile file by ID. |
| `POST /api/v1/jobs` | `202` | Submits an audiobook job. External ID requests use `source_id` and optional `speech_profile_id`; server paths are accepted only in the explicit authorized-path mode. |
| `POST /api/v1/document-jobs` | `202` | Submits a document job. ID requests use both `source_id` and `profile_id`; authorized paths are available only in the explicit path mode. |
| `GET /api/v1/jobs`, `GET /api/v1/jobs/{job_id}`, `GET /api/v1/jobs/{job_id}/events` | `200` | Lists and polls persisted jobs and cursor-based events. |
| `POST /api/v1/jobs/{job_id}/retry`, `POST /api/v1/jobs/{job_id}/cancel` | `202`, `200` | Preserves the existing retry and cancellation semantics. |
| `GET /api/v1/artifacts/{artifact_id}` | `200` | Returns safe filename, size, digest, media type, creation time, and job ID for a completed job output. `artifact_id` is the job ID. |
| `GET /api/v1/artifacts/{artifact_id}/content` | `200`, `206` | Downloads the registered completed output by ID, never by a client-supplied path. |

Expected error statuses include `400` invalid request/reference, `401` missing or invalid bearer token, `403` disallowed origin, `404` unavailable ID or artifact, `409` lifecycle conflict, `413` configured upload limit exceeded, and `422` application/resource validation. Request errors use the JSON envelope `{ "error": { "type", "message", "category", "code", "stage", "package", "selector", "details" } }`. Authentication, origin, not-found, upload-too-large, path-reference, profile-dependency, and external-provider failures have stable codes, including `unauthorized`, `origin_denied`, `not_found`, `upload_too_large`, `path_reference_disabled`, `path_reference_not_absolute`, `path_reference_unresolvable`, `path_reference_outside_allowed_roots`, `mixed_resource_references`, `profile_dependencies_not_supported`, `external_provider_fetch_disabled`, `external_resource_mutation_disabled`, and `external_resource_source_not_allowed`. Other HTTP failures use their documented domain code or an `http_<status>` fallback. Error text and details must not disclose secrets or absolute paths.

Legacy `/sources/import` and `/sources/imports/{source_id}` routes remain for compatibility. Prefer `/transfers/sources` and its path-free status route for external clients. External JSON response projection redacts server paths from legacy responses.

## Persistence and lifecycle

State contains `jobs.sqlite3`, source imports, profiles, pronunciation assets, projects, and outputs. Source and profile IDs persist across server restarts while their managed data remains present. Unclaimed source imports are eligible for cleanup after the configured retention period at startup. Claiming an import through preflight or job submission prevents that automatic cleanup. Explicit source deletion is rejected while a queued or nonterminal job references the import.

Profiles have no delete endpoint or automatic garbage collection. Completed artifacts are addressed through their job record. Terminal job records are pruned oldest-first after the configured cap; the corresponding artifact ID is then unavailable even if output bytes remain on disk. Output-file cleanup and artifact retention are not yet a complete lifecycle policy. Queued jobs resume in FIFO order after restart. Jobs interrupted while preparing or running become failed with `job_interrupted_by_restart` and can be retried through the normal preflight path.

External mode stores a persistent instance-owner identity for managed pronunciation assets, so token rotation does not change asset ownership. This does not resolve asset cleanup while jobs or profiles reference assets.

## Threat model and release blockers

The bearer-token holder is a trusted single operator. Uploads and request fields are untrusted. Readio parsers, archive readers, and engine providers process attacker-controlled content; authentication and byte limits do not sandbox them. Host administrators are trusted. Arbitrary code execution by installed providers is outside the API authentication boundary.

Before external exposure or API v1 freeze, all of the following must be verified:

1. Complete portable voice-profile dependency transfer and the client contract. Core now discovers local reference and prepared-voice dependencies. The server rejects profiles that contain them with `profile_dependencies_not_supported` until upload, digest validation, safe storage, download/reconstruction, and client support are implemented.
2. Request-time and worker-start checks confine path references to configured roots, including queued jobs and resolved document outputs. Source-import deletion is synchronized with in-process status, preflight, registration, and retry operations. Race-safe confinement for arbitrary writes, renames, and deletion, including host filesystem mutation, remains unverified.
3. External catalog searches and refreshes must stay disabled until a provider allowlist and egress policy are verified. The current external mode requires offline catalog, voice-profile creation, audiobook, and speech synthesis requests, disables install/update operations, rejects custom model sources, and disallows network-enabled NLP model selection. This does not yet sandbox installed providers or prove that every provider honors offline mode.
4. Complete storage controls beyond the aggregate source and profile/pronunciation payload caps. Other state, output/artifact storage, temporary-file cleanup, and output/artifact retention remain unbounded or unverified. ZIP-based source archives have structural expansion limits, but parser CPU/time, non-ZIP parser resource use, request timeouts, and worker resource limits remain unverified.
5. Verify source-ID deletion against real worker startup, cancellation and retry lifecycles, plus profile/artifact references with the real application services.
6. Build and run CPU and CUDA images with a working Docker daemon; run the application as non-root with minimal mounts and resource limits.
7. Complete Desktop/Tauri client integration and reconcile the client contract. The Desktop checkout has unrelated pre-existing changes and was not modified as part of this work.
8. Verify a real TLS reverse proxy, forwarded-header trust, allowed-host behavior, and external HTTPS behavior.
9. Run the default fast suite (`pytest -q`) and the subprocess/runtime suite separately (`pytest -o addopts='' -m integration -q`), then run formatting, compile, contract, and release-gate checks on the final state. Do not treat historical test counts as evidence for later edits.

Docker daemon access, GPU validation, real TLS-proxy integration, and a real Desktop runtime remain unavailable or unverified. Keep external exposure and API freeze blocked until evidence exists for every mandatory gate. No publication, push, merge, or license change is authorized by this contract.
