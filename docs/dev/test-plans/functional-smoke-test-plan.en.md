# Functional Smoke Test Plan (Linux / Windows)

> Document type: Real-device Acceptance Test Plan / Semi-Automatic Smoke Testing Guide
> Status: Current
> Last updated: 2026-12-24
> Audience: Maintainers who need to quickly verify user behavior after modifying code on Linux or Windows
>
> Related documentation:
> [`../testing.md`](../testing.en.md) (test layering and quality gate),
> [`../design/backend-architecture.md`](../design/backend-architecture.en.md) (differences in local/SFTP/WebDAV capabilities),
> [`../design/card-detection-design.md`](../design/card-detection-design.en.md) (recognizes camera cards and regular USB flash drives),
> [`../design/upload-safety-design.md`](../design/upload-safety-design.en.md) (do not overwrite or conflict with existing names),
> [`../../user/commands.md`](../../user/commands.en.md) (Commands and exit codes),
> [`../roadmap.md`](../roadmap.en.md) (Uncovered gaps)

---

## 1. Purpose and Positioning

This document describes the workflow, isolation constraints, and coverage boundaries for the cross-platform functional smoke script `devtools/smoke/functional_smoke.py`. The script reuses primary user behaviors by isolating configurations, Status, cache, logs, and synthetic camera cards, while Linux and Windows share the same Python process core `devtools/smoke/`:

- `devtools/smoke/functional_smoke.py`: Unified cross-platform entry point;
- `devtools/smoke/linux_smoke.py`: Thin wrapper preserving the original Linux command format;
- `devtools/smoke/windows/run-win-functional-smoke.ps1`: Thin Windows wrapper that invokes the shared Python entry point after standardizing console/pipeline UTF-8 encoding.

Suitable for execution in the following scenarios:

- Perform an end-to-end regression test after modifying the sync pipeline, ledger, upload/validation, configuration, CLI, or platform adaptation;
- Before release or major refactoring, conduct isolated smoke tests using the three backends of a real NAS: `local` / `sftp` / `webdav`.
- Verify core synchronization and deduplication behavior when no real SD card is available;
- With a real SD card, additionally verify read-only recognition, preview, and online dry-run.

This plan does not replace unit tests, integration tests, or dedicated real-device acceptance:

- Automated quality gates still rely on `pytest`, coverage, ruff, mypy, documentation checks, and script tests;
- Linux udev/systemd installation, automount/unmount, and actual desktop sound/notification display still require manual acceptance according to [`../design/card-detection-design.md`](../design/card-detection-design.en.md), [`../design/audio-notification-design.md`](../design/audio-notification-design.en.md), and `scripts/diagnose-udev.sh`;
- Docker/NAS containers, fnOS WebDAV specifics, and Windows hardware regression are detailed in [`nas-docker-test-plan.md`](nas-docker-test-plan.en.md), [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.en.md), and [`windows-test-plan.md`](windows-test-plan.en.md) respectively;
- Do not execute `sudo`, do not unmount the real SD card, and do not modify system mount or udev configurations.

### 1.1 Division of Labor with pytest

Functional smoke tests and existing automated tests share some user behaviors but serve different purposes:

| Behavior | Main pytest coverage | Functional smoke testing |
|---|---|---|
| Configuration parsing, default values, invalid values, encoding errors | `tests/app/test_config.py`, `tests/app/test_config_parsers.py`, `tests/cli/commands/test_config.py` | End-to-end entry-point checks only for template generation/unconfigured doctor, etc. |
| `inspect` / `preview` / parameter exit codes | `tests/cli/`, `tests/source/` | Verify actual directory behavior for synthetic camera cards, empty cards, and ordinary USB flash drives |
| `sync` / `watch` / locks / hooks | `tests/integration/test_local_backend.py`, `test_watch_flow.py`, `tests/app/test_hooks.py` | Chain first sync, second fast skip, timeout, and hook-to-disk operations through real CLI subprocesses and an isolated file system |
| WebDAV protocol, MOVE, TLS, no overwriting | `tests/target/test_webdav*.py`, `tests/integration/test_webdav_backend.py` | Verify the complete upload, verification, and conflict resolution paths on a real HTTP/WebDAV server |
| Ledger, auditing, verification, reconstruction, reconciliation | `tests/ledger/`, `tests/cli/`, `tests/sync/` | Verify state transitions between multiple real commands |
| Script templates, packaging, Windows compatibility | `tests/integration/test_scripts.py`, `test_packaging.py` | No duplication; handled by automated tests |

Therefore, do not delete or weaken pytest test cases; the purpose of smoke tests is to verify real entry points and real file system/service combinations, not to duplicate all branch assertions.

---

## 2. Security and isolation constraints

The script defaults to creating a temporary root directory (POSIX permissions `0700`), with all local paths confined within it:

- Configuration files are placed in `<root>/<backend>/config/config.yaml` (POSIX `0600`; Windows skips the POSIX permission check);
- `state.dir`, `cache.dir`, `logging.file`, and hook event outputs all point to the root directory;
- Synthetic card, duplicate content card, empty card, and regular USB drive directories are all generated by the script;
- Hooks use an independent Python helper to capture stdin bytes, without relying on `/bin/sh`, ensuring consistency between both ends;
- All backend configurations enforce `source.eject: never`, `feedback.sound.mode: off`, and `feedback.notifications.mode: off`, and enable `transfer.verify.mode: hash`;
- Real SD cards only perform `inspect`, `preview`, and `sync --dry-run`, without writing or unmounting;
- Real configurations extract connection fields in read-only mode and do not use the production photo root or ledger root therein.

When using a remote backend, an isolation root directory must be explicitly provided and meet the following security conditions:

- The path must be an absolute POSIX path, cannot be `/`, and cannot contain `.` or `..`;
- The path must include the string `smoke` to prevent accidental pointing to the production photo directory or ledger directory;
- The parent directory must already exist, while the isolation root directory itself must **not exist**; the script refuses to reuse existing directories;
- After creating the isolation root directory, the script writes a marker file `.nas-photosync-smoke-marker`, and pre-creates empty `photos/` and `ledger/` subdirectories;
- Before cleanup, it reconfirms the existence of the marker file, then deletes only the isolation root directory created by the script; if the marker is missing, deletion is refused and failure is reported;
- SFTP cleanup is performed via `ssh` with strict host key verification; WebDAV cleanup reuses `devtools/probes/webdav_probe.py`'s authentication/TLS client to recursively `DELETE`.

By default, local and remote test directories are cleaned up after completion; cleanup is also attempted upon failure. Using `--keep` allows retaining the local root directory and remote isolation directory for troubleshooting; after troubleshooting, you must manually confirm and delete them according to their paths.

---

## 3. Quick Start

The script runs in the project environment via `uv run` without requiring additional installation of test frameworks or browser components.

### 3.1 Linux (Offline Default)

Test only the `local` backend; no NAS or physical SD card required:

```bash
uv run python devtools/smoke/functional_smoke.py
# Compatible with existing entry points
uv run python devtools/smoke/linux_smoke.py
```

### 3.2 Linux Three Backends + Physical Card Read-Only Check

First confirm that the physical card mount point exists, and provide a brand-new isolated root directory for SFTP/WebDAV:

```bash
STAMP="$(date +%Y%m%d-%H%M%S)"
uv run python devtools/smoke/functional_smoke.py \
  --backends local,sftp,webdav \
  --real-card "/run/media/$USER/SD_CARD" \
  --sftp-config ~/.config/nas-photosync/config.yaml \
  --sftp-remote-root "/volume1/.nas-photosync-smoke-${STAMP}-sftp" \
  --webdav-config ~/.config/nas-photosync/config.yaml \
  --webdav-remote-root "/WebDAVTest/.nas-photosync-smoke-${STAMP}-webdav"
```

### 3.3 Windows

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1 `
  -Backends local,sftp,webdav -RealCard E:\
```

The Windows wrapper only sets console/pipeline UTF-8 encoding and passes parameters through to `devtools/smoke/functional_smoke.py`; `-TestRoot`, `-SftpConfig`, `-SftpRemoteRoot`, `-WebdavConfig`, `-WebdavRemoteRoot`, `-Keep`, `-VerboseOutput` and `-ExtraArgs` correspond to shared entry parameters.

### 3.4 General Parameters and Exit Codes

- `--sftp-config` / `--webdav-config` only read connection fields from these sources and overwrite all photo, ledger, status, cache, and log paths in the new isolated configuration;
- Alternatively, you can bypass existing configurations and explicitly pass in `--sftp-host`, `--sftp-port`, `--sftp-user`, `--sftp-key`, `--sftp-known-hosts`, `--webdav-url`, `--webdav-user`, `--webdav-password-file`, `--webdav-ca-file`, `--webdav-server-name` instead;
- `--test-root PATH` can specify a local test root that must be empty or nonexistent;
- `--verbose` prints the full output of subcommands; `--keep` preserves the current state; `--command-timeout 秒` adjusts the timeout for individual commands (default 300 seconds).

Exit codes: `0` All passed; `1` Any step or cleanup failed; `2` Parameter or environment error.

---

## 4. Automation Workflow and Criteria

The following steps are executed on every run; except where explicitly marked "per backend," the rest are performed only once.

### 4.1 Global Commands and Offline Behavior

| ID | Behavior | Criteria |
|---|---|---|
| L-01 | `config init --profile client-local` Template Generation | Exits with 0; files generated; permissions under POSIX `0600` (Windows skips permission bit check) |
| L-02 | No template configured, executes `doctor --offline --json` | Exits with 1; `status=error`, explicitly reports missing required fields |
| L-03 | `inspect` Reads simulated camera card | Exits with 0; both balanced/manual are camera cards, media count is 3 |
| L-04 | `inspect` Reads empty DCIM/DCF card | Exits with 0; manual is recognized as a camera card, balanced reason is `empty_dcf_card` |
| L-05 | `inspect` Reads standard USB drive directory | Exits with 1; not a camera card, reason `no_dcim` |
| L-06 | `preview --json` Offline Preview | Exits with 0; total/candidates are both 3, and no SQLite cache is created |
| L-07 | `feedback-test --check-only --json` | Exits with 0; schema version matches `check_only` |
| L-08 | `watch` Timed out waiting for standard USB drive | Exit 3; no sync triggered, no upload, no hook generated |

### 4.2 Core Sync and Ledger Process Repeated for Each Backend

Execute separately for each backend in `--backends` using independent configuration, Status, and composite card:

| ID | Behavior | Criteria |
|---|---|---|
| L-10 | Prepare remote isolation root (remote backend) | Parent directory exists, root directory is brand new, write marker and create empty `photos`/`ledger` |
| L-11 | Preflight on `doctor --json` | Exit 0; Status `ok`; backend name correct |
| L-12 | `sync --dry-run --json` | Exit 0; `uploaded=0`, `failed=0` |
| L-13 | First `sync --json` sync: 3 media items | Exit 0; `uploaded=3`, `verified=3`, `failed=0` |
| L-14 | External hook event | JSONL captured by Python hook helper contains `started` and `success` |
| L-15 | `status --json` | Exit 0; `processed=3`, `present=3` |
| L-16 | `verify-card --json` | Exit 0; Conclusion `safe`, `backed_up=3` |
| L-17 | `verify-card --quick --json` | Manifest used; safe downgrade to `incomplete` allowed when composite card lacks stable card identifier |
| L-18 | `verify-card --offline --json` | No remote check; conclusion is `likely_safe` or other safe downgrade results |
| L-19 | `audit --hash` | Exit 0; NAS file and ledger locations are both 3, missing/changed/unregistered are all 0 |
| L-20 | `reconcile` | Exit 0; 3 files found, `present=3`, `missing=0` |
| L-21 | `ledger pull` and `ledger export` | Exit 0; exported file is not empty; POSIX permissions `0600` (skipped on Windows) |
| L-22 | `rebuild` rebuilds cache | Exit 0; after rebuild `status.processed=3` |
| L-23 | Second `sync --json` | Exit 0; `uploaded=0`, `failed=0` (fast skip) |
| L-24 | `watch --mount-point ... --no-eject` | Exit 0; existing card has no new uploads in a single sync, do not unmount |
| L-25 | `sync --full-hash --json` | Exit 0; processed content is not re-uploaded |
| L-26 | Synchronize empty DCF card | Exit 0; `uploaded=0`, `failed=0` |
| L-27 | Synchronize regular USB drive | Exit 1; `status=not_camera_card`, `uploaded=0`, hooks not triggered |
| L-28 | Synchronize cards with duplicate content | Exit 0; identical content is not uploaded repeatedly |
| L-29 | Synchronize with name conflict but different content | Retain the original file without overwriting; upload 1 new item and generate a new file with a hash suffix. |
| L-30 | After conflict `audit --hash` | Exit code 0; NAS file and ledger positions are both 4, missing/changed/unregistered are all 0. |
| L-31 | After conflict `status` and `verify-card` | `processed=4`, `present=4`; camera card verification remains `safe` |

### 4.3 Optional read-only check for actual SD cards

When `--real-card PATH` is provided (Windows can pass drive letters such as `E:\`), additionally execute:

| ID | Behavior | Criteria |
|---|---|---|
| L-40 | `inspect` reads the actual card | balanced identifies as a camera card with media count greater than 0 |
| L-41 | `preview --json` reads the actual card | Status `success` and total count greater than 0 |
| L-42 | `sync --dry-run --json` reads the actual card | Status `success`, `uploaded=0`, `failed=0` |

The actual card check only scans and reads metadata; it does not upload, write inventories, update ledgers, or unmount.

---

## 5. Overriding boundaries and manual supplements

The script deliberately focuses on user behavior and isolates smoke tests, avoiding duplication of all branches in automated unit tests and excluding items requiring system privileges or hardware observation:

| Not covered or only partially covered | Description / Supplementary method |
|---|---|
| Linux udev rules, systemd service/timer installation | Requires root and actual system units; manual acceptance according to the installation documentation and `scripts/diagnose-udev.sh` |
| `--automount` read-only mounting/unmounting | Requires root, block devices, and systemd; headless installation documentation and card detection design verification as per procedure |
| Sound is actually audible, desktop notifications are actually visible | Scripts disable feedback and use `feedback-test --check-only`; actual desktop verification performed manually according to notification documentation |
| Windows Toast/bubbles, `.cmd` launcher, enumeration of actual drive letters | Covered by Windows test plans, `run-win-smoke.ps1`, and existing pytest coverage; functional smoke tests cover only shared CLI/file system paths |
| `ledger import --from-nas` / `audit --adopt` | Depends on `exiftool` or substantial download traffic; accepted through specialized testing and real library validation |
| `ignore` / `restore` maintenance commands | Covered by automated testing; scripts retain core synchronization and ledger user paths |
| Bulk large files (videos, long transfers) for real keys/hosts | Covered by upload security unit tests and Docker/WebDAV real-device plans |
| Docker images, Compose, NAS containers | See NAS Docker Test Plan and Docker CI smoke test. |

If user commands or configuration behaviors are added later, steps should first be supplemented here or clearly assigned in the corresponding design test plan to avoid script and document drift.

---

## 6. Recent Execution Summary

On 2026-12-23, the script was run on a Linux development machine using `local,sftp,webdav` three backends: all 78 items passed; after refactoring the shared core, the three-backend regression was completed again, taking approximately 37 seconds, with SFTP and WebDAV isolated root directories both passing tag verification cleanup (remote directories confirmed nonexistent). No real SD card was inserted this time, so the `--real-card` items of L-40–L-42 were not executed; this read-only path had already been individually verified in a previous manual smoke test.
