# fnOS WebDAV Real-Device Acceptance Test Plan

> Document type: Real-device acceptance test plan
> Status: Executed (2026-12-16 fnOS isolation test directory; 2026-12-19 supplemented client import/adoption, path prefix, concurrent MOVE, upload timeout, container WebDAV, 403 permission denied)
> Last updated: 2026-12-23
> Audience: Maintainers performing fnOS WebDAV acceptance
>
> Related documentation:
> [`../design/webdav-backend-design.md`](../design/webdav-backend-design.en.md) (Design and known limitations),
> [`../design/backend-architecture.md`](../design/backend-architecture.en.md) (Capability model),
> [`../../user/configuration.md`](../../user/configuration.en.md) (User configuration),
> [`../../user/commands.md`](../../user/commands.en.md) (Commands and exit codes),
> [`../roadmap.md`](../roadmap.en.md) (Uncovered gaps)

---

## 1. Purpose and scope

Verify on fnOS real devices the native WebDAV backend (`nas-photosync[webdav]`) for photo upload, validation, non-overwriting conflict handling, ledger synchronization, auditing, diagnostics, and error-safe failures, while confirming compatibility with existing local/SFTP behavior.

This test plan records only general steps and de-identified conclusions; do not write actual NAS IPs, usernames, passwords, test root paths, certificate fingerprints/private keys, or local configurations into the repository, logs, or commit history. Document examples uniformly use placeholder values.

---

## 2. Prerequisites and isolation constraints

- Install using `nas-photosync[webdav]`; also prepare a basic environment without extra installed as a control.
- Users restrict the WebDAV exposure range on fnOS; acceptance testing uses only explicitly specified dedicated test directories, such as logical paths `/WebDAVTest/Photos` and `/WebDAVTest/Ledger`.
- Do not manipulate the existing photo library or other directories, and do not delete files that were not created by the test script.
- Create the password file locally and save it with `0600` permissions; when entering the password, there should be no echo and it should not be written to the configuration.
- By default, use certificate scheme A: `verify_tls: true` + `ca_file` (exported PEM) + `tls_server_name` (NAS hostname in certificate SAN).
- The WebDAV entry URL can be either the root address or a form with a path prefix, depending on the actual exposed address; plaintext HTTP is used only to explicitly enable fallback verification for `allow_insecure_http: true`.
- During real-device verification, do not modify NAS mount configurations, WebDAV exposure ranges, or system certificates.

The configuration template can first be generated via `nasphotosync config init --profile client-webdav`, then fill in the placeholder values; key configurations include backend, isolated photo/ledger root, URL, username, password file, TLS/CA/SNI, plaintext HTTP switch, authentication method, case sensitivity, and proxy switch. See the user configuration documentation for complete fields.

### 2.1 Auxiliary Detection (Optional)

Protocol behavior and error mapping can be tested first in a dedicated test root directory using `devtools/probes/webdav_probe.py` for read-only/isolation detection; operate only on the explicitly specified `--test-root`, with strict TLS validation by default:

```bash
uv run python devtools/probes/webdav_probe.py \
  --url https://<nas-host>:5006 \
  --username <nas-user> \
  --password-file ~/.config/nas-photosync/webdav.pass \
  --test-root /WebDAVTest
```

When the certificate SAN contains only the hostname and the URL uses an IP, append `--ca-file <pem> --tls-server-name <name>`. Self-signed certificate TLS use cases in `tests/integration/test_webdav_probe.py` require `openssl` in `PATH`; otherwise skip according to conditions; Windows users can install OpenSSL (e.g., `winget install --id ShiningLight.OpenSSL.Light -e`), or add the directory containing Git for Windows' built-in `usr\bin\openssl.exe` to `PATH` and rerun the test.

---

## 3. Acceptance Checklist

Record commands, expectations, actual results (masked), pass/fail status, and notes item by item during execution. After completing each item, clean up any test files you created, unless the item explicitly requires retention for recovery verification. `[x]` indicates passing fnOS real-device verification; see Section 5.2 for conditionally uncovered items.

### A. Installation and Basic Diagnostics

- [x] A1. Basic Installation (without extra): Running `--help` and `config init --profile client-webdav` to generate the template proceeds normally; if required fields in the template are empty, `doctor --offline` explicitly reports unconfigured and exits with a non-zero code; when executing commands with a WebDAV backend, it prompts to install extra and exits with a non-zero code and no traceback.
- [x] A2. After installing extra, httpx is available and the configuration template can be generated.
- [x] A3. `doctor --offline` verifies that the backend, WebDAV configuration, extra, and TLS meet expectations; provides error/warning messages for incorrect password file permissions or missing CA.
- [x] A4. Online doctor returns reachable status; intentionally using an incorrect password returns unreachable status or authentication reasons (masked status codes, without revealing the password), with a non-zero exit code.

### B. First Sync and Fast Skip

- [x] B1. Isolated Test Directory Preparation: A small batch of JPG/RAW/video files is prepared; the first sync succeeds, and the photos and ledger segments are placed in the isolated directory, `.temp` with no residue.
- [x] B2. Resyncing the same card: fast skip takes effect, resulting in no duplicate uploads or ledger events.
- [x] B3. Verifying size and hash checks separately: the hash involves an additional streaming download of a temporary file to compute SHA-256; verification failures do not generate final photo or ledger events.

### C. Conflicts and No Overwrites

- [x] C1. If the final path already contains identical content, uploading a photo with the same name and content reuses the existing file without overwriting it, and the temporary file is deleted.
- [x] C2. If a photo with the same name but different content (prioritizing same size but different content) is pre-placed: a new file with a hash suffix is generated, while the original file's bytes and size remain unchanged.
- [x] C3. On the server side, `MOVE Overwrite: F` returns 412 if the target exists; preexistence checks take effect before placement, ensuring that no final photo is placed via overwrite on any path.
- [x] C4. No `.temp` residue remains in the final directory; temporary filenames include a host/run identifier prefix and do not follow monthly subdirectories.

### D. Interruptions, Cleanup, and Recovery

- [x] D1. Simulating an interrupted upload (network outage, process cancellation, or session termination): no half-finished files remain in the final directory, and the ledger does not record this photo.
- [x] D2. Resynchronizing: precise journal cleanup or expired cleanup takes effect; expired cleanup only deletes old temporary files with parsable mtime exceeding the threshold.
- [x] D3. If a local file is modified mid-upload (or a local snapshot change is simulated), the operation fails before final placement, and temporary files are cleaned up.

### E. Ledger, Verification, and Reconciliation

- [x] E1. `ledger pull` / `status` push and pull ledgers, with sidecar verification passing; host directories are created automatically.
- [x] E2. Strict pull succeeds; after manually corrupting the sidecar or segment content in the test directory, strict pull fails with clear error reporting (restore or clean up after testing).
- [x] E3. `verify-card` and `reconcile` normally use recursive PROPFIND to list directories and skip the top-level `.temp`.
- [x] E4. The same set of photo/ledger directories is accessed alternately by SFTP and WebDAV; the ledger format is compatible with the photo layout, with no duplicate uploads or ledger corruption.

### F. Auditing, Import, and Adoption

- [x] F1. `audit` (without `--hash`) outputs normally.
- [x] F2. `audit --hash` computes remote photo SHA-256 via streaming GET; missing/content changes/unregistered statistics are accurate; records bandwidth cost and timing profile (anonymized).
- [x] F3. When no remote shell is available, import/adoption is no longer rejected at the entry point but instead proceeds via client-side streaming scan.
- [x] F4. `audit --hash --adopt` downloads candidate files in a single operation; only unregistered paths have metadata parsed and adopted events generated, with correct audit statistics.
- [x] F5. `ledger import --from-nas` streams downloads and generates adopted events; failed disconnections do not write to the ledger; local temporary files are cleaned up file by file.

### G. Security Failures and Error Handling

- [x] G1. Incorrect password: authentication failure is mapped to an authentication error, no ledger is written, and the password is not disclosed.
- [x] G2. Incorrect URL/port/path prefix: connection failure or redirection rejection occurs, and silent success does not happen.
- [x] G3. Certificate errors: TLS verification fails when the CA is not trusted; hostname verification fails when the SNI does not match despite trusting the CA; Scheme A succeeds; `verify_tls: false` is usable but generates an alert.
- [x] G4. Plaintext HTTP: configuration phase rejection occurs if not explicitly allowed; once explicitly enabled, it can run and generate alerts (test directory only).
- [x] G5. Writing to unauthorized directories: 403 is mapped to a permission error, upload security fails, and no ledger is written.
- [x] G6. Does not use `OPTIONS Allow` header inference capability; server-declared methods that are not supported do not affect actual PUT/MKCOL/GET/HEAD/MOVE behavior.

### H. Large Files and Resource Performance

- [x] H1. When uploading large videos (ranging from hundreds of MiB to 21 GiB), client memory usage remains bounded, and after a successful upload, the remote size matches the SHA-256 hash.
- [x] H2. For large files, hash verification, conflict reuse, or `audit --hash` is performed; download hashes are also processed in a streaming manner, with no linear memory growth.
- [x] H3. Temporary file cleanup after upload timeouts or failures meets expectations; timeout results do not falsely report success.

### I. CLI and Exit Codes

- [x] I1. Without extra arguments, commands produce no traceback: sync/maintenance commands return usage/environment errors; doctor reports extra errors according to existing conventions.
- [x] I2. The watch preflight rejects startup and returns 2 when extra arguments are missing or WebDAV offline configuration is invalid (e.g., password file missing).
- [x] I3. Online `doctor --json` outputs valid JSON, with correct Status and desensitized reasons.

---

## 4. Logging Template

```text
Date: YYYY-MM-DD
Environment: fnOS version (desensitized), Python version, nas-photosync version, httpx version
Entry point: Root URL / With path prefix
Certificate scheme: Scheme A (ca_file + tls_server_name) / Other
Results: A1–A4, B1–B3, C1–C4, D1–D3, E1–E4, F1–F5, G1–G6, H1–H3, I1–I3
Failed items and fixes:
Known limitations and notes:
```

---

## 5. Acceptance Conclusion

### 5.1 Overall Results

The tests were executed in the fnOS real-device isolation test directory without touching the existing photo directory; all remote test files and directories were cleaned up after testing. All acceptance check items passed or failed safely as expected. Additional verification covered real camera card L0/L1 fast skip, incorrect credentials, 21 GiB-class large files, client import/adoption, path prefix entry, concurrent MOVE operations, upload timeout fault injection, write 403 errors, and WebDAV synchronization/adoption within the development machine's Docker container.

Summary of Key Conclusions:

| Group | Conclusion |
|---|---|
| A Installation and Diagnostics | Basic installation without extras: commands work normally or explicitly prompt for installation; with extras, offline/online doctor results meet expectations |
| B Initial Sync and Fast Skip | Initial sync of small batches of mixed media succeeds; second sync uploads no duplicates; real-card L0/L1 isolation tests all hit targets with no new entries |
| C Conflicts and Non-Overwrite | Content reuse, different content hash suffixes, 412 non-overwrite, and temporary file cleanup all behave as expected |
| D Interruption and Recovery | After force kill/disconnection, no final semi-finished products remain and no corresponding ledger events are generated; journal/expired cleanup takes effect; source file changes prevent final placement |
| E Ledger and Verification | Pulling/strict validation/verify-card/reconcile functions normally; tampered sidecar strict pull fails; SFTP/WebDAV shared directories are compatible |
| F Audit and Import Adoption | Single-client download scan correctly generates adopted events; disconnection failures do not write to the ledger and leave no residual temporary files |
| G Security Failure | Invalid credentials/URL/certificate/plaintext HTTP/403 all result in explicit failure without logging to the ledger and without exposing passwords. |
| H Large Files | 21 GiB-class streaming upload/hash/audit with bounded memory; remote size matches hash; temporary files are cleaned up. |
| I CLI | Missing extra/invalid offline configuration results in no traceback, with exit codes conforming to specifications. |

### 5.2 Conditional Uncovered Scenarios

The following items are subject to existing real-device constraints of fnOS, making direct reproduction or construction on actual hardware impossible. They have been covered by automated tests and do not block acceptance:

- **F5 Import/Acceptance GET 403 Branch**: Write access to 403 has been empirically verified via isolated directory immutability attributes, but GET 403 still cannot be induced under current fnOS configurations (after ordinary permission modifications, GET may still succeed; immutable attributes only prevent writes, not reads). The GET 403 mapping continues to be covered by fake WebDAV automated testing; NAS WebDAV sharing permissions or user permissions remain unchanged.
- **C Non-Compliant Server Ignores `Overwrite: F`**: The real fnOS server returns 412 as per spec and enforces pre-checks before placement; scenarios where the mock server ignores `Overwrite: F` are covered solely by fake WebDAV tests.

### 5.3 Deployment Notes

- **Entrance URL Path Prefix**: The root URL was used during initial acceptance; subsequently, doctor, first/second sync, audit acceptance, and status verification with path-prefixed entrances have been added. For actual deployments, simply follow the user configuration documentation.
- **CA Maintenance After Self-Signed Certificate Renewal**: After renewing or regenerating a certificate, re-export the PEM and update `ca_file`. If using a custom certificate with SAN that includes the current access hostname, `tls_server_name` can be omitted; when CA maintenance is not feasible, `verify_tls: false` can also be explicitly specified (generating alerts and reducing security). These are all optional deployment methods and do not constitute prerequisites for implementation.

### 5.4 Supplementary Verification Evidence Summary

| Date | Scenario | Key Evidence |
|---|---|---|
| 2026-12-19 | F4/F5 Client Import/Acceptance | Each candidate file is GET'd only once; metadata is parsed only for unknown paths; adopted events, sidecars, and time sources are correct; disconnect failures do not write to the ledger, and no remnants remain in temporary directories. |
| 2026-12-19 | Entry with path prefix | doctor/first/second sync/audit adoption/status all pass |
| 2026-12-19 | Authentication and proxy switches | Basic works normally; Digest fails on servers that support only Basic; by default, it does not use environment proxies, and explicitly enabling one results in clear failure if the proxy is unreachable. |
| 2026-12-19 | Concurrent MOVE | Multiple concurrent rounds without overwriting all result in one success and one 412 error; the final content matches the successful side, with no overwrites or corruption. |
| 2026-12-19 | Upload timeout fault injection | After a per-file PUT timeout, synchronization fails with no traceback, and no photos, ledgers, or temporary files remain; batch channels inherit the batch timeout lower limit and do not construct separate batch timeouts. |
| 2026-12-19 | Write 403 | PUT 403 is triggered by isolating immutable directory attributes, resulting in secure upload failure without writing to the ledger. |
| 2026-12-19 | WebDAV inside container | A development-machine Docker WebDAV variant image connects to real fnOS to complete synchronization, hash verification, second skipping, and audit adoption; this was not retested on NAS-native Docker. |

Large-file validation up to the 21 GiB level is considered passing; larger files and hour-long continuous transfers reuse the same streaming path and do not undergo separate real-device testing. Detailed raw output is saved in local archives and is not distributed with the repository.

---

## 6. Pre-reproduction checks

- Confirm using an isolated test directory that does not point to production photos or ledgers.
- Ensure that the password file has restricted permissions and is not written to the repository or logs.
- Confirm that the base installation and extra installation environments can be compared.
- Confirm that the TLS scheme and ingress form (root URL/path prefix) have been recorded.
- Clean up any remote/local temporary files created by each test.
- Conditional uncovered items must be marked as automatically covered by fake to avoid passing on a real machine.
