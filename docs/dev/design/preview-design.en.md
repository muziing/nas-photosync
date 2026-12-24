# Local Preview and Offline Dry-Run Design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-24
> Audience: Maintainers, contributors, and developers who need to perform offline prechecks on camera cards
>
> Related documentation:
> [`ledger-design.md`](ledger-design.en.md) (ledger and local cache),
> [`fast-skip-design.md`](fast-skip-design.en.md) (L0/L1/L2 classification),
> [`photo-layout-design.md`](photo-layout-design.en.md) (target path and monthly layout),
> [`card-detection-design.md`](card-detection-design.en.md) (card recognition),
> [`watch-mode-design.md`](watch-mode-design.en.md) (`watch` lifecycle),
> [`command-hooks-design.md`](command-hooks-design.en.md) (external hooks),
> [`audio-notification-design.md`](audio-notification-design.en.md) (sounds and notifications),
> [`../../user/commands.md`](../../user/commands.en.md) (commands, output, and exit codes)

---

## 1. Background and Issues

Existing `sync --dry-run` and `watch --dry-run` can preview the target paths for candidate photos, but they still fall under "online dry runs": they require checking SFTP host keys/WebDAV configurations; attempting to push to the local outbox; pulling the NAS ledger; and verifying that the NAS target directory is writable. Therefore, when the NAS is unreachable, there is no network, or authentication files are missing, `--dry-run` will fail directly, unable to complete the card precheck. On the other hand, users do need online dry runs—before sharing ledgers across multiple machines or preparing for actual synchronization, reading the latest NAS ledger and confirming write access to the target is valuable.

These two needs coexist, yet their behaviors differ significantly. Rather than requiring users to combine the two Boolean parameters of `--dry-run --offline`, this design introduces a dedicated local command `nasphotosync preview`. Like `inspect`, it is a local diagnostic command: it does not access the NAS, requires no authentication or backend dependencies, performs no uploads, writes no manifests/ledgers/outboxes/business states to the cache, unmounts nothing, plays no sounds, sends no notifications, and triggers no external hooks. Online dry runs remain the responsibility of `sync --dry-run` / `watch --dry-run`, but have been tightened to zero remote writes.

---

## 2. Goals and Non-Goals

Goal: Add `preview [DEVICE]`; do not access the destination backend/NAS at all; perform mount point resolution, camera card identification, scanning, L0/L1 classification, and source → target preview locally; read only local Status, retrieve existing ledger cache and card manifest, degrade when missing or corrupted, without creating/repairing; implement without relying on the destination backend, without building SSH/WebDAV backend, and without requiring OpenSSH, httpx extra, password file, or known_hosts; do not modify source cards, unmount, or write business Status (only write internal untrusted isolation markers in case of cache permission exceptions; except for operation locks and logs); no sound playback, desktop notifications, or hooks; provide human-readable output and stable machine output, with scriptable exit codes; share path preview/rename logic with `sync --dry-run` to avoid result drift between two sets; clearly prompt "Local cache may be expired; classification results are only local estimates"; online dry-run must not produce remote write operations.

Non-goal: Do not add `watch --offline` / `watch --loop --offline`; maintain existing online preview semantics for `watch`; require explicit user execution of `preview` for offline viewing; do not read or repair ledgers, photo directories, or temporary files on NAS; do not perform full SHA-256, write manifests, verify samples, or upload; do not automatically replay local image segments into SQLite cache (v1 only reads existing cache); do not automatically downgrade online dry-run to offline mode when NAS is unreachable, to avoid masking configuration errors.

---

## 3. Command and User Interface Boundaries

Command format, parameters, human-readable output, JSON schema, warning codes, and exit codes shall follow [`../../user/commands.md`](../../user/commands.en.md). Design rules to remember:

- Source card parsing consistent with `sync`: automatic enumeration without parameters uses `strict`; explicit devices use `balanced`; `--mount-point` uses `manual`. `DEVICE` and `--mount-point` are mutually exclusive.
- `--full-hash` / `--no-fast-path` retain compatible meanings: treat all media as candidates for preview (without calculating hashes), facilitating verification of destination paths across the entire card.
- `--limit N` controls the number of candidates displayed one by one in human-readable output, default 100; `0` indicates displaying only summaries; must be a non-negative integer (upper limit `2147483647`); illegal values return exit code 2 via argparse. It only affects human output; `--json` always returns all candidates.
- `--verbose` only affects human output, appending diagnostic statistics on classification reasons sorted by keypresses, usable concurrently with `--limit`; does not affect JSON schema or content.
- No sync/wait parameters such as `--verify-sample`, `--udev`, `--no-eject`, `--loop` are provided.
- Use blocking operation locks, consistent with read-only card commands like `verify-card`, to avoid concurrency with sync or maintenance tasks writing manifests/cache; lock acquisition exceptions return failure.
- Do not invoke feedback, external hooks, generate dry-run events, or perform unmounts.
- Human-readable preview results output to stdout; logs still go to stderr/log files, ensuring clean machine output.

Relationship with existing commands:

| Command | Access to NAS | Behavior Summary |
|---|---|---|
| `inspect` | No | Identifies cards and counts media without scanning all media |
| `preview` | No | Performs local scan, classification, and output from source to target; does not write business Status (except locks/logs) |
| `sync --dry-run` | Yes (read-only) | Online dry-run: reads/pulls latest ledger, checks destination writability; does not hash/upload/write manifest |
| `verify-card` | Default is yes (offline can be local) | Verifies whether cards have been safely backed up, read-only |
| `sync` / `watch` | Yes | True synchronization |

`preview` and `sync --dry-run` output similar preview information; the difference lies in data freshness and verification scope. If an online dry-run fails due to NAS inaccessibility, missing host key, or authentication failure, the logs should indicate that `nasphotosync preview` can be used for local preview.

---

## 4. Local Data and Classification Semantics

### 4.1 Does not access or build the destination backend

`preview` follows an independent local assembly path and does not invoke the backend/uploader for construction: does not load httpx; does not read WebDAV password or CA files; does not check OpenSSH commands, private keys, or known_hosts; does not create a ledger client (thus no local mirror/outbox directory, nor host_id file). The destination path is directly derived from the configured photo root (local photo directory for local backends, logical photo root for others) and layout/rename rules.

### 4.2 Read-only reading of local Status

`preview` reads two types of optional local Status: the ledger SQLite cache provides processed sets and metadata for L1 classification and L0 processed cross-validation; the card manifest provides card records and L0/L1 entries. Read-only constraints: if the database does not exist, do not create an empty database and treat as "no local Status"; if the database is corrupted/overly new/unreadable, do not backup/rebuild/modify original files, log a warning and downgrade to no local Status; if the manifest does not exist or is uninitialized, do not create it and revert classification to candidate; do not write manifest, ledger, outbox, or cache with business data, nor update fields like verification time, present, last_seen, etc.

### 4.3 Classification Meaning and Downgrade Notices

`preview` reuses fast skip classification rules but performs only classification, skipping L2 hashing and rolling verification. When local cache is available and a manifest exists, a trusted/candidate list from a local perspective can be obtained; if cache or manifest is missing, uninitialized, or unreadable, logs/machine output explicitly mark the downgrade, all photos are previewed as candidates, and the destination path remains valid. Since the latest NAS ledger has not been pulled, events unsynchronized from other hosts or previous runs remain invisible, so the number of candidates may appear higher; this is not an error and must be clarified in the output as "local Status estimate, not online confirmed result."

v1 does not automatically replay local mirror segments into the cache. If the local mirror is newer than the SQLite cache, users can first restore the cache using local maintenance commands before previewing; future assessments may explore replaying local mirrors as a read-only temporary database during offline previews.

The reason dictionary for classification statistics reuses the fast skip plan; in `PreviewResult`, keys are sorted as immutable key-value pairs. JSON outputs the same sorted object at the top level `classification.reasons`, and `schema_version` remains 1 (only fields are appended). In early-return scenarios such as errors, empty cards, and non-camera cards, a fixed empty object is output `{}`. This statistic is a diagnostic count; it does not guarantee mutual exclusivity nor that the sum equals the total number of media items (e.g., when entering L1 after an L0 miss, an item may be counted under multiple reasons simultaneously); the true total is subject to `counts`. The reason code is a stable English key that is never translated; the Chinese engineering descriptions in `plan.degraded` are internal diagnostics and are not part of the machine output contract.

### 4.4 Destination Path Preview

Reuse existing preview rules: candidates are read in batch through the shared capture-time resolver to parse media timestamps and offsets, using the resolved `captured_local`; if batch resolution fails, fall back to per-file media timestamps and then to the file mtime. A renamer (flat/monthly layout) generates relative paths; the target path is a POSIX concatenation of the photo root and the relative path; if a single item fails to read or rename, only that item is skipped with a warning logged, without interrupting the entire preview; human output displays candidates in a limited fashion as per `--limit` (default 100, `0` no per-item display) and reports the remaining count and a summary of the destination directory; `--verbose` additionally prints sorted statistics on `code=count` categorization reasons. See the user command documentation for the full output format.

---

## 5. Tightened online dry-run semantics

Even when keeping `sync --dry-run` / `watch --dry-run` in online mode, you must ensure that they do not write any data to the NAS:

1. During the ledger preparation phase, skip outbox flush when dry-run is received.
2. Ledger fetching also adheres to read-only remote semantics in the normal path: no remote ledger directory is created, and no files are written to the remote; the local mirror/cache may still be updated. Strict fetching works similarly—the read-only remote status only means that no remote directories are created.
3. The target preflight performs only read-only checks and does not actively write to the target directory.
4. Local mirror/cache updates are still allowed (they are local and can be rebuilt), but dry-run still does not write the manifest, upload, write ledger events, or unmount.

Failure message: During an online dry-run, if the NAS is unreachable, the host key is missing, or authentication configuration is incorrect, in addition to the existing errors, a prompt suggests using `nasphotosync preview`.

---

## 6. Architecture and Execution Flow

Follow the existing dependency directions: the preview core model is placed in `core/`, local orchestration in `sync/`, assembly and facades in `app/`, and CLI only in `cli/`. `sync/preview.py` does not import `app`, nor does it access the destination backend or the network; `app/runtime.py` remains the sole assembly point, but preview assemblies must not instantiate any destination backends; CLI calls preview services only through the service facade. Specific module and function signatures are subject to the code, and the package structure is shown in [`../architecture.md`](../architecture.en.md).

Execution flow:

```text
CLI parses the preview parameter / loads configuration / initializes logging
  ↓
Acquire a blocking operation lock
  ↓
Press DEVICE / --mount-point / to automatically enumerate and resolve mount points and identify the camera card.
  ↓
Scanning DCIM media
  ├─ No media → Return no_photos (exit 0)
  ↓
Open local ledger cache / manifest in read-only mode (log warning and degrade if missing/corrupted)
  ↓
Read card stability identifier (do not write manifest; log only prompt for capacity/full hash expiration)
  ↓
L0/L1 classification (no hashing, rolling verification, or manifest writing)
  ↓
Read media timestamps and resolve capture-time offsets for candidates → Generate relative path and destination path → Summarize destination directories
  ↓
Output human-readable report or machine output; close read-only database connection; release lock
```

Unified exit only closes resources, does not unload, send notifications, or write business Status.

---

## 7. Acceptance and Future Extensions

Automated tests cover CLI parameters and mutual exclusion, offline isolation (without building destination backend/ledger client/uploader), read-only status and degradation, classification and paths, prompts for non-camera cards/empty cards/multiple cards, lock semantics, no feedback/no hooks, machine output stability, and online dry-run with zero remote writes; see [`../testing.md`](../testing.en.md) for test entry points. This document does not maintain test file lists, documentation synchronization lists, or checklist-style acceptance records.

Implemented extensions: Top-level `classification.reasons` classification reason statistics in machine output (append only, do not change existing field semantics, `schema_version` remains 1); human output includes `--verbose` classification reason diagnostic statistics and `--limit` custom preview counts (default 100, `0` shows only summaries). JSON's `candidates` remains intact regardless of `--limit`/`--verbose`.

Potential future extensions to be evaluated: Offline waiting mode (to be assessed when actual demand arises); replay local images using a read-only temporary database to improve offline classification accuracy without SQLite cache; append optional fields such as `mode` to the `classification` object (append only, do not modify existing fields); other more detailed human outputs, subject to user feedback.
