# NAS Docker Real-Device Acceptance Guide

> Document type: Real-device acceptance guide
> Status: Executed (2026-12-14 initial fnOS round; 2026-12-18 optional WebDAV image content check; 2026-12-19 SEC-09 image pinning and isolation smoke test; 2026-12-20 SEC-14 Compose process limit and release tag contract; 2026-12-24 optional Timezone image content check, official Timezone variant release contract, and post-release GHCR attestation review for 0.10.0)
> Last updated: 2027-01-01
> Audience: Maintainers, developers who need to reproduce NAS container deployments
>
> Related documentation:
> [`../design/docker-deployment-design.md`](../design/docker-deployment-design.en.md) (image structure, permissions, and distribution design),
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.en.md) (user installation steps),
> [`../design/backend-architecture.md`](../design/backend-architecture.en.md) (destination backend contract),
> [`../roadmap.md`](../roadmap.en.md) (Uncovered gaps)
>
> Scope of application: Linux NAS (this round is Feiniu fnOS), Docker 24+, Compose v2.
> Objective: Without writing to the production ledger or modifying production photos, verify the image, permissions, deduplication, resident loop, and hot-swapping.
> The version tags in the command examples in this document are for acceptance demonstration only; replace them with the current version tag when reproducing, but do not overwrite the release tag.

---

## 1. Acceptance Environment

| Items | Value |
|---|---|
| NAS system | Feiniu fnOS (Debian 12) |
| Architecture | x86_64 |
| Docker / Compose | Docker 28.5.2 / Compose v2.40.3 |
| Storage | System disk ext4; data volume ZFS (vendor ACL enabled) |
| External storage | Default parent directory is non-traversable; card reader mount names are unstable |
| Test card | exFAT 64 GB, mixed JPG/RAW media |
| Existing ledger/photo library | Use a production ledger copy and an isolated photo directory for initial verification |

Container user and supplementary group are adjusted according to host UID/GID; user/group values during acceptance testing are not fixed contractual requirements. The current compose example uses adjustable users/groups and supplementary groups; please adjust based on host permissions in actual deployments.

---

## 2. Security Boundaries

Do not write to the production ledger: Use a production ledger copy for real-card testing, and switch back only after confirming zero new entries. Do not modify production photos: Point the initial sync to an isolated photo directory and verify that the photo library file count remains consistent before and after. Do not use privileged mode, do not mount the Docker socket, and do not modify system Docker configurations. Mount cards and existing photo libraries in read-only mode only for diagnostics. During cleanup, delete only test directories created in this round and temporary image packages.

---

## 3. Acceptance Checklist and Steps

### 3.1 Images and Configuration

| ID | Items | Criteria | Status |
|---|---|---|---|
| D-01 | Build using the actual repository's Dockerfile | Build successful, dependency lock installed | Pass |
| D-02 | Offline export/import | Exported archive; target machine's docker load succeeded | Pass |
| D-03 | Tools within the image | exiftool produces output; CLI help functions normally | Pass |
| D-04 | Compose parsing | compose config reports no errors; mount points and users are correct | Pass |
| D-05 | doctor --offline --json | All tests passed; exit code 0 | Pass |
| D-05b | Optional WebDAV image content | Default image does not include httpx; WITH_WEBDAV=1 image can import httpx; official -webdav tag is not published | Local validation passed; CI smoke test integrated |
| D-05c | SEC-09 image fixed and isolated for smoke testing | Base image has fixed digest, locked installation, and program directory non-writable by runtime user; isolation mode image passes inspection; compose enforces read-only root filesystem/drops capability/tmpfs/no-new-privileges, and container internal doctor check passes | Development machine local validation passed (not retested long-term on actual NAS) |
| D-05d | SEC-14 Compose process count limit and release tag contract | compose example limits process count and config passes; release workflow uses PEP 440 tags with latest=auto, publishes only v* tags, publish validates tag ancestry matches version, and enables provenance/SBOM | Local static contract and compose configuration verification passed; after the 0.10.0 release on 2026-12-24, GHCR default and Timezone tag groups were verified to have matching digests and include attestation manifests |
| D-05e | Optional Timezone image content and release | Default image does not include timezonefinder; WITH_TIMEZONE=1 image can import timezonefinder and timezonefinder_available() is true, and does not include httpx; officially publishes `<version>-timezone` / `<major>.<minor>-timezone` / `:latest-timezone` variants (pre-releases only publish `<version>-timezone`); CI smoke builds the Timezone variant | Local validation passed; CI smoke and release contract integrated |

Reproducing key commands (build machine performs building, NAS executes the remaining steps):

```bash
docker build -t nas-photosync:<version>-local .
scripts/export-image.sh -t nas-photosync:<version>-local
# Target machine
docker load -i nas-photosync-<version>-local.tar.gz
docker compose config --quiet
docker compose run --rm nas-photosync --config /config/config.yaml doctor --offline --json
```

When network access is restricted, pass proxies and mirror sources via build-arg as per user documentation; digest overrides for base images remain in place.

### 3.2 Permissions and Mounts

| ID | Items | Criteria | Status |
|---|---|---|---|
| D-06 | Writable persistent directory inside the container | Photo/Status/Cache/Ledger directories successfully probed for write access | Pass |
| D-07 | Real photo library readable and writable | Directories inside the container can be listed, and probe files can be created/deleted | Pass |
| D-08 | Card directory readable | Readable after aligning UID/GID with supplementary groups | Pass |
| D-09 | Parent directory traversable | Container can access external storage if the parent directory has the traverse bit set | Pass |

Key conclusion: When the default permission of an external storage parent directory is inaccessible, setting only the traverse bit is sufficient; do not use chmod 777. Vendor ACLs may only grant access to data volumes, so external storage must rely on supplementary groups and the traverse bit.

### 3.3 Identification, Deduplication, and Ledger

| ID | Items | Criteria | Status |
|---|---|---|---|
| D-10 | inspect identification | Recognized as a camera card, media count correct | Pass |
| D-11 | sync --dry-run | Classify only without writing; target directory and layout correct | Pass |
| D-12 | First real sync (ledger copy) | All hits match existing hashes, 0 uploads, 0 failures | Pass |
| D-13 | Production sync (real ledger) | 0 new entries; photo library file count and ledger segment count unchanged | Pass |
| D-14 | fast-skip | Trusted hit, skip full card read, entire round completed in seconds | Pass |
| D-15 | status --json | Counts consistent with existing ledger | Pass |
| D-16 | audit --hash | No missing items, no changes, no unregistered items | Pass |
| D-17 | ledger import --from-nas | Generated adopted events and ledger segments | Pass (standalone environment) |

### 3.4 persistent, healthy, and hot-swappable

| ID | Items | Criteria | Status |
|---|---|---|---|
| D-18 | watch --loop started | Container is healthy, automatically detects cards and synchronizes | Pass |
| D-19 | docker stop | Exit code 0, no OOM, logs record stop signal | Pass |
| D-20 | Hot-swapping via removal | Removal detected; reinsertion triggers auto-discovery and resynchronization | Pass (mount name change) |
| D-21 | Logs and rotation | No per-second flushing; json-file rotation takes effect | Pass |

Hot-plug observation: After the same card is reinserted, the mount name may change; containers propagated via rslave directly see the new mount without needing to restart; the card UUID remains stable, and fast-skip continues to hit.

---

## 4. Results Summary

2026-12-14 first-round acceptance D-01–D-21 all passed; subsequent D-05b/c/d/e passed local/static contract verification. Key magnitudes: exported image archive is on the order of a hundred MB; first full hash takes minutes; fast-skip hits in seconds; real-card sync yields 0 files/0 ledger events; health check healthy; per-round log volume is low. Specific values vary with version and card scale and are not fixed contracts.

---

## 5. Uncovered Areas and Next Steps

| Items | Status |
|---|---|
| Other NAS devices such as Synology and QNAP | Unverified |
| Full retesting of native WebDAV within NAS's local Docker container | Partially verified (development machine's Docker has connected to real fnOS WebDAV for completed sync/hash/secondary skip/audit adoption; not retested within NAS's local Docker) |
| ARM64 image | Not built |
| Large file/video uploads and long-running operations | Unverified |
| Complete Status Recovery After Container Rebuild | Partially verified (host_id remains unchanged) |
| GHCR release tag/attestation online behavior | After the 0.10.0 release on 2026-12-24, default and Timezone tags were verified to have matching digests and include attestation manifests; other versions and failure/rollback scenarios were not individually exercised |
| GUI operations only | Not accepted according to GUI process |
| Native SMB/FTP backend | Clearly not done; use WebDAV or OS mount + local |
| Cross-host target lock, multi-card queue | Not implemented |

Gap priority see [`../roadmap.md`](../roadmap.en.md).

---

## 6. Reproduction checklist (before next delivery)

- [ ] Repository Dockerfile builds successfully; image tag carries `-local` / `-local-webdav` / `-local-timezone` suffixes and does not overwrite release tags; base image digest remains fixed.
- [ ] The default image does not include httpx or timezonefinder; for WebDAV or Timezone variant verification, WITH_WEBDAV=1 / WITH_TIMEZONE=1 images pass isolation-mode image checks respectively.
- [ ] When compose uses read-only root filesystem, drops capabilities, limits process count, and applies tmpfs with no-new-privileges, config and in-container writes/doctor function normally.
- [ ] Release workflow pushes images only when v* tags are pushed; publish verifies tag ancestry matches version; stable versions update latest and the Timezone `-timezone` tag, pre-releases generate only explicit pre-release tags (including `-timezone`); default and Timezone images carry provenance/SBOM, and no official `-webdav` tag is published.
- [ ] doctor --offline all ok.
- [ ] In-container persistent directories and photo library write probes pass.
- [ ] inspect identifies as camera card, and media count matches card.
- [ ] The first sync uses a ledger copy; switch to the production ledger only after confirming zero new entries.
- [ ] Status counts match the existing ledger, and the photo library file count remains unchanged.
- [ ] fast-skip is hit; the total round-trip time is of the same order of magnitude as in this document.
- [ ] watch --loop + docker stop returns an exit code of 0.
- [ ] Unplug and replug once to confirm automatic rediscovery.
- [ ] Log rotation takes effect, with no per-second spamming.
- [ ] Clean up the test directory and temporary image package; the production ledger/photos remain unaltered.
