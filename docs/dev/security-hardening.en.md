# Completed Safety Hardening Baseline

> Document type: Safety Hardening Record / Completed Baseline
> Status: Completed (SEC-01–SEC-14 fully addressed; all S0/S1/S2 issues resolved; online validation completed with releases 0.8.0, 0.9.0, 0.9.1, 0.10.0, and 0.11.0)
> Last updated: 2027-01-01
> Audience: Maintainers, contributors, and developers evaluating security boundaries and release access controls
>
> Related documentation:
> [`roadmap.md`](roadmap.en.md), [`development.md`](development.en.md), [`release.md`](release.en.md), [`release-setup.md`](release-setup.en.md),
> [`design/ledger-design.md`](design/ledger-design.en.md), [`design/backend-architecture.md`](design/backend-architecture.en.md),
> [`design/upload-safety-design.md`](design/upload-safety-design.en.md), [`design/card-detection-design.md`](design/card-detection-design.en.md),
> [`design/fast-skip-design.md`](design/fast-skip-design.en.md), [`design/verify-card-design.md`](design/verify-card-design.en.md),
> [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md), [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md),
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md)

---

## 1. Scope and Threat Model

This document constitutes the **final safety baseline** for the local static security audit work package dated December 19, 2026: SEC-01 through SEC-14 have all been completed, and S0/S1/S2 tasks are fully concluded. Original audit reports and records of iterative review processes are stored exclusively locally in `docs/dev/archive/`; they are excluded from version control and do not serve as evidence for current acceptance. Current behavior and security boundaries are governed by this document, associated design documents, and user documentation.

Phase breakdown:

- **S0**: Direct impacts on local execution, out-of-bounds local file access, root trust boundaries, or release supply chain (SEC-01–SEC-04);
- **S1**: Core hardening addressing medium-severity issues and high-frequency attack surfaces (SEC-05–SEC-12);
- **S2**: Defense-in-depth and robustness hardening (SEC-13, SEC-14).

Threat model: Filenames in SD cards/local directories, EXIF/container contents, existing filenames on NAS devices, and responses from remote SFTP/WebDAV servers are all treated as untrusted inputs; a compromised NAS does not constitute proof of trusted backup; shared directories, cache, logs, outbox, and configurations on this device cannot assume single-user security; misconfigurations must result in secure failures or explicit alerts rather than silent degradation.

---

## 2. Overview

All items have been completed; the "main landing points" indicate code locations, while implementation details and acceptance records can be found in the corresponding design documents and [`test-plans/`](test-plans/README.en.md).

| ID | Phase | Topic | Main Landing Points |
|---|---|---|---|
| SEC-01 | S0 | SFTP batch command injection and filename input validation | `core/filenames.py`, `media/`, `target/sftp.py`, `sync/cache.py` |
| SEC-02 | S0 | Ledger pull path traversal, remote list parsing, and `host_id` validation | `ledger/client.py`, `target/sftp.py`, `storage/journal.py` |
| SEC-03 | S0 | Automount root helper and installation script trust boundary | `systemd/`, `app/system.py`, `platforms/mounting.py`, `scripts/` |
| SEC-04 | S0 | CI/release supply chain hardening and least privilege | `.github/workflows/`, `pyproject.toml`, `.pre-commit-config.yaml` |
| SEC-05 | S1 | Ledger integrity, event schema, and outbox atomicity | `ledger/client.py`, `storage/ledger_store.py`, `core/events.py`, `sync/card_verify.py` |
| SEC-06 | S1 | Local sensitive file permissions, configuration atomic writes, locks, and temporary files | `core/fsutil.py`, `storage/`, `app/config.py`, `platforms/locking.py` |
| SEC-07 | S1 | SSH/WebDAV validation, credential handling, and detection tools | `app/runtime.py`, `target/sftp.py`, `target/webdav.py`, `devtools/probes/webdav_probe.py` |
| SEC-08 | S1 | External command, mount, and script parameter hardening | `target/local.py`, `source/detector.py`, `platforms/`, `scripts/` |
| SEC-09 | S1 | Docker workflow permissions, build context, and image immutability | `Dockerfile`, `.dockerignore`, `.github/workflows/docker.yml`, `docker/` |
| SEC-10 | S1 | Media/network untrusted input resource limits | `media/exif.py`, `media/heif.py`, `target/webdav.py`, `storage/journal.py` |
| SEC-11 | S1 | Filename cross-platform sanitization and terminal/log control character escaping | `core/filenames.py`, `cli/`, `app/logging.py`, `platforms/` |
| SEC-12 | S1 | Fast Skip and `verify-card` Trust Boundaries | `sync/fastskip*.py`, `storage/sqlite.py`, `storage/manifest.py`, `sync/card_verify.py` |
| SEC-13 | S2 | Numerical Parsing, Watch Signals, and Windows Script Robustness | `app/config_parsers.py`, `app/watch*.py`, `cli/parser_common.py`, `devtools/smoke/windows/` |
| SEC-14 | S2 | Docker Compose, Release Tags, and Documentation/Acceptance Finalization | `.github/workflows/`, `docker/compose.example.yaml`, `docs/` |

---

## 3. Final Security Boundaries

### SEC-01 SFTP Batch Command Injection and Filename Input Validation

- Unified Filename Validation: Reject control characters, surrogates, path separators, double quotes, backslashes, glob wildcards, and `..` segments; replace Windows illegal printable characters with `_`, prepend device names with `_`, trim trailing spaces/dots, truncate by UTF-8 bytes while preserving extensions; scanning, renaming, caching, and the SFTP entry point are unified and reused.
- SFTP uploads uniformly use `sftp put`, batch paths are strictly validated and referenced, and remote shell `scp` paths are removed; `list_files` uses NUL-delimited strict parsing.
- Design and user-visible behavior are detailed in [`design/upload-safety-design.md`](design/upload-safety-design.en.md), [`design/backend-architecture.md`](design/backend-architecture.en.md), and [`../user/troubleshooting.md`](../user/troubleshooting.en.md); compatibility boundaries for older versions containing insecure path incidents are outlined in SEC-05.

### SEC-02 Ledger Path Traversal, Remote List Parsing, and `host_id` Validation

- The ledger path is uniformly validated as a standard POSIX relative path: reject absolute paths, empty segments, `.`/`..`, NUL, backslashes, and control characters/surrogates; segment names ≤255 bytes; normal/strict/read-only pulls execute consistently, with inclusive checks performed on local mirrors, temporary files, outboxes, and push targets.
- SFTP `list_files` strictly parses NUL-delimited triples and rejects illegal paths/bytes/U+FFFD; `host_id` is limited to `[A-Za-z0-9._-]{1,64}` and not `.`/`..`; configurations, local files, journals, outboxes, upload temporary prefixes, and run_id all undergo defensive validation; explicit warnings are issued when regenerating illegal old `host_id` entries, and old mirrors/outboxes/journals are not automatically migrated.
- Path validation and trust boundary details are provided in [`design/ledger-design.md`](design/ledger-design.en.md).

### SEC-03 Automount Root Helper and Installation Script Trust Boundaries

- The root helper is installed as `/usr/libexec/nas-photosync/nas-photosync-udev-helper` (root-owned 0755, executed in isolated system Python), drop-in uses a clean PATH, and user-writable venv/project directory code is no longer executed; system commands use absolute paths and minimal environments.
- Template rendering rejects control characters and escapes `%`; temporary files use `mkstemp` and are atomically replaced; installation/uninstallation/diagnostic scripts validate script directory and parent directory ownership/write permissions, and privileged commands use absolute paths; old insecure drop-ins are automatically migrated while preserving `.bak.< timestamps>`; secure customizations are retained.
- Post-hardening revalidation of root automount has been completed on headless Linux physical machines (installation permissions, secure rejection of paths, read-only mounting of actual camera cards, full udev service lifecycle and uninstall cleanup), with a passing conclusion; migration of old drop-ins and source script paths are ensured by automated testing. The design and acceptance entry points for automount are detailed in [`design/card-detection-design.md`](design/card-detection-design.en.md)'s `--automount` and acceptance chapter sections, while `system` command design is described in [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md).

### SEC-04 CI/Release Supply Chain Pinning and Least Privilege

- Actions pin 40-digit commit SHAs and have Dependabot manually review updates; `twine` and `uv_build` are locked, with CI/Release unifying `--locked` and `uv build --no-build-isolation`; runtime dependency declarations comply with the upper compatibility bound and lock hashes; pre-commit hooks `rev` pin SHAs.
- Release workflows restrict release events, verify tag ancestors match versions, and `SHA256SUMS` independently reviewed artifacts before upload; build and release jobs enforce separation of least privilege.
- Environment approvals, branch/tag protection, and signing are external repository settings; operational requirements are detailed in [`release-setup.md`](release-setup.en.md) §3, and design rationale in [`design/pypi-distribution-design.md`](design/pypi-distribution-design.en.md) §6; release workflows have been validated online through TestPyPI drills and official PyPI/GHCR/SSH-signed tag releases for versions 0.8.0 (2026-12-20), 0.9.0 (2026-12-21), 0.9.1 (2026-12-22), 0.10.0 (2026-12-24), and 0.11.0 (2027-01-01).

### SEC-05 Ledger Integrity, Event Schema, and Outbox Atomicity

- `LedgerEvent` strictly validates field types/ranges/paths and event consistency; the storage layer skips invalid events and aggregates alerts, failing in strict mode; `next_rev` throws `RevisionLimitError` upon reaching the limit for safe handling by the caller.
- The outbox uses same-directory temporary files + fsync + replace atomic writes; it strictly parses entire segments before pushing, retaining truncated/invalid segments to avoid transmission; pull/mirror/sidecar checksum verification is performed, skipping alerts for normal pulls but enforcing validation and ignoring `verify_segments: false` for strict pulls (including `verify-card`).
- Decision: Do not introduce hash chains/signatures/HMACs, maintain V2 multi-host write compatibility; same-directory sidecars can be replaced by users with the same write permissions, so a compromised NAS does not constitute proof of trusted backup; recommend isolating NAS ACLs by host. See [`design/ledger-design.md`](design/ledger-design.en.md).

### SEC-06 Local Sensitive File Permissions, Config Atomic Writes, Locks, and Temporary Files

- `core/fsutil.py` provides security primitives: private directories 0700, files 0600, `O_NOFOLLOW`/`O_CLOEXEC`/`O_EXCL`, fstat identity verification, mkstemp atomic writing, symbolic link traversal with trusted root semantics; logging, SQLite, manifest, cache, journal, outbox, configuration, and lock files are uniformly tightened.
- Config `--force` first successfully writes a temporary file before replacing the original, retaining the original config on failure; lock file fd verification and `fchmod`; LocalBackend enforces per-segment path constraints, rejects symbolic links and boundary violations; source files, direct uploads, and WebDAV use verified fds and recheck inodes/size/mtime; `ledger export` streams use 0600 atomic writing with symbolic link protection.
- Known limitations: On Windows without `O_NOFOLLOW`, lstat/fstat identity revalidation is used; on exFAT/FAT without stable inodes, pre-check degrades to lstat. See [`design/upload-safety-design.md`](design/upload-safety-design.en.md) and [`design/ledger-design.md`](design/ledger-design.en.md).

### SEC-07 SSH/WebDAV Verification, Credential Handling, and Discovery Tools

- `strict_host_key_checking: false` and `batch_mode: false` directly reject illegal or null values during config building, doctor, and watch pre-checks; return true and issue alerts for invalid inputs; strictly validate host/username/port; ControlPath uses user-private directories.
- WebDAV URL errors are uniformly desensitized; password files open with `O_RDONLY|O_NOFOLLOW|O_NONBLOCK` and undergo fstat permission/owner verification; if `webdav_probe.py` TLS verification fails, it FAILS without sending credentials, only explicit `--insecure` can bypass this, while HTTP requires explicit `--allow-insecure-http` and output control character escaping.
- See [`design/backend-architecture.md`](design/backend-architecture.en.md) and [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md).

### SEC-08 External Commands, Mounting, and Script Parameter Hardening

- Removed `LocalBackend.run_shell(shell=True)`; local/remote exiftool uses argv lists, absolute paths, and `--` while validating `photo_root`; mount/unmount/findmnt/lsblk use fixed absolute paths and validate mount points and candidate removable devices to prevent accidental unmounting of system directories; SFTP remote shell uses absolute POSIX paths + `--`; notification/audio commands and export scripts are hardened in sync.
- Automounts owned by root/helper with 0711 permissions, helper mount point with 0700 permissions, directory fd validation and pre-mount inode review, mount options including `uid/gid/umask=077`, and automatic cleanup of mount points created by helper after service exit.
- Known boundaries: Service-level `PrivateMounts` not enabled; detector uninstall candidate validation does not reuse `ID_DRIVE_FLASH_SD=1` fallback (fail-closed). Post-hardening real-device revalidation conclusions are in SEC-03; design and boundaries are detailed in `--automount` section of [`design/card-detection-design.md`](design/card-detection-design.en.md).

### SEC-09 Docker Workflow Permissions, Build Context, and Image Pinning

- `docker.yml` Top-level only `contents: read`, publish separately `packages: write`, smoke without credentials; `Dockerfile` fixed python/uv multi-architecture index digest, `uv sync --locked --no-dev --no-editable`, `/app` root is unwritable; `.dockerignore` aligns with `.gitignore`.
- Compose enables `read_only`, `cap_drop: ALL`, and tmpfs; `check-docker-image.py` checks images within isolated containers that have no network, drop all capabilities, read-only root file systems, and `no-new-privileges`.
- Known boundaries: No online Actions long-running tests triggered, no real NAS re-runs of read-only Compose long-running tests; apt did not introduce snapshots. See [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md).

### SEC-10 Media/Network Untrusted Input Resource Limits

- EXIF has bounded reading (2 MiB), thumbnails are disabled, and exceptions are caught; HEIF limits Exif item count, size budgets, and extent boundaries; journal, ledger export/local segments, outbox, and sidecar settings have upper limits on size/lines/line width.
- WebDAV responses use bounded streaming reads, rejecting DTD/ENTITY and accepting only UTF-8 XML; GET verifies encoding and uses raw byte counts, while HEAD does not read the body; SFTP has bounded `read_text` and streaming `download_file` with upper limits—exceeding these terminates child processes; remote single-file 32 GiB hard limit safety failures do not truncate.
- No new `defusedxml` is added. See [`design/media-support.md`](design/media-support.en.md) and [`design/webdav-backend-design.md`](design/webdav-backend-design.en.md).

### SEC-11 Filename Cross-Platform Cleaning and Terminal/Log Control Character Escaping

- Unified filename cleaning and multibyte extension truncation; control character/proxy item/format character escaping covers CLI human interaction and JSON output, udev/mounting helper, and logs; `SafeFormatter` escapes exceptions and stacks, sensitive EXIF/GPS fields are filtered, and exception logs record only types.
- Log exception line breaks are escaped as visible `\n` (readability trade-offs are documented); independent mounting helper retains minimal escaping implementation due to inability to import package modules. See [`design/upload-safety-design.md`](design/upload-safety-design.en.md) and [`design/media-support.md`](design/media-support.en.md).

### SEC-12 Fast Skip and `verify-card` Trust Boundary

- L0/quick only trusts manifest entries with valid `verified_ts`; `fast_skip.verified_ttl_days` defaults to 0, non-negative, capped at 36500 days, invalid for future times; anomaly detection, alerts, and degradation for manifest/SQLite/sidecar/parent directory permission owners.
- Untrusted cache persists flags and isolates rebuild: deletes old database/WAL/SHM/-journal, rebuilds under controlled schema and verifies exact SQLite internal object whitelist; untrusted manifest isolation rebuild yields an empty manifest and persists state, while sync/staging/hash/manifest sync remain subject to trusted constraints.
- `verify-card` output distinguishes remote size confirmation from content hash confirmation using `remote_content_not_hashed`; adds `manifest_permissions_untrusted` / `ledger_cache_permissions_untrusted`; `--quick`/`--offline` max out at `likely_safe`. Even with the same user or a compromised NAS, it remains a known boundary, backed by rolling verification, full hashing, and full `verify-card`. See [`design/fast-skip-design.md`](design/fast-skip-design.en.md), [`design/verify-card-design.md`](design/verify-card-design.en.md).

### SEC-13 numeric parsing, watch signals, and Windows script robustness

- Configuration and CLI numerics unify finite value/overflow/boolean/range validation (10-year seconds, 32-bit integer cap), incorporating `loop_interval_sec` / `removed_settle_sec` into watch configuration; secure parsing of `_parse_size`, audit nice/ionice.
- Watch wait changed to maximum 0.25-second interruptible sleep in segments, signal handler sets only stop flag, logs moved out of handler; SIGTERM exits with code 0, SIGINT exits with code 130.
- Windows setup script rejects line breaks/control characters and validates ports, escapes YAML parameters; PowerShell dynamic tests skip in no pwsh environment, static contracts covered by tests. See [`design/watch-mode-design.md`](design/watch-mode-design.en.md).

### SEC-14 Docker Compose, release tagging, and documentation/acceptance wrap-up

- Docker tags use `type=pep440` + `flavor: latest=auto`; pre-releases publish only explicit tags; publish enables provenance (`mode=max`) and SBOM; Compose adds `pids_limit: 256`.
- Publish adds `fetch-depth: 0`, `origin/master` ancestor verification and `check-version.py --expect`; [`release.md`](release.en.md) incorporates S0/applicable security items into release gates. See [`design/docker-deployment-design.md`](design/docker-deployment-design.en.md).

---

## 4. Acceptance and Maintenance Requirements

- Full gate pass: test and line/branch coverage gates, ruff check / format, mypy, docstrings, Windows compatibility static checks, documentation link and metadata/path reference checks, `mkdocs build --strict`, pre-commit full hook, shellcheck, script/supply chain/Docker asset testing, `docker compose config --quiet` and version consistency checks; commands see [`development.md`](development.en.md) §2.3 and [`release.md`](release.en.md) §3, this document does not record specific test counts or coverage numbers.
- Post-hardening functional smoke tests (real SD card + isolated NAS directory) completed: SFTP full sync, fast skip, `verify-card`, `audit --hash`, tampered sidecar detection, untrusted cache degradation, Local and WebDAV backends, watch signals and lock behavior; SEC-03/SEC-08 hardened root automount real-device re-verification passed (see SEC-03). Real-device acceptance steps and results see [`test-plans/`](test-plans/README.en.md), historical process records saved locally in `docs/dev/archive/`.
- Maintenance requirements: when modifying security boundaries, user-visible rejections/permission behaviors, or release processes, synchronously update corresponding `design/*-design.md`, `docs/user/` Chinese/English mirrors and [`release.md`](release.en.md); transparent records maintained for uncovered boundaries such as Windows real-device PowerShell scripts.
