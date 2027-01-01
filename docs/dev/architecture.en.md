# NAS PhotoSync Architecture Description

> Document type: Architecture volume
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01
> Audience: Developers who need to understand package structure, dependency directions, or runtime assembly
>
> Related documentation:
> [`development.md`](development.en.md) (development guide and quality gate),
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (document index, GitHub repository files),
> [`design/ledger-design.md`](design/ledger-design.en.md),
> [`design/card-detection-design.md`](design/card-detection-design.en.md),
> [`design/watch-mode-design.md`](design/watch-mode-design.en.md),
> [`design/backend-architecture.md`](design/backend-architecture.en.md)

---

## 1. Architectural Background

In the early days, all modules were laid out flat at the `src/nas_photosync/` top level; `main.py` was responsible for assembly, orchestration, manifest policies, uninstallation, and exception mapping, while `cli.py` handled parameter parsing, command implementation, output formatting, and runtime assembly. Logic such as EXIF, SQLite connections, and case-insensitive path lookups was duplicated, and tests relied heavily on patching global variables across modules. The refactoring reorganized packages based on "reasons for change," aiming for single-responsibility files, clear dependency directions, centralized platform differences, injectable dependencies in synchronization flows, and mirrored test directories and source code packages. Current development conventions are governed by Sections 3 and 4 of this document and [`development.md`](development.en.md).

---

## 2. Package Structure

```text
src/nas_photosync/
├── __init__.py / __main__.py     # console_scripts entrypoints and python -m entrypoints
├── app/                          # Composite root: configuration, logging, runtime assembly, run/watch, system integration, doctor, hooks
├── cli/                          # Parameter parsing, command dispatch, output, lock decorators, commands divided by business domain/
├── core/                         # Models, constants, and cross-layer secure file primitives that depend only on the standard library
├── locales/                      # user-visible text JSON (English msgid → Simplified Chinese)
├── systemd/ / udev/              # Sole source of system integration templates (including automount drop-in)
├── platforms/                    # Operating system differences: locks, sounds, notifications, sessions, disks, mounts, systemd, external commands
├── source/                       # Camera card identification, mount point lookup, volume enumeration, card identifiers, unmount lifecycle
├── media/                        # EXIF, HEIF/video container, scanning, hashing, time zones, renaming, path lookup
├── storage/                      # Local SQLite, ledger cache, card manifest, upload batch journal
├── ledger/                       # NAS append-only ledger client
├── target/                       # Destination backend contract and local/SFTP/WebDAV implementations, upload engine
└── sync/                         # Sync pipeline and its stages: discovery, rolling checksum, preview, verification, staging, direct upload, fast skip, import
```

Key module entry points:

| Package | Key Module | Responsibility |
|---|---|---|
| `app` | `config.py` / `config_defaults.py` / `config_parsers.py` / `config_models.py` / `config_validation.py` / `config_wizard.py` | v2 configuration loading, defaults, parse fallbacks, settings models, field validation, and interactive wizard |
| `app` | `runtime.py` / `runner.py` / `services.py` | Single assembly point, run facade, CLI service facade |
| `app` | `watch.py` / `watch_loop.py` / `hooks.py` / `system.py` / `udev_mount.py` | watch one-time/permanent, external hooks, system integration, automount-compatible entry |
| `app` | `doctor.py` / `doctor_messages.py` / `i18n.py` / `logging.py` | preflight diagnostics and messages, interface language negotiation, and safe log formatting |
| `cli` | `parser.py` / `parser_common.py` / `argparse_localization.py` / `program_info.py` / `parsers/` / `commands/` / `context.py` / `output.py` / `decorators.py` | parameter registration and localization, version and license notices, command implementation, configuration context, per-domain output helpers, and operation lock decorators |
| `core` | `results.py` / `events.py` / `photo.py` / `media.py` / `filenames.py` / `fsutil.py` / `preview.py` / `verify.py` / `capture.py` / `feedback.py` / `i18n.py` / `version.py` | results, ledger events, shared media models, extensions, filename safety, file security primitives, preview/verification/capture-time/feedback models, UI text lookup, and version number |
| `platforms` | `locking.py` / `feedback.py` / `sound.py` / `notify.py` / `session.py` / `mounting.py` / `systemd.py` / `disk.py` / `command.py` / `fs.py` / `timezone.py` | platform differences and feedback/mount/system commands, local time zone detection |
| `source` | `cardcheck.py` / `detector.py` / `mounts.py` / `cardid.py` / `lifecycle.py` | Identification, mount/unmount, volume enumeration, card identification, lifecycle |
| `media` | `scanner.py` / `hashing.py` / `exif.py` / `heif.py` / `bmff.py` / `video_meta.py` / `metadata.py` / `renamer.py` / `timezone.py` / `paths.py` | scanning, secure hashing, metadata, BMFF parsing, naming, time zones, and path lookup |
| `storage` | `sqlite.py` / `ledger_format.py` / `ledger_store.py` / `manifest.py` / `journal.py` | Unified SQLite, ledger format and integrity, ledger cache, card manifest, journal |
| `ledger` | `client.py` | Segment pull/push, outbox, local mirror |
| `target` | `contracts.py` / `local.py` / `sftp.py` / `webdav.py` / `uploader.py` | Backend contracts, three backends, upload engine |
| `sync` | `pipeline.py` / `planning.py` / `discovery.py` / `verify.py` / `staging.py` / `hashing.py` / `upload.py` / `fastskip*.py` / `cache.py` / `preview.py` / `card_verify.py` / `import_nas.py` / `remote_scan.py` / `batch.py` / `manifest_sync.py` / `outcome.py` | sync orchestration, plan sharing and stage implementations, batch statistics, manifest sync, and result aggregation |

The complete file-level manifest is authoritative; update test image paths synchronously when adding new modules. See [`development.md`](development.en.md) Section 3 for common development task entry points.

---

## 3. Dependency Directions

```text
core
  ↑
platforms → core
storage   → core
target    → core
media     → core
source    → core, media
ledger    → core, target, storage
sync      → core, platforms, media, source, storage, target, ledger
app       → All of the above (composite root)
cli       → app, core
```

Hard constraints (enforced by `tests/test_architecture.py` static validation):

- The top-level package must comply with the `ALLOWED_PACKAGE_EDGES` allowed matrix: `core` does not depend on internal packages; `platforms`, `storage`, `target`, `media` depend only on `core`; `source` depends only on `core` and `media`; `ledger` depends only on `core`, `target`, `storage`; `sync` depends only on `core`, `platforms`, `media`, `source`, `storage`, `target`, `ledger`; `app` depends on business components but not on `cli`; `cli` depends only on `app` and `core`; the root directory entry point depends only on `core` and `cli`.
- `core/` does not import any `nas_photosync.*`; `core/fsutil.py` uses only the standard library, providing private permissions, `O_NOFOLLOW`/regular file validation, atomic writes, and safe traversal primitives; `core/filenames.py` is the single source for filename cleaning, `host_id` validation, and control character escaping.
- Package-level and intra-package module-level dependencies must be acyclic; cross-top-level packages must not import single-underscore private symbols.
- `target/` and `ledger/` do not import `media/`; shared models live in `core/photo.py`. WebDAV lazily loads `httpx` through an optional extra, and capture-time offset resolution lazily loads `timezonefinder` through the `[timezone]` extra.
- `sync/` does not import `app/`; `sync/pipeline.py` does not create configurations, initialize logs, or assemble real components.
- Only `app/runtime.py` can construct concrete destination backend instances such as `LocalBackend`, `SSHBackend`, `WebDAVBackend`. `app/services.py`, `app/config_validation.py`, `app/doctor.py`, `app/watch.py` may only reference exceptions, pure validation functions, optional dependency probes, or types from `target` via a whitelist; specific backend construction uniformly follows `runtime.build_backend`.
- `app/config.py` and other basic configuration modules do not have reverse dependencies on `sync` business modules.
- Platform branch judgments (`sys.platform`, `os.name`, or imported `IS_WINDOWS` platform constants) are restricted to the whitelist: `platforms/**`, `core/fsutil.py`, `storage/sqlite.py`, `source/mounts.py`, `source/cardid.py`, `source/detector.py`, `target/local.py`, `target/sftp.py`, `target/webdav.py`, `sync/fastskip_models.py`, `app/config.py`, `app/config_validation.py`, `app/doctor.py`, `app/i18n.py`; `fcntl`/`msvcrt`/`winreg` are only allowed to be imported in `platforms/`. New platform differences should first be added to `platforms/`; only when they genuinely involve protocol adaptation or cross-layer primitives should the whitelist and documentation be updated.

The current source code import adheres to the above rules, with no reverse cross-layer dependencies, package/module-level cycles, or private cross-package imports. Past refactoring has moved watch orchestration up to `app/watch.py`, changed uninstall strategies to string injection, centralized extension constant definitions into `core/media.py`; `PhotoFile` was moved to `core`; NAS import orchestration was moved to `sync/import_nas.py`; and CLI access to business services is unified through `app/services.py`.

---

## 4. Key Design Decisions

### 4.1 Synchronization Pipeline

`SyncPipeline` is divided by phase, with phase methods serving only as thin delegates; specific implementations reside in various modules under `sync/`:

```text
_resolve_mount / scan_directory
  → No Photos: NO_PHOTOS (still uses the unified exit)
_prepare_ledger
_preflight_target
_identify_card
_build_plan
  → Dry-run: Online read-only preview; returns after preview (no hashing, no upload, no manifest writing, no writes to NAS)
_verify_samples
_stage_and_upload    # transfer.strategy=stage/auto (when local cache is available)
_direct_upload       # transfer.strategy=direct or fall back to direct transfer for single oversized files
  └─ _hash_candidates → _upload
```

The unified exit converts unexpected exceptions into `SyncStatus.ERROR`; when a camera card is recognized and it is not dry-run, unloading occurs according to `source.eject`, and manifests and local cache are disabled. `SyncDeps` delays creation of ledger cache, ledger client, and manifest via factory, ensuring non-camera-card scenarios do not access NAS. Completely offline `preview` does not go through `SyncPipeline`; it only implements source card recognition, scanning, renaming, and read-only local state reading; semantics are described in [`design/preview-design.md`](design/preview-design.en.md).

### 4.2 Runtime Assembly

`app/runtime.py` is the sole configuration-to-component mapping point, providing construction functions such as `build_ssh_config`, `build_webdav_config`, `build_backend`, `build_ledger_paths`, `build_uploader`, `build_feedback`, `build_preview_deps`, `build_sync_deps`, `build_card_verify_session`, `build_runtime`. Online checks in `doctor` and connectivity probes for the configuration wizard are also assembled via `runtime.build_backend` backend, without directly instantiating concrete backend classes; `doctor` passes SSH/WebDAV configurations already validated during the preflight stage to `build_backend` for reuse, avoiding redundant validation and alerts. `SyncDeps` holds `TargetBackend` but no longer holds `ssh_config`; `Runtime.ssh_config` has values only for SFTP backends. Backend contracts and capability models are detailed in [`design/backend-architecture.md`](design/backend-architecture.en.md). `app/runner.py` handles only parameter validation, configuration loading, log initialization, dependency assembly, and pipeline invocation.

Runtime data flow and persistence boundaries for a single synchronization:

```text
Configuration → app/runtime.py → SyncDeps → SyncPipeline
                         │
                         ├─ Source Card (Read-Only): Recognition → Scanning → Hashing
                         ├─ Local Status: SQLite cache + card manifest + outbox/mirror
                         ├─ TargetBackend → NAS photo directory (temporary files → verification → no overwriting)
                         └─ LedgerClient  → NAS ledger root (write to outbox first, then push append-only segments)
```

### 4.3 CLI

`cli/__init__.py` provides the `main()` entry point, the JSON fallback for feedback-diagnostic argument errors, default `sync`/help handling when no subcommand is specified, and unified mapping of configuration/target exceptions to exit codes; `cli/parser.py` only assembles the top-level parser and injects command functions, `cli/argparse_localization.py` centralizes help and error message localization, `cli/parser_common.py` provides shared parameter validation, the user help footer (online documentation, source code addresses, and license identifier), and subcommand registration helpers, `cli/program_info.py` maintains the copyright, SPDX identifier, and GNU-style legal notice for `--version`/`--license`, while concrete subcommand definitions live in `cli/parsers/` by business domain. Command implementations reside in `cli/commands/`; output for command domains such as inspection, preview, verification, sync, and doctor is split into `cli/commands/*_output.py` as needed, with the rest remaining in the corresponding command modules; JSON/status helpers shared across commands remain in `cli/output.py`. See [`development.md`](development.en.md) Section 6 for steps to add subcommands; user commands, parameters, and exit codes follow [`../user/commands.md`](../user/commands.en.md).

### 4.4 Deduplication and Convergence

- JPG/RAW EXIF and HEIF/video timestamps are unified via `media/metadata.py` dispatch; file extensions and media type constants are defined in `core/media.py`.
- SQLite connections, PRAGMA statements, and corrupted backup handling are centralized in `storage/sqlite.py`; `ManifestStore` and `LedgerStore` share trust status through `SQLiteStoreBase`, with controlled schema validation, read-only probes, and context shutdown; status directories and sensitive file permissions, `O_NOFOLLOW`, and atomic write primitives are unified in `core/fsutil.py`.
- Ledger segment/outbox/sidecar quotas, digest parsing, newline candidate digest determination, and segment filename portability assessment are concentrated in `storage/ledger_format.py`; `ledger/client.py` and `storage/ledger_store.py` share these functions while preserving their respective exception and error message wrappers.
- Source file secure hashes, snapshot verification, and fstat consistency checks are centralized in `media/hashing.py`; scanners, `verify-card`, and the local cache share these functions while retaining their individual error mappings.
- Fast skip plan construction, public configuration views, and preview target path resolution are centralized in `sync/planning.py`; `sync/pipeline.py` and `sync/preview.py` share these functions while preserving original log messages and downgrade priorities.
- Platform command failure details are uniformly provided via `platforms/command.py::command_error_detail`; notification and sound modules retain their original private aliases.
- `source/cardcheck.py` aggregates media samples, sidecars, and unknown file statistics during a single DCF directory traversal, while preserving its original private query wrapper.
- Cross-platform filename cleaning, `host_id` validation, and control character escaping are unified in `core/filenames.py`; scanning/rename/staging/SFTP boundaries, CLI human output, and logging are shared across `SafeFormatter`.
- Case-insensitive path lookup is centralized in `media/paths.py`; SSD detection is handled in `platforms/disk.py`.
- `UploadEngine` depends solely on protocol-neutral `UploadBackend` from `target.contracts`; SSH/SFTP bulk operations and remote script primitives are confined to `SSHBackend` internally, with temporary directories explicitly passed in by the engine via `temp_dir` parameters. `NASUploader` compatibility facades and `runtime.NASUploader` aliases have been removed; `target/__init__.py` exports only contracts, with specific backends assembled by `app/runtime.py` from their respective submodules.
- `operation_lock` receives lock file paths; platform locks do not depend on `Config`.
- `verify-card` Read-only determination is in `sync/card_verify.py`, assembled via `build_card_verify_session`; it does not enter the synchronization pipeline, nor does it write to the ledger, manifest, or source card.

### 4.5 Platform Module Boundary

`source/mounts.py` and `source/cardid.py` still contain Linux/Windows branches within a single file. Both logic sections are small in scale and share constants and helper functions; splitting them further would result in patch testing costs exceeding the benefits, so they remain as a single platform adaptation module; other platform differences are placed in `platforms/`.

### 4.6 Internationalization

`core/i18n.py` only performs in-memory table lookups; `app/i18n.py` handles language negotiation, `locales/*.json` loading and fallbacks; `cli/context.py` re-merges languages according to `language` after configuration loading. Language priority follows `--lang` > `NASPHOTOSYNC_LANG` > configuration `language` > `LC_ALL`/`LC_MESSAGES`/`LANGUAGE`/`LANG` > system UI language > `en`. Before constructing the parser, it defaults to CLI/environment/system settings language to ensure `--help` does not depend on configuration files; after configuration loading, `language` is layered on top. The original English text serves as the msgid; user-visible text calls `tr()`/`trn()`, falling back to English if no translation exists. Logs are primarily in English and do not call `tr()`; `--json` output, configuration keys, exit codes, and ledger formats are never translated. Shell script message catalogs reside in `scripts/i18n/`, and `sudo` will read `SUDO_USER` configuration for fallback.

### 4.7 udev automount and umount

`system install-udev --automount` renders an automount drop-in within the package and installs `platforms/mounting.py` as a standalone helper owned by root. Key design points are: the synchronization main process still runs as a regular user; the root-prefixed component only calls the fixed-path helper and does not execute Python in user-writable venv/project directories; the helper is self-contained, depending only on the standard library and absolute-path system tools; mount root/mount point permissions and read-only mount options restrict access by other local users; after the service exits, it cleans up mounts created by the helper itself without triggering program uninstall notifications. Specific identification/udev design can be found in [`design/card-detection-design.md`](design/card-detection-design.en.md), and security controls/trust boundaries are in [`security-hardening.md`](security-hardening.en.md) SEC-03/SEC-08.

---

## 5. Testing and Validation Entry Point

The test directory mirrors the source code package; layered testing, dependency injection, and quality gates are in [`testing.md`](testing.en.md), and common commands are in [`development.md`](development.en.md) §2.3. When modifying architecture or dependency boundaries, run at least:

```bash
uv run pytest tests/test_architecture.py -q --no-cov
uv run ruff check .
uv run mypy src
```

Development conventions, documentation synchronization, and pre-commit full gating are in [`development.md`](development.en.md) Section 11 and [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository files).
