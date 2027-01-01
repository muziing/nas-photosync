# PyPI Distribution Design

> Document type: Distribution design
> Status: Published (0.10.0, 2026-12-24; includes the ledger V2 capture-time offset model, optional timezone extra, Timezone Docker image variant, and image slimming; 0.11.0 release preparation in progress)
> Platforms: Linux / Windows
> Last updated: 2027-01-01
> Audience: Maintainers, release managers
>
> Related documentation:
> [`../release.md`](../release.en.md) (daily release operations manual),
> [`../release-setup.md`](../release-setup.en.md) (initial release configuration and supply chain baseline),
> [`../security-hardening.md`](../security-hardening.en.md) (security hardening baseline),
> [`../development.md`](../development.en.md) (development gatekeeper and build commands),
> [`webdav-backend-design.md`](webdav-backend-design.en.md),
> [`docker-deployment-design.md`](docker-deployment-design.en.md),
> [`../../user/commands.md`](../../user/commands.en.md),
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository files)

---

## 1. Objective

Upgrade NAS PhotoSync from "cloning source code `uv sync`" to "a standard Python tool installed from PyPI," while retaining the existing two paths of running from source code and container images:

- `uv tool install nas-photosync`, `pipx install nas-photosync`, `uvx` are available;
- wheel includes all data required for execution (language directories, system integration templates) and does not depend on repository directories;
- sdist includes source code, documentation, user scripts, and tests, enabling independent building and review;
- Release via GitHub Actions + PyPI Trusted Publishing, without storing API tokens in the repository;
- After installation, udev/systemd integration can be completed without cloning the repository;
- Installation and basic commands for Linux / Windows and Python 3.12–3.14 have been verified.

This document only records design decisions and rationale: see [`../release.md`](../release.en.md) for routine release operations and rollbacks, [`../release-setup.md`](../release-setup.en.md) for initial release environment configuration, and [`../security-hardening.md`](../security-hardening.en.md) for supply chain and security boundaries; user installation, configuration, and commands are authoritative as documented in `docs/user/`.

---

## 2. Package Name and Entry Point

| Items | Value |
|---|---|
| PyPI Project Name | `nas-photosync` |
| Import Package | `nas_photosync` |
| Command | `nasphotosync` |
| Module Entry Point | `python -m nas_photosync` |
| License | `GPL-3.0-or-later`(PEP 639 `license` + `license-files`) |

The project name, import name, and command name remain unchanged to avoid breaking existing scripts and usage habits. The root README serves as PyPI's sole project description: all links use GitHub absolute URLs to prevent relative links on the PyPI project page from becoming invalid; `README.pypi.md` is not maintained separately for PyPI to prevent divergence between the two descriptions.

---

## 3. Minimum Python Version Requirement

**Decision: `requires-python = ">=3.12"`.**

Rationale:

- 3.12 is a stable version still widely used; systems like Ubuntu 24.04 and Debian 12/13 can directly use their system interpreters;
- Runtime dependencies (exifread, PyYAML, tzdata) all support 3.12; `timezonefinder` and `httpx` are optional `[timezone]` and `[webdav]` extras and are not part of the base installation;
- Both Linux CI and Windows CI cover 3.12/3.13/3.14;
- Continue using 3.14 as the primary development interpreter, balancing new features with user-facing considerations.

Prerequisites: The code is compatible with Python 3.12 syntax and does not use PEP 758–exclusive syntax such as bracketless multiple exceptions, nor 3.13/3.14–exclusive syntax; `ruff target-version = "py312"` and `mypy python_version = "3.12"`; classifiers declare support for 3.12–3.14.

No support is provided for version 3.11 and earlier: Version 3.11 is nearing end-of-life, and supporting it would increase the testing matrix costs.

---

## 4. Versioning Strategy

- With `MAJOR.MINOR.PATCH`, MINOR releases in the 0.x series may include behavioral changes;
- The version number is synchronously maintained in `pyproject.toml` at both `version` and `src/nas_photosync/core/version.py::__version__`; inconsistencies are intercepted by tests and `devtools/checks/check-version.py`; `__init__.py` re-exports `__version__` and provides the `console_scripts` entry point `main()` (lazily importing the CLI);
- The Git tag is fixed as `v<version>`; the release workflow verifies that the tag matches the version and that the tag commit lies within the `master` history.
- Without introducing `hatch-vcs` or dynamic versions: `uv_build` does not support `dynamic = ["version"]`; to keep the backend simple, we will continue using static versions with consistency checks and refrain from implementing fully automated version number inference.
- The initial PyPI release is version 0.5.1 (Python 3.12 support, improved packaging, `system` commands, sufficient to distinguish it from the source-only 0.4.0); subsequent releases follow the same process, with the current version being 0.11.0 (release preparation in progress).

---

## 5. Build Artifact

### 5.1 wheel

- Pure Python `py3-none-any`;
- Includes `nas_photosync/**`, `locales/**`, `systemd/**` (including automount drop-in), `udev/**`, `py.typed`;
- Does not include tests, documentation, scripts, or repository configuration;
- No `-stubs` package is published; type information is provided by `py.typed`.

### 5.2 sdist

- Includes `pyproject.toml`, `uv.lock`, `README.md`, `README.en.md`, `LICENSE`, `CHANGELOG.md`, `SECURITY.md`, `SECURITY.en.md`, `CONTRIBUTING.md`, `CONTRIBUTING.en.md`;
- Includes `src/**`, `tests/**`, user-facing `scripts/**`, `docker/**`, `docs/**`, `hooks/**`, `overrides/**`, `mkdocs.yml`;
- Exclude the project root `devtools/**` (development/CI/release validation scripts, not for external distribution), cache, build artifacts, personal notes and process documentation (`docs/dev/archive/**`, `docs/dev/progress.md`), coverage data, and databases;
- The exclusion method is `[tool.uv.build-backend] source-include` + `source-exclude` + default exclusions; the complete list is subject to `pyproject.toml` and `devtools/release/check-sdist.py`; `devtools/release/check-wheel.py` and `devtools/release/check-sdist.py` verify required and prohibited content in CI and before release; wheels built from sdist must be consistent with the set of wheel files built directly.

### 5.3 Optional extras (WebDAV and time zone lookup)

The WebDAV backend uses `httpx`, and GPS-coordinate time zone lookup uses `timezonefinder`; both are distributed as optional dependencies to keep the base installation lightweight:

```toml
[project.optional-dependencies]
timezone = ["timezonefinder>=9.0.0,<10"]
webdav = ["httpx>=0.29,<1"]
```

- The base installation does not include `httpx`, `timezonefinder`, or their transitive dependencies; the related feature source code is still distributed with the base wheel, without separate release packages;
- `media/timezone.py` imports `timezonefinder` lazily only when a GPS-coordinate time zone lookup is needed; when absent, synchronization continues with built-in sources such as EXIF offset, GPS clock difference, same-camera sessions, and the default time zone, and `doctor --offline` reports the `timezone_extra` status;
- `target/webdav.py` does not import httpx at the top level; it imports it lazily only when constructing the backend. If it is missing, an error with `pip install 'nas-photosync[webdav]'` instructions is thrown. `doctor --offline` reports missing optional dependencies at `backend: webdav`; the `--help`, `config init` and `sftp`/`local` processes are unaffected.
- `devtools/release/check-wheel.py` checks `Provides-Extra: webdav` / `timezone`, `Requires-Dist` entries with the corresponding `extra == ...` markers, and confirms that base dependencies exclude `httpx` and `timezonefinder`; CI and the release workflow only smoke-test the base installation, while clean-environment installation verification for `[webdav]` and `[timezone]` is performed manually by maintainers according to the pre-release steps in [`../release.md`](../release.en.md);
- The default Docker image maintains the base installation without automatically increasing image size and does not preinstall the `timezone` extra (it uses the built-in fallback offset sources); an official Timezone image variant with the `[timezone]` extra is also published (built with `WITH_TIMEZONE=1`, tags suffixed with `-timezone`; it pulls in `timezonefinder`, `numpy`, and other dependencies, making the image larger); native WebDAV in the container is built independently via `WITH_WEBDAV=1`, no official `-webdav` image tag is published, and the two can be combined for local builds.

Protocol semantics, configuration, and real-device acceptance are detailed in [`webdav-backend-design.md`](webdav-backend-design.en.md) and [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md).

---

## 6. Release Channels and Supply Chain

### 6.1 Channels and Trusted Publishing

| Channel | Trigger | Purpose |
|---|---|---|
| TestPyPI | `workflow_dispatch`, input confirmation | Release rehearsal, metadata inspection |
| PyPI | Push `v*` tag | Official Release |
| GHCR | Push `v*` tag (`docker.yml`) | Container image, kept independent |

Design Highlights:

- Use PyPI Trusted Publishing (OIDC): GitHub Environment `pypi` / `testpypi`, PyPI side pending publisher binds owner `muziing`, repo `nas-photosync`, workflow `release.yml` with corresponding environment; workflow only requests `id-token: write`, does not store API token in repository;
- Use `pypa/gh-action-pypi-publish`, enable attestations;
- Official PyPI release triggered only by `push` `v*` tag events; `workflow_dispatch` (`target=testpypi`), only TestPyPI is released to avoid rehearsals triggering official release simultaneously;
- PyPI filenames are non-overwritable and irreversible: conduct TestPyPI rehearsal first, official version only increments without overwriting, metadata issues use `yank` to preserve installability; see [`../release.md`](../release.en.md) for operational steps and failure rollback.

### 6.2 Pre-Release Validation Design

The release workflow completes the following guards before upload (see [`../release.md`](../release.en.md) §3 for executable commands):

1. Tag commit must be an ancestor of protected branch `master`, and tag must match `pyproject.toml` / `core/version.py` versions;
2. After `uv sync --locked`, execute `uv build --no-build-isolation`: `[build-system]` precisely fixes `uv_build==0.14.0`; dev group synchronizes fixation and records hash via `uv.lock`; PEP 517 isolates builds from reading `uv.lock`, while non-isolated builds reuse backend installed from lockfile to avoid re-parsing by version range;
3. `uv run --locked twine check dist/*`: `twine` resides in locked `dev` dependency group, no need for `uvx` temporary resolution of release tools;
4. Install wheel in a clean virtual environment, smoke test `--version`, `--help`, `config init --profile client-local` fill in temporary writable directory then pass `doctor --offline` (default template required fields are empty, if unfilled `doctor --offline` reports errors as expected); check wheel required data (language files, `py.typed`, system templates) and verify sdist can build same wheel;
5. Generate independent `SHA256SUMS` artifacts for `dist/*.whl` and `dist/*.tar.gz`, review with `sha256sum -c SHA256SUMS` before release job upload; do not include checksums in `dist/` to avoid accidental upload by release action.

### 6.3 Supply Chain Hardening (SEC-04) Design Implications

Release chain is part of trust boundary: all GitHub Actions `uses:` fix complete 40-digit commit SHA and retain version comments, Dependabot updates weekly and requires manual review; runtime dependency declarations are compatible with upper bound, `uv.lock` locks tested exact versions and hashes; pre-commit hook `rev` fixes SHA, `additional_dependencies` consistent with lockfile; build and release jobs are separated with minimal privileges, constrained by `pypi` / `testpypi` environments respectively, warehouse side supporting environment manual approval, `master` branch protection and `v*` tag protection, prioritizing signed tags. Complete security baseline see [`../security-hardening.md`](../security-hardening.en.md) SEC-04, operational configuration see [`../release-setup.md`](../release-setup.en.md) §3.

---

## 7. System Integration Command Design

PyPI users do not have a repository directory; the source script `scripts/install-udev.sh` depends on project `.venv/bin/python -m nas_photosync` and cannot be reused directly. **Decision: Add a new `nasphotosync system` command group, with templates distributed alongside the wheel.**

| Command | Function |
|---|---|
| `system install-udev` | Install udev rules and trigger services; `--automount` simultaneously generates read-only automount/unmount drop-ins. |
| `system uninstall-udev` | Remove udev rules, trigger services, and automount drop-ins. |
| `system install-timers` | Install daily reconcile / weekly audit timers. |
| `system uninstall-timers` | Remove timers and services. |
| `system status` | Display platform information, resolved executable paths, and whether managed files are installed. |

Key constraints:

- Linux only; other platforms return 2 and explain that they are unsupported; write operations require root, and non-root users are prompted to use `sudo`; `system status` and `--dry-run` do not require root;
- Resolve running user via `SUDO_USER`; if undetermined, require explicit `--user`; prioritize executables via `--executable`, then `shutil.which("nasphotosync")`, finally `sys.argv[0]`; rendered units use absolute executable paths, prohibit writing relative paths, and no longer depend on repository `.venv`.
- Before installation, if target files exist and differ in content, back them up as `.bak.<timestamp>` first; uninstallation only deletes fixed paths managed by this tool, leaving configurations, ledgers, and photos untouched; all write operations support `--dry-run`.
- Command failures return 1, parameter/platform/permission errors return 2; user-visible text follows `tr()` while logs remain in English.

`--automount` Trust Boundary Design: Additionally install root-owned independent helpers `/usr/libexec/nas-photosync/nas-photosync-udev-helper` (copies of `platforms/mounting.py` within the package, 0755); drop-ins `ExecStartPre` / `ExecStopPost` invoke helpers via `/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin`, prohibiting execution of Python in user-writable venv/project paths; reinstallation without this parameter preserves secure custom drop-ins and helpers, automatically migrating detected old insecure paths and logging warnings; template rendering rejects control characters and escapes `%`; temporary files use `mkstemp`. Mount/unmount permission models, known boundaries, and verification entry points are detailed in [`card-detection-design.md`](card-detection-design.en.md)'s `--automount` and verification entry section.

Single Source of Templates: `src/nas_photosync/udev/` and `src/nas_photosync/systemd/` within the package (including automount drop-ins) are the sole template sources; `scripts/` does not retain template copies. `nasphotosync system` reads templates via `importlib.resources` to render installed executable paths; source installation scripts read the same templates from repositories or sdist, rendering `@CLI_COMMAND@` / `@CLI_BIN_DIR@` into Python commands and directories for project `.venv`; `@UDEV_HELPER@` is fixedly rendered as the root helper path. Both paths share placeholder contracts such as `@RUN_USER@` / `@RUN_GROUP@` / `@RUN_HOME@`; rendered text varies based on executable location; contract testing prohibits `scripts/` from reappearing duplicate templates, verifies no leftover placeholders, rejects control characters, and escapes `%`. Maintenance requirements for placeholder contracts and script trust boundaries are outlined in [`../development.md`](../development.en.md)'s "Deployment Scripts and System Integration" chapter.

---

## 8. Documentation and Installation Experience

- The README's front page provides PyPI installation commands, moving source installation to "Running from Source"; Windows documentation no longer requires `git clone`;
- The online documentation site is <https://nas-photosync.muzing.top/> (Chinese root path, English `/en/`); the PyPI `Documentation` link points to this site, and the repository remains the factual source of the documentation;
- User documentation covers installation, upgrade, uninstallation, PATH, differences between `pipx` and `uv tool`, with Chinese-English synchronization (English entry `README.en.md`);
- Commands in user documentation use `nasphotosync ...`; only development documentation retains the `uv run` format;
- Release operations are uniformly converged on [`../release.md`](../release.en.md).

---

## 9. Clearly Not Doing

- No Conda, Homebrew, Snap, AUR, or system packages will be released, nor will system package repositories be maintained;
- No single-file binaries (e.g., PyInstaller) or multi-architecture wheels/binary extensions will be produced;
- Docker images will not be adopted as the sole distribution method;
- Synchronization, ledger, and upload semantics will remain unchanged; cross-host locks, multi-card queues, and other business features will not be implemented within this design;
- No auto-updater will be developed;
- No udev installations without root privileges will be performed; no Windows services or startup autostart will be created;
- No fully automated version number derivation for the release process will be implemented (see §4).
