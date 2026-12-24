# Upload security design: disk persistence, non-overwriting, and post-upload verification

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-24
> Audience: maintainers, contributors, and developers who need to understand the baseline of "trusted copying"
>
> Related documentation:
> [`ledger-design.md`](ledger-design.en.md) (ledger access control and recovery semantics),
> [`fast-skip-design.md`](fast-skip-design.en.md) (source card rolling verification),
> [`backend-architecture.md`](backend-architecture.en.md) (backend capability model),
> [`webdav-backend-design.md`](webdav-backend-design.en.md) (WebDAV capability differences),
> [`photo-layout-design.md`](photo-layout-design.en.md) (target path and monthly directories),
> [`../security-hardening.md`](../security-hardening.en.md) (file names, permissions, and command security baseline),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields)

---

## 1. Problems to Be Solved

The synchronization target of NAS PhotoSync is a "trusted copy," not "success if the command returns 0." Three categories of issues must be resolved before writing `uploaded` events:

1. **Local cache may not have truly been flushed to disk**: After a power outage or kernel crash, the final cache file may be zero-length or contain partial data.
2. **Remote files with the same name may be overwritten**: Overwriting renames result in data loss if the content differs.
3. **Relying solely on the transmission command exit code**: Network, remote file system, or disk errors can still cause content corruption even after the command returns successfully.

Together, these three form the "upload security baseline"; failure in any one can lead to inconsistencies between ledger records and actual files on the NAS.

---

## 2. Local staging to disk

### 2.1 Write order

When local caching is enabled (`transfer.strategy: stage` or `auto`,), photos are written to the cache directory in two steps. The first step only copies and computes the hash; the second step writes to disk:

```text
stage (candidate photos, including processed photos):
Write <seq>-<basename>.part → flush
  → Inline SHA-256 computation during copying
  → Hash-based filtering of processed/duplicate content
  → No upload required: directly delete .part (no fsync, no read-back)

commit (confirm photos to be uploaded):
os.fsync(file)
  → Re-read .part and compute SHA-256
  → Compare with source hash computed during copy
  → Atomically replace .part with <seq>-<basename>
  → fsync(session_dir)
```

Candidate photos are read in full from the source card only once; the hash obtained during the copy phase is used directly for deduplication, listing, ledger, and upload verification. Photos filtered out are neither committed as final cache objects nor fsync'd or read back for verification. `<seq>` is a fixed-width incrementing sequence number within the session: since camera cards allow files with identical names across different DCIM subdirectories, and session directories are flat, using basename directly would cause the latter file to overwrite the earlier temporary content, resulting in a mismatch between the cached object's recorded hash and the actual bytes. The sequence prefix ensures unique on-disk filenames; the original basename remains stored in the cache object field for renaming, ledger, and journal use.

### 2.2 Why a second hash is needed

The hash computed during copying comes from reading the source file and can only verify "the bytes read," not whether those bytes were completely written to the local disk. During the commit phase, re-reading the temporary file and comparing hashes allows detection of local disk write errors, short writes by the filesystem or driver, or inconsistencies between the local copy and the read source content. Read-back verification is performed only on photos confirmed for upload; data for processed photos may remain in the page cache when deleted, so there is no need to incur on-disk write and read-back costs for them. On failure, delete `.part`; such photos are treated as cache failures and do not enter the upload batch.

Security constraints for local cache and sensitive state files: the cache root directory and session directories are private, with `.part` and final cached photos having private permissions; `.part` is opened exclusively/without following symbolic links, and pre-set symbolic links do not write through to targets; source files and temporary copies are opened securely and verified as regular files, and before cleanup, only temporary paths confirmed as regular files are deleted. Specific primitives are detailed in [`../security-hardening.md`](../security-hardening.en.md) SEC-06.

### 2.3 Platform differences and direct upload

POSIX files and directories both perform fsync; Windows files perform fsync, while directory fsync is skipped. Direct upload mode (`transfer.strategy: direct`, or single oversized candidate automatically falling back to direct upload) does not write local files, thus eliminating local rename and fsync operations; remote verification remains effective. Implementation points: platform fsync/atomic replacement occurs at `platforms/fs.py`, while caching stages/commit/discard occur at `sync/cache.py`.

### 2.4 Mid-session changes to the source card

When writing normally to a camera card, files are already complete before removal; however, during synchronization, files may continue to be written, truncated, or deleted, or the card may be removed/replaced and mounted at the same mount point. Handling is divided into three layers:

1. **Before/after scanning and opening source files**: During scanning, snapshots of size/mtime_ns/inode/device are recorded; temporary storage, batch hashing, and verification hashes all open source files securely and use fstat on opened fds to verify snapshot consistency before and after reading; if inconsistent or if the source path has been replaced by a symbolic link, reject the file, delete `.part`, and do not write to the ledger.
2. **Before direct upload**: Open source files securely and verify snapshots; skip inconsistent, symbolic-link, or unreadable files and count them as failures; if candidate hash reading fails, return an overall upload failure for the entire sync, rather than silently succeeding as "no new photos."
3. **Before direct transfer and final placement**: Record snapshots for upload items, and re-verify during finalize; on changes, delete remote temporary files and do not place final files. WebDAV streams from verified fds and reviews metadata snapshots of the same fds after requests; SFTP reviews source snapshots before and after transfer and rejects symbolic links or local source files replaced during transmission.

Card identity is re-verified before upload: return `card_id` or `SOURCE_CHANGED` upon capacity/volume label change, and do not start uploading; after upload completion, re-verify changes and log only WARNING, with successfully verified files still treated as successful. Single-file changes are handled as "single-file failure, continue with other files"; only card replacement confirmed before upload will abort the entire sync. This check can detect normal writes/truncations/card swaps, but does not guarantee protection against "manual in-place modifications preserving size/mtime," which falls outside the declared fast-skip adversarial boundary.

### 2.5 Cache Space and Retention Policy

The effective cache cap is the lesser of the configured limit and the remaining free space:

```text
min(cache.max_size_gb, free space - cache.min_free_gb)
```

`cache.max_size_gb` limits peak usage per sync batch; when exceeded, automatic batching occurs; `cache.min_free_gb` ensures system always maintains free space during copying; returns `local_cache_full` if result is less than or equal to 0, indicating pre-copy failure and no staging file creation.

Cleanup timing is determined per batch, requiring simultaneous satisfaction of: all files in this batch uploaded successfully; each successfully uploaded file passes size or hash verification (`verify.mode: off` considered unverified); no staging failures and no source card changes; `cache.cleanup_on_success: true`. If any condition is unsatisfied, retain the current session and log the reason. Upon starting the next sync, old sessions exceeding `cache.retention_days` are deleted (0 disables auto-cleanup); current session is never deleted; cleanup failures are logged as WARNING only. Cleanup processes only subdirectories matching the session naming pattern to avoid deleting irrelevant directories due to `cache.dir` mis-matching main directories or similar locations. Direct transfer mode does not create a staging directory.

---

## 3. No Overwriting of Target Files

### 3.1 Candidate Name Rules

Final filenames are determined by "capture time + normalized original filename." Original filenames undergo unified safety normalization first: card files containing control characters, illegal UTF-8 bytes, or path separators are skipped at scan entry with alerts, and are not cached or uploaded; Windows illegal printable characters and glob square brackets are replaced with `_`, trailing spaces and dots are removed, and `_` is prepended to the device name; excessively long original names are truncated by UTF-8 byte count, retaining the extension and appending a digest suffix to reserve space for renaming prefixes and conflict counters, ensuring final single filenames stay within common filesystem limits; cache staging names also undergo normalization with `.part` suffix length reserved. File name sanitization, control character escaping, and logging security are covered in [`../security-hardening.md`](../security-hardening.en.md) SEC-01/SEC-11.

If the normalized name is already occupied, seek available names in the following order:

```text
YYYYMMDD_HHMMSS_mmm_original.ext
YYYYMMDD_HHMMSS_mmm_original name__<first 8 chars of content hash>.ext
YYYYMMDD_HHMMSS_mmm_original name__<first 8 chars of content hash>_2.ext
...
```

Content hash suffixes are deterministic: repeated uploads of identical content always yield the same set of candidate names, allowing crash recovery from "upload success but ledger write failure" to reuse existing files instead of continuously generating new names.

### 3.2 Atomic Non-Overwrite

- Prefer hard links to create final files: hard link creation is atomic, returning failure if the target exists, eliminating race conditions inherent in "check-first-rename" approaches.
- When the file system does not support hard links, fall back to non-overwriting renaming and check whether temporary files disappear.
- The WebDAV backend first checks if the final path exists, then uses absolute `Destination` + `MOVE Overwrite: F`; if the target exists, return 412 to treat it as already existing; when the server does not support MOVE, fail safely without degrading to overwriting placement.
- Under no circumstances use bare renames or overwrite-based final placements that would overwrite target files.
- After a remote rename timeout/disconnection/5xx error, determine the outcome based on the existence of the final and temporary files and retry safely according to configuration, see Section 3.8.
- When the final file is located in a monthly subdirectory, create the target directory before uploading; temporary files remain in the `.temp` first layer.
- With `ledger.host_id` configured, the temporary filename is `<host_id>-<run_id>-<final basename>`, `run_id` randomly generated by each uploader instance per upload; two machines uploading targets with the same name simultaneously will not share the same temporary file.

### 3.3 Existing File Reuse

When a canonical name already exists, first compare file sizes; **conflict reuse always compares remote SHA-256**, no longer relying on `transfer.verify.mode`; even in default size mode, files with different content but same size will not be mistakenly identified as identical. If the target-side SHA-256 (calculated remotely via SFTP, within the local process, or streamed downloaded to the client via WebDAV) is unavailable, times out, or fails, refuse reuse and continue attempting hash suffixes. Comparisons must use full remote paths, not just relative names, otherwise location errors may occur in monthly directories. If consistent, treat as idempotent retry: delete the temporary file and directly write to the ledger using the existing name; if inconsistent, continue trying candidate names with hash suffixes; callers without content hashes should fail directly upon encountering conflicts, refusing guesses or overwrites.

### 3.4 Ledger Records and Multi-Host Concurrency Boundaries

The ledger `name` must be the actual used final relative path, not the initially generated canonical name; monthly layouts include the `YYYY-MM/` prefix. Upload results backfill the actual remote name, and ledger events are written accordingly.

Multi-host boundaries: Final files are placed atomically without overwriting, so concurrent writes from two machines to the same target will not overwrite existing files; identical content reuses existing targets, while different content generates hash suffixes; remote temporary files are isolated by `host_id` + `run_id`. Currently, there are no cross-host locks/claims: the same physical card will not be inserted into two machines simultaneously, and real-world concurrency usually involves multiple machines each syncing different cards, or transferring the same card to another machine before the previous hop's ledger segment has been synced to the NAS; these situations may result in repeated transmission of identical content and appended duplicate events, but will not overwrite existing files. With consistent configuration, identical content reuses the same final path; only when configurations such as the default time zone or directory layout differ may files with identical content but different paths be generated. The current commitment is "no corruption, no mistaken reuse," not "cross-host deduplication." The upper limit for conflicting candidate names is 100; exceeding this number causes the photo to fail, preventing infinite name generation.

### 3.5 Target Directory Writable Preflight

After fetching the ledger and before calculating photo hashes, the uploader checks the NAS photo root directory: if the directory exists, verify its own writability; if it does not exist, trace upward to the nearest existing ancestor directory and verify its writability, as the uploader creates the full path. If the remote end explicitly prohibits writing, return `TARGET_UNWRITABLE`, exit code 1, and send a critical notification; udev mode also treats this as a failure, not a benign skip. When unable to determine, log only WARNING and proceed, avoiding misjudgments caused by restricted shells, temporary network errors, or differences in server capabilities; actual uploads will still fail again.

### 3.6 Source Card Read-Only Covenant

The program maintains a read-only covenant for source cards: do not write, truncate, delete, or rename source files; do not modify source file permissions or timestamps; do not format or erase cards; post-sync "unmounting" refers to OS unmounting, not erasure. This covenant is verified by protected open functions and in-card file snapshots used in integration testing; scanning, EXIF reading, card recognition, and local cache copying must never open source card paths in write mode.

### 3.7 Remote Rename Timeout and Retry

The configuration fields are `transfer.rename.timeout_sec`, `retries`, `retry_backoff_sec`; see the user configuration documentation for complete default and invalid value fallbacks. Design rules: single rename attempt timeout is a positive number; retry count is a non-negative integer; backoff is a non-negative number of seconds; invalid value fallback defaults to the alarm threshold. The implementation scope is limited to the final placement of photos; atomic replacement of ledger segments still uses the backend's default timeout and existing outbox retry mechanism, which is outside this policy.

The backend returns four Statuses on a single attempt:

| Status | Meaning |
|---|---|
| `new` | Confirm that the final file was created by this operation and the temporary file has been consumed |
| `exists` | Confirm that the final file exists and has not been overwritten; pass to upper-layer conflict reuse or hash suffix |
| `retry` | Uncertain error detection confirmation: if the temporary file exists and the final file does not, a safe retry is possible |
| `error` | Explicit failure or undetectable status; no automatic retry |

SFTP and WebDAV perform short timeout probes for "uncertain result" errors (timeout, connection interruption, transport-level non-zero exit, HTTP 408/429/5xx); probing does not treat "probe failure" as "non-existence":

| Final File | Temporary File | Category |
|---|---|---|
| Exists | Does Not Exist | `new` (rename actually succeeded, logged as warning) |
| Exists | Exists | `exists` (no overwrite, proceed to conflict reuse/hash suffix) |
| Does Not Exist | Exists | `retry` |
| Does Not Exist | Does Not Exist | `error` (do not assume success) |
| Probe Failure | — | `error` (no retry) |

For explicit responses (authentication/permission/method not supported/412/400/409/413/507/redirection, etc.), directly return `exists` or `error`; do not perform probing or retries. For Local backends, hard link operations complete immediately, ignoring timeouts and never returning `retry`.

The upload engine cycles according to the retry policy: each attempt sends a single timeout to the backend; upon receiving `new` / `exists` / `error` it returns immediately; upon receiving `retry` with remaining attempts, it logs a warning, waits for exponential backoff, and retries the same temporary file; if attempts are exhausted, it returns `error`. Safety boundary: each retry still uses non-overwriting primitives only, never overwriting the final file; retries occur only when probing confirms "temporary file still exists, final file does not exist"; retries do not re-upload bytes; if probing fails or neither exists, it fails immediately—even if actually successful—allowing safe recovery in the next sync via deterministic candidate name + full SHA-256 collision reuse.

---

## 4. Post-Upload Verification

### 4.1 Verification Modes

`transfer.verify.mode` supports `off` / `size` / `hash` / `sample`; historical value `auto` is deprecated, warned during configuration loading and reverted to default `size`, no longer silently handled per `off`. `off` verifies nothing, relying solely on transfer command exit codes; `size` compares remote file sizes (default); `hash` verifies remote file SHA-256 and compares it with content hash; `sample` compares all files by size, performs deterministic sampling based on content hash, then computes SHA-256 for some files. When WebDAV lacks server-side hashing, both hash/sample and collision reuse are computed client-side via streaming download.

`size` and `off` cannot detect corruption where "size matches but content differs"; use `hash` when strong consistency is required. Collision reuse is not limited by this mode: always compare remote SHA-256 when the target already exists.

### 4.2 Timing of Verification and Ledger Control

```text
Upload to .temp
  → Optional remote fsync
  → Verify temporary file (size/hash)
  → Atomic rename without overwrite
  → Write uploaded event
```

Verification completes before renaming, so no "renamed but unverified" files appear in the final directory. If any step fails, no ledger is written, and the next retry occurs. Ledger events only accept upload results of `success and verified`; success results in `off` mode are also marked as verified but with verification method none, indicating "no content verification but accounting allowed." Results separately tally hash verification passes, size-only verification passes, failures, and this verification mode.

### 4.3 Hash Commands, Timeouts, and Remote fsync

SFTP remotes use NUL-delimited hash output, compatible with filenames containing spaces or newlines; WebDAV uses streaming GET for client-side computation. Hash timeouts are estimated based on file size: `size / 20 MiB/s + 60` seconds, lower bound 300 seconds, upper bound 3600 seconds; post-upload verification and collision reuse share the same budget. Size verification uses fixed short timeouts. Transmission-stage timeouts are configured independently, see Section 6.

After each upload batch, attempt a remote fsync once to overwrite the temporary files of that batch; if NAS does not support it, log debug and disable subsequent attempts in this run; WebDAV lacks an fsync primitive, so it is a no-op with debug logging, and disk durability is handled by the server—this is a known capability difference. Remote fsync failure does not affect the upload result; read-back verification provides the ultimate fallback.

---

## 5. Failure Modes

| Failure points | Result |
|---|---|
| Local cache write failure or fsync failure | The photo does not enter the upload batch, and no ledger event is generated |
| Local copy hash mismatch on second pass | Delete `.part`; the photo fails, and no ledger event is generated |
| Remote temporary file verification failure | Do not rename or update the ledger; retry next time |
| Rename timeout/disconnection/5xx: probe confirms the temporary file still exists but the final file no longer does | Retry according to the retry policy; still does not overwrite the final file |
| Rename probe failure or indeterminate result | Return error immediately without assuming success; next sync relies on conflict reuse or hash suffix recovery |
| Rename retries exhausted | The photo fails, and temporary files are cleaned up as best as possible without updating the ledger |
| Final file name collision with different content | Use a new name with a hash suffix to avoid overwriting the existing file |
| Rename successful but ledger not written | On next retry, identify the final file with identical content and reuse it |
| Transfer or verification failed | Attempt to delete temporary files; do not write to ledger |
| Process interrupted leaving temporary files | Next sync will precisely clean up via journal, with age-based fallback cleanup |
| Batch timeout | Log and roll back to per-file upload, each file using its own timeout budget |

---

## 6. Large file timeout

Configuration fields are `transfer.timeout.mode` (`auto` / `fixed`, `base_sec`, `min_speed_mib_s`, `max_sec`); see user config docs for full defaults. Per-file calculation:

```text
fixed: base_sec
auto:  min(max_sec, base_sec + size / (min_speed_mib_s × 1 MiB))
```

`auto` is the default; if `max_sec` is less than `base_sec`, it is automatically raised to `base_sec`; at `min_speed_mib_s <= 0`, it degrades to using only `base_sec` to avoid division by zero; the config parsing layer handles fallback for invalid values, and the uploader consumes only validated timeout parameters.

Bulk upload (SFTP batch or other backend `upload_many`) transfers all files in a single batch; batch timeout is:

```text
batch_timeout = max(600, int(1.2 × Σ per-file timeouts + 120))
```

After batch timeout, log the number of files, total size, and timeout value, then roll back to per-file upload; the rollback will re-transfer some already-completed temporary files, which is an acceptable cost on the failure path. Logging records key context at batch start/success/rollback/failure (file count, total MiB, timeout, elapsed time, average throughput, errors), without outputting a real-time progress bar; use debug for per-file finalize to avoid flooding the screen during large batches. SSH common options enable connection keep-alive; link deadlocks are judged failed within about 60 seconds to avoid waiting idly during hour-level timeouts.

---

## 7. Temporary files and interruption recovery

### 7.1 Delete on failure

Transmission failures or timeouts, verification failures, atomic rename failures, and finalize exceptions will all attempt to delete the remote temporary files from the current run. Temporary filenames do not follow monthly subdirectories; they are always placed in the `.temp` first level. When configuring `host_id`, use `<host_id>-<run_id>-< final basename>` to keep `.temp` in a flat structure, preventing multiple hosts from sharing the same temporary file. Byte-level resumable transfers are not performed, so retaining semi-finished files is pointless; deletion failures are logged only at debug level and do not affect the upload result.

### 7.2 Expiration Cleanup

`transfer.temp.max_age_hours` controls expiration cleanup (0 disables it). Each sync performs one cleanup before the first batch upload: SFTP uses NUL-delimited remote find, compatible with filenames containing spaces and newlines; if find capability is unavailable, log debug and skip; local directly iterates `.temp` and cleans up by file mtime; only basename is accepted, path separators are rejected to avoid out-of-bounds deletions; SFTP deletes in chunks based on command length to avoid exceeding remote shell limits. Non-shell backends use directory mtime instead of remote find.

### 7.3 Batch Journal

Locally, JSONL is appended only, defaulting to `state.journal_dir` under `<host_id>/< time>-<uuid8>.jsonl`. Record types:

```json
{"v":1,"type":"batch_start","batch":"...","remote":"/volume1/Photos","items":[{"id":0,"src":"DSC_0001.JPG","name":"2026-12/20261201_171230_000_DSC_0001.JPG","temp":"20261201_171230_000_DSC_0001.JPG","size":123,"hash":"...","cached":"/cache/..."}]}
{"v":1,"type":"item","id":0,"state":"uploaded","remote_name":"...","verify":"hash","existing":false,"error":null}
{"v":1,"type":"item","id":1,"state":"failed","error":"..."}
{"v":1,"type":"batch_end","uploaded":1,"failed":1,"seconds":30.2}
```

Rules: `batch_start` is written before upload, recording initial remote relative paths and flat temporary filenames; append `item` after each photo completes; write `batch_end` and delete the journal when the entire batch succeeds, retain it if there are failures; read all journals on startup, pass unmarked uploaded temporary filenames to the uploader for precise deletion, and fall back to name if old journals lack the temp field; automatically truncate journals older than 14 days. The journal root directory is private from the host directory, journal files have private permissions, secure standard file primitives are used for writing/reading, and target confirmation as regular files occurs before deletion. The journal is auxiliary status: corrupted lines, permission errors, and write failures are logged only at WARNING level, never blocking synchronization nor serving as ledger truth.

### 7.4 Recovery Semantics

Guarantees for re-synchronization after interruption:

1. Photos with written ledger: fast skip or direct skip via ledger metadata.
2. Renamed but not yet logged: content hash and deterministic candidate names allow the uploader to reuse the final file, supplementing `uploaded`.
3. Photos only at temporary files: re-upload this batch, cleaning up remnants first.
4. Local cache directory: successfully verified batches are cleaned up immediately; retained upon failure, unverified status, or source card changes, and cleaned up during the next sync start if retention days are exceeded.

What is not done: byte-level resumable transfers; multi-host claiming. Currently still operating with single-host + local lock.

---

## 8. Testing and Acceptance Entry Point

Automated tests cover staging with only temporary storage without disk persistence, commit fsync order, secondary hash inconsistencies, homonym unification, cache policies and retention cleanup, platform fsync differences, non-overwrite and conflict reuse, verification modes and failure gating, filename safety, output/log escaping, timeouts and keep-alive, rename quadrant probing and retries, temporary file cleanup, journal lifecycle and interruption recovery; test stratification and access control see [`../testing.md`](../testing.en.md). This document does not maintain a test file list or test count.

Real SD card + NAS isolated directory upload security smoke tests have covered full-sync SFTP/local/WebDAV, fast skip, verification, tampering detection, untrusted cache degradation and interruption recovery; detailed real-device steps and results see [`../test-plans/`](../test-plans/README.en.md), security baseline see [`../security-hardening.md`](../security-hardening.en.md).
