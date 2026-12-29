# CPU server image

`Dockerfile.cpu` builds a non-root HTTP server image from a staged `ttsforge` and
`ttsforge-server` wheel pair. It does not build either wheel from the checkout.
The server wheel's dependency metadata is checked against the staged core wheel
with `pip check`; the core wheel must satisfy the server's declared version
range.

Stage compatible wheels into `dist/`, then build with their exact filenames:

```sh
docker buildx build \
  --file images/Dockerfile.cpu \
  --build-arg TTSFORGE_CORE_WHEEL=<core-wheel-filename> \
  --build-arg TTSFORGE_SERVER_WHEEL=<server-wheel-filename> \
  --tag ttsforge-server:cpu \
  .
```

The runtime dependency pins are in `requirements-cpu.lock`. Regenerate them with
`uv==0.11.21` for Python 3.13 and Linux amd64. The staged core and server wheels
are installed separately and are not listed in that lock file.

## Runtime and data

The image runs as UID/GID `10001:10001` and includes `ffmpeg` and `ffprobe`.
It starts the server in external mode on container port 8765. Startup still
fails closed unless the operator supplies `TTSFORGE_TOKEN_FILE`,
`TTSFORGE_ALLOWED_ORIGINS`, `TTSFORGE_ALLOWED_HOSTS`, and
`TTSFORGE_TRUSTED_PROXIES`. The configured allowed root is `/data`; arbitrary
server-path references remain disabled unless explicitly enabled.

| Container path | Purpose | Required persistence |
| --- | --- | --- |
| `/data/state` | SQLite state, imports, profiles, and server-managed assets | Yes |
| `/data/models` | Shared model/cache location for configured providers | Usually |
| `/data/projects` | Operator-authorized project inputs | If used |
| `/data/output` | Operator-authorized outputs | If used |
| `/data/tmp` | Temporary processing files | No |

The image creates `/data` and the writable data directories for UID/GID 10001.
`/data/state` is created mode `0700` because external mode rejects a state
folder accessible to group or world. Empty named volumes inherit these image
permissions. Bind mounts must be writable by UID/GID 10001, and the mounted
state directory must remain mode `0700`. Do not share one SQLite state root
between server processes. Provider-specific cache paths beyond `XDG_CACHE_HOME`
and `HF_HOME` have not all been verified.

At this checkout, dependency resolution found only `ttsforge` versions through 0.5.5,
while the server wheel requires `ttsforge>=0.5.6,<0.6`. Stage a coordinated
compatible core wheel before building. Do not lower the server requirement to make
the image resolve.

The Docker daemon is unavailable in the current environment, so this image has
not been built or run here. Real CPU synthesis, document conversion, volume
persistence, and graceful shutdown remain required container release checks.
