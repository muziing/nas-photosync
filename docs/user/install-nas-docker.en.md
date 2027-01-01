# Run on a NAS with Docker

> Document type: installation guide
> Status: current (verified on fnOS, 2026-12-14)
> Platforms: Docker-capable NAS (fnOS / Synology / QNAP, etc.)
> Last updated: 2027-01-01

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
  WebDAV, and without the optional `[timezone]` extension, so it uses the
  built-in fallback offset sources) and supports `backend: local` and `sftp`;
  GHCR also publishes an official Timezone variant with the `[timezone]`
  extension (tags suffixed with `-timezone`); using native `backend: webdav`
  inside the container requires building an image with `--build-arg
  WITH_WEBDAV=1`; the two build arguments can be combined for local builds; no
  official `-webdav` tag is published, and `backend: local` remains preferred
  when the container runs on the NAS itself; native SMB/FTP backends are not
  provided;
- the card is never formatted, erased, or automatically ejected.

Verified environment: fnOS (Debian 12), Docker 28.5.2, Compose v2.40.3,
x86_64, exfat card. Other NAS vendors and ARM are not yet verified; see
[`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.en.md)
and [`../dev/test-plans/nas-docker-test-plan.md`](../dev/test-plans/nas-docker-test-plan.en.md).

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
build with matching `PUID`/`PGID` values. On the NAS, inspect directory ownership
and the current user ID:

```bash
# Show owner and permissions of the photo and ledger directories; column 1 is UID:GID
stat -c '%u:%g %A %n' /volume1/Photos /volume1/.nas-photosync/ledger
# Show the current user's UID/GID/groups; use this to decide the Compose user: value
id
```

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
# Generate the container template on a machine with nasphotosync installed; no NAS connection and no writes to container /config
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
  scan_roots: ["/cards"]      # Only scan the mounted USB card root inside the container
  discovery: fs               # Do not rely on lsblk in the container; use scan_roots only
  eject: never                # Never try to unmount a host card; the container has no mount/eject permission
  card_id: auto               # Reads card UUID when /run/udev is mounted; consider "off" only if unavailable
  watch:
    loop: true                # Wait for the next card forever; set false for a one-shot container

destination:
  backend: local              # Write directly to the mounted photo and ledger directories
  local:
    photos_dir: /photos       # Mount point for host /volume1/Photos
    ledger_dir: /ledger       # Mount point for the host ledger directory; keep it separate from photos

state:
  dir: /state                 # Must be persistent: SQLite, manifest, ledger mirror, outbox, and journal live here

cache:
  dir: /cache                 # Staging cache directory; must be writable and backed by persistent storage

logging:
  file: ""                    # Empty string means no log file, stderr only (collected by docker logs)

feedback:
  sound:
    mode: "off"               # Sound is off by default in container/headless environments
  notifications:
    mode: "off"               # Desktop notifications are off by default in container/headless environments
```

Notes:

- `discovery: fs` scans only `scan_roots` and does not rely on `lsblk` inside the container;
- `eject: never` prevents any unmount attempt on host cards;
- `logging.file: ""` disables the log file and logs to stderr only (collected by docker logs);
- `feedback` turns off sound and notifications (no desktop environment; see [`notifications.en.md`](notifications.en.md) for full behavior).

---

## 4. Get the image and start the container

The image only needs to be built once: the NAS never builds it, and the running
container needs no network access (Python, the venv, and all dependencies are
baked into the image). There are three ways to get the image onto the NAS.

### 4.1 Pull from GHCR (recommended)

```bash
# Copy the example, then edit your own file; keeping compose.yaml separate eases upgrades
cp docker/compose.example.yaml docker/compose.yaml
# Edit NAS paths, UID/GID (see section 2), and the image tag in your compose.yaml
docker compose -f docker/compose.yaml up -d
# Check status and recent logs; the container should become healthy without configuration errors
docker compose -f docker/compose.yaml ps
docker compose -f docker/compose.yaml logs --tail 50
```

GHCR prebuilds two kinds of images: the default base image (without the WebDAV
or Timezone extra), and the Timezone variant with the `[timezone]` extension
enabled. Stable releases publish:

- Default image: `:<version>`, `:<major>.<minor>`, and `:latest`;
- Timezone variant: `:<version>-timezone`, `:<major>.<minor>-timezone`, and
  `:latest-timezone`.

Prereleases (for example `0.9.0rc1`) only publish an explicit `:<version>` and
`:<version>-timezone` and never move `:latest`, `:<major>.<minor>`, or their
`-timezone` tags. `latest` / `latest-timezone` track stable releases only; pin
`image` or `NAS_PHOTOSYNC_IMAGE` to a specific version tag for reproducible
deployments. To use the Timezone variant, for example:

```bash
NAS_PHOTOSYNC_IMAGE=ghcr.io/muziing/nas-photosync:latest-timezone \
  docker compose -f docker/compose.yaml up -d
```

For WebDAV or WebDAV+Timezone combinations, build locally as described in
sections 4.2 and 4.3.

If `ghcr.io` is unreachable, pull through a mirror and re-tag it (the tag must
match the `image` in your compose file):

```bash
# Pull through the mirror, then tag it back to the ghcr.io name used by Compose; tags must match
docker pull ghcr.m.daocloud.io/muziing/nas-photosync:latest
docker tag ghcr.m.daocloud.io/muziing/nas-photosync:latest \
  ghcr.io/muziing/nas-photosync:latest
```

### 4.2 Build from source

```bash
# Build a local image from the repository root; -t sets the local tag, overwrite it on rebuilds
docker build -t nas-photosync:local .
# Point the Compose image name at the local image, then start it
NAS_PHOTOSYNC_IMAGE=nas-photosync:local \
  docker compose -f docker/compose.yaml up -d
```

To change the default user inside the image, add
`--build-arg PUID=... --build-arg PGID=...` at build time.

To enable the optional Timezone Finder (`[timezone]` extra, which maps GPS
coordinates to the local time zone), use the official `-timezone` variant from
GHCR; to customize PUID/PGID or build a local patch, you can also build a local
image with `WITH_TIMEZONE=1`:

```bash
# WITH_TIMEZONE=1 installs the timezone extra; use a local tag to avoid confusion with official release tags
docker build --build-arg WITH_TIMEZONE=1 \
  -t nas-photosync:local-timezone .
# Point Compose at the local image with Timezone support
NAS_PHOTOSYNC_IMAGE=nas-photosync:local-timezone \
  docker compose -f docker/compose.yaml up -d
```

`WITH_TIMEZONE=1` and `WITH_WEBDAV=1` are independent and can be used alone or
together. The default image does not contain `timezonefinder`; without this
extension, capture-time offsets are still resolved from EXIF offsets, GPS clock
differences, same-camera sessions, and the configured default time zone, and the
`timezone_extra` check in `doctor --offline` reports the fallback sources. To
enable both WebDAV and Timezone:

```bash
docker build --build-arg WITH_WEBDAV=1 --build-arg WITH_TIMEZONE=1 \
  -t nas-photosync:local-webdav-timezone .
```

### 4.3 Optional: native WebDAV inside the container

When the container runs on the NAS itself, prefer `backend: local`. Consider
this path only when the container runs on another host or cannot conveniently
bind-mount the target photo/ledger directories. No official `-webdav` image tag
is published; build it yourself:

```bash
# WITH_WEBDAV=1 installs the webdav extra; use a local tag to avoid confusion with official release tags
docker build --build-arg WITH_WEBDAV=1 \
  -t nas-photosync:local-webdav .
# Point Compose at the local image with WebDAV support
NAS_PHOTOSYNC_IMAGE=nas-photosync:local-webdav \
  docker compose -f docker/compose.yaml up -d
```

To enable Timezone time zone lookup at the same time, append
`--build-arg WITH_TIMEZONE=1`, for example with the tag
`nas-photosync:local-webdav-timezone`.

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
  `scripts/export-image.sh -t nas-photosync:local-webdav`; the default output is
  `nas-photosync-local-webdav.tar.gz`.

### 4.4 Offline import (NAS has no network)

Export a compressed tarball on any machine that already has the image:

```bash
# -t selects the local image tag; the default output is nas-photosync-local.tar.gz in the current directory
scripts/export-image.sh -t nas-photosync:local
# writes nas-photosync-local.tar.gz (about 110 MB)
```

Copy it to the NAS, load it, and start the container:

```bash
# Decompress and load the image layers; keep the filename and tag consistent with the export
gunzip -c /tmp/nas-photosync-local.tar.gz | docker load
# Point Compose at the imported local tag before starting the container
NAS_PHOTOSYNC_IMAGE=nas-photosync:local \
  docker compose -f docker/compose.yaml up -d
```

Only image layers are transferred: `/config`, `/state`, the photo directory, and
the ledger directory must be prepared separately. Offline export also works for
the official Timezone variant or local build tags (for example
`scripts/export-image.sh -t ghcr.io/muziing/nas-photosync:latest-timezone`).

### 4.5 Run with docker run

```bash
# Do not put # comments after a backslash continuation in a multi-line command; see the table below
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

Flag reference (adjust host paths, `--user`, and the image tag as needed):

| Flag | Purpose | Adjustable? |
|---|---|---|
| `--name nas-photosync` | Container name used by `docker logs` / `docker exec` | Can rename; keep later commands consistent |
| `--restart unless-stopped` | Restart after NAS reboot or crash, except manual stop | Recommended; omit for temporary debugging |
| `--read-only` | Read-only root filesystem; only mounted volumes and `/tmp` are writable | Recommended |
| `--cap-drop ALL` | Drops all Linux capabilities | Recommended; no privileged operations needed |
| `--pids-limit 256` | Caps processes in the container, reducing fork-bomb risk | Sufficient for one service; raise if genuinely needed |
| `--security-opt no-new-privileges:true` | Prevents privilege gain via setuid and similar mechanisms | Recommended |
| `--tmpfs /tmp:...size=64m,mode=1777` | 64 MB in-memory `/tmp` with noexec/nosuid/nodev; enlarge for large WebDAV staging files | Adjust to the largest single file |
| `--user 1000:1000` | Container UID:GID; must be able to read/write photo and ledger directories | Set from `stat`/`id` |
| `-e TZ=Asia/Shanghai` | Container time zone for logs and some time displays | Use your IANA time zone |
| `-v "$PWD/config:/config:ro"` | Read-only mount for configuration and the WebDAV password file | Adjust host path; keep `:ro` |
| `-v "$PWD/state:/state"` | Persists cache, manifest, ledger mirror, and outbox | Required persistent storage; never use a temp directory |
| `-v "$PWD/cache:/cache"` | Upload staging cache | Can move to a disk with more space |
| `-v /volume1/Photos:/photos` | Target photo directory matching `/photos` in the config | Replace with the real photo path |
| `-v /volume1/.nas-photosync/ledger:/ledger` | Target ledger directory matching `/ledger` in the config | Replace with the real ledger path |
| `-v /volumeUSB1:/cards:ro,rslave` | Read-only USB parent mount with hot-plug propagation | Replace with the NAS USB root; keep read-only |
| `-v /run/udev:/run/udev:ro` | Lets the container read card UUID for fast-skip | Keep when possible; see section 2 if unavailable |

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
   # Create the Docker daemon systemd drop-in directory
   sudo mkdir -p /etc/systemd/system/docker.service.d
   # Write daemon proxy variables; replace 7890 with your proxy port
   sudo tee /etc/systemd/system/docker.service.d/http-proxy.conf >/dev/null <<'EOF'
   [Service]
   Environment="HTTP_PROXY=http://127.0.0.1:7890"
   Environment="HTTPS_PROXY=http://127.0.0.1:7890"
   Environment="NO_PROXY=localhost,127.0.0.1,::1"
   EOF
   # Reload systemd and restart Docker for the proxy to take effect (reload does not reread Environment=)
   sudo systemctl daemon-reload
   sudo systemctl restart docker
   ```

   `Environment=` changes require `systemctl restart docker`; `reload` does not
   re-read them. Confirm with `docker info` that `HTTP Proxy` / `HTTPS Proxy`
   are set.

2. **Keep the daemon unchanged and point the base images to a mirror** through
   build arguments:

   ```bash
   # Point both base images at the mirror with --build-arg; keep the @sha256 digests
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
  # Use the host network and pass proxies to the build; needed when apt-get / uv sync must go online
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
  section 4); configuration and state are not deleted automatically;
- before upgrading from an old image that uses a V1 ledger to a V2-ledger
  version, migrate the ledger and rebuild the local cache on the host as
  described in section 3.2 of
  [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md); the migration tool
  is not included in the container image and cannot be run inside the container.

---

## 7. Health and logs

```bash
# Follow container logs (with an empty logging.file, logs go to stderr and are collected here)
docker logs -f nas-photosync
# Run the offline config/directory check inside the container; all checks should be ok with exit code 0
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
# Read ledger status inside the container (requires mounted /state)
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
| Want GPS-coordinate-based time zone lookup | the default image does not include `timezonefinder`; use the GHCR `:latest-timezone` variant or build with `WITH_TIMEZONE=1`; check whether `timezone_extra` in `doctor --offline` reports fallback sources |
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
- Read-only diagnostics inside the container: pass an explicit mount path, for example `nasphotosync inspect /cards/<card-mount-dir>`; automatic enumeration in `inspect` and `verify-card` does not read `source.scan_roots` / `source.discovery`, so a path is required in the container;
- Full troubleshooting: [`troubleshooting.en.md`](troubleshooting.en.md)

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
