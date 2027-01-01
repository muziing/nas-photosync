# NAS PhotoSync Testing Guide

> Document type: Development Documentation / Testing Guide
> Status: Current
> Last updated: 2027-01-01
> Audience: Maintainers and contributors who write automated tests, perform regressions, or conduct real-device acceptance
>
> Related documentation:
> [`development.md`](development.en.md) (development environment, commands, and quality gate),
> [`windows-compat.md`](windows-compat.en.md) (Windows implementation and testing compatibility rules),
> [`architecture.md`](architecture.en.md) (package structure and dependency directions),
> [`test-plans/README.md`](test-plans/README.en.md) (real-device acceptance entry point and rerun determination),
> [`security-hardening.md`](security-hardening.en.md) (security gate and trusted boundary),
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (overall repository documentation index, GitHub repository files)

---

## 1. Test Layering and Directory

Test directories mirror the source code package layer by layer: `tests/app/`, `tests/cli/` (including `tests/cli/commands/` and `tests/cli/parsers/`), `tests/core/`, `tests/integration/`, `tests/ledger/`, `tests/media/`, `tests/platforms/`, `tests/source/`, `tests/storage/`, `tests/sync/`, `tests/target/`, plus cross-module tests such as `test_architecture.py`, `test_docs_links.py`, `test_docs_site.py`, `test_entrypoint.py`, `test_i18n_catalog.py`, `test_log_language.py`, `test_packaging.py`, `test_supply_chain.py`.

| Layer | Location | Focus |
|---|---|---|
| Unit Testing | `tests/<package>/` | Pure functions, boundaries, exception branches, platform branches |
| Integration Testing | `tests/integration/` | watch process, locks, exit codes, simulated NAS, local backend, WebDAV, scripts |
| Real-Device Testing | Manual / Script | udev, real card reader, real NAS, Windows, WebDAV, Docker; see [`test-plans/`](test-plans/README.en.md) |

Convention:

- Strictly one test file per module: each non-`__init__.py` source module has exactly one `test_<module>.py` in the mirrored directory; edge, security, and feature cases are all merged into that file, and no additional `test_<module>_edge.py` or other split test files are added; cross-module integration tests go in `tests/integration/`, and repository-level contract tests go in the `tests/` root;
- Test file naming `test_*.py`, test functions `test_*`; class names correspond to the class or function group under test;
- Integration tests are placed in `tests/integration/`, covering watch flow, local backend, read-only cards, scripts, WebDAV integration, and packaging contracts;
- pytest uses `--import-mode=importlib` and `pythonpath = ["src"]`, without modifying `sys.path`;
- When modifying the sync pipeline, at least cover success, failure, benign skip, lock conflict, and other paths;
- When modifying configuration parsing, cover default values, valid values, invalid value fallbacks, and configuration merging;
- When modifying the CLI, cover parameter parsing, exit codes, and key outputs;
- Tests involving real hardware are placed in manual acceptance documentation, not in unit tests.

---

## 2. Dependency Injection and Stubs

- `SyncPipeline` injects detector, scanner, uploader, feedback, renamer, resolver, backend, journal_dir, and storage/ledger/listing factories via `SyncDeps`; tests do not patch module global variables.
- `watch_once` / `watch_loop` provide `sync_func` and `notify_func` injection points; clock and sleep have thin wrappers for easy replacement.
- WebDAV protocol testing uses `tests/target/webdav_fake.py`'s standard library memory-only fake server, without accessing the real NAS.
- Unit tests do not access real SD cards, real NAS, or real desktop sessions; platform-specific branches are covered by monkeypatch/parameter injection, with `pytest.skip` used when necessary.
- When modifying module locations, simultaneously update the `tests/` image path and patch target; do not use meaningless tests to measure heap coverage.

---

## 3. Quality Gate

The command list for the quality gate, test tiering commands, document checks, and build commands are uniformly maintained in [`development.md`](development.en.md) §2.3; this section is the sole authoritative source for repository commands. Run the full pre-commit hook (including pytest and coverage gates) before submitting. This section only records test-related rules:

- Both line coverage and branch coverage must be no less than 99%, as checked by `devtools/checks/check-coverage.py` and pre-commit;
- When coverage is insufficient, prioritize adding real branch test cases; uncovered branches must either have test cases added or have their reasons documented in the design;
- After modifying test- or platform-related code, run `devtools/checks/check-windows-compat.py`, and comply with the Windows implementation and testing conventions of [`windows-compat.md`](windows-compat.en.md).
- When adding or modifying scripts in `devtools/`, update [`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md) (GitHub repository file) and add contract checks in `tests/integration/test_scripts.py`;
- In addition to pytest, CI runs the default `local` backend functional smoke test `devtools/smoke/functional_smoke.py` on Ubuntu Python 3.14; three-backend and real-card checks are still run manually as needed.

---

## 4. Script and Real-Device Acceptance Entry Points

User-facing scripts are located in `scripts/`; development/CI/release validation scripts are in `devtools/`; manifest and distribution conventions can be found in [`scripts/README.md`](https://github.com/muziing/nas-photosync/blob/master/scripts/README.md) and [`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md) (both GitHub repository files, not included on the documentation site). `devtools/` is not distributed with sdist.

| Scenario | Entry Point | Authoritative Steps and Determinations |
|---|---|---|
| Cross-platform feature smoke testing (synchronization, deduplication, ledger, hooks, etc.) | `devtools/smoke/functional_smoke.py`, `devtools/smoke/linux_smoke.py`, `devtools/smoke/windows/run-win-functional-smoke.ps1` | [`test-plans/functional-smoke-test-plan.md`](test-plans/functional-smoke-test-plan.en.md) |
| Windows real-device regression | `devtools/smoke/windows/setup-win-e2e.ps1`, `run-win-smoke.ps1`, `run-win-functional-smoke.ps1` | [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.en.md) |
| fnOS native WebDAV acceptance and probing | `devtools/probes/webdav_probe.py`, related pytest-directed test cases | [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.en.md) |
| NAS Docker Acceptance | `scripts/export-image.sh`, `devtools/release/check-docker-image.py` | [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.en.md) |
| Manual Diagnosis of Linux udev / automount | `scripts/install-udev.sh`, `scripts/diagnose-udev.sh` | [`design/card-detection-design.md`](design/card-detection-design.en.md) and [`test-plans/README.md`](test-plans/README.en.md) |
| Acceptance Status and Gaps | — | Section 4 of [`test-plans/README.md`](test-plans/README.en.md) and [`roadmap.md`](roadmap.en.md) |

The specific commands, isolation constraints, and regression checklists for scripts and real-device acceptance tools shall follow the corresponding test plans; the development guide and design documents shall only retain entry links, without duplicating operational steps or acceptance logs. The pytest test cases for `devtools/probes/webdav_probe.py` require `openssl` in `PATH`; see [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.en.md) for Windows environment preparation.

---

## 5. Entry Point for Acceptance Status

Acceptance conclusions are uniformly recorded in the boundary description of the corresponding design document and `test-plans/`; pending real-device acceptance items and their priorities are listed in Section 4 of [`roadmap.md`](roadmap.en.md). When new or changed acceptance results are obtained, they shall be written back to the authoritative test plan/design document, and the status table of [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository file) shall be updated; other documents shall only be linked, without duplicating acceptance logs.
