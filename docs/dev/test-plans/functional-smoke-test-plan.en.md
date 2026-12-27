# Functional Smoke Test Plan (Linux / Windows)

> Document type: Real-device Acceptance Test Plan / Semi-Automatic Smoke Testing Guide
> Status: Current
> Last updated: 2026-12-27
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
- `devtools/smoke/windows/run-win-functional-smoke.ps1`: Thin Windows wrapper that invokes the shared Python entry point after standardizing console/pipeline UTF-8 encoding;
- `devtools/smoke/` shared core: `flows`, `isolation`, `remotes`, `runner`, `scenarios`, and other modules that host cross-platform workflows, mixed media, negative scenarios, and platform-specific checks.

Suitable for execution in the following scenarios:

- Perform an end-to-end regression test after modifying the sync pipeline, ledger, upload/validation, configuration, CLI, or platform adaptation;
- Before release or major refactoring, conduct isolated smoke tests using the three backends of a real NAS: `local` / `sftp` / `webdav`.
- Verify core sync, deduplication, verification, audit, and recovery behavior when no real SD card is available;
- With a real SD card, additionally verify read-only recognition, preview, and online dry-run.

This plan does not replace unit tests, integration tests, or dedicated real-device acceptance:

- Automated quality gates still rely on `pytest`, coverage, ruff, mypy, documentation checks, and script tests;
- Actual installation of Linux udev/systemd units, automount/unmount, and visible desktop sound/notification still require manual acceptance according to [`../design/card-detection-design.md`](../design/card-detection-design.en.md), [`../design/audio-notification-design.md`](../design/audio-notification-design.en.md), and `scripts/diagnose-udev.sh`;
- Docker/NAS containers, fnOS WebDAV specifics, and Windows hardware regression are detailed in [`nas-docker-test-plan.md`](nas-docker-test-plan.en.md), [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.en.md), and [`windows-test-plan.md`](windows-test-plan.en.md) respectively;
- Do not execute `sudo`, do not unmount the real SD card, and do not modify system mount or udev configurations.

### 1.1 Division of Labor with pytest

Functional smoke tests and existing automated tests share some user behaviors but serve different purposes:

| Behavior | Main pytest coverage | Functional smoke testing |
|---|---|---|
| Configuration parsing, default values, invalid values, encoding errors | `tests/app/test_config.py`, `tests/app/test_config_parsers.py`, `tests/cli/commands/test_config.py` | Cover end-to-end entry points for template profiles, overwrite refusal/`--force`, migration, non-TTY interaction, and invalid encoding |
| `inspect` / `preview` / parameter exit codes | `tests/cli/`, `tests/source/` | Verify actual directory behavior for synthetic camera cards, empty cards, regular USB drives, mixed media, and the video switch |
| `sync` / `watch` / locks / hooks | `tests/integration/test_local_backend.py`, `test_watch_flow.py`, `tests/app/test_hooks.py` | Chain first sync, fast skip, timeout, `started`/`success`/`no_photos` hooks, lock conflicts, and signals through real CLI subprocesses and an isolated file system |
| WebDAV protocol, MOVE, TLS, no overwriting | `tests/target/test_webdav*.py`, `tests/integration/test_webdav_backend.py` | Verify the complete upload, verification, and conflict resolution paths on a real HTTP/WebDAV server |
| Ledger, audit, verification, rebuild, reconcile, and recovery | `tests/ledger/`, `tests/cli/`, `tests/sync/` | Verify state transitions between multiple real commands, negative detection, and recovery flows |
| Script templates, packaging, Windows compatibility | `tests/integration/test_scripts.py`, `test_packaging.py` | Verify wrapper argument forwarding, encoding, and the smoke script's own cleanup/safety boundaries |

Therefore, do not delete or weaken pytest test cases; the purpose of smoke tests is to verify real entry points and real file system/service combinations, not to duplicate all branch assertions.

---

## 2. Security and isolation constraints

The script defaults to creating a temporary root directory (POSIX permissions `0700`), with all local paths confined within it:

- Configuration files are placed in `<root>/<backend>/config/config.yaml` (POSIX `0600`; Windows skips the POSIX permission check);
- Global checks use an isolated directory whose name contains spaces and Chinese (such as `aux local 中文 空格`) to cover paths with spaces/non-ASCII characters;
- `state.dir`, `cache.dir`, `logging.file`, and hook event outputs all point to the root directory;
- Synthetic cards (camera card, empty card, regular USB drive, duplicate content card, mixed media card, and out-of-DCIM media card) are all generated by the script;
- Hooks and the lock helper process use independent Python helpers without relying on `/bin/sh`, consistent on both platforms;
- All backend configurations enforce `source.eject: never`, `feedback.sound.mode: off`, and `feedback.notifications.mode: off`, and enable `transfer.verify.mode: hash`;
- Real SD cards only perform `inspect`, `preview`, and `sync --dry-run`, without writing or unmounting;
- Real configurations extract connection fields in read-only mode and do not use the production photo root or ledger root therein.

When using a remote backend, an isolation root directory must be explicitly provided and meet the following security conditions:

- The path must be an absolute POSIX path, cannot be `/`, and cannot contain `.` or `..`;
- The path must include the string `smoke` to prevent accidental pointing to the production photo directory or ledger directory;
- The parent directory must already exist, while the isolation root directory itself must **not exist**; the script refuses to reuse existing directories;
- After creating the isolation root directory, the script writes a marker file `.nas-photosync-smoke-marker`, and pre-creates empty `photos/` and `ledger/` subdirectories;
- Before cleanup, it reconfirms the existence of the marker file, then deletes only the isolation root directory created by the script; if the marker is missing, deletion is refused and failure is reported;
- SFTP cleanup is executed via `ssh` with strict host key verification; WebDAV cleanup reuses `devtools/probes/webdav_probe.py`'s authenticated/TLS client for recursive `DELETE`;
- Compare local business state and remote directory tree snapshots before and after `sync --dry-run` to verify zero writes.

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

The CI job `Functional smoke (Linux local)` automatically runs the default `local` backend smoke test on pushes to `master` and on pull requests; three-backend and real-card checks are still run manually by maintainers as needed.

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

### 4.1 Global Commands, Configuration, Error Paths, and Platform-Specific Checks

| ID | Behavior | Criteria |
|---|---|---|
| L-01 | `config init --profile client-local` Template Generation | Exits with 0; files generated; permissions under POSIX `0600` (Windows skips permission bit check) |
| L-02 | Default refusal for existing config and `--force` overwrite | Without `--force` exits 2 and leaves original file bytes unchanged; `--force` updates according to profile while preserving other fields |
| L-03 | Generate `client-sftp` / `client-webdav` / `nas-docker` templates | Exit 0, mode `0600`; backend and `nas-docker` container paths/loop settings are correct |
| L-04 | No template configured, executes `doctor --offline --json` | Exit 1; `status=error`, and `required_fields` explicitly reports missing required fields |
| L-05 | Run `config init --interactive` without a TTY | Exit 2 without creating a config file |
| L-06 | `config migrate --dry-run` and write-back | Exit 0; dry-run does not modify the file; write-back creates a `0600` backup, migrates fields correctly, and is idempotent when repeated |
| L-07 | Invalid UTF-16 configuration and invalid CLI arguments | Exit 2; prints a UTF-8 hint without Traceback; invalid config bytes remain unchanged |
| L-08 | `inspect` reads camera card / empty DCF card / regular USB drive | Camera card balanced/manual true with 3 media; empty card manual true and balanced reason `empty_dcf_card`; USB drive exits 1 with reason `no_dcim`; path includes a trailing separator |
| L-09 | `inspect` reads mixed media card and video switch | JPG/HEIF/video/sidecar counts are correct; with `media.include_videos: false`, `videos_enabled=false`, `media_total` excludes videos while `video_count` is retained |
| L-10 | `preview --json` previews camera card and mixed media card | Exit 0; total/candidate counts are correct; no SQLite cache is created |
| L-11 | `feedback-test --check-only --json` | Exits with 0; schema version matches `check_only` |
| L-12 | `verify-card` error/incomplete/out-of-scope scenarios | Regular USB drive `error` exits 1; missing path `error` exits 2; uninitialized manifest `--quick` is `incomplete` and exits 1; media outside DCIM is `not_safe` with `out_of_scope=1` |
| L-13 | `watch` single/`--loop` timeout on regular USB drive | Exit 3; no hooks are triggered and no local business writes occur |
| L-14 | `sync` with unknown device | Exit 1; `status=mount_not_found`, `uploaded=0`, `failed=0` |
| L-15 | `sync` with unwritable target photo directory | Exit 1; `status=target_unwritable`, `uploaded=0`, and no success/no_photos hooks are triggered |
| L-16 | Independent subprocess holds the local operation lock | Manual `sync --json` exits 1 with `status=lock_busy`; `sync --udev` exits 0 with `lock_busy`; no hooks are triggered |
| L-17 | Linux platform-specific checks | `system status` and install/uninstall `--dry-run` exit 0 and report no changes; `watch --loop` returns 0 on SIGTERM and 130 on SIGINT |
| L-18 | Windows platform-specific checks | Synthetic card path is an absolute drive-letter path; `scripts\nas-photosync-watch.cmd --help` exits 0 and forwards `--timeout` |
| L-19 | Isolated paths containing spaces/Chinese | All global checks pass under an isolated directory containing spaces and non-ASCII characters |

### 4.2 Core Sync, Verification, and Recovery Flow Repeated per Backend

Execute separately for each backend in `--backends` using independent configuration, Status, and composite card:

| ID | Behavior | Criteria |
|---|---|---|
| L-20 | Prepare remote isolation root (remote backend) | Parent directory exists, root directory is brand new, write marker and create empty `photos`/`ledger` |
| L-21 | Preflight on `doctor --json` | Exit 0; Status `ok`; backend name correct |
| L-22 | `sync --dry-run --json` zero-write preview | Exit 0; `uploaded=0`, `failed=0`; before/after comparison of local state/cache business rows and remote directory tree shows no business writes |
| L-23 | First `sync --json` sync: 3 media items | Exit 0; `uploaded=3`, `verified=3`, `failed=0` |
| L-24 | External hook event | JSONL contains `started` and `success` with `uploaded=3` |
| L-25 | `status --json` | Exit 0; `processed=3`, `present=3` |
| L-26 | `verify-card --json` | Exit 0; Conclusion `safe`, `backed_up=3` |
| L-27 | `verify-card --quick --json` | Exit 1; verdict may only be `likely_safe`/`incomplete`, never `safe`; manifest was used |
| L-28 | `verify-card --offline --json` | Exit 1; verdict `likely_safe`; `remote_checked=false` and `offline=true` |
| L-29 | `audit --hash` | Exit 0; NAS file and ledger locations are both 3, missing/changed/unregistered are all 0 |
| L-30 | `reconcile` | Exit 0; 3 files found, `present=3`, `missing=0` |
| L-31 | `ledger pull --force` and `ledger export` | Exit 0; exported file mode `0600` (skipped on Windows); every line is valid JSONL with at least 3 `uploaded` entries |
| L-32 | `rebuild` rebuilds cache | Delete `cache.db` first; rebuild exits 0 and reports local mirror replay; after rebuild `processed=3`, `present=3` |
| L-33 | Second `sync --json` | Exit 0; status `success`, `uploaded=0`, `failed=0` |
| L-34 | `watch --mount-point ... --no-eject` | Exit 0; new hooks contain `started`/`no_photos`, `uploaded=0`, and no `success` |
| L-35 | `sync --full-hash --json` | Exit 0; status `success` and no re-upload |
| L-36 | Synchronize empty DCF card | Exit 0; status `no_photos`; new hooks contain `started`/`no_photos` and no `success` |
| L-37 | Synchronize regular USB drive | Exit 1; `status=not_camera_card`, `uploaded=0`, hooks not triggered |
| L-38 | Synchronize cards with duplicate content | Exit 0; status `success` and identical content is not uploaded again |
| L-39 | Synchronize with name conflict but different content | Status `success`; original file is preserved without overwrite, one new item is uploaded with `verified=1`, and a `success` hook with `uploaded=1` is triggered |
| L-40 | Post-conflict `audit --hash`, `status`, and `verify-card` | Files and ledger locations are both 4; `processed=4`, `present=4`; card verification remains `safe` (`backed_up=3`) |
| L-41 | `verify-card` after adding an unuploaded photo | Exit 1; `status=not_safe`, `not_uploaded=1`, `backed_up=3`, and the issue list contains that file |
| L-42 | `ignore --path` and `verify-card --strict-ignored` | Default verification allows `ignored=1` and is `safe`; strict mode exits 1 with `not_safe`; subsequent sync does not upload the ignored file |
| L-43 | `restore HASH` and re-upload | `restore` writes 1 forgotten event; verification becomes `not_safe`/`forgotten=1`; sync re-uploads 1 item; verification returns to `safe`/`backed_up=4`; `audit` reports 5 files and ledger locations, `processed=5`, `present=5` |

### 4.3 Mixed Media and Local Negative Ledger Scenarios

The following scenarios use separate local-backend isolated environments and do not access a real NAS:

| ID | Behavior | Criteria |
|---|---|---|
| L-50 | Mixed media card syncs JPG/HEIF/video | 3 media items are uploaded and hash-verified; the `XMP` sidecar is counted but not copied; `verify-card` is `safe` with sidecar total 1; `audit --hash` is clean with 3 items |
| L-51 | Sync mixed card with `media.include_videos: false` | Only 2 items (JPG/HEIF) are uploaded; `verify-card` exits 1, is `not_safe`, reports video `not_uploaded=1`, and includes `videos_disabled_by_config` warning |
| L-52 | Verification/audit/reconcile/recovery after deleting a local NAS file | `verify-card` reports `missing_on_nas=1`; `audit` reports `Missing: 1`; `reconcile` reports `missing=1`; after `restore --missing --yes`, sync re-uploads and verification returns to `safe` |
| L-53 | Tamper with a local NAS file's content | `verify-card` reports `remote_size_mismatch=1`; `audit` reports `Changed content: 1`; after restoring original content, audit is clean |
| L-54 | Add an unregistered file under the photo root | `audit --hash` reports `Unregistered: 1`; after deletion, audit is clean |

### 4.4 Optional Read-Only Check for Real SD Cards

When `--real-card PATH` is provided (Windows can pass drive letters such as `E:\`), additionally execute:

| ID | Behavior | Criteria |
|---|---|---|
| L-60 | `inspect` reads the actual card | balanced identifies as a camera card with media count greater than 0 |
| L-61 | `preview --json` reads the actual card | Status `success` and total count greater than 0 |
| L-62 | `sync --dry-run --json` reads the actual card | Status `success`, `uploaded=0`, `failed=0` |

The actual card check only scans and reads metadata; it does not upload, write inventories, update ledgers, or unmount.

---

## 5. Overriding boundaries and manual supplements

The script deliberately focuses on user behavior and isolates smoke tests, avoiding duplication of all branches in automated unit tests and excluding items requiring system privileges or hardware observation:

| Not covered or only partially covered | Description / Supplementary method |
|---|---|
| Actual installation and triggering of Linux udev rules/systemd units and `--automount` mount/unmount | Requires root, real block devices, and systemd; the script only verifies `system ... --dry-run`, and manual acceptance follows the installation docs and `scripts/diagnose-udev.sh` |
| Sound is actually audible, desktop notifications are actually visible | Scripts disable feedback and use `feedback-test --check-only`; actual desktop verification performed manually according to notification documentation |
| Windows Toast/balloon notifications, real drive-letter auto-enumeration, fixed-disk readers, and real reader hardware | Verified by manual items such as R-04/R-05/R-25–R-31 in the Windows test plan; functional smoke automatically covers paths with spaces/Chinese, absolute drive-letter path form, `.cmd --help`, and invalid config encoding |
| `ledger import --from-nas` / `audit --adopt` | Depends on `exiftool` or substantial download traffic; accepted through specialized testing and real library validation |
| Destructive negative scenarios on remote backends (deleting/tampering/adding NAS files) | Automated negative audit/recovery runs only on the local backend; real SFTP/WebDAV runs non-destructive flows only, and destructive scenarios are covered by specialized tests |
| Bulk large files (videos, long transfers) for real keys/hosts | Covered by upload security unit tests and Docker/WebDAV real-device plans |
| Real SD card upload and unmount | Smoke only performs read-only checks on real cards; upload/unmount are verified on real devices according to card detection and the Windows test plan |
| Docker images, Compose, NAS containers | See NAS Docker Test Plan and Docker CI smoke test. |

If user commands or configuration behaviors are added later, steps should first be supplemented here or clearly assigned in the corresponding design test plan to avoid script and document drift.

---

## 6. Recent Execution Summary

On 2026-12-25, the default `local` backend was run on a Linux development machine (including the new configuration/error paths, mixed media, local negative ledger, and Linux platform-specific checks): all 93 checks passed in about 29 seconds. No real NAS was connected and no real SD card was inserted, so SFTP/WebDAV and L-60–L-62 were not executed; Windows real-device items were also not executed this time and need re-verification according to [`windows-test-plan.md`](windows-test-plan.en.md).

On 2026-12-23, the previous flow was run with the `local,sftp,webdav` three backends: all 78 checks passed, the three-backend regression after the shared-core refactor took about 37 seconds, and both SFTP and WebDAV isolated root directories passed marker verification cleanup.
