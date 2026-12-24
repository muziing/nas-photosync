# NAS PhotoSync Local `watch` Mode Design

> Document type: Functional design
> Status: Current
> Last updated: 2026-12-23
> Platforms: Linux desktop, Windows 10/11; `--loop` primarily targets Linux/NAS containers
> Audience: Maintainers, contributors, and developers who need to understand the `watch` lifecycle and concurrency boundaries
>
> Related documentation:
> [`card-detection-design.md`](card-detection-design.en.md) (camera card recognition, volume enumeration, and udev),
> [`audio-notification-design.md`](audio-notification-design.en.md) (sound and notification design),
> [`platform-support.md`](platform-support.en.md) (platform matrix),
> [`upload-safety-design.md`](upload-safety-design.en.md) (upload safety and rename retries),
> [`../security-hardening.md`](../security-hardening.en.md) (security baseline),
> [`../../user/commands.md`](../../user/commands.en.md) (commands, parameters, and exit codes),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields),
> [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.en.md) (Windows real-device acceptance)

---

## 0. Quick Overview

- **Objective**: For regular Linux/Windows users, no root access or system services are required; start `watch` first, then insert the card. Upon detecting a valid camera card, perform one sync and exit; `--loop` is used for NAS/container resident waiting.
- **Main Workflow**: Validate configuration/parameters → Backend preflight → Wait for and identify camera card (including settle double confirmation) → Acquire operation lock → `run()`/`SyncPipeline` sync (identification, scheduling, upload/validation, ledger events, feedback) → Unmount according to `source.eject` → Exit or wait for the next round.
- **Concurrency and Locks**: Idle waiting does not hold locks, and `status` is not blocked; during synchronization, only single-card support is allowed, udev non-blocking conflicts are gracefully skipped, a single `watch` lock conflict results in exiting 1, and `--loop` waits for the next round.
- **Boundaries**: Windows does not auto-unmount, does not autostart on boot, and has no automatic trigger design; `--dry-run` is an online read-only dry run, while completely offline preview uses a separate `preview`; ordinary USB drives are ignored and continue waiting, while empty cards report "no photos" and exit 0.
- **Implementation and Acceptance**: Entry points and loops are at `app/watch.py` / `app/watch_loop.py` / `app/runner.py`; testing and Windows real-device regression can be found in [`../testing.md`](../testing.en.md) and [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.en.md).

---

## 1. Background and Objective

Early operating methods were designed for headless Ubuntu: udev monitored card readers, systemd triggered one-time sync services, and the program searched for mount points by device name and unmounted after syncing. This required pre-installing udev/systemd, which was unsuitable for regular Linux desktops and could not be directly applied to Windows.

`watch` provides a simpler approach: users start the program in the terminal first, then insert the camera SD card; upon detecting a valid card, the program performs one sync and then exits. Core objectives:

- Deliver Linux and Windows versions as the same package;
- Regular Linux users require no root access and do not depend on udev/systemd;
- Regular Windows users need no system service installation; SFTP backend relies on the system OpenSSH Client, `local` does not, `webdav` requires optional `[webdav]` extra;
- Reuse existing scanning, hashing, caching, uploading, ledger, and database logic;
- Do not disrupt existing udev/systemd/manual `sync` behaviors.

By default, `watch` operates in single-run mode: wait → identify → sync → exit, without continuing to wait for the next card. `watch --loop` (or `source.watch.loop: true`) provides resident waiting, primarily targeting NAS hosts and containers; it is not recommended for deployment on Windows.

---

## 2. Non-Objectives and Limitations

Specifically excluded: tray GUI, autostart on boot, exe/single-file packaging, parallel sync of multiple SD cards, PTP/MTP, reverse sync from NAS to local, modification of NAS ledger format, SSH password authentication or disabling SSH host key verification, introduction of new runtime dependencies such as `psutil`/`pyudev`/`paramiko`. WebDAV uses `password_file` and does not fall under SSH authentication.

Known limitations: Windows does not automatically unmount/eject SD cards; only one card is processed at a time, no parallelism; runs once by default, requires `--loop` for persistence; long paths on Windows are still subject to system policy limits; fixed drives are determined by BusType, no longer user-switchable to expand the candidate range; beep sounds depend on hardware/system capabilities and will silently degrade if unavailable.

---

## 3. User Scenarios

1. Linux desktop users run `watch`, insert a camera card, the program synchronizes, then exits.
2. Windows users run `watch`, insert a card reader, the program synchronizes, then exits.
3. If the card is already inserted when starting the program, it processes immediately without needing to reinsert.
4. Inserting a standard USB flash drive causes the program to ignore it and continue waiting.
5. Inserting an empty camera card causes the program to recognize it as a camera card, report "no photos," and exit with code 0.
6. Using `--timeout`, if no valid card is detected after timeout, exit code 3.
7. Users with existing udev/systemd environments should continue using their original methods, unaffected.
8. When only interested in a specific fixed drive letter or directory, use `--mount-point` to skip automatic enumeration.

---

## 4. CLI and Configuration Boundaries

Command format, complete parameters, default values, and exit codes are governed by [`../../user/commands.md`](../../user/commands.en.md) and [`../../user/configuration.md`](../../user/configuration.en.md). Design constraints to remember:

- `--config` can be placed either before subcommands or after `watch`.
- `--timeout` / `--interval` must be finite numbers, capped at 10 years; `--interval` and configuration `poll_interval_sec` must be greater than 0; `--verify-sample` must be a non-negative 32-bit integer. Illegal values result in direct parameter parsing errors and exit code 2.
- `watch` configurations undergo unified validation before runtime; exit code 2 occurs for out-of-range values, non-finite values, conversion overflows, or type errors.
- `--no-eject` modifies only in-memory configurations and does not write back to files; therefore, `watch` must pass the loaded `Config` directly to `run()` and must not allow it to reread the configuration file.
- `--dry-run` is an online read-only preflight: it reads the latest NAS ledger and checks target writability, without hashing, uploading, writing manifests, or making writes to the NAS. Fully offline preview uses a separate `preview` command; see [`preview-design.md`](preview-design.en.md).
- No `--continuous`, `--skip-existing`, or `--retry` are provided outside of `--loop`.

`watch` has unique exit codes:

| Exit Code | Meaning |
|---|---|
| 0 | Sync completed; includes no new photos or empty cards |
| 1 | Card detected but sync failed, or sync-stage lock conflict |
| 2 | Parameter, configuration, or environment error (e.g., missing OpenSSH, missing WebDAV extra, invalid WebDAV offline configuration) |
| 3 | No valid card detected by `--timeout` expiration |
| 130 | User interrupted with Ctrl+C |

When exiting with codes 2 or 3, if `feedback.notifications.mode` is enabled, corresponding error/timeout desktop notifications are sent; Ctrl+C (130) does not trigger a notification. See the user command documentation for mappings between sync result Status and common exit codes.

---

## 5. Single `watch` execution flow

```text
Start
  ├─ Validate watch configuration
  ├─ Apply --no-eject override
  ├─ Start preflight (skip local; sftp checks OpenSSH/private key/known_hosts; webdav checks extra/offline configuration)
  ↓
Scan candidate volumes ──discover valid card──┐
  │                     │
  │ No discovery        ▼
  │                     Waiting for settle_sec
  │                     │
  │                     Preflight valid
  │                     │
  ├─ Poll at interval ◄──┘ (return to polling if card is removed)
  │
  ├─ Timeout → Exit 3
  ↓
Acquire operation lock (exit 1 if occupied)
  ↓
Call run(mount_point=..., config=config, policy=...)
  │                     └─ SyncPipeline: Identify → Plan → Upload/Verify → Ledger Event → Feedback
  │                     (The unified exit of run unmounts via source.eject; no action on Windows)
  ↓
Exit 0 / 1
```

### 5.1 Start preflight

- `backend: local` passes directly; OpenSSH not required.
- `backend: webdav` checks `httpx` optional dependencies and offline configuration (URL, password file, CA/TLS combination); return 2 for invalid or missing items.
- `backend: sftp` checks whether `ssh`, `sftp`, `ssh-keygen` exist; if any command is missing, log installation prompt and return 2.
- Unsupported `smb` / `ftp` backends log error and suggest using `webdav` or `local` instead, returning 2.
- Missing SSH private key and `known_hosts` only trigger alerts; actual synchronization fails via `run()`.
- Preflight does not access the network and does not require the NAS to be online.

### 5.2 Start Scan and Polling

Immediately after startup, a single scan is performed; therefore, the behaviors of "card inserted before startup" and "card inserted after startup" are identical. If no valid card is detected, a re-scan is initiated using `poll_interval_sec`; during idle periods, only one wait log entry is recorded to prevent excessive logging. Polling does not rely on udev, systemd, `findmnt` or Windows services; each polling cycle performs directory/drive-level checks without traversing the entire SD card. The rules for candidate volume enumeration and identification are outlined in [`card-detection-design.md`](card-detection-design.en.md) and will not be repeated here.

### 5.3 Stable Waiting

After initially detecting a valid card, wait for `settle_sec`; then re-verify that `DCIM`, the DCF subdirectory, and media files remain valid; proceed to synchronization only upon successful confirmation. If the card is removed or becomes invalid during this waiting period, return to polling without exiting.

### 5.4 Multi-card Handling

All candidate volumes have been sorted and deduplicated; only the top-ranked volume is processed; logs are recorded for other valid cards but they are ignored; upon completion of synchronization, the process exits without processing additional cards. The current version explicitly supports single-card operation, with no queuing, waiting, or parallel processing; see [`../roadmap.md`](../roadmap.en.md) for multi-card queue candidates.

### 5.5 Locks and Synchronization

No operational lock is held during idle waiting; thus, `status` will not be blocked. Before entering synchronization, attempt a non-blocking lock acquisition; if the lock is occupied, log "Another task is running; this version does not support multi-card/concurrent operations; skipping this insertion," then exit with code 1 without queuing. After acquiring the lock, call `run()`; `watch` uses `SyncResult.exit_code` as the exit code.

### 5.6 Ctrl+C

Both the waiting phase and the synchronization phase catch `KeyboardInterrupt` exceptions, log user-interrupted events, and return code 130. The context manager releases the lock, preventing deadlocked files that would require manual cleanup.

### 5.7 `--loop` Resident Process

`watch --loop` or `source.watch.loop: true` is used for NAS host/container:

1. Wait for a valid camera card.
2. Synchronize once within the operational lock.
3. Wait for the card to disappear from the candidate volumes and stabilize `removed_settle_sec`.
4. Proceed to the next round after waiting for `loop_interval_sec`.

Limitations and signal semantics:

- Synchronization does not repeat while the card remains inserted; it requires removal and reinsertion.
- `SIGTERM` returns 0, `SIGINT` returns 130; signal semantics are POSIX‑only and do not apply to Windows as a persistent deployment target.
- The signal handler only sets a stop flag and exit code, without writing logs or acquiring locks within the handler; signal logs are recorded outside the handler.
- Persistent waiting uses segmented sleeps of up to 0.25 seconds to check the stop flag, and exits as soon as a signal is received, avoiding delays from long `loop_interval_sec` or `removed_settle_sec`.
- On lock conflicts, log the event and wait for the next round without queuing.
- Preflight errors, configuration errors, and timeout errors still return 2/3.
- Waiting for removal is polling‑based: hit detection is downgraded to DEBUG, with INFO logged only on "card detected/card removed."
- Hot‑plug in containers and card identification dependencies are detailed in [`docker-deployment-design.md`](docker-deployment-design.en.md).

---

## 6. Module Architecture and Call Relationships

`watch` orchestration resides in `app/watch.py` (one‑off) and `app/watch_loop.py` (persistent), with the CLI entry at `cli/commands/sync.py`. Call relationships:

```text
cli/commands/sync.cmd_watch
  └─ app/watch.watch_once
       ├─ app/config.Config.watch_settings
       ├─ source/mounts.list_candidate_mounts
       ├─ source/cardcheck / source/detector
       ├─ platforms/locking.operation_lock
       └─ app/runner.run
            ├─ app/runtime.build_sync_deps
            ├─ sync/pipeline.SyncPipeline
            └─ Unified exit points: unmount, feedback, resource shutdown
```

The public signature constraints of `run()` are: `device_name` and `mount_point` are mutually exclusive; `config` and `config_path` are mutually exclusive; when `mount_point` is explicitly specified, candidate volumes are no longer enumerated; `watch` passes its own memory configuration to `run()` to ensure that temporary overrides such as `--no-eject` take effect. The complete function signature is subject to the code; see [`../architecture.md`](../architecture.en.md) for package structure and dependency directions.

---

## 7. Platform Differences Affecting `watch`

The platform capability matrix is available at [`platform-support.md`](platform-support.en.md); sound/notification implementation is available at [`audio-notification-design.md`](audio-notification-design.en.md). Differences that directly affect the `watch` lifecycle:

- File locking: POSIX uses `fcntl.flock`; Windows uses `msvcrt.locking` byte range locks.
- Mount point discovery: Linux uses `lsblk` real volume enumeration and directory fallback; Windows uses drive letter enumeration + BusType.
- Uninstallation: On Linux, press `source.eject` to attempt; on Windows, no action is taken, only a prompt is logged.
- SSH connection reuse: POSIX enables `ControlMaster`/`ControlPath`/`ControlPersist`; Windows disables it to avoid socket path and drive letter ambiguities.
- Single-file upload: All platforms uniformly use `sftp put` to avoid ambiguities in legacy `scp` remote shell paths and `C:\...` colons.
- Daemon loop: Linux supports `SIGTERM`/`SIGINT` semantics; Windows has limited signal semantics and is not recommended as a target.

Windows-related modules are implemented via platform branches or delayed imports; Windows-specific modules are not imported at the top level. CLI imports on Linux do not depend on `fcntl`, `os.uname`, `df`, `findmnt`, `udisksctl`, `sudo`, `beep` or `/dev/console`.

---

## 8. Locks, Concurrency, and Maintenance Tasks

Operation locks serialize synchronization, reconciliation, auditing, reconstruction, and maintenance commands. Lock files default to `~/.local/share/nas-photosync/nas-photosync.lock` and can be overridden with `state.lock_path`. The public API is `operation_lock(lock_path, blocking=True/False)`.

Concurrency semantics:

- udev synchronization uses non-blocking locks; when busy, it gracefully skips and exits with code 0 to prevent service accumulation.
- `watch` idle waiting does not hold locks, so `status` is not blocked.
- During `watch` synchronization, if busy, it immediately exits with code 1 without queuing or waiting; the current version only supports single cards.
- During `watch --loop` synchronization, if busy, it logs and waits for the next round.
- `verify-card`, `preview` and maintenance tasks block and wait by default; `inspect` / `doctor` / `system` do not hold locks.
- When a process exits or crashes, the operating system releases the lock, preventing "deadlock files."

Windows implementation details: A uniform non-blocking flag is used; blocking semantics are implemented via Python-level loops; retry interval is 0.1 seconds to allow timely interruption via Ctrl+C; `read()` cannot determine whether a lock file is empty because reading while another handle holds a byte-range lock throws `PermissionError`; instead, `os.fstat(...).st_size` is used to determine if lock file initialization is needed; writing the PID to the lock file is auxiliary information and can be ignored on failure; permission setting failures are logged only at debug level. Secure opening and tightened permissions for lock files are detailed in [`../security-hardening.md`](../security-hardening.en.md) SEC-06.

---

## 9. Uninstallation Strategy

`source.eject` supports `auto` / `always` / `never`:

| Strategy | Linux | Windows |
|---|---|---|
| `auto` | Only attempt `udisksctl unmount -b <block_device>`; on failure, only log | No operation |
| `always` | Attempt according to platform capabilities; can fall back to `sudo umount` | No operation |
| `never` | Do not unmount | Do not unmount |

`--no-eject` overrides configuration, equivalent to using `never` for this run. Unmounting is performed at the unified exit point in `run()` when a camera card is detected and this is not a dry-run; empty cards, no new photos, and successful uploads all follow the unified exit. Unmount failures do not affect synchronization results; only warnings are logged. Windows returns "Not supported," does not throw exceptions, and does not automatically eject the SD card.

Headless Linux's optional `--automount` is not controlled by `source.eject`: the helper unmounts its own mount after the service exits, occurring after program termination, thus bypassing the program's uninstallation process or triggering `notify_ejected`. In automount mode, it is still recommended to set `source.eject` to `never` to avoid duplicate attempts by the program. See [`card-detection-design.md`](card-detection-design.en.md) for details.

---

## 10. SSH Security Policies and Windows Prerequisites

The Windows SFTP backend requires the system OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`), an SSH private key, and `known_hosts`; `local` does not require SSH; `webdav` requires optional extras, valid offline configuration, and a password file, but does not need OpenSSH. If OpenSSH commands are missing, `watch` will start and immediately exit with code 2; if the private key or `known_hosts` is missing, only a warning is issued—actual synchronization fails and exits with code 1.

Security constraints: Always use `StrictHostKeyChecking=yes` and `BatchMode=yes`; do not disable host key verification, do not prompt interactively for passwords, and do not introduce SSH password authentication; always use POSIX-style remote paths, converting local paths to POSIX form during SFTP batch processing. OpenSSH records default port 22 using only the hostname, resorting to `[host]:port` only for non-default ports; `check_known_host()` must invoke `ssh-keygen -F` according to the same rules.

Windows disables SSH connection reuse; POSIX `ControlPath` prioritizes using user-specific private directories, falling back to UID-isolated temporary private directories when missing or unavailable. All platforms uniformly use `sftp put` for single-file and batch uploads; batch processing paths undergo validation for control characters/quotes/wildcards/`..` before referencing. Remote rename timeouts and retries are configured via `transfer.rename.*`; after timeout/disconnection, final and temporary file statuses are checked without ever overwriting final files; see [`upload-safety-design.md`](upload-safety-design.en.md). The complete security baseline is outlined in [`../security-hardening.md`](../security-hardening.en.md) SEC-07/SEC-08.

---

## 11. Failure Handling and Edge Cases

| Scenario | Behavior |
|---|---|
| No card at startup | Print a wait log once and poll at intervals |
| `--timeout` expires with no card | Exit with code 3 |
| Card inserted at startup | Scan and process immediately |
| Standard USB flash drive | Ignore and continue waiting; no ringing, no notification, no NAS access |
| Empty camera card | Enter synchronization, report "no photos", exit with code 0 |
| Multiple valid cards simultaneously | Sort and take the first card; ignore other records |
| Remove card during stable wait period | Return to polling; do not exit |
| Remove card during synchronization | Upload/read failure: return failure result and exit with code 1 |
| NAS unreachable | Ledger pull or connection test failure: exit with code 1 |
| `known_hosts` host key missing | Failure before synchronization: exit with code 1 |
| Partial photo upload failure | Return `UPLOAD_FAILED`, exit with code 1, write failure count to results |
| Operation lock is occupied | `watch` Log warning and exit 1; `--loop` Wait for the next round |
| Execute `status` while idle waiting | Not blocked |
| Ctrl+C | Log user interrupt, exit 130 |
| Path contains spaces | Configuration, card path, and cache path are all passed as parameters, without concatenating shell strings |
| Card reader is recognized as a fixed disk | Determined by BusType; use `--mount-point` on failure |
| Remote rename timeout/disconnection | Return success, exists, retryable, or failure after detecting final and temporary files; if retries are exhausted, mark as failed this time and re-upload next time |
| Beep sound unavailable | Silent degradation, does not affect exit code |

---

## 12. Testing and Acceptance Entry

Automated testing covers `watch` timeout, startup with card inserted, detection after insertion, USB drive ignore, empty card, multiple cards, lock conflict, sync failure, `--mount-point`, `--no-eject`, Ctrl+C, backend preflight, `--loop` signal and segmented waiting, hook exception isolation, etc.; see [`../testing.md`](../testing.en.md) for test layering and access control. This document does not maintain a test file list or test count.

Windows real-device regression is complete; current results, BLOCKED items, and reproduction steps are available at [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.en.md). Linux recognition and udev acceptance are documented in [`card-detection-design.md`](card-detection-design.en.md) and [`../test-plans/`](../test-plans/README.en.md); unresolved hardware gaps are listed in [`../roadmap.md`](../roadmap.en.md).

---

## 13. Future Extensions

Multi-card sequential queuing is an unimplemented candidate; key constraints are detailed in [`../roadmap.md`](../roadmap.en.md). Full offline preview is provided by a separate `preview` command; the offline waiting mode has not yet been committed. Windows persistent deployment, tray/boot startup, and automatic uninstallation remain outside the scope.
