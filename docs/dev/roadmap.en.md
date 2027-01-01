# Roadmap and priorities

> Document type: Roadmap
> Status: Current (directional guidance, not a version commitment)
> Last updated: 2027-01-01
> Audience: Maintainers, contributors, and developers who need to assess the project's current state and next steps
>
> Related documentation:
> [`security-hardening.md`](security-hardening.en.md) (security hardening baseline and boundaries),
> [`design/project-positioning.md`](design/project-positioning.en.md) (positioning, scope, and non-goals),
> [`design/platform-support.md`](design/platform-support.en.md) (platform matrix),
> [`release.md`](release.en.md) (daily release process),
> [`release-setup.md`](release-setup.en.md) (initial release configuration),
> [`test-plans/`](test-plans/README.en.md) (real-device acceptance steps and results)

---

## 1. Current Status

The current version is **0.11.0**, released to PyPI on 2027-01-01; the previous version, **0.10.0**, was released on 2026-12-24. The recommended installation methods are `uv tool install nas-photosync` or `pipx install nas-photosync`; source code execution and Docker images remain available. Version 0.11.0 has completed TestPyPI testing, SSH-signed tag `v0.11.0` releases, GitHub Release and GHCR images (default images `0.11.0` / `0.11` / `latest` and Timezone variants `0.11.0-timezone` / `0.11-timezone` / `latest-timezone`, with consistent digests and attestation manifests), and `uv tool` and `pipx` installations from official PyPI, with metadata and version verification successfully confirmed.

Currently, **P0 (trusted copy baseline) has no outstanding functional deliverables**. Core capabilities have been implemented and automated: camera card content recognition, SHA-256 deduplication, NAS append-only ledger, no retransmission for deleted chunks, fast skip and rolling checksums, rebuildable local cache, secure uploads and resumable transfers, `local`/`sftp`/optional `webdav` backend, flat/monthly directory layouts, degraded desktop sound/notification/beeper support, external command hooks, Linux udev/`--automount`, Linux/Windows `watch` and `watch --loop` support, read-only `inspect`/`preview`/`verify-card` access, local feedback diagnostics `feedback-test`, ledger maintenance commands, PyPI distribution and system integration commands, machine-readable output, and bilingual user documentation.

Major real-device acceptance tests have been completed: Linux card recognition/udev/standard USB drive rejection/auto-unmount/fast skip, headless `--automount` main path and revalidation after SEC-03/SEC-08 hardening, Windows `watch` regression and supplementary validation across multiple Python versions, mixed HEIF/video cards, `verify-card` support, official PyPI installation and system integration, NAS Docker, and fnOS WebDAV. Detailed steps, environments, results, and uncovered items are consolidated in [`test-plans/`](test-plans/README.en.md) and its corresponding design documents; this page does not duplicate acceptance logs.

SEC-01–SEC-14 (S0/S1/S2) have all been completed; final security boundaries are defined in [`security-hardening.md`](security-hardening.en.md). This is not a functional rollback; future releases must still confirm applicable security items according to [`release.md`](release.en.md).

---

## 2. Status and Priority Agreement

| Category | Meaning |
|---|---|
| **Completed** | Code, tests, and documentation have been delivered and meet the acceptance criteria outlined in the corresponding design documents. |
| **To Be Completed** | The direction has been confirmed or work is partially finished, but finalization, supplementary acceptance, or additional documentation is still required; this does not indicate scheduling for a specific release. |
| **Candidate / To Be Evaluated** | The feature has been discussed or has a designated entry point in the design, but implementation has not yet been committed; requirements and costs must first be confirmed. |
| **Deferred** | Clearly not being pursued at this time; may be reevaluated if conditions change in the future. |
| **Not a Goal** | Confirmed as outside the scope of this project; see [`design/project-positioning.md`](design/project-positioning.en.md). |

Priority Definitions:

- **P0**: Trusted copy baseline; no version shall roll back.
- **P1**: Release closure, reliability, and maintainability verification.
- **P2**: Optional enhancements or validation dependent on specific hardware/environment.

---

## 3. Index of Completed Features

Implementation details, configuration semantics, and acceptance records are subject to the corresponding design documents; this page serves only as an entry point.

| Features | Design Document | Remarks |
|---|---|---|
| Ledger, delete/restore, audit, multi-machine merge | [`design/ledger-design.md`](design/ledger-design.en.md) | Cross-host concurrency coordination is a low-priority candidate |
| Fast skip and rolling verification | [`design/fast-skip-design.md`](design/fast-skip-design.en.md) | Linux/Windows have been tested |
| Camera card recognition, udev, `--automount`, volume enumeration, `inspect` | [`design/card-detection-design.md`](design/card-detection-design.en.md) | Main link has been accepted; simultaneous physical insertion of multiple cards still needs to be addressed |
| `watch` lifecycle and platform differences | [`design/watch-mode-design.md`](design/watch-mode-design.en.md) | Linux/Windows have been accepted |
| Sound, desktop notifications, and buzzer degradation, `feedback-test` diagnostics | [`design/audio-notification-design.md`](design/audio-notification-design.en.md) | Linux/Windows have been tested |
| External command hooks and headless notification integration | [`design/command-hooks-design.md`](design/command-hooks-design.en.md) | Synchronization results, `started`/`ejected` lifecycle and watch control flow events |
| Upload security, no overwriting, verification, and interruption recovery | [`design/upload-safety-design.md`](design/upload-safety-design.en.md) | Includes remote rename timeout and secure retries |
| Destination backend `local` / `sftp` / `webdav` | [`design/backend-architecture.md`](design/backend-architecture.en.md), [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md) | WebDAV is an optional extra and has been accepted by fnOS. |
| Photo directory layout `flat` / `monthly` | [`design/photo-layout-design.md`](design/photo-layout-design.en.md) | Hybrid storage is supported, but no migration of existing data is provided. |
| Media formats and time sources | [`design/media-support.md`](design/media-support.en.md) | Hybrid cards HEIF/video have been accepted. |
| `verify-card` read-only verification | [`design/verify-card-design.md`](design/verify-card-design.en.md) | Implemented and accepted via real-device acceptance. |
| `preview` local read-only preview and online dry-run tightening | [`design/preview-design.md`](design/preview-design.en.md) | Completely offline, without triggering feedback/hooks. |
| Docker deployment and hot-swapping | [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md) | Accepted by fnOS. |
| PyPI distribution and `system` installation command | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) | Version 0.11.0 has been released to PyPI (2027-01-01); post-release acceptance has been completed. |
| Album integration boundaries | [`design/project-positioning.md`](design/project-positioning.en.md), [`design/command-hooks-design.md`](design/command-hooks-design.en.md) | No built-in upload adaptation; external library/index + hook |

---

## 4. To be completed

The following items do not block daily use of the current version, but should be finalized when conditions permit, with results documented back in the corresponding design document or test plan.

### 4.1 Real-Device Acceptance Gaps (P1, to be addressed when hardware is available)

| Items | Existing Evidence | Items to Be Added |
|---|---|---|
| Real RAW-only Card | Mixed card NEF uploaded; Windows copy of NEF sample passed | Real-device acceptance for pure RAW card: recognition, time, upload, ledger, and secondary deduplication |
| Pure HEIF-only Card | Mixed card `.HIF` accepted; Windows-composed HEIF sample passed | Real-device acceptance for pure HEIF card |
| Pure DCIM video-only card | Mixed card MOV accepted; Windows-composed MP4/MTS/M2TS passed | Real-device acceptance for pure video card and MTS/M2TS fallback mtime |
| Alarm for multiple camera cards inserted simultaneously | Code and automated tests cover "process only the first card + WARNING" | Use two physical cards to verify udev and `watch` behavior |

### 4.2 Other Environment and Hardware Acceptance (P2, On-Demand)

| Items | Current Status | Description |
|---|---|---|
| Windows Fixed-Drive Card Reader / BusType Failed | No corresponding hardware; BLOCKED | Explicit `--mount-point` has been verified; supplementary acceptance required when hardware is available |
| Dedicated Buzzer Hardware | Windows `winsound.Beep` confirmed audible; Linux dedicated buzzer backend not yet validated on real-device verification | Headless machines already have basic buzzer alerts; specialized hardware acceptance has lower priority |
| Other NAS Vendors | Only fnOS has completed Docker/WebDAV acceptance | Verified mount paths, permissions, `/run/udev` and fast-skip |
| ARM64 Container Image | Not built; CI currently only produces `linux/amd64` | Part of multi-architecture build enhancement; see candidate list |
| Docker Large Videos/Long-Running Processes | Direct upload of large videos and > 24h residency unverified | On-demand Docker patch acceptance |
| Complete Status Recovery After Container Rebuild | Only verify `host_id` persistence | Patch `/state`, `/cache`, outbox, and journal recovery verification |
| fnOS Docker GUI Process | Acceptance only via SSH + Compose/CLI | Patch acceptance following the GUI process |

### 4.3 Security Hardening

SEC-01 through SEC-14 have all been completed; final unification of digest, security boundaries, and maintenance requirements can be found in [`security-hardening.md`](security-hardening.en.md). Before release, still follow the [`release.md`](release.en.md) security gate: confirm applicable security items are completed, or clearly document reasons for postponement.

---

## 5. Candidates / Pending Evaluation

The following items have no confirmed implementation commitments or version schedules; when a decision is made to proceed, first update the corresponding design documents and clearly define acceptance criteria. The current commitment remains "no corruption, no accidental reuse," rather than cross-host deduplication.

| Direction | Items | Current State and Decision Points |
|---|---|---|
| Concurrency and Multi-machine | Multi-machine Concurrency Coordination/Claim | Typical deployment inserts only one card into one machine at a time; actual concurrency at most causes duplicate reads/transfers and duplicate events, without damage or overwriting. Candidate direction is NAS atomic `mkdir` coordination to handle stale/TTL, NFS/SMB atomicity and renewal; evaluate only when observed duplicate latency becomes an issue. |
| Triggers and Queues | Multi-Card Sequential Queue | Current single-card + `watch --loop` serial waiting; see "Multi-Card Queue Candidates" below for key constraints |
| Destination Backend | `rclone` backend | Used to override SMB/WebDAV/S3 when not mounted; requirements and security semantics have not yet been evaluated |
| Upload Strategy | `target_temp` card → target `.temp` streaming strategy | Currently only `stage`/`direct`; need to evaluate target-side permissions, verification, and the complexity of interruption recovery |
| Media | MTS/M2TS Container Time Parsing | Currently MP4/MOV/M4V parsing is `mvhd`, with MTS/M2TS falling back to mtime; need to assess whether parsing complex containers is worthwhile |
| Media | `include_sidecars` Configuration | Sidecar files are not copied by default; `inspect`/`sync` will generate statistics and alerts; a toggle can be added in the future as needed |
| Media | Sony XAVC/AVCHD/`MP_ROOT` Directories | Currently only `DCIM` is scanned; this is an independent scope expansion that requires separate evaluation |
| Platform | Multi-Architecture Docker Image (arm64) | CI currently only builds `linux/amd64`; need to confirm target NAS hardware and build costs |
| Platform | macOS Compatibility | No commitment; portability retained—reassess after purchasing a Mac `/Volumes`, `diskutil`, `launchd` etc. |
| fast skip | RAW/Fixed-size format-specific policies, phase-timing baseline | Current correctness coverage is complete; performance optimization and stronger content fingerprinting are pending improvements |

### Multi-card queue candidate (not implemented)

The original `multi-card-queue-design.md` draft has been deleted; key design constraints remain here, with a full redesign to follow upon project approval:

- Currently, for a single card: when a task is already running, if the udev new process encounters a non-blocking lock conflict, it issues a WARNING and exits with status 0; `watch` when multiple valid cards are detected, only the first card in path order is processed, while the others are logged and ignored; no queuing, no waiting, and no parallelism.
- If multi-card support is added in the future, prioritize an **ordered queue** over parallelism: `app.runner.run()` retains single-card responsibilities, with an outer batch orchestrator handling enumeration, sorting, deduplication, per-card locking, result aggregation, and audible alerts; locks will not be held for long periods, allowing maintenance commands to run between cards.
- Two candidate models exist for udev: Model A uses per-device services + blocking locks—minor changes but may lead to multi-process queuing and repeated event scans on the same card; Model B uses a single-worker queue, enabling consolidated alerts and sequencing but requiring major architectural adjustments. Evaluate Model A first upon project approval.
- Do not adopt short-term `recent` marking for deduplication: this could cause rapid plugging and unplugging to be mistakenly skipped; currently rely on locks + SHA-256 idempotency to ensure data safety, accepting potential duplicate service leading to repeated scans/reads.
- Failure strategy candidates: Global failures such as NAS unreachability, missing host keys, or configuration errors halt the entire batch; individual card upload/read failures allow continuation to the next card with eventual failure return; Ctrl+C immediately stops the entire batch.
- Unmounting and alert candidates: Unmount each card according to `source.eject`; unmounting a multi-slot card reader may affect other slots, so `never` is recommended; summarize one alert at the end of batch execution, with cross-service consolidation requiring a single worker in udev.
- Finalization required before implementation: Positioning and API of the batch orchestration module, changing the `cmd_sync` global lock to a per-card lock, `SyncResult` aggregation, disabling single-card alerts and passing pre-identified card identities, defining the set of fatal failure statuses, `watch` exit boundaries, and migrating configurations/behaviors.

---

## 6. Temporary Suspension and Non-Goals

Currently explicitly suspended: Multi-card ordered queues, multi-architecture images (arm64), macOS feature development and testing, large-scale performance optimization, and algorithm rewriting. "Suspension" does not mean abandonment; reassessment begins with confirming actual needs, data security boundaries, and acceptance criteria.

Unified non-goals can be found in [`design/project-positioning.md`](design/project-positioning.en.md). Core boundaries include: No albums/GUI/AI, PTP/MTP, formatting/wiping/deleting cards, multiple targets/second copies/cloud backups, phone backups/universal file sync, professional DIT reporting, direct uploads to Immich/PhotoPrism, native SMB/FTP backends, migration of existing directory layouts, or Windows automatic unmounting.

---

## 7. Working Principles

- Each release must first ensure P0 safety items before addressing new features; the safety baseline is documented in [`security-hardening.md`](security-hardening.en.md), and release procedures are documented in [`release.md`](release.en.md).
- User-visible behavioral changes are updated in sync with the corresponding designs in `docs/user/` (Chinese-English) and `docs/dev/`; changes to development workflows are updated in [`development.md`](development.en.md).
- The roadmap provides directional guidance and does not commit to specific release timelines; pushes, taggings, and PR merges require explicit authorization at the time of execution.
- Competitor benchmarking principle: Leverage engineering details (no-overwrite, fsync, read-back, journal, directory preview, templates, notifications), but do not adopt product boundaries (GUI, MHL/PDF, multi-target, albums, PTP/MTP, formatting); prioritize ledger management, delete-before-transfer, multi-device support, and cache reconstruction on the first screen. Detailed competitor snapshots have been moved to local archives and do not serve as the basis for current implementation.
