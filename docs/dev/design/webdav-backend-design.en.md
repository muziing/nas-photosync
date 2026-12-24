# Native WebDAV Backend Design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-23
> Audience: Maintainers implementing, testing, documenting, and accepting the native WebDAV backend
>
> Related documentation:
> [`backend-architecture.md`](backend-architecture.en.md) (backend contract and capability model),
> [`upload-safety-design.md`](upload-safety-design.en.md) (non-overwrite and verification semantics),
> [`ledger-design.md`](ledger-design.en.md) (ledger invariants),
> [`pypi-distribution-design.md`](pypi-distribution-design.en.md) (optional dependencies and distribution),
> [`../security-hardening.md`](../security-hardening.en.md) (SEC-07/SEC-10 security boundaries),
> [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md) (real-device acceptance),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields)

---

## 1. Background and Objective

The existing destination backends are `local` and `sftp`. Some NAS devices (especially home NAS and fnOS) offer WebDAV access but do not enable SSH/SFTP, or configuring system mounts on the client side is inconvenient. This design introduces a third native backend, `webdav`, which directly uses the NAS's WebDAV service via HTTP/HTTPS to complete photo uploads, ledger synchronization, verification, and auditing.

WebDAV already covers scenarios where "NAS does not support or does not wish to enable SSH"; the native SMB/FTP backends have been evaluated and will no longer be developed, while SMB/NFS continue to be used after mounting by the operating system via `local`.

Goals: Fully implement the existing `TargetBackend` contract and accurately declare capabilities; distribute as an optional extension without introducing HTTP client dependencies in the base installation; enforce HTTPS with certificate verification by default, supporting explicit trust configuration for self-signed certificates; use streaming processing for large file upload and download hashes, avoiding loading entire files into memory; when no remote shell is available, import and adoption are completed through client-side streaming scanning; share the same photo layout, ledger format, and ledger semantics with local/SFTP.

Non-goals: Do not perform WebDAV mounting, FUSE, or disguise WebDAV as a local directory; do not implement multi-card concurrency, cross-host locking, or claims; do not rely on WebDAV proprietary extensions (Nextcloud chunked upload, `OC-Checksum` etc.); do not support remote shell, remote `exiftool`, or remote `sha256sum`; do not create separate distribution packages; do not alter existing local/SFTP behavior, nor enable additional dependencies in the default Docker image.

---

## 2. Confirmed Decisions

| Decision Items | Conclusion |
|---|---|
| Dependency Distribution Method | Optional dependency `nas-photosync[webdav]`, not packaged separately; the optional dependency is `httpx` |
| HTTP client | `httpx` (BSD license, compatible with the project's GPL-3.0-or-later) |
| Password storage | Read only from `password_file`; do not write passwords to YAML; securely open and validate regular files, owners, and permissions, rejecting symbolic links and overly permissive permissions |
| Plain-text HTTP | By default, `http://` is denied; explicit `allow_insecure_http: true` is required to allow execution |
| Environment proxies | Default `use_env_proxy: false` to prevent LAN NAS requests from mistakenly going through the system proxy |
| Conflict reuse | Download target files via streaming GET and compute SHA-256 locally, preserving the existing semantics of the upload engine |
| Auditing and importing | `audit --hash` supports streaming download and computation; `audit --hash --adopt` and `ledger import --from-nas` use client-side scanning: compute hashes and parse metadata in a single download, requiring local temporary disk space |
| Atomic non-overwrite | Confirmed on real devices that `MOVE Overwrite: F` returns 412 and leaves original files unchanged when the target exists; adds an existence precheck before placement; declares `atomic_no_overwrite=true`, retaining the known limitations of server-side MOVE atomicity |
| Authentication methods | The real-device testing declares only Basic; `auth: auto` negotiates compatibility with Basic/Digest. |
| Self-signed certificate | Uses `verify_tls: true` + `ca_file` + `tls_server_name` (the hostname in the certificate's SAN/CN); if the certificate's SAN includes the current access address, `tls_server_name` can be omitted. |
| Real-device testing isolation | Probing and acceptance operate only on explicitly specified test directories, without touching existing photo libraries. |

---

## 3. Existing contracts and consumption points

New backends cannot implement only upload functions. The actual consumption points related to the target end in the current code are:

| Consumption point | Method/capability used | WebDAV implementation key points |
|---|---|---|
| Upload engine upload | `ensure_dir`, `upload`, `remote_size`, `sha256`, `place_no_overwrite`, `delete_file`, `cleanup_stale_temp` | Streaming PUT, temporary files, MOVE without overwriting, download with re-computed hash |
| Upload engine conflict reuse | Always call `sha256` to compare content when the final name already exists | No server-side hash; must stream-download the target file |
| Upload engine capability preflight | `atomic_no_overwrite`, `probe_writable`, `check_known_host` | Capabilities are declared truthfully; writability is inferred via WebDAV permission sets |
| ledger client | `ensure_dir`, `exists`, `list_files`, `read_text`, `write_text_atomic`, sidecar | Recursive directory listing; PUT temporary file + MOVE replacement; automatic creation of parent directories |
| `verify-card` / `reconcile` | Recursive `list_files`, `case_sensitive` | PROPFIND traverses layer by layer; case-sensitivity capabilities are configurable |
| `audit --hash` | `hash_files` | Streaming GET computes per file; filter by metadata first then download |
| `audit --hash --adopt` / `ledger import` | `list_files`, `download_file`, media parsing | No remote shell: stream downloads one by one to local temporary files, client computes hashes and parses media timestamps |
| `doctor` | `test_connection`, configuration and path checking | WebDAV configuration, password file, certificate, and online connection checks |
| Upload preflight | `transfer.require_atomic_rename` and capability declaration | Depends on server-side MOVE support; fails safely if unsupported |

The unique authoritative capability table resides at [`backend-architecture.md`](backend-architecture.en.md); this document does not duplicate a second capability model.

---

## 4. Optional dependencies and packaging design summary

The WebDAV backend uses `httpx` as an optional dependency; the base installation does not include httpx or its transitive dependencies. The WebDAV source code remains distributed with the base wheel and is not packaged separately. `target/webdav.py` does not import httpx at the top level, deferring the import until backend construction; if missing, it raises an error with installation instructions, translated into readable output and an exit code at the command boundary. `doctor --offline` reports missing optional dependencies when `backend: webdav` occurs, but `--help`, `config init`, and sftp/local processes are unaffected. The default Docker image maintains the base installation; within containers, native WebDAV is built independently via `WITH_WEBDAV=1`, and no official `-webdav` tag is published.

See [`pypi-distribution-design.md`](pypi-distribution-design.en.md) and [`../release.md`](../release.en.md) for packaging metadata validation, clean install smoke tests, CI dual environment (base/extra) verification, and release procedures. User installation commands and upgrade instructions retaining extra are documented in the user installation/configuration guide.

---

## 5. Configuration Design Boundaries

Complete fields, default values, valid ranges, and examples follow [`../../user/configuration.md`](../../user/configuration.en.md). Key semantics to remember:

- `url` is required; by default, it must be an absolute `https://` URL. `http://` is allowed only when explicitly specified in `allow_insecure_http: true`. userinfo, query, and fragment components are prohibited. Trailing redundant `/` are removed, while the path prefix is retained.
- `username` is required; `password_file` is required, expands `~`. After safely opening and validating regular files, owner, and permissions, it reads UTF-8 text, removing only a single trailing newline. An empty content results in an error. Under POSIX, overly permissive permissions trigger an immediate error requiring `chmod 600`. Windows skips POSIX permission bit checks.
- `verify_tls` defaults to true; setting it to false issues a warning and is noted in documentation as discouraged. `ca_file` is optional, pointing to PEM certificates/CA, merged with the system trust store. If the file does not exist or parsing fails, a clear error is reported.
- `tls_server_name` is optional, used when the connection address is an IP but the certificate SAN/CN specifies another hostname. It applies only to `verify_tls: true`. This hostname is used for verification and SNI, while TCP still connects to the host at `url`.
- `auth` supports `auto` / `basic` / `digest`. Invalid values revert to auto with a warning. Auto mode negotiates based on the first 401 `WWW-Authenticate` and caches the result.
- `case_sensitive` maps to backend capabilities. For Linux NAS, it is expected to be true; if the underlying filesystem is case-insensitive, it can be set to false.
- `use_env_proxy` defaults to false to prevent environmental proxies from affecting LAN NAS.
- No separate WebDAV timeout configuration is added: single-file upload timeouts reuse `transfer.timeout.*`; final placement/rename timeouts and retries reuse `transfer.rename.*`; metadata queries and default streaming reads use fixed reasonable client-side timeouts (connection timeout and single-read idle timeout, excluding long transfers with continuous data progress).

Path semantics: `destination.webdav.url` denotes the WebDAV root address and may include a path prefix. `destination.photos_root` / `ledger_root` continue using logical absolute paths relative to the URL concatenation. Paths are UTF-8 URL-encoded segment by segment, prohibiting `.` / `..` segments that escape the root path. In ledger events, `name` remains a POSIX path relative to the photo root directory, sharing the same ledger format with local/SFTP. Credentials carried in URLs are rejected; URLs and request paths in logs must not contain passwords or Authorization headers.

Templates and Diagnostics: `config init --profile client-webdav` generates placeholder templates. `doctor` performs offline checks of configuration fields, password file existence and permissions, CA readability, risk switches, and extra availability. Online checks verify connection success/failure and mask reasons, without proactively writing to photo directories for destructive probing.

---

## 6. HTTPS and Self-Signed Certificates

HTTPS adds a TLS encryption layer over HTTP, preventing usernames and passwords from traversing the LAN in plaintext. A certificate is the server's "identification" presented during the TLS handshake. Self-signed certificates are not issued by a public CA trusted by default, so clients reject them by default. `ca_file` gives this self-signed certificate to the program, explicitly trusting it, which is much safer than disabling verification. The certificate's SAN/CN must match the access hostname. If the self-signed certificate does not list the current access address, hostname verification will fail even with `ca_file` configured. `verify_tls: false` completely bypasses certificate and hostname verification; the link remains encrypted but cannot prevent a man-in-the-middle from impersonating the NAS, serving only as an explicit downgrade requiring a warning.

Decision Table:

| Detection Result | Recommended Configuration |
|---|---|
| Certificate SAN includes hostname/IP of the URL | `verify_tls: true` + `ca_file` |
| Certificate SAN contains only an alternative name; use IP for the URL | `verify_tls: true` + `ca_file` + `tls_server_name` (Recommended) |
| Certificate SAN contains only an alternative name that is resolvable | Can also directly use HTTPS URL with this hostname + `ca_file` |
| Unable or unwilling to maintain `ca_file` | Explicitly use `verify_tls: false` and retain warning; still encrypted but no identity verification |
| Only plaintext HTTP port can be used | Must explicitly use `allow_insecure_http: true`; strongly not recommended |

Current Decision: For default self-signed certificates, adopt `verify_tls: true` + `ca_file` + `tls_server_name`. If a certificate with SAN containing the current access IP/domain and longer validity is subsequently imported into the NAS system settings and WebDAV is specified to use it, `tls_server_name` can be omitted; this capability remains reserved for other general WebDAV servers where SAN does not match the access address. After certificate renewal or regeneration, PEM must be re-exported and `ca_file` updated; this is a deployment and operations matter and does not alter the backend implementation contract.

The detection script `devtools/probes/webdav_probe.py` relies solely on standard libraries, requires explicit specification of a test root path, creates a uniquely named temporary subdirectory only within that directory, deletes its own creations upon completion, does not scan or modify other paths, and does not print passwords or Authorization headers. By default, TLS is strictly verified; failure results in FAIL without sending credentials; when the URL uses IP but the certificate SAN is a hostname, `--tls-server-name` can be used to specify verification and SNI hostname (TCP still connects to the URL host, consistent with backend `tls_server_name` semantics); skipping certificate verification is allowed only with explicit `--insecure`; plaintext HTTP must explicitly use `--allow-insecure-http`. Detection covers availability, certificate information, authentication challenges, PROPFIND/MKCOL/PUT/GET/DELETE/MOVE behavior, path encoding, large file characteristics, and proxy switching. Actual machine detection and acceptance results are shown in [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md).

---

## 7. Protocol and Backend Operation Semantics

This section retains only the contracts and trade-offs that must be adhered to by the design; method-by-method implementation details shall be governed by code docstrings.

### 7.1 HTTP Client

A synchronous HTTP client is used, with each backend instance reusing a single client and serially reusing the connection. No redirect following: WebDAV PUT/MOVE redirects may incorrectly change the method or lose the request body; upon encountering a redirect, an explicit error is reported requiring URL correction. By default, environmental proxies are not trusted. TLS defaults to using the system trust store with `ca_file` appended; when `verify_tls: false` occurs, an unverified SSL context is used with a warning. Authentication supports Basic/Digest; auto mode negotiates based on the first 401 and caches it to avoid repeated negotiation for each file; passwords exist only in memory and are not logged. `tls_server_name` SNI/hostname verification is passed via request extensions, while the connection target remains determined by the url.

The ability to infer via the `OPTIONS Allow` header is not used: the Allow header of live services may be incomplete, but the method may still be available; capabilities are determined by actual request results. Upload timeouts use the single-file timeout passed from the upload engine; streaming uploads check the total time budget during local file reading to prevent slow operations from timing out. By default, no implicit retries are performed for failed requests: although PUT can overwrite temporary paths, timeout/disconnected results are uncertain; recovery is handled by journaling and the next idempotent sync to avoid duplicate traffic and incorrect state determination.

### 7.2 Error Mapping Principles

| Scenario | Mapping and Handling |
|---|---|
| DNS failure, connection failure, timeout, 5xx | Target unreachable errors, or structured failures with explicit error text |
| 401, TLS certificate/hostname verification failure | Authentication errors indicate authentication or certificate issues; passwords are not output |
| 403 | Permission errors |
| 404 | Handle according to operation semantics: exists returns false; list returns empty; delete is treated as success; read/upload returns "not found" error |
| 405 / 501 | Unsupported target errors and secure upload failures do not degrade to overwrite writes |
| 412 | Place mapping without overwriting is treated as exists |
| 409 / 400 | Explicit errors with status codes and paths |
| 413 / 507 | Request too large/server space insufficient is not recorded as success |
| Malformed XML response | Clarify errors; do not treat empty results as directory-empty-induced ledger misjudgments. |

Methods such as `exists` and `list_files` must distinguish between "404 not found" and authentication/permission/network errors; the latter must never be disguised as non-existence or an empty directory.

### 7.3 Directories, Reading, and Hashing

Directory creation uses recursive MKCOL by path segment; repeated creation is treated as already existing. In-process caching confirms directories; concurrent creation conflicts are considered successful. Directory listing employs `Depth: 1` for layered BFS, without relying on `Depth: infinity`; parses href, size, modification time, and resource type in multistatus responses. href undergoes percent-decoding and correctly strips request-path prefixes, compatible with absolute URLs or relative paths. Skips the directory itself, non-file resources, and top-level `.temp`; missing mtime defaults to None. 404 root-directory responses return empty lists; authentication/network errors are raised.

Text reading accumulates streams and strictly decodes UTF-8; ledger segments and sidecars have size limits. `download_file` writes local files via GET streaming, processing chunks to avoid loading incomplete files into memory, returning actual bytes written. Actual accumulated bytes are constrained by a hard limit, independent of server-reported sizes or HTTP Range headers. Local write failures raise OSError; partial files are cleaned up by the caller. Ledger-segment writing replaces it with PUT + MOVE using temporary files in the same directory, attempting to delete temp files on failure. No extra read-back verification occurs; content is still verified during strict pull operations. Deletion operations returning 2xx or 404 are considered successful; others raise exceptions.

Hash enumeration first filters by extension, mtime, and size, downloading only matching files; computes SHA-256 streamwise. Single-file 404s can be skipped and logged; authentication failures, network interruptions, and 5xx errors require aborting and raising exceptions—silent skipping is prohibited to prevent audits from falsely reporting remaining files as missing. Remote shell methods raise unsupported errors and never execute locally. Connectivity tests perform lightweight PROPFIND on the root URL to determine reachability and successful authentication, without requiring the photo root to exist. Writability probes query the current user's permission set on the nearest existing ancestor directory: returns writable if write permission exists, unwritable if explicitly denied, unknown (retaining warning semantics) if the server does not report permissions; normal sync preflight avoids proactive writes to destinations to prevent dry-run side effects. Host-key checks return true; trust is established through TLS certificate validation.

### 7.4 Upload and Placement

Uploads use streamable file objects via PUT, explicitly carrying Content-Length, avoiding chunked transfer for broader server/proxy compatibility. 2xx codes indicate success; failures return explicit errors and attempt to clean up temporary paths, avoiding loading entire files into memory. Batch uploads call sequentially, reusing connections; failure on the first item causes overall failure.

No overwriting placement: first check if the final path exists; if already present, directly return exists to prevent servers from overwriting existing files when ignoring `Overwrite: F`; otherwise, issue MOVE with absolute Destination, `Overwrite: F` and single timeouts. 2xx returns new, 412 returns exists. Explicit error responses return error or exists; no probing or retries. For timeouts, disconnections, or HTTP 408/429/5xx, briefly probe final/temp file status, returning new/exists/retry/error according to upload-security-designed quadrants. Under no circumstances use `Overwrite: T` for final photo placement.

Remote size reads HEAD Content-Length; falls back to PROPFIND if missing or invalid, returning None if unreadable. Remote hash computation uses streamable GET; failures return None, handled by the upload engine as verification failures, with conflicts resolved via refusal reuse. fsync is a no-op and logs debug messages. Temporary cleanup accepts only legal basenames, rejecting path separators and `.`/`..`. Expired cleanup deletes only files with parsable mtime earlier than the threshold; skips those with missing mtime to avoid risky deletions. Logs debug messages for failed single-file deletions and continues.

### 7.5 Upload Security, Ledger, and Audit Semantics

Final files are not overwritten: precheck + `Overwrite: F` + 412; fails if the server does not support MOVE, refusing to fall back to PUT writing directly to the final path or overwrite-style MOVE. Post-upload verification follows the upload engine: default size uses remote size; hash/sample streamily GETs temporary files to compute SHA-256, generating additional download traffic. Same-name conflict reuse always downloads the target file to compute full SHA-256, preserving the existing security invariant of "same size, different content does not mistakenly allow reuse." Cleans up temporary files on upload failure, verification failure, or MOVE failure; residual traces from interruptions are handled by journaling and expired cleanup. WebDAV lacks fsync; persistence after power outages/server crashes is guaranteed by the server, representing a known capability difference.

Ledger-segment format, event content, `host_id` directory structure, sidecars, and existing backends are fully consistent; ledgers can be shared when switching SFTP/WebDAV to point to the same directory. Temporary files are written before ledger-segment publication, sidecars write after the segment, aligning their crash window with existing SFTP semantics. Ledger root/host directories are automatically created recursively; cannot assume parent directories already exist. Strict pull, verification, and recovery do not rely on remote shells.

Auditing and Import: Audits without `--hash` are normally supported; `audit --hash` streamily downloads all or filtered remote photos to compute hashes, requiring documentation and logs to highlight bandwidth costs; `ledger import --from-nas` and `audit --hash --adopt` perform client-side scanning without remote shells, downloading each candidate file once, computing SHA-256 for all, with only unknown ledger paths additionally parsing metadata and generating adopted events; authentication/permission/network errors abort without writing events, skipping single-file 404s that disappear after listing and logging warnings; local temp files are deleted one by one, with peak space usage roughly equivalent to the largest single file. `verify-card` / `reconcile` are normally supported, relying on recursive directory listing. CLI needs to capture target-end errors to prevent tracebacks from exposing information directly to users.

### 7.6 Safety and Logging Red Lines

Passwords exist only in memory with restricted permissions `password_file`; they are not output in YAML, command-line arguments, logs, exceptions, or doctor JSON. Embedded credentials in URLs are rejected; fixed obfuscation messages are used for URL parsing/validation errors, without echoing the original URL, userinfo credentials, or underlying parsing exception text. HTTP plaintext is rejected by default, with a warning when explicitly enabled; `verify_tls: false` must be warned, and this is not recommended in documentation. GPS or photo content is not logged; error information retains methods, obfuscation paths, and HTTP status codes to facilitate troubleshooting without disclosing credentials. Logs use fixed English; user-visible prompts follow translation. Complete security controls are detailed in [`../security-hardening.md`](../security-hardening.en.md) SEC-07/SEC-10/SEC-11.

---

## 8. Untrusted Response Resource Limits

Responses from remote WebDAV servers are treated as untrusted input, and the client sets hard upper limits (module-level constants, with test-injectable small thresholds):

| Items | Default limit | Behavior |
|---|---|---|
| Non-PROPFIND response bodies | 64 KiB | Streamed bounded reading, rejecting non-identity content encodings, counting raw bytes, failing on overflow |
| PROPFIND XML byte count | 2 MiB | Independent validation at network and parsing layers, failing on overflow |
| Number of individual entries in a PROPFIND response | 10000 | Failing on overflow, without returning truncated results |
| Directory traversal depth / total number of entries | 64 / 100000 | BFS records depth and accumulates entries, failing safely on overflow |
| XML nesting depth / number of elements | 64 / 100000 | Explicit stack-iteration validation, defending against depth/element amplification |
| XML encoding | UTF-8 only | Reject BOM, NUL, and non-UTF-8 declarations to prevent encoding changes from bypassing DTD checks. |
| DTD/ENTITY Declarations | Reject | The standard library parser does not resolve external entities; explicitly reject them in conjunction with size/depth/item limit defenses against amplification. |
| Text Responses | 16 MiB (sidecar 4 KiB) | Aligned with the ledger segment read limit; exceeding the limit results in failure without echoing content. |
| Download Temporary Files / GET Streams | 32 GiB hard limit | Accumulate actual read bytes block by block; Content-Length is only used for early rejection and cannot replace actual counting. |

Illegal XML, responses exceeding limits, DTD/entity declarations, and oversized downloads all result in safe failures logged as English ERRORs; `list_files` does not treat empty/truncated results as empty directories to avoid ledger misjudgments. HEAD requests have no response body; their Content-Length indicates the target file size and does not apply the default non-HEAD response body limit. Legally oversized videos can use SFTP/local or have code constants adjusted on demand; currently, single-connection serial uploads do not guarantee concurrent throughput.

---

## 9. Known Limitations

- WebDAV lacks server-side SHA-256: conflicting reuse, hash/sample verification, and `audit --hash` require downloading content, incurring bandwidth costs.
- WebDAV lacks fsync: disk durability depends on the server.
- WebDAV lacks remote shell: importing and adoption require clients to stream candidate files one by one, requiring local temporary disks to accommodate the largest single file; metadata parsing uses the client's media module, and some additional tags readable by exiftool are outside the client's parsing scope.
- `atomic_no_overwrite` relies on server-side MOVE semantics: in single-machine sequential scenarios, this is protected by existence prechecks and `Overwrite: F`; when multiple hosts concurrently place different content into the same final path, extreme race conditions still depend on the atomicity of server-side MOVE.
- Plain-text HTTP and `verify_tls: false` constitute explicit degradation, reducing credential and transmission security.
- The response resource limit is used to defend against untrusted servers/corrupted responses and decompression amplification; when the limit is exceeded, a security failure occurs instead of truncation continuing.
- Currently, uploads are serial over a single connection, with no commitment to parallel throughput.

---

## 10. Testing and Acceptance Entry

Automated testing uses an in-memory fake WebDAV server relying only on the standard library, covering configuration, authentication/TLS, path encoding, PROPFIND, error mapping, upload engine integration, ledger round-trips, client import/adoption, optional dependencies, and packaging contracts; it does not access a real NAS. See [`../testing.md`](../testing.en.md) for test layering and gatekeeping; this document does not maintain a test file list or test count.

fnOS real-device acceptance has been completed, covering installation/diagnostics, initial and secondary synchronization, verification, conflict reuse and hash suffixes, non-overwriting placement, interruptions and journal recovery, expired temporary cleanup, ledger fetching/strict verification, verify-card, reconcile, audit, client import/adoption, security failures, streaming large files, and SFTP shared directory compatibility. A small number of conditional uncovered items (GET 403 branch for import/adoption, non-compliant server ignore `Overwrite: F`) are covered automatically by fakes; see [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md) for deployment notes and detailed results. Future hardware/environment gaps are listed at [`../roadmap.md`](../roadmap.en.md).
