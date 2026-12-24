# NAS PhotoSync Development Documentation

> Document type: Development documentation portal
> Status: Current
> Last updated: 2026-12-24
> Audience: Maintainers, contributors, and developers who need to modify or debug NAS PhotoSync

> **Audience notice**: This directory is intended for developers who wish to study internal principles, modify code, or participate in maintenance. If you only want to install and use NAS PhotoSync, please read [`../user/README.md`](../user/README.en.md) first.

The online documentation site is <https://nas-photosync.muzing.top/> (Chinese root path; English `/en/`), built and deployed by `mkdocs.yml`. This page serves as the online entry point for developer documentation; a complete repository-wide documentation map and single source of truth table are maintained at [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository files, not part of the documentation site).

---

## 1. Recommended reading order

```text
Project root README.md      Understand what the tool does
  → development.md          Get it running, locate the code, and perform common checks
  → architecture.md         Grasp layering, dependency directions, and runtime assembly
  → testing.md              Learn how tests are written, and how to execute regression and real-device acceptance tests
  → roadmap.md              Know current priorities, plans, and items on hold
  → security-hardening.md   Familiarize yourself with completed security baselines and boundaries
  → design/*.md             Read the corresponding design according to your tasks
  → test-plans/*.md         Read the corresponding plan and results when real-device acceptance is required.
```

---

## 2. Find documentation by task

| What I need to do | First, see |
|---|---|
| Set up the environment, run the program, and check quality gate commands | [`development.md`](development.en.md) §2 (§2.3 is the sole authoritative source for commands) |
| Understand the package structure, dependency directions, and runtime assembly | [`architecture.md`](architecture.en.md) |
| Write tests, prepare fakes/dependency injection, and select regression entry points | [`testing.md`](testing.en.md), [`test-plans/README.md`](test-plans/README.en.md) |
| Modify platform-related code, Windows scripts, or tests | [`windows-compat.md`](windows-compat.en.md) |
| Add new configuration fields, CLI commands, or extension points | [`development.md`](development.en.md) §3–§6 |
| Modify ledger, recovery, or audit semantics | [`design/ledger-design.md`](design/ledger-design.en.md) |
| Modify fast skip and local manifest | [`design/fast-skip-design.md`](design/fast-skip-design.en.md) |
| Modify camera card recognition, udev, or `--automount` | [`design/card-detection-design.md`](design/card-detection-design.en.md) |
| Modify `watch` lifecycle, locks, or unmounting | [`design/watch-mode-design.md`](design/watch-mode-design.en.md) |
| Modify destination backend, upload security, or WebDAV | [`design/backend-architecture.md`](design/backend-architecture.en.md), [`design/upload-safety-design.md`](design/upload-safety-design.en.md), [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md) |
| Modify sounds, notifications, or external command hooks | [`design/audio-notification-design.md`](design/audio-notification-design.en.md), [`design/command-hooks-design.md`](design/command-hooks-design.en.md) |
| Modify Docker images or NAS deployments | [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md) |
| Modify packaging, PyPI distribution, or system integration | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) |
| Perform routine releases | [`release.md`](release.en.md) |
| Configure the release environment, Trusted Publisher, or repository protection for the first time | [`release-setup.md`](release-setup.en.md) |
| View security hardening baselines, threat models, and trusted boundaries | [`security-hardening.md`](security-hardening.en.md) |
| Assess current priorities, acceptance gaps, and deferred items | [`roadmap.md`](roadmap.en.md) |
| Modify public documentation sites or documentation conventions | [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository files), [`development.md`](development.en.md) §11.3 |

---

## 3. Documentation Map

### 3.1 Development Process and Standards

- [`development.md`](development.en.md): Development environment, common commands, and quality gate (the sole authoritative source), code structure, configuration/CLI extension steps, build and development conventions;
- [`architecture.md`](architecture.en.md): Package structure, dependency directions, runtime assembly, and key design decisions;
- [`testing.md`](testing.en.md): Test directories and naming, dependency injection/stubs, test layering, quality gate entry points, and real-device acceptance tool index;
- [`windows-compat.md`](windows-compat.en.md): Windows encoding implementation conventions, testing/CI compatibility rules, and local static checks;
- [`security-hardening.md`](security-hardening.en.md): SEC-01–SEC-14 security hardening completion baselines, final implementations, and security boundaries;
- [`release.md`](release.en.md): Routine release gates, version bumps, TestPyPI/PyPI operations, and rollbacks;
- [`release-setup.md`](release-setup.en.md): Initial release of accounts, Trusted Publisher, GitHub Environment, repository protection, and supply chain baseline;
- [`roadmap.md`](roadmap.en.md): Current Status, To Be Completed, Candidate/Pending Evaluation, and Deferred.

### 3.2 Design Document (`design/`)

- [`design/project-positioning.md`](design/project-positioning.en.md): Positioning, Scope, Non-Targets, and Album Integration;
- [`design/platform-support.md`](design/platform-support.en.md): Platform Support Matrix, Mounting Strategy, and macOS Policy;
- [`design/media-support.md`](design/media-support.en.md): Photo/HEIF/Video Scope and Time Source;
- [`design/backend-architecture.md`](design/backend-architecture.en.md): Destination Backend Contract, Capability Model, and Extension Methods;
- [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md): Native WebDAV Backend, Protocol Semantics, and Acceptance Boundaries;
- [`design/upload-safety-design.md`](design/upload-safety-design.en.md): Local Persistence, No Overwrite, Post-Upload Verification, Timeout, and Interrupt Recovery;
- [`design/photo-layout-design.md`](design/photo-layout-design.en.md): Flat/Monthly Directories, Time Source, and Mixed Storage;
- [`design/ledger-design.md`](design/ledger-design.en.md): Ledger Data Model, Recovery Semantics, Reconciliation/Audit, and Multi-Node Scaling;
- [`design/fast-skip-design.md`](design/fast-skip-design.en.md): Fast Skip for L0/L1/L2, Rolling Verification, and Missed Transfer Boundaries;
- [`design/verify-card-design.md`](design/verify-card-design.en.md): `verify-card` read-only backup verification and determination model;
- [`design/preview-design.md`](design/preview-design.en.md): Local `preview` read-only preview and offline dry-run semantics;
- [`design/card-detection-design.md`](design/card-detection-design.en.md): Camera Card Recognition, udev, `--automount`, Volume Enumeration, and `inspect`;
- [`design/watch-mode-design.md`](design/watch-mode-design.en.md): `watch` lifecycle, locks, unmounting, and platform differences;
- [`design/audio-notification-design.md`](design/audio-notification-design.en.md): Sound, notification, and buzzer downgrade chain;
- [`design/command-hooks-design.md`](design/command-hooks-design.en.md): External command hook events, payload contracts, and security boundaries;
- [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md): Container image structure, mounting, permissions, distribution, and upgrades;
- [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md): PyPI distribution, artifacts, release channels, and system integration.

### 3.3 Real-device acceptance (`test-plans/`)

- [`test-plans/README.md`](test-plans/README.en.md): Acceptance entry points, Status summary, and rerun determination table;
- [`test-plans/functional-smoke-test-plan.md`](test-plans/functional-smoke-test-plan.en.md): Cross-platform functional smoke scripts, process coverage, and isolation constraints;
- [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.en.md): Windows regression checklist, steps, and results;
- [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.en.md): NAS Docker real-device acceptance checklist, results, and uncovered items;
- [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.en.md): fnOS native WebDAV acceptance checklist, isolation constraints, and results.

Repository-level documentation (not included in the documentation site) can be found at [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md), [`AGENTS.md`](https://github.com/muziing/nas-photosync/blob/master/AGENTS.md), [`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md), and [`scripts/README.md`](https://github.com/muziing/nas-photosync/blob/master/scripts/README.md) (all GitHub repository files).

---

## 4. Document synchronization when modifying code

The fixed actions for synchronizing documents according to change type are outlined in Section 7 of [`AGENTS.md`](https://github.com/muziing/nas-photosync/blob/master/AGENTS.md) (GitHub repository file); document maintenance and the single source of truth rule are detailed in Sections 5 and 8 of [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository file). Core principles:

- User-visible behavior is written in `docs/user/` (Chinese factual source + same-directory `.en.md` English mirror); development documentation is written in `docs/dev/` (Chinese factual source + same-directory `.en.md` English mirror);
- Development processes and quality gates are documented in `development.md`; package structure and dependencies are documented in `architecture.md`; testing and real-device entry points are documented in `testing.md`; Windows compatibility is documented in `windows-compat.md`;
- Design philosophy, data formats, invariants, and boundaries are documented in their respective `design/*-design.md`s;
- Write the real-device acceptance steps and results under `test-plans/`; write current gaps and priorities under `roadmap.md`;
- Write security boundaries under `security-hardening.md`; write daily releases under `release.md`; write initial release configurations under `release-setup.md`;
- For other documents, only link to authoritative sources; do not copy complete configuration tables, command lists, test checklists, or acceptance logs.

---

## 5. Document Maintenance Conventions

- Under `docs/`, Chinese documentation retains metadata beneath the title: Document type, Status, Last updated; exceptions for root facade files and local archives are listed in [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository files);
- User documentation does not explain internal algorithms, data models, or system calls; development documentation does not duplicate complete user configuration tables or command lists; design documentation focuses on design philosophy and trade-offs, without listing excessive code implementations;
- Historical migration, implementation records, and review conclusions are not used as the basis for current implementation; when retention is necessary, clearly mark them as historical or move them locally under `docs/dev/archive/` (already excluded by `.gitignore` and sdist, not submitted for tracking);
- Use relative links for intra-site interlinking; when referencing repository files outside the documentation site (such as `docs/README.md`, `AGENTS.md`, `scripts/README.md`, `devtools/README.md`, `.github/workflows/*`), use absolute GitHub repository URLs and label the link text with "GitHub repository file";
- The English mirror of the development documentation is incrementally maintained via `devtools/i18n/translate_docs.py --all` combined with `docs/i18n/glossary.zh-en.yaml` and standard PO translation memory `docs/i18n/tm/zh-en.po`; manually reviewed entries can be marked with `reviewed` in PO;
- After modifying documents, run the document-checking command in [`development.md`](development.en.md) §2.3 (document links, metadata/path references, offline checking of development documentation translation mirrors, `mkdocs build --strict`);
- Module/class/function docstrings are checked by `devtools/checks/check-docstrings.py` and automatically executed via pre-commit.

---

## 6. Document Status Conventions

Unified status categories are listed in Section 7 of [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository file): **Current**, **Current (including historical records)**, **Implemented/Completed/Published**, **Executed/Accepted**, **Draft**, **Reference Snapshot**, **Archived/Historical**. For roadmap statuses of "To Do/Candidate/Deferred," refer to [`roadmap.md`](roadmap.en.md); implementation tracking, session logs, and temporary progress snapshots are not included in the repository.
