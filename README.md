# TTSForge Server

The `ttsforge-server` distribution contains the HTTP API used by TTSForge Studio and other clients. It is an optional addon to TTSForge core, not a browser UI.

Install it in the same Python environment as TTSForge:

```bash
python -m pip install ttsforge-server
```

Start the foreground server on loopback with an operator-provided token:

```bash
export TTSFORGE_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
ttsforge-server start --port 8765
```

The module entry point is also available:

```bash
python -m ttsforge_server start --port 8765
```
Run bounded, read-only diagnostics with `ttsforge-server status` and `ttsforge-server doctor`. The integrated forms are `ttsforge server status` and `ttsforge server doctor`; see [`docs/server.md`](docs/server.md) for options and exit codes.


The API preserves the v1 interface and existing managed-local state layout. `/api/v1/health` and `/openapi.json` contract metadata are public; other `/api/v1` routes require a bearer token. Keep the service on loopback for local use. The managed-local launcher rejects non-loopback hosts. External mode is available only for staged development and is not approved for network exposure or API v1 freeze. See the [external deployment contract](docs/external-deployment-contract.md) for its current limitations and release gates.

See [`docs/server.md`](docs/server.md) for server operation details and [`docs/api/openapi-v1.json`](docs/api/openapi-v1.json) for the checked-in API schema.
