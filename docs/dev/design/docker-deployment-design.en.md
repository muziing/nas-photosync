# Docker Deployment Design

> Document type: Design Specification
> Status: Current
> Last updated: 2027-01-01
> Audience: Developers maintaining container images, adjusting deployment methods, or troubleshooting NAS container issues
>
> Related documentation:
> [`backend-architecture.md`](backend-architecture.en.md) (destination backend contract),
> [`upload-safety-design.md`](upload-safety-design.en.md) (disk write and verification),
> [`watch-mode-design.md`](watch-mode-design.en.md) (`watch --loop` lifecycle),
> [`card-detection-design.md`](card-detection-design.en.md) (card recognition and volume enumeration),
> [`fast-skip-design.md`](fast-skip-design.en.md) (card identification and fast skip),
> [`../release.md`](../release.en.md) (publish operations and image digest upgrade),
> [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md) (real-device acceptance records),
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.en.md) (user installation steps)

---

## 1. Goals and Scope

Container deployment targets scenarios where the card reader is directly connected to the NAS: the container reads cards mounted by the host, uses `backend: local` to write photos and the ledger to persistent directories on the NAS, and uses `watch --loop` to remain resident, waiting for the next card.

Goals: No Python, uv, or project code installed on the NAS; only Docker required; no internet access during runtime (the image includes a venv and dependencies) and no build process on the target machine; no privileged mode, no Docker socket mounting, and no udev execution; sharing the same ledger semantics and relative path conventions as existing SSH/SFTP deployments.

Non-goals: Mounting/unmounting cards inside the container (handled by the NAS host); concurrent multi-card queues; cross-host destination locks; official release of independent image tags with native WebDAV (the default image maintains a basic installation; the Timezone extra is released as an independent official image variant, while WebDAV only provides the `WITH_WEBDAV=1` local build parameter, and the two build parameters can be used independently or together); multi-architecture releases (CI currently produces only linux/amd64).

---

## 2. Image Structure

`Dockerfile` employs a three-stage build: the uv stage provides only uv/uvx; the builder stage is based on a fixed-digest Python slim image, copies uv, project metadata, and source code, and installs locked dependencies into `/app/.venv` with caching and bytecode compilation disabled; the runtime stage is likewise based on a fixed-digest Python slim image, installs the minimal system packages required for operation (ca-certificates, libimage-exiftool-perl providing exiftool, openssh-client, tzdata), creates a non-root running user and persistent directories, and copies only `.venv` and `LICENSE` from the builder, leaving uv/uvx, uv cache, source code, lock files, and `.pyc` files out of the final image. Program directories remain owned by root and unwritable, the entrypoint is `nasphotosync`, and the default command is `watch --loop --config /config/config.yaml`.

Design Highlights:

| Decision | Reason |
|---|---|
| The base image uses a global ARG and pins `tag@sha256:` | By default, it keeps upstream addresses and immutable content; in network-restricted environments, use build-arg to point to a mirror, but still retain the digest when overwriting |
| Separate builder and runtime stages, copying only `.venv` and `LICENSE` | uv/uvx, source code, lock files, and project metadata are not needed at runtime, preventing build tools and build leftovers from entering the final image |
| `uv sync --locked --no-dev --no-editable --no-cache` | Do not install dev dependencies; verify lock file consistency; do not retain uv download/extraction cache; dependencies are installed into the image venv, so the source directory or network access is not needed at runtime; append the corresponding `--extra` according to `WITH_WEBDAV` / `WITH_TIMEZONE` |
| `UV_COMPILE_BYTECODE=0` | Do not generate `.pyc` files during installation, reducing image size; `PYTHONDONTWRITEBYTECODE=1` remains set at runtime, and first-import compilation overhead in a long-running container is negligible |
| The program directory remains owned by root | The running user has no write permissions on the program or venv, preventing container processes from modifying code |
| APT packages are not pinned to exact Debian versions | Debian repositories remove old versions replaced by security updates; the base image is already fixed by digest, APT sources use signed metadata, and only the minimal package set is installed |
| Retain exiftool | The ledger import can be run inside the container without relying on the host |
| Retain openssh-client | The SFTP backend can still be used in containers; the local backend is unnecessary but retained for compatibility |
| Non-root user | Run with the host UID/GID to prevent photos from being owned by root |
| `WITH_WEBDAV` / `WITH_TIMEZONE` accept only 0/1 | Base installation by default (no WebDAV or timezone extra); explicitly setting each to 1 installs the corresponding extra; both can be enabled together; timezonefinder pulls in dependencies such as numpy and noticeably increases image size; invalid values fail the build |
| Publish an official Timezone variant; do not publish an official `-webdav` tag | The default image stays lean; GPS-coordinate-based time zone lookup is a first-class capability, and publishing a separate `-timezone` variant makes it directly pullable; WebDAV containers serve only as edge cases and remain local-build only; the official release matrix therefore adds a larger image variant, increasing GHCR storage and build time |

The specific value of the base image digest and the upgrade command shall follow `Dockerfile`, asset testing, and [`../release.md`](../release.en.md); during upgrades, both the tag and digest must be updated simultaneously, along with corresponding test updates. Image building requires network access (for base images + PyPI), but runtime does not.

---

## 3. Runtime Contract

### 3.1 Mounting

| Host | Container | Read/Write | Reason |
|---|---|---|---|
| config/ | /config | Read-Only | Configuration is not included in the image; changes take effect after restarting the container. |
| state/ | /state | Read/Write | SQLite, manifest, ledger image, outbox, journal, host_id |
| cache/ | /cache | Read/Write | staging: staging and inline hashing |
| Photo Library | /photos | Read/Write | `destination.local.photos_dir` |
| Ledger | /ledger | Read/Write | `destination.local.ledger_dir` |
| Card mount parent directory | /cards | Read-Only | `source.scan_roots`; mounting is handled by the host. |
| /run/udev | /run/udev | Read-Only | Allow the container to read the card's file system UUID. |

```text
Host NAS                                      Container (non-root, read-only root filesystem)
├── /vol.../cards  ──read-only bind(+rslave)──►  /cards（source.scan_roots）
├── config/        ──read-only bind──────────►  /config/config.yaml
├── state/         ──read-write bind──────────►  /state (SQLite/inventory/outbox/mirror/journal)
├── cache/         ──read-write bind──────────►  /cache (staging)
├── photos/        ──read-write bind──────────►  /photos（destination.local.photos_dir）
├── ledger/        ──read-write bind──────────►  /ledger（destination.local.ledger_dir）
└── /run/udev      ──read-only bind──────────►  /run/udev (card UUID → fast-skip)
```

Configurations and photo directories enter the container only via mounts: the image contains only the program and dependencies, while the build context excludes sensitive or development artifacts such as documentation, tests, scripts, development tools, Git, local notes, environment files, configurations, databases, keys, logs, and cache. Personal paths are not included in the image layers.

### 3.2 Configurations and Paths

Configurations are generated by `nasphotosync config init --profile nas-docker` and mounted read-only after host persistence; within the container, `--config /config/config.yaml` points to it. `source.scan_roots`, `destination.local.photos_dir` / `ledger_dir`, `state.dir`, `cache.dir` are all container paths; the actual host paths appear only on the left side of the compose mount. In ledger events, `name` is always relative to the photo root directory, so the same NAS ledger can be reused simultaneously for SSH/SFTP, native WebDAV, and container local uploads without retransmission when deployment methods change.

---

## 4. Permission Model

The container runs as non-root, with UID/GID matching the owner of the host photo/ledger directories. If the NAS uses supplementary groups to control external storage, append the corresponding GID using `group_add`. The parent directory of external storage must allow traversal: for example, fnOS's `/vol00` is inaccessible by default; granting only the execute bit (e.g., 711) suffices without granting directory listing permissions. Do not use `chmod 777` to resolve permission issues; prioritize aligning UID/GID or groups.

Security baseline: `no-new-privileges: true`, read-only root filesystem, dropping all capabilities, limiting container processes, read-only card directories, no privileged mode, and no Docker socket mounting. When the root filesystem is read-only, only persistent directories bound via bind mount and `/tmp` tmpfs are writable; program directories owned by root remain unwritable. For large temporary files during WebDAV import/validation, increase `/tmp` to accommodate the maximum single file size or switch to a dedicated persistent volume. When directly `docker run`, it is also recommended to pass in a read-only root filesystem, drop capabilities, enable no-new-privileges, and use `/tmp` tmpfs.

fnOS empirical conclusion: POSIX permissions on data volumes may seem strict, but vendor ACLs grant access to specific UIDs; external storage lacks this fallback layer, necessitating supplementary groups and parent directory execute bits. Refer to the test plan for specific acceptance environments; acceptance values should not be treated as fixed contracts.

---

## 5. Camera Cards and Hot Swapping

### 5.1 Host Mounting and Propagation

NAS mounts the card to a vendor-determined directory; the mount name is unstable and may change for the same card, so configurations should not hardcode specific subdirectories. Compose uses a read-only bind + `rslave` propagation on the parent directory of the card mount, allowing the container to detect cards inserted or removed after startup. `source.discovery: fs` + `source.scan_roots: ["/cards"]` locates directories containing `DCIM`, without relying on lsblk inside the container. `source.eject: never`: The container does not attempt to unmount the host's card.

### 5.2 Card Identification and Fast Skip

Fast skip relies on stable card identification. On Linux, identifiers come from the mounted filesystem's UUID, while reading the UUID inside a container requires the udev database:

| Mounted at /run/udev | Card ID | Behavior |
|---|---|---|
| Mounted (recommended) | `linux-uuid:<UUID>`, reliable | fast-skip hit, repeated card insertion completes in seconds |
| Not mounted | unknown | Performs a full hash each time and writes equivalent-sized temporary data into the cache |

`source.card_id: "off"` is only used in environments where the UUID cannot be read at all; it means actively foregoing fast skip and is not the default recommendation for containers. See [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md) for measured performance levels.

---

## 6. Distribution and Versions

| Channel | Implementation | Applicable |
|---|---|---|
| GHCR Pre-built (Default) | Only pushes of `v*` tags trigger publishing; PRs touching Docker-related files and manual triggers run credential-free smoke tests (covering default, WebDAV, and Timezone variants) | NAS can access ghcr.io or a mirror site. |
| GHCR Timezone Variant | The publish job builds simultaneously with `WITH_TIMEZONE=1`; tags append `-timezone` to the default tags (stable versions include `<major>.<minor>-timezone` and `:latest-timezone`) | Users who need to resolve the local time zone from GPS coordinates alone |
| Offline Import | `scripts/export-image.sh` export compressed package, target machine `docker load` | NAS is offline, deployed on an internal network. |
| Local Build | `docker build`, use build-arg and host network when network access is restricted; local patches can use tags such as `-local-timezone` | Development verification, custom images (such as WebDAV+Timezone) |
| Optional WebDAV build | `--build-arg WITH_WEBDAV=1`, use the `-local-webdav` suffix for tags; can be combined with `WITH_TIMEZONE=1` | Edge cases where containers are not on the NAS itself or in a target directory where bind mounting is inconvenient. |

Version convention: Release image tags are generated by CI from Git tags; local patch images use suffixes like `-local`, without overwriting release tags. Stable versions update the default image's `:<version>`, `:<major>.<minor>`, and `:latest`, and the Timezone variant's `:<version>-timezone`, `:<major>.<minor>-timezone`, and `:latest-timezone`; pre-release versions only publish explicit `:<version>` and `:<version>-timezone` tags, without moving latest/minor or their corresponding `-timezone` tags. The release job verifies before login/push that the tag commit is in the main branch history and matches the project version; released images include provenance and SBOM attestation. All Actions use fixed full commit SHAs, dependency updates are reviewed manually after Dependabot creates PRs; workflows have minimal top-level permissions, with release permissions granted only to the release job. See [`../release.md`](../release.en.md) for specific operations and review commands.

In compose, specify images via variables; defaults follow stable latest. Need to pin to specific version tags for reproducible deployments. The compose example does not contain `build:`; upgrades rely on image tags, do not use `up --build` on NAS. Build only linux/amd64; to support ARM NAS, modify the workflow platform and confirm QEMU/binfmt and dependent wheels are available.

---

## 7. Health Checks and Logs

The image has built-in health checks: `doctor --offline --json`, failures cause Docker to mark it unhealthy. When configuring `logging.file: ""`, no log file is written and logs go only to stderr, collected by Docker. compose must configure json-file log rotation, otherwise resident container logs will grow indefinitely. Log polling has been noise-reduced: while waiting for the next card, it no longer outputs detection logs every second, recording INFO only on state changes.

---

## 8. Upgrades, Rollbacks, and Data Security

Upgrades replace only the image and containers; the Status, photo library, and ledger directories remain unchanged. Before upgrading from a version using a V1 ledger to a V2-ledger version, migrate the ledger and rebuild the local cache on the host as described in the user ledger recovery guide; the migration tool is not distributed with the image and cannot run inside the container. The ledger is the single source of truth; if Status is lost, it can be rebuilt from the ledger at the cost of re-hashing the card. Do not delete outbox, as it stores ledger events that have not yet been pushed. To roll back, simply point compose's image to the old tag and recreate the container. Before initial deployment to a production photo library, we recommend practicing with a temporary photo directory + ledger copy to confirm permissions, deduplication, and ledger writes are correct before switching over.

---

## 9. Verified Boundaries and Uncovered Items

The main Docker deployment pipeline on fnOS has passed acceptance testing: image build/import/export, offline doctor/status, real-card recognition and synchronization, fast-skip secondary sync, auditing and import, daemon loop and stop signals, health checks, hot-plugging, and compose lifecycle. Content checks for default, WebDAV, and Timezone variant images, SEC-09 image pinning and runtime hardening, and SEC-14 release tags and Compose process count limits have all been verified via local/static contracts. Detailed steps, environment, and results can be found at [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md).

Uncovered or partially verified items: full retesting of native WebDAV within NAS local Docker (partially verified on a development machine Docker); full long-running retest of compose on a real NAS after SEC-09 hardening; GHCR online attestation was reviewed with the 0.10.0 release (default and Timezone tag digests match and include attestation manifests, 2026-12-24), but failure and rollback flows were not exercised; other NAS vendors and different UID mappings; ARM64; large files/videos, long runs (>24h), and full recovery after container recreation; GUI-only management workflows; concurrent multi-card operations and cross-host target locks. Priority of gaps can be found at [`../roadmap.md`](../roadmap.en.md).

---

## 10. Design Decision Log

| Decision | Reason | Cost |
|---|---|---|
| Use local containers instead of in-container sftp | No SSH dependency, no exposed keys; paths directly auditable | Requires host to mount cards and directories |
| Retain staging instead of direct upload | Reuse existing checksums/journal/no overwrite/rename semantics; retries possible on failure | First sync requires one cache write |
| Mount /run/udev as read-only | Restore card UUID and fast-skip without exposing block devices | Depends on the host having a udev database |
| Does not run udev inside the container | The container lacks management permissions for systemd/udev, posing a high risk of privilege escalation | Hot-plugging depends on bind propagation |
| Log rotation is handled in compose | The deployment party determines the retention policy; the application is not bound to the host machine | Users must configure explicitly |
| NAS internal path + relative ledger | SSH shares the ledger with Docker, avoiding retransmission when switching deployment methods | Requires consistent semantics for the root photo directory |
| Timezone extra is released as an independent official image variant | Users who need GPS-coordinate-based time zone lookup can pull it directly from GHCR; the default image remains lean with a base installation | The official release matrix adds a larger image variant (timezonefinder pulls in dependencies such as numpy) |
| WebDAV extra is used only as a local build parameter | The primary scenario is local on the NAS; WebDAV is an edge path; can be combined with Timezone for local builds | Users requiring WebDAV must build it themselves |
| Base image tag + digest are fixed; apt does not use precise version locking | Prevents upstream tag drift; apt repositories do not retain old versions, and precise version locking would cause irreproducible build failures | Upgrading the base image requires maintainers to verify the digest and synchronize testing |
| Read-only root filesystem at runtime + dropped capabilities + tmpfs | Processes inside the container cannot modify the image code or gain additional capabilities | WebDAV temporary space for large files is limited by tmpfs size |
| Compose limits the number of processes | Reduces the risk of fork bombs or runaway processes | Extreme concurrent scaling or external hooks may require increasing this value |
| Release tags follow PEP 440 + latest=auto | Consistent with PyPI version tags; only stable versions move latest | Pre-releases require explicitly pulling pre-release tags |
| Publish job enables provenance/SBOM | Images are traceable to build artifacts and dependency manifests | First online release requires manual verification |
| Publish job runs only when v* tags are pushed | Prevents manual triggers or branch events from bypassing semantic versioning | Manual triggers are used only for smoke tests |
| Publish validation checks tag ancestry and version consistency | Maintains the same supply-chain gatekeeping as PyPI releases | Requires full history and version verification steps |

---

## 11. Related documentation

User installation and troubleshooting: [`../../user/install-nas-docker.md`](../../user/install-nas-docker.en.md); Real-device acceptance records: [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md); Backend capabilities and extensions: [`backend-architecture.md`](backend-architecture.en.md); Disk persistence and verification semantics: [`upload-safety-design.md`](upload-safety-design.en.md); Resident loop and signals: [`watch-mode-design.md`](watch-mode-design.en.md); Release operations: [`../release.md`](../release.en.md).
