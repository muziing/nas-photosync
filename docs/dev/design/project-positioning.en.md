# Project Positioning and Scope

> Document type: Project positioning / scope description
> Status: Current
> Last updated: 2026-12-23
> Audience: Maintainers, contributors, developers evaluating whether to use this project
>
> Related documentation:
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (overall document index, GitHub repository files),
> [`../roadmap.md`](../roadmap.en.md) (Roadmap and Priorities),
> [`platform-support.md`](platform-support.en.md) (Platform Support Matrix),
> [`media-support.md`](media-support.en.md) (Photo, HEIF, Video Scope),
> [`command-hooks-design.md`](command-hooks-design.en.md) (External Command Hooks)

---

## 1. One-sentence positioning

**NAS PhotoSync is a headless-first camera card ingestion tool: it registers photos and videos from the card onto an append-only ledger on the NAS using content hashes, ensuring no retransmission when the card is reinserted, no retransmission after file deletion, and rebuildability after device changes or cache loss.**

It is neither a faster card-copying tool nor photo album or backup software. Card copying, checksumming, and directory organization are merely entry points; what truly sets it apart is its long-term state of "processing each piece of content only once."

---

## 2. Problems to be solved

Camera cards are repeatedly inserted into different computers, causing duplicate photos and videos. Common tools can perform "copying," but they often fail to address these questions: If the same photo has already been uploaded, how can we avoid re-uploading it upon reinsertion? After deleting unwanted files in the NAS photo album, why don't they reappear upon subsequent insertions? How can we determine which content has already been processed after local SQLite corruption, deletion, or switching to another computer? When multiple computers synchronize to the same NAS, how can the "processed" status be shared? Can it operate without installing Python, Docker, or agents on the NAS—relying only on SSH, WebDAV, or a mounted directory? How can data loss or overwriting be prevented if the camera card is removed during synchronization, files change, or target filenames conflict?

NAS PhotoSync answers these questions with "content hashing + NAS append-only ledger."

---

## 3. Target and Non-Target Users

Target users: Photography enthusiasts and semi-professional users who have a NAS (SSH, native WebDAV, or SMB/WebDAV/NFS mount), use Linux headless servers, Linux desktops, or Windows desktops, accept CLI/YAML without requiring a graphical interface, care about "no reupload, no retransmission after file deletion, no state loss after device change" rather than just "emptying the card," process one card at a time without needing multi-card concurrent queues.

Non-target users: Users who require a desktop GUI, photo album browsing, sharing, AI search, or facial recognition; users who need mobile backups, PTP/MTP direct camera connection, or general file synchronization; users who require professional DIT handoffs, MHL/ASC MHL, or PDF reports; users who need multi-destination/second copies/cloud backups; macOS users (currently lacking real-device verification and no support commitment).

---

## 4. Core Invariants

These are product semantics that should not change due to new features:

1. **Content hash is identity**: The identity of a photo/video is its SHA-256 hash, not the filename, path, or capture time.
2. **The NAS ledger is the single source of truth**: Local SQLite and the card manifest are merely caches; they can be deleted and rebuilt.
3. **Append-only**: Ledger events are never deleted or rewritten; Status is derived from these events.
4. **No retransmission after file deletion**: Once a file is deleted on the NAS, the ledger retains the "processed" record; explicit execution of `restore` is required for retransmission.
5. **Multi-machine sharing**: Each machine writes only its own `ledger/<host_id>/`, and all host directories are merged during reads.
6. **NAS agent-free**: The NAS only requires SSH, an accessible WebDAV service, or a writable mount directory; no installation of Python, Docker, or this project's services is required.
7. **Read-only source card**: Do not delete, rename, write to, or format the camera card.
8. **No ledger entries on failure**: When upload/validation fails, no `uploaded` event should be appended to avoid discrepancies like "ledger says it exists, but NAS does not."

---

## 5. Relationship with Alternatives

| Category | Representative | Relationship to This Project |
|---|---|---|
| Verification copy/unmount | dropbay, piclift, SD Offload, Bitmatch, ingesto, offloadmaster, RPD | Addresses "safely copying a card somewhere"; this project addresses "how to prevent duplicates long-term after copying" |
| Self-hosted photo albums | Immich, PhotoPrism, Synology Photos, fnOS albums | Downstream display/management; this project solely handles delivering raw files to the NAS directory |
| General Backup | restic, borg, Kopia, rsync/rclone | Backup/Snapshot/Repository; this project does not implement repository formats or retention policies |
| Built-in NAS Vendor Features | Synology USB Copy, UGREEN/Feiniu USB Import | Zero installation but platform-locked, weak deduplication, no ledger; can serve as an alternative for NAS USB scenarios |
| DIY Scripts | udev + exiftool + rsync | A few scripts may work; this project turns "verification, ledger, recovery, auditing, multi-machine" into a product |

Principles for Learning from Competitors: Adopt engineering details (no-overwrite, fsync, read-back, journal, directory preview, templates, notifications), but avoid adopting product boundaries (GUI, MHL/PDF, multiple targets, albums, PTP/MTP, formatting); do not compete directly on "card-copy speed/multi-disk/DIT"; prioritize ledger, delete-and-retransmit prevention, multi-machine support, and cache reconstruction. Detailed competitor snapshots have been moved to local archives and are not used as the basis for the current implementation.

---

## 6. Scope

| Capability | Description |
|---|---|
| Camera Card Recognition | Based on DCIM/DCF/media files/EXIF, independent of card reader model |
| Photos | JPG/JPEG/JPE + common RAW formats; HEIF/HEIC/HIF supported at the transfer level |
| Videos | MP4/MOV/M4V/MTS/M2TS within DCIM; no support for professional movie formats |
| Hashing and Deduplication | SHA-256; fast skip; forced full hash |
| NAS ledger | Append-only segments, outbox, adopt/reconcile/audit/restore/ignore/rebuild |
| Upload | SSH/SFTP, local directories, and native WebDAV (optional extra); atomic writes, post-upload verification |
| Directory organization | Flat view and monthly directories; layout affects only new uploads; mixed storage supported |
| Feedback | Desktop notifications, sounds, buzzer fallback; external command hooks support headless pushing and post-sync integration |
| Uninstallation | Automatic uninstallation on Linux (headless mode can use automount: the service performs a read-only mount and unmounts upon exit); manual ejection on Windows |
| Distribution | Main distribution on PyPI; optional Docker; source code provided for development |

---

## 7. Non-targets

### 7.1 Confirmed not to be done

| Items | Description |
|---|---|
| Albums/Browsing/Sharing/Search/AI/Face/Tags | Handed over to Immich, PhotoPrism, Synology Photos, etc. |
| GUI (Desktop/Web/Tray) | CLI + systemd/udev + Notifications |
| PTP/MTP | Only supports block devices/card readers; does not support direct connection from cameras or phones |
| Formatting/Wiping Deletion of cards | Source card is read-only; users must perform these operations themselves when needed |
| Multiple destinations/Second copy/Cloud backup | The NAS itself is responsible for backups; multiple destinations are handled by dedicated card-copying tools |
| Phone backup/General file synchronization/Multi-user | Not within the scope of this tool |
| MHL/ASC MHL/PDF reports | Professional handover standards; not required for personal ledgers |
| Professional video formats (MXF/CRM/ProRes RAW, etc.) | Only supports common consumer-grade formats |
| Automatic unmounting on Windows | Manual eject is sufficient |
| Direct upload with Immich/PhotoPrism | Uploads only to the NAS directory; the photo app scans it itself |
| Native SMB/FTP backend | Use WebDAV when the NAS does not support or you do not want to enable SSH; use SMB/NFS with OS mounting + local for those cases |
| Migration/rearrangement of existing directory layouts | The directory layout is a path strategy applied during upload and affects only new uploads; mixing flat and monthly structures is supported |

### 7.2 Deferred/Pending

Multi-card queue: currently single-card; see [`../roadmap.md`](../roadmap.en.md) for candidate constraints. macOS support: not committed; no feature implementation or testing, but portability is retained. `rclone` backend: candidate; override SMB/WebDAV/S3 when mounting is undesirable. Full candidates and priorities are subject to the roadmap.

---

## 8. Photo App Integration Boundaries

**This tool only uploads raw files to the NAS directory and does not directly call the Immich/PhotoPrism upload API.** The NAS directory is the single source of truth; the photo app provides the downstream view.

Recommended approach:

- Immich: Configure the NAS photo directory as an External Library, read-only indexed, without file copying; mount the NAS directory to the container and ensure readable permissions; automatic file watching on the NAS is often unreliable, so use scheduled scanning. External libraries do not perform hash-based deduplication, but this tool has already deduplicated files by SHA-256. Do not point both an upload library and an external library at the same set of files, as duplicates may occur.
- PhotoPrism: Use the NAS photo directory as originals/index and run indexing; do not copy files—the NAS remains the source of truth; verify directory permissions and sidecar behavior.
- Synology Photos / fnOS Gallery: Point to the same NAS directory and let them scan independently.

Alternative approaches and trade-offs: import folder + CLI will copy/move files to the photo app's hosted library, requiring additional storage and potentially introducing delete semantics conflicts; direct upload APIs lead to duplicate storage, delete semantics conflicts, API coupling, key/permission distribution, and expansion of product boundaries. If users simply want "insert card and go straight into Immich," recommend a dedicated tool or custom script rather than extending this project.

When automatic triggering of scanning/upload after synchronization is required, use the generic `hooks.commands` instead of built-in photo app adapters. Hooks execute only after event subscription completes, passing structured results via stdin JSON and environment variables; default execution bypasses shell, includes timeouts, and logs failures without altering synchronization results or exit codes; sensitive values like API keys are managed by the user script. See [`command-hooks-design.md`](command-hooks-design.en.md) for event and payload contracts.

---

## 9. Boundary Decision Summary

| Boundary | Decision |
|---|---|
| Source Device | Camera card (DCIM/DCF); regular USB flash drives are rejected |
| Destination | Single NAS root directory; SSH/SFTP, native WebDAV, or local mount |
| Target Protocol | Native support for SFTP and WebDAV; native SMB/FTP is not supported |
| Status Truth | NAS ledger; local cache can be rebuilt |
| Card Write Operations | Read-only; no deletion/modification/formating |
| UI | CLI + systemd/udev + Notifications |
| Platform | Linux (headless/desktop) + Windows; macOS is untested and unsupported |
| Trigger | Linux udev; Linux/Windows watch (one-time or loop) |
| Concurrency | Single card; queuing for multiple cards is temporarily unavailable |
| Media | JPG/RAW/HEIF + DCIM contains common videos; professional formats are not processed |
| Directory Layout | flat default; monthly optional; affects only new uploads, mixed storage is legal, no migration of existing data provided |
| Post-Upload Verification | Implemented, mode configurable |
| Distribution | PyPI primary distribution; Docker optional |
| Machine-Readable Output | Retains JSON (not MHL/PDF) |
| Album Integration | No direct upload; external library/index + external command hooks |

---

## 10. Positioning Self-Check

Ask before adding new features:

1. Does it strengthen "content hash + ledger + no retransmission for deleted chunks + multi-machine/cache reconstruction"?
2. Does it allow more content on the NAS side, write to the source card, or make the ledger no longer the single source of truth?
3. Does it bring the project into albums, GUIs, professional DIT workflows, general backups, or multi-target scenarios?
4. Can it hand off to external tools via JSON/CSV/command hooks instead of entering the core?
5. Can it be delivered independently without a GUI, macOS, or multi-card queuing?

If the answer is mainly "no," it should not enter the core scope.
