# NAS PhotoSync Windows Real-Device Acceptance Guide

> Document type: Real-device acceptance guide
> Status: Executed (2026-12-11 full regression; 2026-12-15 supplemented Python 3.12/3.13/3.14; 2026-12-22 coding-specific automated regression and R-09/R-30 isolated real-device retests passed; R-06 hardware blockage)
> Last updated: 2027-01-01
> Audience: Maintainers performing Windows real-device regression
>
> Related documentation:
> [`../design/watch-mode-design.md`](../design/watch-mode-design.en.md) (watch design),
> [`../design/card-detection-design.md`](../design/card-detection-design.en.md) (identification and volume enumeration),
> [`../design/audio-notification-design.md`](../design/audio-notification-design.en.md) (sound and notification design),
> [`../../user/commands.md`](../../user/commands.en.md) (Commands and exit codes),
> [`../roadmap.md`](../roadmap.en.md) (Uncovered gaps)
>
> Scope: Windows 10/11, Python 3.12+, uv, system OpenSSH Client (SFTP backend).
> Objective: Complete `nasphotosync watch`'s Windows real-device regression without affecting production photos or the ledger.
> Tools: `devtools/smoke/windows/config.win-e2e.example.yaml`, `devtools/smoke/windows/setup-win-e2e.ps1`, `devtools/smoke/windows/run-win-smoke.ps1`, `devtools/smoke/windows/run-win-functional-smoke.ps1`.

---

## 1. Summary of Current Findings

2026-12-11 Regression tests R-01 to R-36 were completed as planned on Windows 11 + Python 3.14: `watch`; real card reader upload, ledger, sound, and notifications have all undergone real-device verification; R-06 (fixed disk card reader, BusType failure scenario) was marked BLOCKED due to hardware unavailability. On 2026-12-15, full testing, TestPyPI installation, and `watch` smoke tests were supplemented using Python 3.12/3.13/3.14. On 2026-12-22, specialized coding automation regression and isolated real-device retesting of R-09/R-30 were completed: an isolated test configuration derived from real SFTP and WebDAV setups was used, writing only to a temporarily created remote test directory that was cleaned up afterward, without touching the actual photo or ledger directories; R-06 remains BLOCKED. Detailed original evidence is stored in a local archive directory and is not distributed with the repository or sdist; this document retains only reproducible steps, criteria for judgment, and a summary of current results.

Windows does not implement udev automatic triggering, automatic unmounting, MTP/PTP, or auto-start on boot; these are scope limitations rather than regression failures. Linux-side identification and udev acceptance can be found in [`../design/card-detection-design.md`](../design/card-detection-design.en.md) and [`../test-plans/`](../test-plans/README.en.md).

---

## 2. Regression Checklist and Criteria for Judgment

| ID | Items | Criteria | Current Results |
|---|---|---|---|
| R-01 | Python + `uv sync` | Independent `.venv`, no replication of Linux environment | Pass |
| R-02 | OpenSSH Client | `ssh` / `sftp` / `ssh-keygen` are all functional, watch preflight passed | Pass |
| R-03 | PowerShell notification precedes | PowerShell executable; can revert toast bubbles upon failure | Pass |
| R-04 | Built-in card reader | BusType SD/MMC recognizable, real upload successful | Pass |
| R-05 | USB card reader | Drive letter enumeration and upload normal | Pass |
| R-06 | Fixed disk card reader | Can handle `--mount-point` when BusType unavailable | BLOCKED: No hardware |
| R-07 | Standard USB flash drive | Ignore and continue waiting, no sound/no notification, do not access NAS | Pass |
| R-08 | Card ID Consistency | The same card has consistent IDs across internal/USB card readers | Pass |
| R-09 | Paths with Spaces and Non-ASCII Characters | Projects, configurations, cache, logs, and mount point paths can contain spaces or Chinese characters; configurations must remain UTF-8 without BOM | Pass (Re-test Chinese/space paths and invalid encoding configurations on 2026-12-22 using real SFTP/WebDAV isolated directories) |
| R-10 | Card Inserted Before Startup | Identify immediately and sync once, exit code 0 | Pass |
| R-11 | Card Inserted After Startup | Poll to detect and sync, exit code 0 | Pass |
| R-12 | No Card Timeout | Exit code 3 upon receiving a wait timeout notification | Pass |
| R-13 | Ctrl+C | Exit code 130 without sending a notification | Pass |
| R-14 | Operation Lock Conflict | Exit code 1 in non-blocking scenarios, output WARNING | Pass |
| R-15 | Do Not Automatically Unmount | The drive letter remains after synchronization | Pass |
| R-16 | Exit Code | 0/1/2/3/130 consistent with user command documentation | Pass |
| R-17 | New photo upload | Renaming, media time, and ledger events are correct | Pass |
| R-18 | No new photos/fast skip | Second run does not retransfer; rolling verification is normal | Pass |
| R-19 | `--dry-run` | Classify only, no hashing, no upload, no write to NAS | Pass |
| R-20 | Full/verification parameters | `--full-hash`, `--no-fast-path`, `--verify-sample` take effect | Pass |
| R-21 | NAS failure | Exit 1, failure sound + critical notification including reason | Pass |
| R-22 | Local cache | Cache path, cleanup, and SSD detection conservative judgment are normal | Pass |
| R-23 | status / ledger | Commands such as status and ledger pull are normal | Pass |
| R-24 | Success/failure sounds | Audible rise/fall tone | Pass |
| R-25 | Sound mode | auto/buzzer audible; desktop/off silent; volume ignored | Pass |
| R-26 | Result notifications | Notifications appear for start, sync completion, no new photos, and failure | Pass |
| R-27 | Toast fallback | Bubble notification appears when Toast is unavailable | Pass |
| R-28 | Notification switches | mode, notify_started, notify_no_photos, show_mount_point take effect | Pass |
| R-29 | Preflight failure notifications | Exits with code 2 and receives error notification on invalid parameters or missing OpenSSH | Pass |
| R-30 | Chinese, multiline, and special characters | Title/body Chinese, multiline, emoji, `&<>`, and control characters/isolated surrogates do not garble or break scripts; Toast XML can be strictly parsed | Pass (backend verification of emoji/control characters/isolated surrogates after real-device notification on 2026-12-22; fallback to bubble when Toast is unavailable) |
| R-31 | PowerShell missing | Skips notification, logs a warning once, and synchronization is unaffected | Pass |
| R-32 | Uninstall notification does not appear | Windows does not uninstall, notify_ejected is not triggered | Pass |
| R-33 | Automated testing | No POSIX import errors; Windows-specific branch executed with no failures/errors | Pass |
| R-34 | Startup script | `scripts\nas-photosync-watch.cmd` parameter passthrough works normally; script is pure ASCII and does not modify the session code page | Pass |
| R-35 | Test configuration template | feedback.sound / feedback.notifications take effect | Pass |
| R-36 | Logs are clean | No Traceback or exceptions caused by POSIX-specific commands | Pass |

### 2.1 2026-12-22 Specialized encoding isolation retest on real devices

This round of testing uses only a temporarily created local test root directory containing Chinese characters and spaces, along with isolation test configurations derived from actual SFTP and WebDAV settings. Remote photo and ledger directories both point to the temporarily created isolation directory, which was deleted after testing and did not read from or write to the actual photo or ledger directories.

- **R-09**: Both SFTP and WebDAV backends completed simulated card `watch` upload (exit code 0, `status` shows 3 photos processed); configuration, card, cache, logs, and mount point paths all contain Chinese characters and spaces. The generated configuration is UTF-8 without BOM, and Chinese path values can be correctly read back by `Config`; logs can be strictly decoded as UTF-8, with no NUL bytes, LF line endings, Traceback, or traces of POSIX-specific commands. Saving the same configuration as GBK and UTF-16 files and running `status` both return exit code 2, output UTF-8 prompts, no Traceback, no creation of status/cache directories, and unchanged original file bytes.
- **R-30**: `feedback-test --notification --json` call on real device returns `status=ok`; due to unregistered AUMID, Toast falls back to `windows-balloon` as expected. Subsequently, using the actual notification backend, texts in Chinese/multi-line/emoji/`&<>` and texts containing `\x01`, `\x1b`, `\x7f`, and isolated surrogate pairs were sent twice, both returning `status=ok` and `backend=windows-balloon`, with no crashes or notification failures. Strict parsing of Toast XML is covered by automated unit tests.

---

## 3. Environment and Isolation Test Preparation

Recommended separation: code working copy, test configuration and data, test logs, and NAS isolation test directory should be kept separate. Windows and Linux must not share the same `.venv`; on Windows, `uv sync` must be re-executed, and virtual environments, caches, or coverage artifacts must not be copied from Linux.

Obtain the code using a Git bundle (preserving history) or a zip snapshot; a SHA-256 checksum can be provided alongside the delivery package. Create an isolated environment:

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\setup-win-e2e.ps1 `
    -NasHost YOUR_NAS_HOST -NasPort 22 -NasUser YOUR_NAS_USER
```

To test paths containing spaces, use `-TestRoot` with spaces and add `-Force`. The script validates parameters used in configuration or as paths (rejecting line breaks/control characters, validating port ranges, escaping YAML strings), generates configurations from templates, creates simulated cards, empty cards, and standard USB drive directories, establishes isolated ledger/database/log/cache directories, and does not write to user default configurations. After generation, verify that the SSH host, username, private key, known_hosts, and photo root in the configuration are correct; the template enables strict host key verification and batch mode by default, with remote photo/ledger directories pointing to NAS isolated test directories.

First confirm SSH and host keys:

```powershell
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST echo ok
ssh-keygen -F "YOUR_NAS_HOST" -f C:\Users\YOUR_USER\.ssh\known_hosts
# For non-default ports: ssh-keygen -F "[YOUR_NAS_HOST]:PORT" -f ...
```

OpenSSH uses plain hostname records for the default port 22 and only uses `[host]:port` for non-default ports; NAS PhotoSync follows the same rules. NAS PhotoSync neither disables host key verification nor prompts interactively for passwords.

---

## 4. Automated Smoke Testing

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1
# When both code style and type need to be checked:
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1 -IncludeLint
```

Scripts check uv, dependency synchronization, CLI imports, timezone data, watch help, and full testing. Windows skips many POSIX cases, so full testing consistently uses `--no-cov`; coverage gates execute only on Linux coverage jobs. Passing criteria: all script outputs pass; tests have no failed/error results; skipped items are allowed but must record reasons (Windows and Linux skip sets differ, judged by "no failures, no errors"). Before starting, scripts unify this process's `[Console]::OutputEncoding`, `[Console]::InputEncoding` and `$OutputEncoding` to UTF-8 without BOM; logs use a single UTF-8 without BOM and LF line-ending write function; logs are saved in the test directory logs, viewable via `Get-Content -Encoding UTF8`, and post-smoke confirmation ensures logs strictly decode as UTF-8, contain no NULs, and Chinese `watch --help` is readable:

Functional smoke tests symmetrical to Linux use shared Python cores, do not access real NAS/real card readers, and isolated directories are automatically cleaned by default:

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1
# Optional real card read-only checks and triple-backend isolated directories:
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1 `
    -Backends local,sftp,webdav -RealCard E:\
```

See [`functional-smoke-test-plan.md`](functional-smoke-test-plan.en.md) for unified workflows, isolation constraints, pytest division of labor, and coverage boundaries. Real card reader, sound, and notification items in this plan's R-04/R-05/R-24–R-31 are not included in the automated functional smoke test and still require manual re-verification according to this plan after changes.

Functional smoke on Windows automatically covers paths with spaces/Chinese, absolute drive-letter path form, `scripts\nas-photosync-watch.cmd --help` argument forwarding, and invalid configuration encoding; real drive-letter auto-enumeration, fixed-disk readers, Toast/balloon notifications, and notification display still require manual verification according to this plan.

```powershell
$log = Get-ChildItem "$TestRoot\logs\smoke-*.log" | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content -LiteralPath $log.FullName -Encoding UTF8 -TotalCount 20
```

Additionally, run a coding subset in a regular PowerShell session that **clears `PYTHONUTF8` / `PYTHONIOENCODING`** to verify test self-consistency rather than relying on the global UTF-8 environment; CI's `test-windows` job runs the complete test suite under `PYTHONUTF8=0` and ensures on Linux/Windows runners that `openssl` is within `PATH` to prevent TLS probe use cases for self-signed certificates from being skipped. `run-win-smoke.ps1` defaults to setting `PYTHONUTF8=1` for child processes; when verifying non-UTF-8 environments, explicitly add `-KeepPythonEnv` to preserve the current unset state:

```powershell
Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1 -TestRoot $TestRoot -KeepPythonEnv
uv run pytest tests/integration/test_webdav_probe.py tests/integration/test_scripts.py --no-cov
```

`tests/integration/test_scripts.py` automatically overrides Chinese output in PowerShell and script runtime validation between Windows PowerShell 5.1 and pwsh 7 (if installed); `test_webdav_probe.py`'s Chinese assertions also do not depend on `PYTHONUTF8`. This document does not record specific passed/skipped counts to avoid drift with changing test suites.

Supplementary notes on TLS self-signed certificate probe use cases (2026-12-22): `openssl` must be in `PATH` (related use cases will automatically skip if missing):

```powershell
uv run pytest tests/integration/test_webdav_probe.py -v --no-cov
```

- `test_probe_self_signed_certificate_with_and_without_ca_file`: Actually executed and passed;
- `test_probe_tls_server_name_overrides_certificate_hostname`: Actually executed and passed, verifying `--tls-server-name`;
- `test_probe_insecure_flag_allows_self_signed_with_warning`: Executed successfully and passed;
- The remaining `world-readable password`, `symlink`, parent directory symbolic link, and FIFO use cases are POSIX-specific scenarios and are skipped as expected on Windows.

---

## 5. Key Manual Acceptance Steps

The following commands are executed by default in the root directory of the code working copy, using test configuration `$Cfg` and test root `$TestRoot`. After each command is executed, check `$LASTEXITCODE`.

- **No Card Timeout (R-12)**: Run `watch --timeout 5` without inserting a card; after about 5 seconds, exit with code 3, and the logs show waiting and timeout messages, with no Traceback.
- **Missing OpenSSH (R-29)**: Temporarily remove OpenSSH from the current session PATH to confirm that ssh cannot be found; run watch to exit with code 2, and the logs indicate missing OpenSSH; restore the PATH after inspection.
- **Ctrl+C (R-13)**: Press Ctrl+C during the waiting phase to exit with code 130; the logs record user interruption, and running again can normally acquire the lock. If the terminal displays other exit codes, refer to the logs and actual `$LASTEXITCODE` for verification.
- **Non-blocking status during waiting (R-23)**: Window A runs `watch --timeout 60`, and Window B runs `status`; B returns 0 within seconds while A is still waiting.
- **Simulated Card Upload (R-10/R-17)**: `watch --mount-point "$TestRoot\SD_CARD" --no-eject` exits with code 0; the logs identify the camera card and upload simulated photos, with files and ledger segments appearing in the NAS isolated directory, and the local status count increasing.
- **Empty Card (related to R-18)**: `watch --mount-point "$TestRoot\EMPTY_CARD" --no-eject` exits with code 0, reports no photos, and neither uploads nor adds new ledger events.
- **Regular USB Flash Drive (R-07)**: `watch --mount-point "$TestRoot\USB_DRIVE" --timeout 10` exits with code 3; it is not recognized as a camera card and does not perform uploads.
- **Real SD Card (R-04/R-05/R-15)**: After confirming the drive letter, run `watch --mount-point E:\ --no-eject` or use `--mount-point` for automatic enumeration; exits with code 0, photos are uploaded to the NAS isolated directory, new ledger events are added, and the drive letter remains after synchronization. When the card reader is recognized as a fixed disk, the program attempts to read BusType; if BusType fails, an explicit drive letter is used.
- **Second Run (R-18)**: Running the same card again exits with code 0, no new photos are added, the number of photos on the NAS does not increase, and no duplicate upload events are generated.
- **Paths with Spaces and Non-ASCII Characters (R-09)**: Regenerate configurations with `-TestRoot` containing spaces and Chinese characters respectively, and run simulated card uploads; the configuration/card/cache/log/mount point paths remain successful, with no path parsing or quote errors; the generated `config.yaml` is UTF-8 without BOM, and Chinese values can be correctly read back by `Config`. Manually save the configuration as GBK/ANSI or UTF-16 and then run `nasphotosync --config <path> status`; it should return code 2, prompting to save as UTF-8 with no Traceback/SQLite database writes.
- **Operation Lock Conflict (R-14)**: Window A holds the operation lock with Python for a period of time, while Window B immediately runs watch; B exits with code 1, and the logs indicate that a task is already running and multi-card/concurrent operations are not supported; after A releases the lock, normal synchronization can proceed without unhandled lock exceptions.
- **Dry-run and Full Parameters (R-19/R-20)**: Dry-run only categorizes media without hashing/uploading/writing lists, leaving the number of NAS files unchanged; `--full-hash` / `--no-fast-path` makes all media candidates; `--verify-sample 1` validates only a small sample.
- **NAS Failure (R-21)**: Temporarily points to an unreachable host, exits with code 1; failure sound and critical notification include the reason.
- **Automatic Drive Letter Enumeration (R-04/R-05)**: Ensures the target card is the only valid candidate before running watch without `--mount-point`; can automatically enumerate actual drive letters. When multiple valid cards exist, processes only the first path listed and ignores others.

- **Special Character Notification (R-30)**: Confirms that titles/bodies displaying Chinese, multiple lines, or emojis render correctly; notifications do not crash when containing abnormal text such as `\x01`, `\x1b`, or isolated surrogate pairs, and Toast XML remains parsable (covered by automated unit tests; use real-device notification testing or construct anomalous filenames to trigger failure notifications and confirm no data loss). Windows terminal garbled Chinese and notification display are due to different encoding boundaries and should not be used to determine notification failure.

Log Inspection (R-36):

```powershell
Select-String -Path "$TestRoot\logs\nasphotosync.log" `
    -Pattern 'Traceback|fcntl|os\.uname|findmnt|udisksctl|\bsudo\b|\bbeep\b'
Get-Content -Encoding UTF8 -Tail 100 "$TestRoot\logs\nasphotosync.log"
```

Acceptance criteria: No Traceback errors, no exceptions caused by missing POSIX-specific capabilities, logs strictly decodable as UTF-8 with readable Chinese; expected prompts like "Windows does not support automatic unmounting" are permitted.

---

## 6. Sound and Notification Acceptance Criteria

Test configuration defaults to auto for sound and notifications. Upon successful sync, an ascending tone should play and a start/completion notification appear; for no new photos, a start/no new photos notification appears; on failure, a descending tone plays and a start/failure notification appears. If Toast is unavailable, bubble fallback is allowed. Since Windows does not perform automatic unmounting, no unmounting notifications will occur.

Key finding: Windows 11 silently discards Toasts without registered AUMIDs; calls succeed but neither banners nor the Action Center appear. Therefore, before sending notifications from the backend, verify whether the app exists in the Start menu list; otherwise, trigger bubble fallback. To determine if a notification is visible, rely on actual screen/Action Center display rather than exit codes alone. WinRT Toast types may be unavailable under PowerShell 7, triggering automatic bubble fallback; Start menu enumeration, WinForms, and watch exit codes remain unaffected.

If the machine lacks a buzzer or the system beep API is unavailable, silent degradation is permitted, but it must not affect the sync exit code. Disable sound if you wish to avoid repeated alerts; disable notification mode or separately turn off start/no new photos notifications when notifications are unnecessary. Notification dwell time only approximates effectiveness on Windows. Additional verification required: Exit 3 with no card timeout and receive a wait timeout notification; exit 2 for missing OpenSSH or invalid parameters and receive an error notification; Ctrl+C does not send notifications; missing PowerShell triggers only one warning with no impact on synchronization.

---

## 7. Quick Reference for Exit Codes

| Exit Code | Meaning | Typical Scenarios |
|---|---|---|
| 0 | Success | Upload complete, no new photos, empty card |
| 1 | Sync Failure | NAS unreachable, authentication failed, upload failed, card removed, lock conflict |
| 2 | Configuration/Environment Errors | Invalid parameter, missing OpenSSH, missing WebDAV extra |
| 3 | Wait timeout | No valid card detected despite timeout expiration |
| 130 | User interrupted | Ctrl+C |

The complete command and exit codes shall be subject to [`../../user/commands.md`](../../user/commands.en.md).

---

## 8. Judgment Criteria and BLOCKED Conditions

Minimum conditions for regression to be judged as DONE: All automated smoke tests pass without failure; no card timeouts, missing OpenSSH, Ctrl+C, concurrent status checks, or paths containing spaces as expected; at least one real SD card upload completed; no new photos found on the second run; empty cards, standard USB flash drives, lock conflicts, automatic unmounting, and automatic drive letter enumeration as expected; no platform-related Tracebacks in logs; results written into this document and synchronized to the roadmap gap.

2026-12-11 Judgment: Minimum conditions met, but R-06 fixed-disk card reader is outside minimum conditions, marked as BLOCKED; regression conclusion for this round is DONE. If Windows cannot access NAS, projects dependent on NAS such as uploads, ledger, full synchronization of empty cards, and lock conflicts must be marked as BLOCKED; regression acceptance cannot be marked as DONE. Windows platform behaviors unrelated to NAS can first be verified using simulated cards and automated tests.

Currently uncovered items: R-06 fixed-disk card reader/BusType failure; actual RAW-only cards; multiple physical cards inserted simultaneously. See [`../roadmap.md`](../roadmap.en.md) for unified follow-up hardware gaps.

---

## 9. Clean Up Test Environment

After confirming test completion, delete only the isolated test directory and the NAS isolated test directory (verify path correctness before deletion). Do not delete the production photo directory, production ledger directory, or code repository.

---

## 10. Safety and Scope Notes

Do not disable SSH host key verification or use password authentication; Windows should not automatically eject/unmount SD cards; PTP/MTP not supported, only card readers mounted as disks; Windows primarily uses single-instance watch, no auto-start on boot, `watch --loop` exists but is not a recommended deployment method for Windows; test configuration points only to the NAS isolated directory, do not change the photo root to the production photo directory.
