# Destination Backend Architecture

> Document type: Design Specification
> Status: Current (local / SFTP / WebDAV)
> Last updated: 2027-01-01
> Audience: Developers who need to add new destination backends, adjust upload workflows, or understand differences in backend capabilities
>
> Related documentation:
> [`upload-safety-design.md`](upload-safety-design.en.md) (disk write, no overwrite, and verification),
> [`webdav-backend-design.md`](webdav-backend-design.en.md) (WebDAV protocol and known limitations),
> [`ledger-design.md`](ledger-design.en.md) (ledger path and integrity boundaries),
> [`docker-deployment-design.md`](docker-deployment-design.en.md) (container deployment),
> [`../security-hardening.md`](../security-hardening.en.md) (command and path security baseline),
> [`../architecture.md`](../architecture.en.md) (package structure and dependency direction)

---

## 1. Objective

Extract the "target end" from SSH-specific logic so that the synchronization pipeline depends only on a set of capability contracts:

- `local`: NAS local directory, Docker bind mount, SMB/WebDAV/NFS already mounted by the OS.
- `sftp`: Existing SSH/SFTP backend.
- `webdav`: Native HTTP/HTTPS WebDAV backend (optional dependency `nas-photosync[webdav]`).

Non-objectives: Do not install an agent on the NAS; do not implement native `smb` / `ftp` backends (WebDAV already covers scenarios where the NAS does not support or does not wish to enable SSH; SMB/NFS are used after being mounted by the operating system `local`; implementing the protocols separately is costly with low returns); do not implement multi-targets/second copies; do not introduce parallel uploads; do not expose protocol differences to `sync/`.

---

## 2. Layering and Module Responsibilities

`target/` depends only on `core/` and optional third-party libraries, and does not import `media/`, `source/`, `sync/`, `app/`. Module responsibilities:

| Module | Responsibility |
|---|---|
| `contracts.py` | `RemoteFile`, `TargetCapabilities`, exceptions, protocol-neutral `RemoteBackend` / `UploadBackend` contracts, the combined `TargetBackend` protocol, and the `download_file` contract |
| `uploader.py` | `UploadEngine`: Conflict candidate, temporary file, verification, journal callback, timeout, and rename retry; relies solely on `target.contracts`, does not import any specific backend |
| `local.py` | `LocalBackend`: Copy, fsync, hard link non-overwrite, hash, temporary cleanup |
| `sftp.py` | `SSHConfig` / `SSHBackend`: OpenSSH command, SFTP batch, remote verification |
| `webdav.py` | `WebDAVConfig` / `WebDAVClient` / `WebDAVBackend`: Isolation of `httpx`, streaming PUT/GET, PROPFIND, MOVE non-overwrite/replacement, temporary cleanup |

See [`../architecture.md`](../architecture.en.md) for complete dependency directions. The upload engine directly calls each backend's upload, conflict placement, verification, and cleanup primitives; new backends must reuse `UploadEngine` and must not duplicate conflict/verification/temporary file logic.

`UploadBackend` contains only protocol-neutral primitives: capability declaration, connection check, directory, upload/batch upload, non-overwrite placement, remote size/hash, persistence hint, deletion, and temporary file cleanup. `remove_temp_files(names, *, temp_dir=...)` is explicitly passed by the engine as a temporary directory, and backends no longer save or receive engine state. SSH/SFTP-specific methods such as `run_script`, `run_sync`, `remove_temp_chunk`, `run_sftp_batch` and `upload_one_sftp` belong exclusively to `SSHBackend`; `LocalBackend` and `WebDAVBackend` do not implement compatibility stubs. `target/__init__.py` only re-exports contract members; specific backend classes are imported directly from their respective submodules by `app/runtime.py` or tests.

---

## 3. Capability Model

`TargetCapabilities` explicitly declares: `atomic_no_overwrite` (whether "place only if target does not exist"), `atomic_replace` (whether temporary files can be atomically replaced), `remote_hash` (whether server-side SHA-256 is supported), `remote_fsync` (whether fsync is supported), `recursive_list` / `mtime` (directory and cleanup capabilities), `remote_shell` (whether remote shell is supported), `case_sensitive` / `max_path_chars`.

Capability declarations describe the true contract of a backend; when adding a new backend, it must declare truthfully, and missing capabilities must result in explicit degradation or failure—silent changes to security semantics are prohibited. Current consumption points:

- `verify-card` consumes `case_sensitive` to perform case-matching of remote locations.
- `transfer.require_atomic_rename` is consumed by the upload engine: both pipeline preflight and the upload entry point check `atomic_no_overwrite`; this is mandatory, and a lack of capability results in a `TARGET_UNSUPPORTED` rejection; setting it to false allows degradation and logs a single warning.
- Expired temporary cleanup for non-SSH backends uses directory mtime instead of remote find.
- `webdav`'s `remote_hash=false` indicates that the server cannot directly compute hashes; `sha256()` / `hash_files()` still implement this but compute hashes on the client via streaming download. `remote_shell=false` only indicates the absence of a remote shell and no longer prevents import/adoption: non-shell backends stream data to local temporary files via `download_file()` for hash computation and metadata parsing by `sync/remote_scan.py`; local/SFTP backends with shells retain the `exiftool` path.

Current capability declarations of the three backends:

| Capability | `local` | `sftp` | `webdav` |
|---|---|---|---|
| Atomic non-overwrite placement | `os.link` (same as filesystem hard link) | `ln`, fallback `mv -n` | Preflight + `MOVE Overwrite: F` (412 considered exists) |
| Atomic replace | `os.replace` | Remote `mv -f` | Temporary file PUT + `MOVE Overwrite: T` |
| Server-side hash | Local SHA-256 | `sha256sum -z` | None (streaming download, client computes) |
| fsync | Files + directories | `sync -f` Best-effort | None (no-op) |
| Recursive directory listing / mtime | Direct traversal / stat | `find` / stat | `PROPFIND Depth: 1` BFS / `getlastmodified` (optional) |
| Shell / metadata commands | Local subprocess (argv `exiftool`, no shell; `remote_shell=True` used to unify selection of the local exiftool path) | Remote shell (absolute path + `--`) | Not supported |
| Streaming download to a local file | Local copy | `sftp get` batch processing | Streaming GET (no Range dependency) |
| Case-sensitive | Depends on the host file system | Always True | Configured by `destination.webdav.case_sensitive`, default True |

If any future added backend lacks capabilities, it must be explicitly downgraded or rejected at the entry point as shown in the table above.

---

## 4. Upload Process

```text
UploadEngine
  ├─ ensure_dir(photo_root/.temp, final dirs)
  ├─ backend.upload_many/upload   → Temporary file
  ├─ backend.remote_size/sha256   → Validation
  ├─ backend.place_no_overwrite   → Final path
  ├─ backend.sync_paths           → fsync as much as possible
  └─ journal updates / ledger events
```

The upload engine accesses the backend only via the `UploadBackend` protocol and does not read or modify the backend's SSH/SFTP Status; temporary directories are computed by the engine and explicitly passed via the `remove_temp_files`/`cleanup_stale_temp` parameters.

Key differences among backends:

- **local**: Copies to the same filesystem using `.temp`, hard links to the final path after fsync; returns exists if the target already exists, then the uploader decides whether to reuse or rename based on content hash; returns error when hard linking is unsupported, avoiding fallback to renaming which might overwrite the target. Local `exiftool` imports are invoked directly with the argv list, without using shell.
- **SFTP**: Prioritizes `ln`, falls back to `mv -n`; remote hash verification; fsync as much as possible; SFTP batch processing fails and reverts file-by-file; all platforms use `sftp put` uniformly for both single-file and bulk uploads, no longer relying on the legacy `scp` remote shell path interpretation. Batch processing paths and remote shell commands undergo strict validation, absolute POSIX paths and `--` options terminate execution; SSH security toggles, host/username/port validation, and ControlPath private directory follow security baselines SEC-07/SEC-08.
- **WebDAV**: Streams PUT uploads to `.temp`, with explicit Content-Length; HEAD/PROPFIND performs size checks, streamed GET recalculates SHA-256 for hash verification and conflict reuse; checks the final path before placement, then uses absolute Destination + `Overwrite: F` MOVE; treats 412 as existing, and after timeout/disconnection/5xx issues, short timeouts probe final and temporary file statuses to confirm safe retries before returning retry; never overwrites final files under any circumstances. No remote shell/fsync/server-side hashing; audits, imports, and adoption all compute hashes client-side via streaming downloads. Protocol details and resource limits are documented in [`webdav-backend-design.md`](webdav-backend-design.en.md).

Single attempts at `place_no_overwrite` are handled by each backend with timeout and result classification, returning `new` / `exists` / `retry` / `error`; retry loops are uniformly executed by `UploadEngine` according to `transfer.rename.*`. Ledger segments `write_text_atomic` use overwrite replacement semantics and are excluded from this retry strategy. Complete non-overwriting, conflict reuse, verification gating, and recovery semantics are detailed in [`upload-safety-design.md`](upload-safety-design.en.md).

---

## 5. Path Semantics

- Remote backends: `destination.photos_root` / `destination.ledger_root` are logical absolute paths within the NAS.
- Local backends: `destination.local.photos_dir` / `ledger_dir` are actual directories on the local machine/container.
- In ledger events, `name` is always a path relative to the photo root directory, allowing both types of backends to share the same ledger.
- File names from cards, locals, or remotes undergo unified normalization; scanners reject control characters, illegal UTF-8 bytes/path separators, while renamers handle Windows illegal characters, reserved device names, trailing spaces/dots, and ultra-long truncations. Specific rules are outlined in security baselines SEC-01/SEC-11.
- SFTP batch processing parameters and remote list outputs are strictly validated, rejecting control characters, quotes, backslashes, wildcards, `..` segments, and illegal bytes; ledger clients uniformly validate remote list items across all backends against normalized relative paths, and perform inclusion checks after concatenating local mirrors/outboxes. Ledger path boundaries are specified in [`ledger-design.md`](ledger-design.en.md).
- Traversal and file operations at `LocalBackend` do not follow symbolic links, remaining confined within the configured root; the root itself serves as a trust anchor, inspecting only path components below it. Uploaded temporary files retain default permissions on the target end to avoid altering photo sharing permissions on the NAS; ledger segments and sensitive local files use private permissions for atomic writes.

---

## 6. Configuration and Assembly

Only `app/runtime.py` is responsible for selecting and constructing the specific backend (`doctor`); the online check and connectivity probe of the configuration wizard also uniformly call `runtime.build_backend` without directly instantiating the backend class; `doctor` passes SSH/WebDAV configurations that have been validated in the preflight stage to avoid redundant parsing and alerts):

```text
config.destination.backend
  ├─ local   → LocalBackend
  ├─ sftp    → SSHBackend(build_ssh_config(config))
  ├─ webdav → WebDAVBackend(build_webdav_config(config))
  └─ Others  → Explicit error reporting (unsupported backend)
```

`WebDAVBackend` delays importing `httpx` during construction; if missing, CLI/doctor/watch converts it into installation prompts, avoiding third-party HTTP dependencies in base installations. `SyncDeps` holds `TargetBackend` but no longer holds `ssh_config`; SSH host key checks are uniformly invoked via `backend.check_known_host()`, with local and WebDAV backends returning True. Except for `app/runtime.py`, `app/config_validation.py`, `app/doctor.py`, `app/watch.py` only invoke `target.webdav`'s pure validation functions according to a whitelist, assisted by exceptions or optional dependency probes, without directly constructing specific backends (see sections 3 of `tests/test_architecture.py` and [`../architecture.md`](../architecture.en.md) for the whitelist).

---

## 7. Triggering and Deployment Summary

| Deployment Form | Trigger | Destination Backend | Description |
|---|---|---|---|
| Linux Desktop | udev or manual `watch` | sftp / local / webdav | Cards are automounted by the desktop; WebDAV requires extra setup |
| Headless Linux | udev (with `--automount` optional) or system-level mounting | sftp / local / webdav | See user documentation for headless installation |
| Windows Desktop | Manual `watch` | sftp / local / webdav | No automatic unmounting or autostart on boot |
| NAS local machine | Manual or systemd timer | local | Card mounted by NAS |
| NAS container | `watch --loop` | local (default image does not include WebDAV extra) | bind mount + read-only card directory, without privileged |

For the image structure, mount contract, permission model, card identification, and distribution method of container deployment, see [`docker-deployment-design.md`](docker-deployment-design.en.md); for user steps, see [`../../user/install-nas-docker.md`](../../user/install-nas-docker.en.md); for real-machine conclusions, see [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md). Inside the container, there are two environment-related prerequisites: the card directory must be bind-mounted read-only from the host; stable card identification relies on `/run/udev` read-only mounting, and when UUID cannot be read, fast-skip degrades to full hashing.

---

## 8. Future Extensions and Protocol Decisions

Currently, the destination backends are `local`, `sftp`, and native `webdav`. Native SMB/FTP backends have been explicitly ruled out: WebDAV already covers scenarios where "NAS does not support or does not wish to enable SSH," while SMB/NFS can continue to be used after being mounted by the operating system via `local`; implementing atomic non-overwriting, checksumming, permissions, and testing for native SMB/FTP would incur costs far exceeding the actual benefits, so no configuration placeholders remain, nor are these features planned for implementation.

If there is indeed a new requirement for a target protocol, first reassess the requirements and security semantics, then proceed with the following steps to extend:

1. Implement the contracts for `RemoteBackend` and `UploadBackend` (combined as `TargetBackend`), and declare the actual capabilities.
2. Reuse `UploadEngine`, without duplicating conflict/checking/temporary file logic.
3. Clarify the server-side semantics and degradation strategy for `place_no_overwrite`.
4. Add contract testing and acceptance testing on real servers/containers.
5. Updated the user configuration documentation, platform matrix, and this page's capability table.

Native WebDAV has been implemented under the same contract, allowing direct connection to the NAS's WebDAV entry point or continued use after mounting by the operating system `local`. See [`../testing.md`](../testing.en.md) for testing tiers and access controls; this document does not maintain a test file list.
