# TTSForge server extraction reconnaissance

Scope source: `ttsforge_server_implementation.md`. This report records the local checkout state and baseline before production source changes. The destination checkout currently contains user-provided briefs and ledger state; they are not implementation changes.

## Repository and environment inventory

| Repository | Branch / HEAD | Working tree at reconnaissance | Runtime and packaging | CI |
| --- | --- | --- | --- | --- |
| Destination `ttsforge-server` | `main`, `f18b3038570079e2b88af83f5c00055e4638c8201026b834329274c8f08fd29e` | untracked `.ledger/`, old brief, new brief and Windows zone files; no tracked source edits | only README, Apache-2.0 LICENSE and `.gitignore` tracked; no package version or build backend yet | none |
| Core `ttsforge` | `main`, `353de1cb28990a833bba6d6327e021b30bc1ebc7` | staged modifications only in releaseledger event and release record; core source files clean | installed/source version `0.5.5`; Python `>=3.10`; setuptools and setuptools-scm | Python 3.10–3.13 on Ubuntu, macOS and Windows |
| Reference addon `ttsforge-library` | `main`, `92a0cd7a8cf1e081173dd944d34d10c74ab71110baa087e522f5756a053a30ca` | pre-existing README, tests, CLI, plugin and service changes plus an untracked implementation brief | Python `>=3.10`; setuptools/setuptools-scm; distribution version is dynamic | Python 3.10 and 3.13 on Ubuntu, macOS and Windows; build and isolated-wheel smoke test |
| Desktop consumer `ttsforge-desktop` | `main`, `f4ca0c5fa40972b3df2670685595e1aac1645702` | pre-existing edits across README, API contract/schema, runtime manifest, Svelte/client code and tests, plus a new component | runtime manifest pins Python 3.13, core 0.5.3 with `desktop` extra, API v1 | Vitest and platform builds; desktop worktree is not clean |

Do not overwrite or fold in any of the listed unrelated worktree changes. A search under `/home/nahrstaedt/src` did not find the referenced desktop/core implementation briefs. A broader `/home/nahrstaedt` search timed out, so global absence is not established.

The local Docker CLI and Compose plugin are present. `docker info` cannot access `/var/run/docker.sock` (permission denied), so container build and run verification is unavailable in this environment unless access changes.

## Baseline checks

Commands were run through Taskledger implementation command wrappers from the destination checkout, before source edits:

| Check | Result |
| --- | --- |
| Core server-specific suite: 18 `tests/test_server_*.py` files | `144 passed, 1 skipped` |
| Full core suite: `python -m pytest -q ../ttsforge/tests` | `634 passed, 2 skipped` |
| Library suite: `python -m pytest -q ../ttsforge-library/tests` | `169 passed` |
| Desktop suite: `npm test --prefix ../ttsforge-desktop` | `99 passed` across 15 files |
| Live generated API schema | API version 1, 63 operations over 58 paths; generated schema equals the core `docs/api/openapi-v1.json` parsed JSON |
| Temporary SQLite state created by current server | `jobs.sqlite3`, `user_version=0`; tables `jobs`, `job_queue_sequence`, `job_events` |

Taskledger command evidence: `check-0001` server tests, `check-0002` full core suite, `check-0003` library suite, `check-0004` live schema/state probe, `check-0005` desktop suite, `check-0006` static import inventory, and `check-0008` route inventory. `check-0007` was a malformed diagnostic probe and was corrected by `check-0008`; it made no project changes.

## Existing package and import boundary

Core's existing addon host is `ttsforge.addons`, entry-point group `ttsforge.addons`, API version 1, with `load_addon(command)` returning an `AddonRegistration`. `ttsforge-library` is registered as `library = "ttsforge_library.plugin:register"`. Core's CLI has an existing library dispatch path. Server registration should use the current API version value and loader validation, not a second registry.

The current production HTTP package is `ttsforge/server/` (17 Python files). Its 18 server-specific test files are in core `tests/`. HTTP modules use core application services/errors/models/events/serialization and `ttsforge.readio_backend`; internal server imports are package-local. HTTP request and response models live in the server package, separate from core application dataclasses. Runtime third-party imports are FastAPI, Starlette, Pydantic and `python-multipart`; the launcher lazily imports Uvicorn and the app. Runtime metadata checks use `importlib.metadata`.

Important subprocess distinction: `ttsforge/server/jobs.py` starts the HTTP job worker with `python -m ttsforge.server.worker`; that HTTP worker module imports server request models and must move with the HTTP package. The separate JSONL protocol worker `ttsforge/worker/server.py` is core-owned and must remain there. Worker protocol stdout/stderr separation and process cancellation are covered by existing tests.

The full line-level import inventory is recorded in `check-0006`. Dynamic/indirect references found include launcher lazy imports, the worker's lazy service factory, `JobManager`'s module string, tests which launch or patch `ttsforge.server.*`, and the desktop runtime package probe. No packaged HTTP data assets were found in `ttsforge/server`; API schema and server docs are currently in core `docs/`.

## Compatibility consumers

The available desktop checkout is a real consumer, not an absent repository:

- `src-tauri/src/backend.rs` launches `python -m ttsforge.server --host 127.0.0.1 --port 0 --token ... --state-dir ...` and parses a `server.ready` JSON record. It requires the host to be `127.0.0.1`, a nonzero actual port, API major 1, then probes authenticated system/runtime operations.
- `src-tauri/src/packages.rs` probes `import ttsforge.server.app` in its managed runtime.
- The current desktop manifest pins core 0.5.3; local core source/version is 0.5.5. The modified desktop API schema has the same 58 path keys as core's live schema, but paths/components differ semantically. The generated core schema currently has 63 operations. Review the semantic diff and version skew before changing either consumer contract; do not overwrite the dirty desktop schema.
- Existing core tests invoke `python -m ttsforge.server`, patch `ttsforge.server.*`, and exercise HTTP app and worker modules. Those tests are migration inputs, not evidence that the new package is already installed.

## API, state and security baseline

The exact current route/method/request/response contract is the generated core schema (`docs/api/openapi-v1.json`); its raw-file SHA-256 is `d083363a9d536ee13f0a72876ba7f4e591c2eebfaf19c2bcaa814fe5374b6385`. Canonical JSON SHA-256 of the live schema is `c3baea6555df207948d4c5612ba74a153ed219ff332382358f09ed92d12fffa1`. The schema has 63 operations. The live route inventory, including method, path, operation ID, bearer/public classification, body presence and response codes, is preserved in Taskledger check `check-0008`.

All `/api/v1` routes use bearer auth except public `GET /api/v1/health`. Existing CORS includes the three explicit Tauri origins (`tauri://localhost`, `https://tauri.localhost`, `http://tauri.localhost`) plus explicitly supplied browser origins. Local startup accepts only loopback hosts, defaults to `127.0.0.1:8765`, supports port 0, requires a token from `--token` or `TTSFORGE_TOKEN`, accepts repeated `--allow-origin`, and emits the readiness JSON only after Uvicorn startup. Existing state defaults to `~/.local/state/ttsforge` and includes `imports/`, `pronunciation-assets/`, `jobs.sqlite3`, `projects/` and `outputs/`. App construction currently creates the state/import directory and database, so doctor must not instantiate the app.

Path-bearing endpoints and response fields are widespread (source/document inspection, profiles, speech inventory, projects, previews, setup and jobs). Existing `/sources/import` is multipart and already returns a UUID source ID, but its response also contains a server-local path. Portable mode must use IDs and authenticated downloads without exposing or trusting arbitrary client paths. Existing upload bounds, filename handling, path containment, cleanup, and G2Lex asset IDs are part of the baseline and should be reused rather than bypassed.

## Licensing and release notes

Core is MIT licensed; destination and library carry Apache-2.0 licenses. Preserve the MIT copyright/license for extracted core-derived code in a clearly scoped third-party notice. Do not change the destination LICENSE or claim the copied implementation is newly Apache-licensed. Exact server/core version pairs and release order remain unverified until packaging and wheel checks; nothing is published by this task.


## Extraction progress

The mechanical extraction for Taskledger todo-0003 copied the HTTP package and its tests from core HEAD `353de1cb28990a833bba6d6327e021b30bc1ebc7` into `ttsforge_server/`, with the 63-operation OpenAPI schema and server documentation moved into this checkout. Core-bound imports now target `ttsforge.application` and `ttsforge.readio_backend`; local server imports remain relative, and the HTTP worker subprocess now targets `python -m ttsforge_server.worker`. The separate core JSONL worker was not copied or modified.

The copied server test files passed 144 tests with one existing skip when run by file. The result matches the pre-extraction core server suite baseline. Package and addon registration work is in progress; no package has been published. The extracted MIT-derived source is scoped in `THIRD_PARTY_NOTICES.md`; the destination Apache-2.0 `LICENSE` remains unchanged.
