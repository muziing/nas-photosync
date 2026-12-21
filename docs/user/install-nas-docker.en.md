# Run on a NAS with Docker

> Document type: installation guide
> Status: current (verified on fnOS, 2026-12-14)
> Platforms: Docker-capable NAS (fnOS / Synology / QNAP, etc.)
> Last updated: 2026-12-20

This page covers a USB card reader attached to the NAS and NAS PhotoSync
running in a container. The container reads the card and writes to NAS-local
photo and ledger directories with `backend: local`; SSH is not required.

---

## 1. Scope and limitations

Suitable when:

- the NAS auto-mounts USB storage to a directory;
- that directory can be bind-mounted read-only into the container;
- photo and ledger directories live on persistent NAS storage and can be
  bind-mounted or stored in named volumes;
- the image is built once and reused: the NAS only pulls or imports it, and the
  running container needs no outbound network.

Limitations:

- the container does not mount or eject cards and does not run udev;
- do not run `sudo`, `udisksctl`, or `umount` inside the container;
- block-device identity may be unavailable in the container, so fast-skip may
  fall back to full hashing;
- the default image uses the base install (without the `httpx` extra needed by
  WebDAV) and supports `backend: local` and `sftp`; using native `backend: webdav`
  inside the container requires building an image with
  `--build-arg WITH_WEBDAV=1` (no official `-webdav` tag is published), and
  `backend: local` remains preferred when the container runs on the NAS itself;
  native SMB/FTP backends are not provided;
- the card is never formatted, erased, or automatically ejected.

Verified environment: fnOS (Debian 12), Docker 28.5.2, Compose v2.40.3,
x86_64, exfat card. Other NAS vendors and ARM are not yet verified; see
[`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.md)
and [`../dev/test-plans/nas-docker-test-plan.md`](../dev/test-plans/nas-docker-test-plan.md).

---

## 2. Directories and permissions

Example layout:

| Purpose | Host path | Container path |
|---|---|---|
| Config | `./config` | `/config` (read-only) |
| State | `./state` | `/state` |
| Cache | `./cache` | `/cache` |
| Photos | `/volume1/Photos` | `/photos` |
| Ledger | `/volume1/.nas-photosync/ledger` | `/ledger` |
| USB root | `/volumeUSB1` | `/cards` (read-only) |
| udev database | `/run/udev` | `/run/udev` (read-only) |

The container runs as `1000:1000` by default. Override `user:` in Compose or
build with matching `PUID`/`PGID` values.

The example Compose file enables runtime hardening: the container root
filesystem is read-only (`read_only: true`), all Linux capabilities are dropped
(`cap_drop: ["ALL"]`), the container is limited to 256 processes
(`pids_limit: 256`, reducing fork-bomb or runaway-process risk), and
`no-new-privileges:true` is set. The program directory `/app` is not writable,
`/config` is mounted read-only, and only the mounted `/state`, `/cache`,
`/photos`, `/ledger`, and `/tmp` are writable. `/tmp` is a 64 MB tmpfs by
default (`noexec,nosuid,nodev,mode=1777`). If WebDAV import or verification
inside the container needs to stage a larger single file, increase the `tmpfs`
size in Compose or use a dedicated persistent volume. The single `watch`
process plus a few short-lived child processes fit easily within
`pids_limit: 256`; raise it only if your setup genuinely needs more.

Mounting `/run/udev` read-only lets `findmnt` inside the container read the
card's filesystem UUID. With a stable card identity, `fast-skip` can hit and a
re-inserted card syncs in seconds. Without it the identity degrades to
`unknown`, every insertion re-hashes everything (about 3 minutes for a 15 GB
card), and an equal amount of temporary data is written to `/cache`. If the
container still cannot read the UUID, set `source.card_id` to `"off"` to skip
the lookup explicitly (note that `off` also disables fast-skip).

Some NAS platforms (for example fnOS) gate external-storage access on
supplementary groups; if the container cannot read the card, add the matching
host group with `group_add`, for example `group_add: ["1000"]`. The parent
directory of external storage (such as `/vol00` on fnOS) must also be
**traversable** by the container user; `chmod 711 /vol00` grants traversal
without granting directory listing.

---

## 3. Generate the configuration

`/config` is mounted read-only inside the container, so the **interactive
configuration wizard is not available for container configuration**: you cannot
write to `/config` inside the container, and `--interactive --profile nas-docker`
is rejected with a message to generate the template on the NAS host.

On a machine with `nasphotosync` installed (or the NAS host; either PyPI or a
source checkout), generate the template:

```bash
nasphotosync config init --profile nas-docker
```

The `nas-docker` template already fixes the container paths `/photos`, `/ledger`,
`/state`, `/cache`, and `/cards`; edit the remaining fields as needed. See section
1.2 of [`configuration.en.md`](configuration.en.md) for the interactive wizard and
field validation, and section 15 of [`commands.en.md`](commands.en.md) for
template generation rules. Copy the result to the host's `config/config.yaml`,
edit it on the host as needed, and verify:

```yaml
config_version: 2

source:
  scan_roots: ["/cards"]
  discovery: fs
  eject: never
  card_id: auto
  watch:
    loop: true

destination:
  backend: local
  local:
    photos_dir: /photos
    ledger_dir: /ledger

state:
  dir: /state

cache:
  dir: /cache

logging:
  file: ""

feedback:
  sound:
    mode: "off"
  notifications:
    mode: "off"
```

`discovery: fs` avoids relying on `lsblk` inside the container. `eject: never`
prevents any unmount attempt. `logging.file: ""` logs to stdout/stderr only.
`feedback` turns off sound and notifications (no desktop environment; see
[`notifications.en.md`](notifications.en.md) for full behavior).

---

## 4. Get the image and start the container

The image only needs to be built once: the NAS never builds it, and the running
container needs no network access (Python, the venv, and all dependencies are
baked into the image). There are three ways to get the image onto the NAS.

### 4.1 Pull from GHCR (recommended)

```bash
cp docker/compose.example.yaml docker/compose.yaml
# edit NAS paths and UID/GID in docker/compose.yaml
docker compose -f docker/compose.yaml up -d
```

GHCR publishes `:<version>`, `:<major>.<minor>`, and `:latest` for stable
releases; prereleases (for example `0.9.0rc1`) only publish an explicit
`:<version>` prerelease tag and never move `:latest`. `latest` tracks stable
releases only; pin `image` or `NAS_PHOTOSYNC_IMAGE` to a specific version tag
for reproducible deployments.

If `ghcr.io` is unreachable, pull through a mirror and re-tag it (the tag must
match the `image` in your compose file):

```bash
docker pull ghcr.m.daocloud.io/muziing/nas-photosync:latest
docker tag ghcr.m.daocloud.io/muziing/nas-photosync:latest \
  ghcr.io/muziing/nas-photosync:latest
```

### 4.2 Build from source

```bash
docker build -t nas-photosync:local .
NAS_PHOTOSYNC_IMAGE=nas-photosync:local \
  docker compose -f docker/compose.yaml up -d
```

To change the default user inside the image, add
`--build-arg PUID=... --build-arg PGID=...` at build time.

### 4.3 Optional: native WebDAV inside the container

When the container runs on the NAS itself, prefer `backend: local`. Consider
this path only when the container runs on another host or cannot conveniently
bind-mount the target photo/ledger directories. No official `-webdav` image tag
is published; build it yourself:

```bash
docker build --build-arg WITH_WEBDAV=1 \
  -t nas-photosync:0.7.0-local-webdav .

NAS_PHOTOSYNC_IMAGE=nas-photosync:0.7.0-local-webdav \
  docker compose -f docker/compose.yaml up -d
```

Configuration and mount notes:

- on a machine with `nasphotosync` installed, run
  `nasphotosync config init --profile client-webdav` to generate a template (it
  only sets the backend to `webdav` and leaves the URL, username, password file,
  photo root, and ledger root blank); fill them in on the host and place the
  file at `config/config.yaml`; do not rely on running the interactive wizard
  against the read-only `/config` inside the container;
- put the password file at host `config/webdav.pass` (container path
  `/config/webdav.pass`), run `chmod 600` on the host, and never put the
  password in YAML; make sure the container UID can read it; set
  `destination.webdav.password_file` to `/config/webdav.pass`;
- put a self-signed CA for `ca_file` under `config/` as well and use the
  container path `/config/<ca-file-name>`;
- set `destination.webdav.url` to the NAS LAN address; do not use `127.0.0.1`,
  which points to the container itself;
- the WebDAV backend does not use `/photos` or `/ledger` target directories,
  but `/config`, `/state`, `/cache`, and read-only `/cards` are still required;
  `/config` can stay read-only;
- check inside the container before syncing:

  ```bash
  docker exec nas-photosync nasphotosync --config /config/config.yaml \
    doctor --offline --json
  ```

  `webdav_extra`, `webdav_config`, and related checks should report ok;
- WebDAV has no remote shell, so `ledger import --from-nas` and
  `audit --hash --adopt` stream files to the client to compute hashes and
  metadata; expect extra download traffic and ensure `/tmp` (or the system
  temporary directory) can hold the largest single file; the example Compose
  file defaults `/tmp` to a 64 MB tmpfs, adjust it as described above;
- for offline distribution, run
  `scripts/export-image.sh -t nas-photosync:0.7.0-local-webdav`; the default
  output is `nas-photosync-0.7.0-local-webdav.tar.gz`.

### 4.4 Offline import (NAS has no network)

Export a compressed tarball on any machine that already has the image:

```bash
scripts/export-image.sh -t nas-photosync:0.7.0
# writes nas-photosync-0.7.0.tar.gz (about 190 MB)
```

Copy it to the NAS, load it, and start the container:

```bash
gunzip -c /tmp/nas-photosync-0.7.0.tar.gz | docker load
NAS_PHOTOSYNC_IMAGE=nas-photosync:0.7.0 \
  docker compose -f docker/compose.yaml up -d
```

Only image layers are transferred: `/config`, `/state`, the photo directory, and
the ledger directory must be prepared separately.

### 4.5 Run with docker run

```bash
docker run -d \
  --name nas-photosync \
  --restart unless-stopped \
  --read-only \
  --cap-drop ALL \
  --pids-limit 256 \
  --security-opt no-new-privileges:true \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777 \
  --user 1000:1000 \
  -e TZ=Asia/Shanghai \
  -v "$PWD/config:/config:ro" \
  -v "$PWD/state:/state" \
  -v "$PWD/cache:/cache" \
  -v /volume1/Photos:/photos \
  -v /volume1/.nas-photosync/ledger:/ledger \
  -v /volumeUSB1:/cards:ro,rslave \
  -v /run/udev:/run/udev:ro \
  ghcr.io/muziing/nas-photosync:latest
```

The default command is:

```text
nasphotosync watch --loop --config /config/config.yaml
```

`--loop` waits for card removal after each sync, then waits for the next card.
A card that stays inserted is not synced repeatedly.

### 4.6 Building with restricted network

The image defaults to base images pinned to upstream multi-architecture
digests:

```text
python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8
```

and does not depend on the BuildKit `docker/dockerfile` frontend image. If the
NAS or the build host cannot reach Docker Hub / ghcr.io directly, you have two
options:

1. **Configure a proxy for the Docker daemon** (recommended; covers `docker.io`,
   `ghcr.io`, and Compose builds):

   ```bash
   sudo mkdir -p /etc/systemd/system/docker.service.d
   sudo tee /etc/systemd/system/docker.service.d/http-proxy.conf >/dev/null <<'EOF'
   [Service]
   Environment="HTTP_PROXY=http://127.0.0.1:7890"
   Environment="HTTPS_PROXY=http://127.0.0.1:7890"
   Environment="NO_PROXY=localhost,127.0.0.1,::1"
   EOF
   sudo systemctl daemon-reload
   sudo systemctl restart docker
   ```

   `Environment=` changes require `systemctl restart docker`; `reload` does not
   re-read them. Confirm with `docker info` that `HTTP Proxy` / `HTTPS Proxy`
   are set.

2. **Keep the daemon unchanged and point the base images to a mirror** through
   build arguments:

   ```bash
   docker build \
     --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 \
     --build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 \
     -t nas-photosync:local .
   ```

   For Compose builds, put the same values into `build.args`. Keep the
   `@sha256:` digest when overriding the mirror; do not fall back to a mutable
   tag. If a mirror serves a different digest, verify it with
   `docker buildx imagetools inspect <image:tag>` before pinning.

Notes:

- `registry-mirrors` only affects `docker.io` and does not proxy `ghcr.io`;
- public mirrors are maintained by third parties and may change or rate-limit;
  the repository keeps upstream defaults and lets you override them;
- `apt-get` and `uv sync` inside the build container use the container's own
  network and are **not** affected by the daemon proxy. If they need a proxy,
  also pass `--network host` (the build container then shares the host loopback)
  or use the host gateway IP:

  ```bash
  docker build --network host \
    --build-arg HTTP_PROXY=http://127.0.0.1:7890 \
    --build-arg HTTPS_PROXY=http://127.0.0.1:7890 \
    -t nas-photosync:local .
  ```

---

## 5. USB hot-plug

Docker bind mounts do not propagate later host mount events by default. Options:

1. **Recommended**: bind the NAS USB parent directory (for example
   `/volumeUSB1`) read-only to `/cards` with `rslave` propagation;
2. start or restart a one-shot container after the host has mounted the card;
3. use a host udev/systemd rule to run `docker run --rm` per insertion.

Propagation support varies by NAS vendor and must be verified on the target
device. Do not use `--privileged` just for hot-plug.

---

## 6. State, ledger, and upgrades

- `/state` must be persistent: SQLite, manifest, ledger mirror, outbox,
  journal, and `host_id` live there;
- do not delete `/state/outbox`; it holds ledger events not yet pushed;
- the NAS ledger remains the source of truth; if `/state` is lost, the cache can
  be rebuilt from the ledger (see [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md)
  for semantics and recovery operations);
- the image ships `exiftool`, so you can run
  `nasphotosync --config /config/config.yaml ledger import --from-nas`
  inside the container to record existing NAS photos as `adopted` events;
- upgrading the image only needs a container restart (change the image tag as in
  section 4); configuration and state are not deleted automatically.

---

## 7. Health and logs

```bash
docker logs -f nas-photosync
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
docker exec nas-photosync nasphotosync status --json
```

The image includes a `HEALTHCHECK` running `doctor --offline`; configuration or
directory errors make `doctor` return 1 and mark the container unhealthy.

---

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| Card not visible | host mount exists; bind propagation is effective |
| Waiting for card forever | `source.scan_roots` points to the host mount parent |
| Full hash every time | is `/run/udev` mounted read-only? without it the card identity is `unknown` |
| Container cannot read the card | permissions on `/vol00` and parents; on fnOS add the `Administrators` group via `group_add` |
| Write failures | container UID/GID permissions on `/photos` and `/ledger` |
| Ledger push failures | `/state` is persistent; outbox is retained |
| Base image pull times out during build | configure a daemon proxy, or use `--build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim@sha256:...` to point at a mirror (keep the digest) |
| `ghcr.io` is unreachable | `--build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14@sha256:...`, or use a daemon proxy |
| `Read-only file system` inside the container | only mounted `/state`, `/cache`, `/photos`, `/ledger`, and `/tmp` are writable; verify those mounts and enlarge the `/tmp` tmpfs if needed |
| `latest` did not change after a prerelease | prereleases only publish an explicit prerelease tag and do not move `latest`; set `NAS_PHOTOSYNC_IMAGE=...:<version>` |
| Container unhealthy | inspect `doctor --offline --json` checks |
| `webdav_extra` error under a WebDAV config | are you using the default slim image? Use an image built with `WITH_WEBDAV=1` |
| WebDAV password-file permission error | host `config/webdav.pass` must be `600` and readable by the container UID |
| Cannot run `config init --interactive` in the container, or the profile is rejected | `/config` is read-only in the container and the wizard is not available there; generate the template on the NAS host with `config init --profile nas-docker` and edit host `config/config.yaml` |
| `ledger import --from-nas` / `audit --hash --adopt` is slow or runs out of temporary space under WebDAV | WebDAV has no remote shell and streams each file to a local temporary file; check network bandwidth and container `/tmp` tmpfs space, or use `local` / SSH |

For container issues see section 8 on this page; for general WebDAV
connection/TLS issues, empty required fields, upgrades, and PATH problems, see
[`troubleshooting.en.md`](troubleshooting.en.md).

---

## Next steps

- First install, interactive configuration, and first sync (non-container setups): [`quickstart.en.md`](quickstart.en.md)
- Configuration fields, interactive wizard, and WebDAV fields: [`configuration.en.md`](configuration.en.md) (sections 1.2 and 4.3)
- Commands, exit codes, and system integration: [`commands.en.md`](commands.en.md)
- Sound and notifications: [`notifications.en.md`](notifications.en.md)
- Ledger semantics and scheduled maintenance: [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md)
- Read-only diagnostics inside the container: `nasphotosync inspect`
- Full troubleshooting: [`troubleshooting.en.md`](troubleshooting.en.md)

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
