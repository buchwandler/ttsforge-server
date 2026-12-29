# External deployment threat model and portable API contract

**Status:** Approved for staged implementation under plan-v2. External deployment remains blocked until portable transfers, operation-level path confinement, resource and provider restrictions, containers, client integration, and release gates are complete.

## Decision boundary

This contract follows the accepted extraction plan. Managed-local remains the default and keeps its current loopback, token, path, readiness, route, state, and worker behavior. External mode is an explicit deployment mode in the same server wheel and uses the same application services and job manager. It is for one trusted operator, not tenant isolation or untrusted public access.

The local TTSForge Desktop checkout exists and is a relevant consumer, but it contains pre-existing changes and was not modified for this contract. Its current API contract describes a managed-local child process, ephemeral loopback port, per-process token, and path-based project operations. The named `ttsforge_desktop_implementation.md` and `ttsforge_core_implementation.md` briefs were not found in the targeted home-directory search. Review against those owners' plans is therefore outstanding. This contract must be reconciled with the current Desktop contract before external client work.

## Current trust boundary and behavior

- Every `/api/v1` operation except `GET /api/v1/health` requires a bearer token. Comparison uses `hmac.compare_digest`. `GET /openapi.json` is public contract metadata.
- Managed-local binds to loopback, defaults to `127.0.0.1:8765`, accepts port `0`, and emits the existing `server.ready` JSON only after startup. The launcher rejects non-loopback hosts.
- CORS accepts same-origin requests, three existing Tauri origins, and explicit additional origins. Wildcard origins are rejected and credentialed CORS is disabled. CORS is not authentication.
- App construction creates the state directory and SQLite database. Diagnostics must not construct the app. Existing state includes `jobs.sqlite3`, imports, pronunciation assets, projects, and outputs.
- Source uploads are streamed in 1 MiB chunks with a 2 GiB default limit. An import receives a UUID, safe filename, SHA-256 metadata, and a 30-day default retention period while unclaimed. Claimed imports are retained. The existing status and upload response models expose a local `path`.
- G2Lex uploads return an opaque asset ID, sanitized filename, and digest. External mode stores a persistent instance-owner identity under state and adopts existing valid asset metadata, so bearer-token rotation does not change asset ownership. The identity file is created with owner-only permissions and rejected if invalid or linked.
- The job manager defaults to one active worker, retains at most 100 terminal jobs, and bounds event history to 1,000 records. There is no aggregate disk quota or external request-rate limit in the current API.

## Path-bearing API inventory

The following inventory is grouped by behavior. It is not a request to expose any current host path to an external client.

| Surface | Current path-bearing behavior | External-mode rule |
| --- | --- | --- |
| Sources | `POST /sources/inspect` reads request `path`. `POST /sources/import` uploads bytes but returns a local path. `GET` and `DELETE /sources/imports/{source_id}` use IDs, while the status response includes a local path. | Accept uploaded bytes and source IDs. Reject client filesystem paths. Return path-free metadata and provide authorized content download by ID. Do not delete an import while an active or queued job references it. |
| Documents | `/documents/inspect`, `/documents/voice-requirements`, and `/documents/preflight` accept `path`, `source`, `profile`, `bundle`, or `output` strings. | Resolve only server-managed source/profile IDs. Do not interpret client strings as server paths. Enforce upload and parser limits. |
| Voice and speech profiles | Profile inspection, creation, inventory, and save operations accept or return profile, source, and output paths. | Use validated uploaded profile IDs or server-created profiles. Keep profile bytes inside the configured profile root and return stable IDs. |
| Audiobook setup and jobs | Setup, preflight, job submission, narration, preview, project, metadata, chapter, QC, and library operations accept project/source/output/root paths. Job and workflow responses can include project, workspace, and output paths. | Use project, source, profile, and artifact IDs. The server chooses output locations. External response projections and errors must not contain absolute paths. |
| Speech profile discovery | `/resources/speech-profiles` accepts a directory and returns profile paths; profile inspection accepts a path. | Reject directory scanning by client path. Expose only server-managed profile IDs and safe metadata. |
| Pronunciation catalogs | Lexicon inspection accepts a selector; profile payloads may contain legacy G2Lex paths as well as `asset_id`. | External requests accept managed asset IDs only. Review selectors and provider behavior to prevent path and URL interpretation. |
| Resource operations | Model operations accept `source` in addition to engine/target data. Catalog discovery can contact provider integrations. | Never fetch arbitrary client-supplied URLs or install arbitrary packages. Restrict model sources and provider egress to reviewed registries and operator-controlled configuration. |
| Other path outputs | Runtime, profile, setup, project, preflight, job, and resource response models can include `path`, `project`, `workspace`, `output`, or nested path strings. Some error messages include paths. | Redact paths centrally and test nested response and error payloads. External responses use IDs and safe display names only. |

## Threat model

### Protected assets

Bearer credentials, imported source and profile bytes, G2Lex assets, job records and events, project metadata, rendered outputs, provider caches, host filesystem contents outside configured roots, and operational availability.

### Adversaries and assumptions

The external API may receive requests from a hostile network peer, a compromised client, or a malicious browser page. Upload contents and request fields are untrusted. A holder of the bearer token has full single-operator authority. The design does not isolate multiple people sharing one token. Host administrators and the operator are trusted; arbitrary code execution by an installed provider is outside the API authentication boundary and requires separate packaging and sandbox review.

### Required controls

1. **Explicit mode and bind safety.** Default to managed-local. External mode must be explicitly selected and must fail closed on missing or invalid required configuration. A container may bind internally to `0.0.0.0`; published ports remain loopback-only by default. A host flag alone must never enable external mode.
2. **Credentials.** External mode requires a high-entropy operator secret supplied by a read-only secret file or Docker secret. Do not accept a raw token on the command line in external mode. Never include secret values in readiness, logs, health responses, errors, image layers, or diagnostics. Keep constant-time bearer comparison. Document rotation and preserve asset ownership across rotation.
3. **Transport and proxy trust.** Require HTTPS for non-loopback clients through a documented TLS reverse proxy or native TLS. Trust forwarded scheme and client-address headers only from configured proxy addresses. Validate the ordinary `Host` header against an explicit allowlist. Do not infer trust from Docker or private-network source addresses.
4. **Origins.** Require explicit origin policy, reject wildcard origins, and do not treat CORS as authorization. The current built-in Tauri origins must not silently become external defaults.
5. **Filesystem confinement.** Client paths are not server paths in external mode. Resolve IDs to server-managed roots. Enforce containment at the actual open, write, rename, and delete operation, not only with an earlier `resolve()` check. Reject traversal, symlink escapes, absolute path injection, unsafe archives, and race-prone path substitutions. Use non-root execution and mount only the state, project, output, cache, and temporary roots needed by the process.
6. **Uploads and downloads.** Enforce per-file byte limits while streaming, aggregate quotas, bounded concurrent uploads/jobs, parser and archive expansion limits, timeouts, and temporary-file cleanup. Download only an authorized ID that resolves to a registered artifact. Sanitize `Content-Disposition` filenames and choose content types from validated file formats. Do not expose arbitrary path reads or directory listing.
7. **Provider and network controls.** Do not expose shell, pip, arbitrary provider installation, arbitrary model URLs, or user-controlled fetches. Restrict provider source selection and outbound network access. Review all provider operations that can download or install resources.
8. **State and lifecycle.** Keep one server process per SQLite state root. Persist ID mappings and job references so restart does not invalidate promised source, profile, project, or artifact IDs. Cleanup must not remove data referenced by queued or active work. Preserve existing job IDs, cursors, structured errors, and worker cancellation semantics.
9. **Information disclosure.** Health stays minimal. External status, capabilities, metadata, and error responses must not reveal absolute paths, secret values, proxy topology, or environment contents. Test nested objects and provider error text, not only top-level fields.

### Known residual risks

- Readio document and archive parsers and engine providers process attacker-controlled content. API limits alone do not provide a sandbox. Container privileges, CPU/memory limits, disk quotas, and worker cleanup remain required.
- External mode persists an instance-owner identity in state and adopts existing valid G2Lex asset metadata, preserving asset access across bearer-token rotation. The remaining asset lifecycle concern is deletion or cleanup while jobs still reference data.
- Current source deletion and source cleanup semantics need an active-job reference check before portable deletion is enabled.
- Provider egress, model cache roots, archive expansion limits, aggregate quotas, and retention for artifacts are not established by the current API.

## Proposed portable API contract

This is a proposal for the same v1 server and shared domain operations. It does not create a second rendering backend. Exact response schemas and route names require review against the Desktop and core consumers before implementation.

### Modes and configuration

- `managed-local` remains the default, with existing flags, environment, readiness, routes, and path semantics unchanged.
- `external` is an explicit opt-in. It requires a secret file, explicit allowed-origin policy, configured allowed roots, an external host allowlist, trusted-proxy CIDRs, and an absolute state directory inside an allowed root. Missing or invalid settings prevent startup.
- Non-secret precedence is command-line override, then environment, then the documented default. There is no configuration-file interface.
- External mode rejects a raw bearer token. `--token-file` or `TTSFORGE_TOKEN_FILE` points to a regular, non-group/world-writable file. Tokens must be 32 to 4096 non-whitespace UTF-8 bytes.
- Implemented option and environment names are `--mode` / `TTSFORGE_MODE`, `--host` / `TTSFORGE_HOST`, `--port` / `TTSFORGE_PORT`, `--token-file` / `TTSFORGE_TOKEN_FILE`, `--state-dir` / `TTSFORGE_STATE_DIR`, repeated `--allow-origin` / comma-separated `TTSFORGE_ALLOWED_ORIGINS`, repeated `--allowed-host` / comma-separated `TTSFORGE_ALLOWED_HOSTS`, repeated `--trusted-proxy` / comma-separated `TTSFORGE_TRUSTED_PROXIES`, and repeated `--allowed-root` / path-separated `TTSFORGE_ALLOWED_ROOTS`.
- External mode requires a fixed nonzero port. It trusts forwarded scheme and client-address headers only from configured proxy CIDRs, rejects non-HTTPS requests except loopback health probes, and does not inherit the built-in Tauri origin list.
- These settings establish startup and transport boundaries only. They do not yet confine current path-bearing operations or make external deployment safe.

### IDs and operations

- Use opaque, stable server-generated IDs for sources, profiles, projects, G2Lex assets, jobs, and downloadable artifacts. IDs are references, not authorization. Every operation still requires the bearer token.
- Reuse the current source upload and G2Lex storage implementations where safe. Add path-free transfer metadata and authenticated content-download operations. Add profile upload and profile ID resolution for document, speech, and voice profiles. Do not expose the physical storage root.
- Existing managed-local path requests and responses remain unchanged. In external mode, existing path-bearing operations reject host paths and use explicit ID references in additive request fields. The server generates output paths. Path-bearing response fields require an external-safe projection with IDs and no absolute paths; the exact v1 schema treatment must be reviewed before implementation.
- Add an artifact registry or equivalent persistent mapping from opaque artifact IDs to files produced by jobs. Successful job responses expose artifact IDs; content retrieval is an authenticated stream with safe filename and content type. Do not authorize a download from a client-supplied path. Previews may remain streamed responses if they do not persist an artifact.
- Keep existing job polling, event cursor, cancellation, and retry semantics. A source or profile cannot be deleted while referenced by queued or active jobs. Artifact and profile retention/deletion semantics need an explicit policy.
- `/api/v1/system/capabilities` should add mode, path-reference behavior, transfer capabilities, and effective limits. It must not report host roots. Managed-local capability values remain backward compatible.

### Candidate transfer operations

These names are working proposals only and should be reconciled with the Desktop client before implementation:

| Operation | Purpose |
| --- | --- |
| `POST /api/v1/transfers/sources` | Stream a source upload and return stable source ID, safe filename, size, digest, and retention state without a host path. |
| `GET /api/v1/transfers/sources/{source_id}` | Return safe source metadata by ID. |
| `GET /api/v1/transfers/sources/{source_id}/content` | Authenticated source download by ID. |
| `POST /api/v1/transfers/profiles` | Upload and validate a voice or speech profile into managed storage, returning a stable profile ID. |
| `GET /api/v1/transfers/profiles/{profile_id}` | Return safe profile metadata. |
| `GET /api/v1/transfers/profiles/{profile_id}/content` | Authenticated profile download by ID. |
| `GET /api/v1/artifacts/{artifact_id}` | Return safe artifact metadata. |
| `GET /api/v1/artifacts/{artifact_id}/content` | Authenticated output download by ID. |
| `GET /api/v1/catalog/g2lex-files/{asset_id}/content` | Optional round-trip download for an already managed G2Lex asset, subject to the stable instance-owner policy. |

The transfer handlers must call the same storage and validation helpers as the existing managed-local routes. These operations must not become a parallel rendering implementation.

### Limits and errors

- Preserve the current source upload limit of 2 GiB and G2Lex limit of 16 MiB unless a separately reviewed compatibility change is approved. Report effective limits through capabilities.
- Select and test explicit limits for profile uploads, total stored bytes, per-operator disk quota, concurrent uploads/jobs, parser/archive expansion, request duration, and output retention before external deployment is enabled. Current absence of those limits is a release blocker, not an implied unlimited allowance.
- New failures use the existing structured error envelope and stable codes for invalid references, disallowed local paths, size/quota limits, missing artifacts, and active-job conflicts. Error details never echo absolute paths or secrets.

## Contract review checklist

Before release, confirm the following deployment and client decisions:

- Mode and configuration precedence, option names, token-file handling, minimum secret policy, origin policy, host allowlist, trusted proxy CIDRs, and TLS deployment boundary.
- Project-ID creation and mapping, profile types and validation, source lifecycle, artifact registration, delete/retention semantics, and token rotation behavior for existing assets.
- Additive request and response schema changes, including how path fields are represented in external mode while preserving managed-local behavior.
- Profile, upload, aggregate disk, archive expansion, concurrency, timeout, and artifact retention defaults.
- Provider allowlist and outbound network policy, cache roots, and whether external mode may initiate model downloads.
- Compatibility with the current Desktop API contract and the missing core/Desktop implementation briefs, when available.

The external-deployment contract was approved for staged implementation under plan-v2. It does not authorize public exposure or release until the path, transfer, provider, quota, container, client-integration, and acceptance gates pass.
