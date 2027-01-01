# NAS PhotoSync Development Guide

> Document type: Development Document / Technical Manual
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01
> Audience: Maintainers, contributors, and developers who need to debug locally or extend NAS PhotoSync
>
> Related documentation:
> [`docs/user/README.md`](../user/README.en.md) (User Documentation),
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (Document Index and Single Source of Truth, GitHub repository files),
> [`architecture.md`](architecture.en.md) (Package Structure, Dependency Direction, and Runtime Assembly),
> [`testing.md`](testing.en.md) (Test Layering, Mocks, and Real-Device Acceptance Entry),
> [`windows-compat.md`](windows-compat.en.md) (Windows Encoding and CI Compatibility Rules),
> [`roadmap.md`](roadmap.en.md) (Current Status and To-Do List),
> [`security-hardening.md`](security-hardening.en.md) (Security Baseline),
> [`release.md`](release.en.md) (Daily Release Operations),
> [`release-setup.md`](release-setup.en.md) (Initial Release Configuration)

---

## 1. Document Purpose

This document answers "how to develop, where the code is, what to modify, and how to verify." It does not repeat user installation steps, configuration field references, complete command lists, or in-depth design principles:

- Installation, configuration fields, daily commands, exit codes, JSON output: see [`docs/user/README.md`](../user/README.en.md).
- Package structure, dependency directions, runtime assembly: see [`architecture.md`](architecture.en.md).
- Test layers, stubs, real-device acceptance tools, and acceptance Status: see [`testing.md`](testing.en.md) and [`test-plans/README.md`](test-plans/README.en.md).
- Windows encoding implementation and testing compatibility rules: see [`windows-compat.md`](windows-compat.en.md).
- Ledger, fast skip, camera card recognition, verification, hooks, and other principles: see the corresponding `design/*-design.md`.
- Current progress, candidates, and pending items: see [`roadmap.md`](roadmap.en.md).

Recommended reading order: Root README → this document → `architecture.md` → read the corresponding design documents by task.

---

## 2. Development Environment and Common Commands

### 2.1 Environmental Requirements

- Python 3.12+ (`requires-python = ">=3.12"`); 3.14 is recommended for local development. CI: both Linux and Windows cover 3.12/3.13/3.14.
- Use [uv](https://docs.astral.sh/uv/) to manage virtual environments and dependencies; 0.13.14 is recommended (matching the version pinned by CI/setup-uv), as older versions may be incompatible with the pinned `uv_build` and fail the `uv build --no-build-isolation` sdist build.
- `shellcheck` is used for static analysis of shell scripts in pre-commit and `tests/integration/test_scripts.py`; it is not part of the Python dependencies managed by `uv` and must be installed separately through the system package manager (for example, Debian/Ubuntu: `sudo apt install shellcheck`, Fedora/RHEL: `sudo dnf install shellcheck`, Arch: `sudo pacman -S shellcheck`, macOS: `brew install shellcheck`). When it is not installed, the related hook and tests print a skip notice and continue (Windows also skips); install it first if you need the full local quality gate.
- Linux development with udev auto-trigger requires systemd; developing only `watch` does not require root.
- Windows development with an SFTP backend requires the system OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`); `local` does not require SSH; `webdav` requires the optional dependency `httpx` (already included in the dev group, or can use `uv sync --extra webdav`); the optional `[timezone]` extra provides `timezonefinder` (already included in the dev group, or can use `uv sync --extra timezone`) and falls back to built-in offset sources when absent.

### 2.2 Initialization

```bash
uv sync
pre-commit install
```

`uv sync` installs runtime and development dependencies according to `uv.lock`. The project uses official PyPI exclusively; see `uv.toml` in the repository root for configuration; when a mirror or proxy is needed, environment variables such as `UV_DEFAULT_INDEX`, `HTTPS_PROXY` / `ALL_PROXY` can override it.

> `uv sync` / `uv sync --locked` by default installs only the `dev` group and not the `docs` group; before running `mkdocs serve` / `mkdocs build --strict` execute `uv sync --locked --group docs` first, otherwise `Unrecognised theme name: 'material'` may be reported.

### 2.3 Common Commands

```bash
# Testing (line/branch coverage enabled by default in pyproject)
uv run pytest
uv run pytest tests/sync/test_pipeline.py -q
uv run pytest -n auto
uv run pytest --testmon

# Document links, metadata, translation mirrors, and the site
uv run pytest tests/test_docs_links.py -q --no-cov
uv run python devtools/checks/check-docs.py
uv run python devtools/i18n/translate_docs.py --check --all
uv run mkdocs serve
uv run mkdocs build --strict

# Static checks and gates
uv run python devtools/checks/check-docstrings.py
uv run mypy src
uv run ruff check .
uv run ruff format --check .
uv run ruff check --fix .
uv run ruff format .
uv run python devtools/checks/check-version.py
uv run python devtools/checks/check-coverage.py
uv run python devtools/checks/check-windows-compat.py
uv run pre-commit run --all-files

# Building (first run uv sync --locked to install the locked uv-build backend)
uv build --no-build-isolation
```

This section is the sole authoritative list of repository commands, test entry points, and quality gates; `AGENTS.md`, `CONTRIBUTING.md` and [`release.md`](release.en.md) reference only this section and do not maintain duplicate command lists. The public documentation site is deployed at <https://nas-photosync.muzing.top/> (Chinese root path, English `/en/`), and `mkdocs.yml`'s `site_url` is consistent with this address; use `uv run mkdocs serve` for local preview and `uv run mkdocs build --strict` for pre-release verification.

Quality gates:

- `pytest` includes line/branch coverage by default; `pyproject.toml` checks `fail_under = 99` and `devtools/checks/check-coverage.py` for line/branch coverage respectively—failure occurs if either falls below 99%.
- `mypy` uses `strict = true`; test code is relaxed via overrides.
- `devtools/checks/check-docstrings.py` requires 100% coverage of Chinese docstrings for modules, classes, and functions (including dunder and nested functions).
- `devtools/checks/check-version.py` verifies that `pyproject.toml` and `core/version.py` versions match.
- Local pre-commit hooks uniformly invoke the project environment via `uv run --locked` to ensure compatibility across Linux and Windows; `pytest` is invoked by `devtools/checks/run-precommit-pytest.py` (utilizing `-n auto --dist loadfile` multi-core parallelism, with `PYTHONUTF8=1` configured, and on Windows following CI policies to use `--no-cov` while bypassing coverage gates), and `shellcheck` prompts a skip on Windows or when not installed, as indicated by `devtools/checks/run-shellcheck.py` (see §2.1 for installation).
- Ruff handles import sorting, checking, and formatting, with a line width of 88 and double quotes; this project does not use independent black/flake8/isort commands.
- Documentation links, site navigation, and architectural constraints are checked by `tests/test_docs_links.py`, `tests/test_docs_site.py`, `tests/test_architecture.py`.
- `translate_docs.py --check --all` does not access the network; it verifies that the English mirror corresponding to the Chinese document in `docs/dev/` exists and matches the rendering result of `docs/i18n/tm/zh-en.po`; this command, along with `check-docs.py` and link checking, is integrated into pre-commit and CI.

### 2.4 Local Execution and Debugging

```bash
uv run nasphotosync                         # No subcommand is equivalent to sync and will enumerate candidate volumes.
uv run nasphotosync sync sda1
uv run nasphotosync sync --mount-point /media/user/SD_CARD
uv run nasphotosync watch
uv run nasphotosync watch --timeout 600
uv run nasphotosync watch --mount-point /media/user/SD_CARD --no-eject
uv run nasphotosync inspect
uv run nasphotosync inspect /media/user/SD_CARD --json --verbose
uv run nasphotosync preview                 # Fully offline local preview.
uv run nasphotosync sync --dry-run          # Online read-only dry run that does not write to the NAS.
uv run nasphotosync verify-card
uv run nasphotosync doctor
```

Logs are written to `~/.local/share/nas-photosync/logs/nasphotosync.log` by default and also output to stderr (primarily in English). Troubleshooting udev trigger issues:

```bash
sudo journalctl -u nas-photosync-trigger@* -f
```

Lock behavior summary: `sync` uses non-blocking locks; maintenance/diagnostic commands such as `status`, `ledger pull/import`, `rebuild`, `reconcile`, `audit`, `restore`, `ignore`, `verify-card`, `preview` use blocking locks; `watch` idle waiting does not hold locks, acquiring only non-blocking locks during actual synchronization; `watch --loop` waits for the next round upon lock conflicts. See [`../user/commands.md`](../user/commands.en.md) for complete commands and exit codes.

---

## 3. Code Structure and Extension Entry Points

The complete package structure, module responsibilities, and dependency directions follow [`architecture.md`](architecture.en.md); this section lists only common task entry points.

| What to Modify | Main Location |
|---|---|
| Synchronization Phases and Results Summary | `sync/pipeline.py`, `sync/planning.py`, and `sync/` phase modules |
| Configuration Loading, Defaults, and Validation | `app/config.py`, `config_defaults.py`, `config_parsers.py`, `config_models.py` |
| Runtime Assembly and CLI Facade | `app/runtime.py`, `app/runner.py`, `app/services.py`, `app/hooks.py` |
| Parameter Parsing and Command Implementation | `cli/parser.py`, `cli/parser_common.py`, `cli/argparse_localization.py`, `cli/program_info.py`, `cli/parsers/*.py`, `cli/commands/*.py`, `cli/context.py`, `cli/decorators.py` |
| Camera Card Recognition, Mounting, and Unmounting | `source/cardcheck.py`, `detector.py`, `cardid.py`, `mounts.py`, `lifecycle.py` |
| udev automount/umount helper | `platforms/mounting.py`, `app/udev_mount.py`, `app/system.py`, drop-in within package `systemd/` |
| Media Format, Metadata, Naming, and Timezone | `media/` (extension constants in `core/media.py`, secure hash primitives in `media/hashing.py`) |
| Local SQLite, Manifest, and Journal | `storage/sqlite.py`, `ledger_format.py`, `ledger_store.py`, `manifest.py`, `journal.py` |
| NAS Ledger and Import | `ledger/client.py`, `sync/import_nas.py`, `sync/remote_scan.py` |
| Destination Backend and Upload Engine | `target/contracts.py`, `local.py`, `sftp.py`, `webdav.py`, `uploader.py` |
| System Integration Templates and Installation | `app/system.py`, `platforms/systemd.py`, package `systemd/`, `udev/`, `scripts/_install-common.sh` |
| `watch` Single-Run/Resident and Feedback | `app/watch.py`, `app/watch_loop.py`, `platforms/feedback.py`, `sound.py`, `notify.py` |
| Read-Only Preview/Verification | `core/preview.py`, `core/verify.py`, `sync/preview.py`, `sync/card_verify.py`, `cli/commands/preview.py`, `cli/commands/verify.py` |

Key points to remember during development: `core/` has no internal dependencies; `cli/` depends only on `app/` and `core/`; `target/` and `ledger/` do not depend on `media/`; `media/` does not depend on `source/`; `sync/` does not depend on `app/`; only `app/runtime.py` assembles real components; platform differences take precedence for `platforms/`, with the existing platform branch whitelist and exceptions governed by Section 3 of [`architecture.md`](architecture.en.md)—no new platform checks are added at the business layer; new EXIF/GPS parsing goes into `media/exif.py`; new SQLite storage uniformly uses `storage/sqlite.connect()`.

---

## 4. Runtime Assembly and Synchronization Pipeline

The invocation entry point, runtime assembly, synchronization phases, and key design decisions are unified in Section 4 of [`architecture.md`](architecture.en.md). When modifying the synchronization flow, first confirm the layered constraints: `cli/` does not directly depend on business implementations, `sync/` does not depend on `app/`—only `app/runtime.py` assembles real components.

`core/results.py` defines `SyncStatus` and `SyncResult`; Status values, JSON fields, and exit code mappings follow [`../user/commands.md`](../user/commands.en.md). During development, remember: when `SyncResult.benign=True`, the exit code is forcibly 0, used for benign skips such as udev non-camera cards or mount point disappearance; `watch` has additional codes 2 (configuration/environment errors), 3 (wait timeout), and 130 (Ctrl+C)—see [`design/watch-mode-design.md`](design/watch-mode-design.en.md). Online `sync --dry-run` / `watch --dry-run` are remote zero-write online rehearsals; complete offline preview is provided by `preview`, see [`design/preview-design.md`](design/preview-design.en.md).

---

## 5. Configuration System

### 5.1 Loading and Merging

`app/config.py`'s `Config`: default path `~/.config/nas-photosync/config.yaml`; can also be specified with `--config`; if the file does not exist, write a complete default configuration (default values are in `app/config_defaults.py::default_config()`); if the file exists, deeply merge it with the default configuration, automatically filling in any missing new fields; non-dictionary YAML is treated as an empty configuration; when an old-version top-level key is detected, migrate it to v2 in memory and log a warning; `config migrate` can write back to the backed-up v2 file. For complete field examples, default values, migration mappings, and user instructions, refer to [`../user/configuration.md`](../user/configuration.en.md); this document does not duplicate the second configuration list.

### 5.2 Key Derivation and Validation

Derivation rules developers need to know:

- `state.database` defaults to `state.dir/cache.db`; `manifest_path` defaults to `manifest.db` in the same directory as `state.database`.
- `state.ledger_dir` / `state.outbox_dir` default to `ledger/` and `outbox/` under `state.dir`; `journal_dir` and `lock_path` default to the parent directory of `state.ledger_dir` (`journal/` and `nas-photosync.lock`); all can be overridden with `state.*`.
- `photo_root` / `ledger_root`: When `backend: local` occurs, prioritize `destination.local.photos_dir` / `ledger_dir`; otherwise, use `destination.photos_root` / `ledger_root`.
- Value and enumeration parsing is centralized in `app/config_parsers.py` / `config_models.py`: illegal values usually trigger warnings and revert to default values; illegal numbers in `watch_settings()` will cause `watch` to return 2; `source.eject` only accepts `auto`/`always`/`never`; `destination.backend` only supports `sftp`/`local`/`webdav`; `transfer.verify.mode: auto` has been deprecated, triggering warnings and reverting `size`.
- Historical placeholders for `source.policy`, `audit.hash_mode`, `destination.smb` / `destination.ftp` have been deprecated: warned and ignored during loading; `config migrate` can clean them up.

### 5.3 New Configuration Items

1. Add default values in `app/config_defaults.py::default_config()`.
2. When validation is required, add properties or parsing functions in `app/config.py` / `config_parsers.py` / `config_models.py` to clearly define fallback/exception strategies for illegal values.
3. Consume configurations in `app/runtime.py` or `sync/pipeline.py`; do not directly read YAML in business modules.
4. Update field descriptions, default values, and applicable Platforms for [`../user/configuration.md`](../user/configuration.en.md) and synchronize the English mirror.
5. Add default values, illegal value checks, configuration merging, and migration tests in `tests/app/test_config.py`.

---

## 6. CLI and Extensions

Complete parameters, outputs, and exit codes are subject to [`../user/commands.md`](../user/commands.en.md). Command domains from a development perspective: `sync`/`watch`/`inspect` in `cli/commands/sync.py`, `preview` in `preview.py`, ledger commands in `ledger.py`, maintenance commands in `maintenance.py`, `verify-card` in `verify.py`, configuration in `config.py`, preflight in `doctor.py`, and system integration in `system.py`. `inspect` human-readable output lives in `cli/commands/inspect_output.py`, `audit` input parsing and filtering lives in `cli/commands/audit_filters.py`, and output construction/rendering for some command domains is split into the corresponding `cli/commands/*_output.py`, with the rest remaining in their command modules.

Code responsibilities:

- `cli/parser.py` only assembles the top-level parser and injects command functions, without handling I/O.
- `cli/parsers/` registers subcommands and parameters by business domain; shared parameter validation and the help footer live in `cli/parser_common.py`, while help and error message localization lives in `cli/argparse_localization.py`.
- `cli/commands/` implements commands according to business domains; do not pile business logic in `cli/__init__.py`.
- `cli/context.py` caches `Config` by parameter and re-merges interface languages after configuration loading.
- `cli/output.py` provides JSON/status helpers shared across commands; command-specific JSON and human-readable output is split into the corresponding `cli/commands/*_output.py` as needed, with unsplit output remaining in the command module.
- `cli/decorators.py` provides blocking lock decorators for maintenance commands; `cmd_sync` manages non-blocking locks itself, as udev lock conflicts should be gracefully skipped with a return code of 0.

New subcommands:

1. Register subcommands and parameters in the corresponding business-domain module under `cli/parsers/`, set `func`, and inject the command function in `cli/parser.py`.
2. Implement `cmd_xxx(args)` in the corresponding domain module in `cli/commands/`, returning an integer exit code.
3. Use `@_locked(blocking=True/False)` or explicit `operation_lock` when serialization is required.
4. Obtain configurations via `cli.context.get_config(args)` before calling construction functions in `app.runtime` or facades in `app/services.py`; do not manually assemble SSH/ledger objects within commands.
5. Add parameters, exit codes, and JSON output tests in `tests/cli/`; add integration tests when necessary.
6. Update [`../user/commands.md`](../user/commands.en.md) and synchronize the English mirror.

---

## 7. Data and Persistence Entry Point

- **NAS Ledger**: The single source of truth; see [`design/ledger-design.md`](design/ledger-design.en.md) for the event model and recovery semantics.
- **Local Mirror and Outbox**: `state.ledger_dir` stores pushed segment mirrors, while `state.outbox_dir` stores segments not yet pushed; do not delete the outbox.
- **SQLite Cache**: `storage/ledger_store.py` is a cache that can be deleted and rebuilt; if corrupted, back up with `storage/sqlite.py` and rebuild.
- **Card Manifest**: `storage/manifest.py` is used for L0 fast skip; it is only trustworthy after cross-validation with the ledger `processed` collection, see [`design/fast-skip-design.md`](design/fast-skip-design.en.md).
- **Upload Security and Cache**: See [`design/upload-safety-design.md`](design/upload-safety-design.en.md) for staging, no-overwrite, checksum, timeout, journal, and cleanup rules.

---

## 8. Device and Platform Adaptation Entry Points

Camera card recognition, DCF/EXIF/container header evidence, three strategies, volume enumeration, udev wide matching, and `--automount` design are detailed in [`design/card-detection-design.md`](design/card-detection-design.en.md); `watch` lifecycle, locks, unmounting, and platform differences are detailed in [`design/watch-mode-design.md`](design/watch-mode-design.en.md); sound/notification backends and degradation chains are detailed in [`design/audio-notification-design.md`](design/audio-notification-design.en.md); platform matrix and mount strategies are detailed in [`design/platform-support.md`](design/platform-support.en.md). User-visible recognition rules are detailed in [`../user/supported-cards.md`](../user/supported-cards.en.md).

Development landing points: Recognition at `source/cardcheck.py`, volume enumeration at `source/mounts.py`, card identification at `source/cardid.py`, mounting/unmounting at `source/detector.py` / `source/lifecycle.py` / `platforms/mounting.py`, platform locks at `platforms/locking.py`, and feedback at `platforms/feedback.py`. Do not directly evaluate `sys.platform` in `sync/`.

### 8.1 Windows Encoding and Compatibility

Windows implementation encoding conventions (standard streams, configuration files, external hooks, notification text cleaning, consistent line breaks) and unified testing/CI compatibility rules are detailed in [`windows-compat.md`](windows-compat.en.md); read this document before modifying platform-related code or tests.

---

## 9. Testing and Quality

Unified test directories and naming, dependency injection and stubs, quality gate rules, test layering, and real-device acceptance tool entry points are detailed in [`testing.md`](testing.en.md). Key points:

- Quality gate commands take §2.3 of this document as the sole authority; run the full pre-commit (including pytest and coverage gates) before submitting;
- Both line coverage and branch coverage must be no less than 99%, checked by `devtools/checks/check-coverage.py`; do not use meaningless tests to inflate coverage;
- After modifying tests or platform-related code, run `devtools/checks/check-windows-compat.py` and comply with [`windows-compat.md`](windows-compat.en.md);
- Real-device acceptance steps and results take [`test-plans/`](test-plans/README.en.md) as the sole authority; development guides and design documents retain only entry links, without copying acceptance forms or operation commands.

---

## 10. Building, Releasing, and Deployment

### 10.1 Building

```bash
uv sync --locked
uv build --no-build-isolation
uv run python devtools/release/check-wheel.py dist/*.whl
uv run python devtools/release/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
```

The wheel package contains only the runtime dependencies: `nas_photosync/**`, `locales/**`, `py.typed`, `systemd/**` (including automount drop-in), and `udev/**`. The sdist additionally includes files required for source code review, user scripts, tests, Docker examples, and the documentation site; `devtools/**` and local procedural documentation `docs/dev/archive/**` are excluded. The complete list is defined by `pyproject.toml` and `devtools/release/check-sdist.py`.

Backend builds of `uv_build` are pinned precisely to `[build-system]` and their hashes are recorded by the dev team along with `uv.lock`; PEP 517 isolated builds do not read `uv.lock`, so `uv sync --locked` precedes `uv build --no-build-isolation`. `twine` is also locked by the dev team; releases/CI use `uv run --locked twine check` and avoid temporary resolution via `uvx`. Rationale for supply chain pinning and least privilege design can be found in [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md), while the security baseline is documented in [`security-hardening.md`](security-hardening.en.md).

### 10.2 Version Numbers

Version numbers are synchronized across both `pyproject.toml` and `src/nas_photosync/core/version.py`; it is recommended to update `uv version --bump ...` and `pyproject.toml` and `uv.lock` before synchronizing `core/version.py`; manual changes to `pyproject.toml` must be followed by `uv lock`. Git tags follow `v<version>`; `devtools/checks/check-version.py` verifies consistency. Daily release procedures are outlined in [`release.md`](release.en.md), and initial release configurations are detailed in [`release-setup.md`](release-setup.en.md).

### 10.3 Deployment Scripts and System Integration

The sole source for system integration templates is the `src/nas_photosync/udev/` and `src/nas_photosync/systemd/` included in the package. `nasphotosync system` reads these templates via `importlib.resources` to render paths for post-installation executables; source-based installation scripts render project `.venv` commands from the same templates in either the repository or the sdist. Both paths share a placeholder contract:

| Placeholder | `nasphotosync system` | Source-Based Installation Script |
|---|---|---|
| `@CLI_COMMAND@` | Absolute Path of Post-Installation `nasphotosync` | `<project>/.venv/bin/python -m nas_photosync` |
| `@CLI_BIN_DIR@` | Directory Containing Executables | `<project>/.venv/bin` |
| `@RUN_USER@` / `@RUN_GROUP@` | Run User/Primary Group | User/Primary Group of `SUDO_USER` |
| `@RUN_HOME@` | Running user home directory | `SUDO_USER` home directory |
| `@UDEV_HELPER@` | `/usr/libexec/nas-photosync/nas-photosync-udev-helper` | Same as left |

No unknown placeholders shall remain after rendering; control characters in placeholder values will be rejected, `%` escaped as `%%`. `scripts/` does not retain template copies; any new placeholders must simultaneously update `app/system.py`, `scripts/_install-common.sh`, and contract tests. The source script verifies the script directory and parent directory chain, public files, message directory, and ownership/permissions of templates before `source`; privileged commands use absolute paths and a clean environment. PyPI-installed users should use `nasphotosync system install-udev` / `install-timers`; `--automount` installs root-owned helpers and drop-ins, design see [`design/card-detection-design.md`](design/card-detection-design.en.md).

### 10.4 Container Image

Image structure and runtime contract see [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md); real-device acceptance see [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.en.md).

```bash
# Local build (add --network host and proxy build-arg when network is restricted)
docker build -t nas-photosync:<version>-local .
docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .
docker build --build-arg WITH_TIMEZONE=1 -t nas-photosync:<version>-local-timezone .
python3 devtools/release/check-docker-image.py --variant default nas-photosync:<version>-local
python3 devtools/release/check-docker-image.py --variant webdav nas-photosync:<version>-local-webdav
python3 devtools/release/check-docker-image.py --variant timezone nas-photosync:<version>-local-timezone

# Offline export / target machine import
scripts/export-image.sh -t nas-photosync:<version>-local
gunzip -c nas-photosync-<version>-local.tar.gz | docker load
```

Convention: Official GHCR publishes the default base image and the `-timezone` variant (`docker.yml`), without publishing an official `-webdav` tag; local patch images use `-local` / `-local-webdav` / `-local-timezone` suffixes (use `-local-webdav-timezone` when both extras are enabled) and do not overwrite release tags; the default image contains neither WebDAV nor timezone extras; base images fix `tag@sha256:`; verify and synchronously update `Dockerfile` and tests when upgrading; builds require network access but run without it; rerun NAS Docker acceptance after modifying Dockerfile, compose, or permission model.

---

## 11. Development Convention

### 11.1 Code

- Comments and docstrings use Chinese; all modules, classes, and functions (including dunder and internally nested functions) must have docstrings.
- Use Ruff for formatting and checking, line width 88, double quotes; type annotations follow `mypy --strict` style.
- Convert exceptions to `SyncResult` at pipeline boundaries, preventing unexpected exceptions from bubbling up to systemd/udev.
- Platform differences are concentrated in `platforms/`; unify path handling with `pathlib`; use POSIX style for remote paths.
- Logs are primarily in English and operationally informative, without calling `tr()`; user-visible text uses `tr()`/`trn()`. GPS data, photo contents, or complete EXIF dictionaries are not recorded; human-readable output and logs uniformly escape control characters.
- Shell script user-visible messages go in `scripts/i18n/en.sh` and `zh-Hans.sh`; new messages must be added to both.
- For new sync phases, add private methods first in `SyncPipeline`; do not write business logic in `app/runner.py`.

### 11.2 Testing

- When modifying module locations, update the `tests/` mirror path and patch target accordingly.
- New branches must have corresponding tests; exception paths and platform branches cannot rely solely on manual verification.
- Line/branch coverage must not fall below 99%; do not use meaningless tests to inflate coverage.
- Tests involving real hardware are placed in manual acceptance documentation, not in unit tests.

### 11.3 Documentation

- Updates to user-visible behavioral changes `docs/user/` correspond to the Chinese documentation and the English mirror in the same directory `.en.md`; updates to development documentation are synchronized with the Chinese documentation `docs/dev/` and the English mirror in the same directory `.en.md`.
- The English mirror of the development documentation is incrementally updated via `uv run python devtools/i18n/translate_docs.py --all`: the glossary is in `docs/i18n/glossary.zh-en.yaml`, and the translation memory consists of standard PO files `docs/i18n/tm/zh-en.po`; manually reviewed entries retain the `reviewed` mark, and machine translations are only retranslated when `--refresh`.
- Developments in workflow, module responsibilities, and extension methods update this document; changes in package structure and dependency directions update `architecture.md`; updates to testing and compatibility rules update `testing.md` / `windows-compat.md`; current progress/to-do list updates update `roadmap.md`; security baseline updates update `security-hardening.md`.
- Changes to data formats, algorithms, or recovery semantics update the corresponding design documents; changes to acceptance criteria update the test plan or boundary specifications in design documents—other documents are linked but not duplicated.
- Historical decisions/migration processes are labeled "historical" in place or removed from the main branch; local process reports go in `docs/dev/archive/` and are not version-controlled.
- After modifying documents, run `uv run pytest tests/test_docs_links.py -q --no-cov`, `uv run python devtools/checks/check-docs.py` and `uv run python devtools/i18n/translate_docs.py --check --all` (the latter two simultaneously check metadata, fence code block language tags, and code block language consistency between Chinese and English mirrors in user and development documentation); if navigation/site structure or documentation is involved, run `uv run mkdocs build --strict`. When internal site references do not point to repository files within the site, annotate "GitHub repository file" or "repository file" in the link text.

### 11.4 Branches and Pull Requests

The branching model features a single mainline: `master` is the only long-lived branch and is always ready for release. **Direct pushes to `master` are strictly prohibited** (including direct pushes after local rebasing); all changes must be merged via Pull Request. `master` must also not perform force pushes or rewrite published history. Branch prefixes align with commit types (`feat/`, `fix/`, `docs/`, `refactor/`, `test/`, `ci/`, `chore/`): branches are cut from the latest `master` and merged within 1–3 days, after which the branch is deleted. One topic per branch per PR; split if diffs exceed approximately 800 lines or require phased review; do not split code + tests + documentation for the same topic. Stack dependencies can be used but should not exceed 3–4 layers.

Merge process: After pushing a branch, open a Draft PR and wait for CI to pass completely. Perform a self-review of Files changed to confirm no secrets, actual NAS addresses, logs, databases, or artifacts are included. The PR title serves as the final commit title, using conventionally formatted Chinese commits. Prefer Merge commits (GitHub's "Create a merge commit" option or `gh pr merge --merge --delete-branch`) to preserve the Verified status of locally signed commits in the PR branch and allow GitHub to sign the merged commit. Do not default to Rebase and merge unless a linear history is explicitly required and signature loss is accepted. Delete the branch after merging and `git switch master && git pull --ff-only`. Do not merge when CI is red. Pushing, tagging, and merging PRs require explicit user authorization at that time.

---

## 12. Reference Documents

For the complete document map and single source of truth, see [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository file). Common development entry points: [`architecture.md`](architecture.en.md), [`testing.md`](testing.en.md), [`windows-compat.md`](windows-compat.en.md), [`roadmap.md`](roadmap.en.md), [`security-hardening.md`](security-hardening.en.md), [`release.md`](release.en.md), [`release-setup.md`](release-setup.en.md), `design/*-design.md`, [`test-plans/`](test-plans/README.en.md).
