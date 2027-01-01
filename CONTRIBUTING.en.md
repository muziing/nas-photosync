# Contributing Guide

[简体中文](CONTRIBUTING.md) | **English**

Thank you for your interest in NAS PhotoSync. This document explains how to set up a development environment, make changes, run tests, and submit changes.

> Before making changes, read [`AGENTS.md`](AGENTS.md), [`docs/dev/development.en.md`](docs/dev/development.en.md), and [`docs/dev/architecture.en.md`](docs/dev/architecture.en.md). The project uses Chinese documentation and Chinese comments; code style is handled entirely by Ruff, without standalone black, flake8, or isort commands.

---

## 1. Requirements

- Python 3.12+ (3.14 recommended for local development)
- [uv](https://docs.astral.sh/uv/)
- `shellcheck` (Linux/macOS, used for static shell script checks; not included in `uv` dependencies and must be installed separately; related checks print a skip notice when absent; see [`docs/dev/development.md`](docs/dev/development.en.md) §2.1 for installation)
- OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`; required only for `backend: sftp` / SFTP-related tests)
- systemd is required when developing udev features on Linux; developing only `watch` mode does not require root
- Windows `watch` mode development requires the system OpenSSH Client

---

## 2. Setup

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
pre-commit install
```

`uv sync` installs runtime and development dependencies according to `uv.lock`. The project uses official PyPI by default; if you need a mirror or proxy, override it via environment variables such as `UV_DEFAULT_INDEX`, `HTTPS_PROXY`, and `ALL_PROXY`.

---

## 3. Common Commands

Environment setup, running, testing, documentation checks, build, and release commands are maintained in [`docs/dev/development.en.md`](docs/dev/development.en.md) §2, where §2.3 is the sole authority for commands and quality gates; before committing, run:

```bash
uv run pre-commit run --all-files
```

---

## 4. Code Structure

Package layout, dependency direction, runtime assembly, and extension points are described in [`docs/dev/architecture.en.md`](docs/dev/architecture.en.md); test directory layout and test doubles are described in [`docs/dev/testing.en.md`](docs/dev/testing.en.md). Core constraints:

- `core/` does not import any `nas_photosync.*`; `cli/` depends only on `app/` and `core/`; `sync/` does not import `app/`;
- Platform differences live in `platforms/`; do not check `sys.platform` directly in business logic;
- Only `app/runtime.py` may depend on all components and assemble real implementations at the same time;
- `tests/test_architecture.py` checks dependency direction and cycles.

---

## 5. Tests and Quality Gates

- Test layering, directory naming, dependency injection, fakes/test doubles, and real-device acceptance entry points are described in [`docs/dev/testing.en.md`](docs/dev/testing.en.md);
- Windows encoding implementation and test/CI compatibility rules are described in [`docs/dev/windows-compat.en.md`](docs/dev/windows-compat.en.md);
- When changing the sync pipeline, configuration parsing, or CLI, cover success, failure, skip, fallback, and exit-code paths according to the corresponding test plans;
- Quality gate commands are in [`docs/dev/development.en.md`](docs/dev/development.en.md) §2.3; both line coverage and branch coverage must be at least 99%;
- CI runs static checks, the full test suite, coverage gates, the Linux local functional smoke test, and builds the wheel and sdist; Windows runs the full pytest suite on Python 3.12, 3.13, and 3.14.

---

## 6. Documentation Requirements

- User documentation goes in `docs/user/`; developer documentation goes in `docs/dev/`;
- The documentation site is deployed at <https://nas-photosync.muzing.top/> (Chinese root path, English at `/en/`); see `mkdocs.yml` for site configuration;
- New documentation must be added to the corresponding map in `docs/README.md`;
- User and developer documentation must be bilingual: Chinese is the source of truth, and English mirrors live next to the Chinese files with an `.en.md` suffix; root contribution and security documents also provide English versions (`CONTRIBUTING.en.md`, `SECURITY.en.md`), and the root README English version is `README.en.md`; developer documentation English mirrors are maintained through `devtools/i18n/translate_docs.py`;
- Documents under `docs/` keep metadata below the title: “文档类型 / 状态 / 最后更新” (English: Document type / Status / Last updated);
- Links within the site use relative links; when referencing repository files that are not published to the documentation site (such as `docs/README.md` and `scripts/README.md`), use absolute GitHub repository URLs and mark them as “GitHub repository file” (rules in `docs/README.md` Section 8);
- Document metadata, fenced code block language tags, consistency of bilingual mirror examples, and repository path references are checked by `devtools/checks/check-docs.py`; documentation links are checked by `tests/test_docs_links.py`; commands are in [`docs/dev/development.en.md`](docs/dev/development.en.md) §2.3;
- Implementation tracking, session logs, and temporary progress snapshots are not committed;
- User-visible behavior changes must update the corresponding user documentation.

---

## 7. Security and Privacy Red Lines

- Do not commit real NAS addresses, ports, usernames, SSH private keys, `known_hosts`, photos, ledgers, or logs;
- Do not put passwords in configuration, and do not disable `StrictHostKeyChecking`;
- Tests must not access real NAS devices, real SD cards, or real user photos;
- Before modifying udev/systemd scripts, explain the risks and verification approach;
- Do not open public issues for security problems; report privately according to [`SECURITY.en.md`](SECURITY.en.md).

---

## 8. Commits and Pull Requests

Use conventional commits:

```text
type(scope): concise summary
```

Common types: `feat`, `fix`, `refactor`, `test`, `docs`, `perf`, `chore`.

Checks before submitting:

- [ ] Pass the complete quality gate according to [`docs/dev/development.en.md`](docs/dev/development.en.md) §2.3 (static checks, docstrings, tests, coverage, documentation checks, and pre-commit);
- [ ] Documentation is synchronized, and link checks and metadata/path reference checks pass;
- [ ] No secrets, personal configuration, logs, databases, or build artifacts are committed.

For Pull Requests, describe:

1. What changed and why;
2. Which platforms were verified (Linux desktop / Linux headless / Windows);
3. Test commands run and results;
4. Whether user configuration, ledger, or installation scripts are affected.

Project Git rules: pushing commits directly to `master` is strictly forbidden; all changes must be merged through Pull Requests. Prefer Merge commits for PR merges (Create a merge commit on GitHub or `gh pr merge --merge`) to preserve Verified signatures on commits in the branch; avoid Rebase and merge unless necessary.

Contributed code is released under the project's GPL-3.0-or-later license by default.
