# verify-card Read-only Card Backup Verification Design

> Document type: Functional design
> Status: Implemented
> Last updated: 2027-01-01
> Audience: Maintainers, contributors, and developers who need to understand the "Is it safe before formatting?" decision model
>
> Related documentation:
> [`ledger-design.md`](ledger-design.en.md) (ledger status and location semantics),
> [`fast-skip-design.md`](fast-skip-design.en.md) (Local List and Trust Level),
> [`card-detection-design.md`](card-detection-design.en.md) (card recognition),
> [`media-support.md`](media-support.en.md) (Supported Media Range),
> [`upload-safety-design.md`](upload-safety-design.en.md) (Upload and Verification),
> [`../security-hardening.md`](../security-hardening.en.md) (SEC-05/SEC-12 Security Boundary),
> [`../../user/commands.md`](../../user/commands.en.md) (commands, parameters, output, and exit codes),
> [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.en.md) (User-side ledger semantics)

---

## 0. Quick Overview

- **Issue**: To determine whether "this card can be safely formatted," it is necessary to verify, file by file, that the card's contents have been transferred to the NAS; `inspect`, `sync`, and `audit` each overwrite only a portion of the data, making it impossible to draw a complete conclusion.
- **Core Decision**: Read-only, file-by-file verification; no writing to cards or ledgers. In full mode, SHA-256 is computed on-site; `--quick` reuses the trusted manifest only for `likely_safe`, and `--offline` provides limited conclusions based on local cache.
- **Boundary Determination**: Returns `safe` only when all files within the synchronization range are `backed_up`, with no out-of-range media, read failures, card changes, or unpushed outbox items; ignored files do not block by default `safe`, but can be tightened using `--strict-ignored`.
- **Verification Strength**: By default, online verification only confirms the existence and size of the NAS location (`remote_content_not_hashed`), without recomputing the remote content hash; `safe` is not a cryptographically independent backup proof for trusted NAS.
- **Implementation and Acceptance**: Read-only checks are performed at `sync/card_verify.py`; no synchronization pipeline is initiated. Test and acceptance records can be found in [`../testing.md`](../testing.en.md) and [`../test-plans/`](../test-plans/README.en.md).

---

## 1. Background and Issues

The most common workflow after taking photos is: insert the card → sync → format the card in the camera. `sync --full-hash` can recover missing files, but it cannot answer the question users really care about: **Is every file on this card safely stored on the NAS?**

The existing commands each cover only a portion: `inspect` reads the card but does not read the ledger; `sync --full-hash` reads the card, computes hashes, and uploads missing files, but cannot detect skipped, ignored, or deleted files on the NAS; `reconcile` scans the NAS directory to update `present`, but cannot determine whether there are unuploaded files on the card; `audit --hash` verifies remote file hashes, but cannot confirm whether the card's current contents match the ledger; `restore` / `ignore` handle only explicit recovery or ignoring. Therefore, a read-only, file-by-file command that provides a definitive answer is needed: `verify-card`. It performs no synchronization, writes no ledger, makes no changes to the card, and applies no formatting; it simply answers, "Based on the ledger and the current state of the NAS, has this card been safely backed up?"

---

## 2. Goals and Non-Goals

Goal: Read-only; do not write/delete/rename/format the source card, nor append to or rewrite ledger entries; verify each supported media file on the card file by file; use the full SHA-256 computed on-site by default to provide provable `safe`; offer `--quick` fast mode, leveraging existing manifests to deliver `likely_safe` without falsely reporting `safe`; provide `--offline` to issue limited conclusions based on local cache when NAS is unreachable; in online mode, confirm the ledger location genuinely exists on the NAS and verify remote sizes; identify sidecar files, supported media outside DCIM, and videos configured for exclusion to avoid "silent safety"; output stable human-readable reports and machine-readable results; explicitly report "incomplete" upon read failure, mid-card change, or NAS unreachability—no guessing; exit codes must be scriptable, with only `safe` returning 0; do not unmount, format, or erase the card; do not run `reconcile`, nor write verification results back to `present`, manifest validation time, or the ledger (except cache replay when pulling the ledger); when no path is specified, process only a single camera card—error out and require explicit specification for multiple cards; video verification is unaffected by `media.include_videos`; files marked by `ignore` are not blocked from `safe` by default—add `--strict-ignored` if stricter conclusions are needed.

Non-goals: Do not format, erase, unmount, or delete files on the card; do not automatically upload, repair, `restore` / `ignore` / `adopt`; do not verify whether sidecar files are backed up—only count and prompt; do not verify backups of professional video directories—report them as "outside sync scope"; by default, do not recompute NAS-side file hashes (handled by `audit --hash`), only verifying path existence and size; no multi-card queuing, GUI, or PTP/MTP; make no promises of absolute correctness in adversarial scenarios where "human-maintained path, size, and mtime are all identical."

---

## 3. Core Definition: What Constitutes "Safely Backed Up"

### 3.1 Single File

For a supported media file `f` on the card, it is considered `backed_up` only when all of the following conditions are met simultaneously:

```text
1. The SHA-256 of f's content is H;
2. A record for H exists in the ledger, and its Status is Available;
3. That record has at least one known Location L (a path relative to the photo root directory);
4. In online mode, L genuinely exists on the NAS;
5. When the ledger records a size, the size of L on the NAS matches the ledger size.
```

Precise rules for "Status Available":

| Ledger Record | Determination |
|---|---|
| No record | `not_uploaded`: Never uploaded/adopted |
| `state=forgotten` | `forgotten`: User explicitly requests reprocessing—cannot be considered safe |
| `state=processed`, with location and location exists, size matches | `backed_up` |
| `state=processed`, with location but location does not exist | `missing_on_nas` |
| `state=processed`, with location but remote size does not match | `remote_size_mismatch` |
| `state=processed`, no location, `last_event=ignored` | `ignored` |
| `state=processed`, no location, other cases | `missing_on_nas` (ledger exception) |

Explanation: `ignored` is also `processed` in the ledger, but only `uploaded` / `adopted` with `name` will enter the location table; therefore, files that are "ignored and never uploaded" have no location. If a file is uploaded first and then `ignore`ed, the location still exists and is processed as `backed_up`. `forgotten` Even if the old location still exists on the NAS, it is not treated as safe. Multiple card files with identical content share the same hash; each file is reported separately, and any file matching the same backed-up content counts as `backed_up` for that file.

### 3.2 Entire Card

The entire card returns `safe` only when all of the following conditions are met:

```text
1. This run uses full mode (on-site complete SHA-256);
2. Online mode, ledger pull succeeds strictly, NAS directory listing succeeds;
3. All supported media files within the sync range are backed_up;
4. No out_of_scope supported media files;
5. No unreadable / changed_during_scan / unknown files;
6. Card identity remains consistent before and after verification, and the card is still at the mount point;
7. No outbox events remain unpushed (the ledger may be incomplete).
```

The scope of `safe` is "supported media files within the sync range already exist on the NAS as recorded in the ledger." It explicitly does not overwrite sidecar files, formats unsupported by this tool, or supported media outside `DCIM` (which will be reported as `out_of_scope` and block `safe`), nor does it verify byte-for-byte integrity of NAS-side files (by default, only existence and size are checked; use `audit --hash` when needed).

### 3.3 Sync Range and Out-of-Sync Media

"Sync Range" follows the sync scanner's semantics: when the card root contains `DCIM`, scan the `DCIM` subtree to the maximum depth configured for the scanner; skip system directories, the recycle bin, symbolic links, and empty files; treat both video and photos as media; `media.include_videos: false` only affects synchronization and does not impact the recognition scope of `verify-card`.

"Out-of-Sync Media" refers to supported media extensions present on the card but outside the aforementioned scanning range, such as files beyond the scan depth under `PRIVATE/M4ROOT/CLIP/*.MP4`, `PRIVATE/AVCHD/BDMV/STREAM/*.MTS`, `MP_ROOT/...`, `DCIM`, or JPG/RAW/HEIF/MP4 files in the card root or other directories. These files will not be uploaded by `sync`, so their presence cannot result in `safe`. Even if the content of an out-of-sync file happens to match the hash in the ledger, this tool does not vouch for it: it did not pass through the sync path, and its location, naming, and metadata semantics are not guaranteed.

### 3.4 Trust Boundaries and Compromised NAS

The `safe` of `verify-card` is a check for consistency with **trusted NAS ledger and NAS directory status**, not a cryptography-based backup proof independent of the NAS. Two levels of confirmation strength must be distinguished:

- **Remote Size Confirmation**: Currently performed online by `verify-card`; confirms only that the location exists on the NAS and that the remote size equals the ledger record; corresponds to the stable warning `remote_content_not_hashed`.
- **Content Hash Confirmation**: Not performed by the current `verify-card`; use `audit --hash` when needed (local/SFTP computes at the target end; WebDAV streams the entire content). Online `verify-card` and `--quick` do not download all NAS content for content hash verification.

A compromised NAS (or an attacker with write access to the ledger/photo directory) can simultaneously forge schema-compliant ledger events, sidecars, and same-size photo files, thereby still allowing `verify-card` to issue `safe`. Therefore, a compromised NAS does not provide a trustworthy backup proof. Local ledger mirrors and SQLite caches likewise do not serve as proof against local malicious writers; they are used only to detect corruption/truncation and improve performance. Currently, no switch has been added to `verify-card` for full remote content hashing: the cost is the same as `audit --hash`, and it does not enhance trustworthiness in "compromised NAS" scenarios.

---

## 4. Verification Modes and Trust Levels

| Mode | Card Content Read | NAS Access | Highest Conclusion | Applicable Scenarios |
|---|---|---|---|---|
| `full` (default) | Each file in the sync range is read in full once, and its SHA-256 is calculated on-site; card identification involves reading a small sample of the header. | Fetch ledger + list directory + check size | `safe` | Before formatting, final confirmation |
| `quick`(`--quick`) | Only `stat` per file, without reading content; card identification involves reading a small sample of the header. | Fetch ledger + list directory + check size | `likely_safe` | Quick self-check for large cards |
| `offline`(`--offline`) | Depends on whether `--quick` simultaneously | No NAS access, using only local ledger cache | `likely_safe` | NAS unreachable, offline troubleshooting |
| `quick + offline` | Only `stat` per file | No NAS access | `likely_safe` | Fastest self-check |

### 4.1 Why default to full

"Whether formatting is allowed" is an extremely asymmetric issue with the wrong direction: falsely reporting "unsafe" at most results in one extra sync, which is low cost; falsely reporting "safe" causes data loss after user formatting, which is unrecoverable. Fast skip (L0/L1) is designed for daily syncing and accepts a very low probability of metadata misjudgment; this probability should not be reused for the final pre-format confirmation. Therefore, the default is full, with complete on-site hashing, returning 0 only when `safe`; `--quick` explicitly lowers the assurance level, returning at most `likely_safe` while keeping the exit code as 1.

### 4.2 Trusted sources for quick mode

`quick` trusts only manifest entries that have **previously been fully hashed and whose current metadata has not changed**: reliable card identification; normal local ledger cache and manifest database/sidecar/parent directory permissions, owners, and no symbolic links; existing and initialized manifest card records; current relative paths having entries in the manifest; entry sizes and mtime_ns matching current values; non-empty content hashes; `verified_ts` existing, parsable, and within `fast_skip.verified_ttl_days` (the time window is disabled when configured to 0).

`verified_ts` is a marker indicating that "the content hash was confirmed by complete SHA-256 at some point"; entries generated by L1 metadata inference lack this marker, so quick will not trust L1. When manifest/cache permissions, owners, or schemas are abnormal, this quick attempt rejects trust, marking the overall result as `unverified`/`incomplete`, accompanied by a stable warning; recoverable anomalies will isolate and rebuild into a brand-new empty manifest/controlled cache, invalidating forged entries, and preventing further writes of trusted status in the current instance. If any condition is not met, the file is marked as `unverified`, resulting in an overall minimum of `incomplete`; no automatic rollback to hashing occurs, nor any guessing. Replacements with the same size and mtime can still fool quick, which is one reason why quick only returns `likely_safe`.

The manifest used by quick is written by `sync`; `verify-card` itself does not update the manifest, so running full just once will not automatically mark the next quick as verified. This is the trade-off for maintaining read-only access, which will be explicitly stated in the report.

### 4.3 offline mode

`--offline` does not pull the NAS ledger or list NAS directories and uses only the local ledger cache: `present=1` is treated as known to exist but can only yield `likely_safe`; `present=0` is `missing_on_nas` (`not_safe`); `present=NULL` is `presence_unknown` (`incomplete`). Remote sizes cannot be verified and the report notes that size verification was not performed. When the local cache is empty or stale, the conclusion is at best `incomplete`. Offline mode still assembles the destination backend and validates its configuration (such as the WebDAV extra or password file); invalid configuration returns exit code 2 without making network requests.

---

## 5. Per-file Status and Overall Conclusion

### 5.1 Per-file Status

| Status | Meaning | Block `safe` | Overall Impact |
|---|---|---:|---|
| `backed_up` | Content is in the ledger and has a location on the NAS | No | — |
| `not_uploaded` | Content hash is not in the ledger | Yes | `not_safe` |
| `forgotten` | Ledger status is `forgotten` | Yes | `not_safe` |
| `ignored` | Ledger `last_event=ignored` with no location | No (yes when `--strict-ignored`) | By default, only counting; strict mode `not_safe` |
| `missing_on_nas` | Ledger has a location, but it does not exist on the NAS | Yes | `not_safe` |
| `remote_size_mismatch` | NAS file exists, but size does not match the ledger | Yes | `not_safe` |
| `out_of_scope` | Supported media is outside the sync range | Yes | `not_safe` |
| `empty` | Supported extensions but size is 0 | No | Warning only |
| `unreadable` | Open/Read/Hash failed | No | `incomplete` |
| `changed_during_scan` | size or mtime changed during hashing | No | `incomplete` |
| `unverified` | Insufficient manifest/metadata change in quick mode | No | `incomplete` |
| `presence_unknown` | offline and `present=NULL` | No | `incomplete` |
| `unknown` | Unclassifiable | No | `incomplete` |

Determination priority from high to low: `unreadable` / `changed_during_scan` → `out_of_scope` → `empty` → ledger determination (`forgotten` / `backed_up` / `remote_size_mismatch` / `ignored` / `missing_on_nas`) → `unverified` / `presence_unknown` / `unknown`. `empty` does not block `safe` because empty files have no content to lose, but they are counted in reports to avoid completely ignoring card anomalies.

### 5.2 Overall Conclusion

| Conclusion | Condition | Exit Code |
|---|---|---:|
| `safe` | full + online + all files `backed_up` + no blocked items | 0 |
| `likely_safe` | quick or offline, and no `not_safe` items, no `incomplete` items | 1 |
| `not_safe` | Any confirmed unbacked-up/inconsistent/out-of-range files exist | 1 |
| `incomplete` | Files that cannot be determined exist, NAS is unreachable, ledger is incomplete, source card has changed, outbox has not been pushed | 1 |
| `error` | Unable to start verification: configuration, paths, multi-card ambiguity, non-camera card, backend does not support | 2 (Usage) / 1 (Non-camera card) |

`error` only indicates "effective verification has not yet begun"; once per-file determination has started, NAS unreachability, incomplete ledger segments, and unreadable files are all categorized as `incomplete` to avoid conflating environmental failures with missing files. Priority: `error > not_safe > incomplete > likely_safe > safe`. If even one file is confirmed missing, report `not_safe` even if some files remain unreadable, because the conclusion is already clear: formatting cannot proceed.

### 5.3 `ignored` and Video & Sidecar Policies

`ignore` represents an explicit user action of "do not upload," which by default is interpreted as the user accepting that the file has no NAS copy; therefore, it does not prevent `safe`; it only takes effect when `ignored` and there truly is no available space. If the hash already has an existing location, it is handled according to `backed_up` from the outset. `forgotten` always prevents `safe`. The report will still display the ignored count; `--strict-ignored` treats ignored files with no location as unbacked, which is a stricter optional mode rather than the default behavior.

`verify-card` always scans videos, unaffected by `media.include_videos`. This is because the user intends to format the entire card, not just "the portion currently configured for synchronization"; if video synchronization is disabled in the configuration, videos will not be uploaded and should appear as `not_uploaded` during verification, rather than silently disappearing from the statistics. The report will include a warning advising the user to either enable video synchronization or explicitly accept that videos will not be backed up.

Sidecar files (XML/THM/LRV/SRT/XMP, etc.) are not copied by default; `verify-card` only counts their quantity and records their extensions, explicitly stating that sidecars are outside the scope of this tool's backup. The presence of sidecars does not prevent `safe` because this aligns with the established project synchronization agreement. Unknown extensions are only counted without influencing the final conclusion. Should future requirements dictate that "security requires sidecars to be secure as well," a stricter sidecar policy can then be evaluated.

---

## 6. Commands, Paths, and Lock Boundaries

Command syntax, parameters, human-readable output, JSON schema, warning codes, and exit codes follow [`../../user/commands.md`](../../user/commands.en.md). Designers must keep the following boundaries in mind:

- When providing `PATH`, it must exist and be a directory; otherwise, it is a usage error. When `PATH` is not provided, enumerate candidate mount points and use the `balanced` strategy to identify camera cards (videos are always included in identification). Report an error if there are 0 cards, use it if there is 1, and require explicit specification for multiple cards.
- If `--format` / `--erase` / `--eject` are not provided: this command never writes to or unmounts the card. If `--fix` / `--upload` / `--adopt` are not provided: other commands are responsible for remedial actions. If `--full-hash` is not provided: the default is full hashing.
- Use local operation locks and block waiting to prevent simultaneous card reads or concurrent modifications to the manifest/ledger cache during ongoing synchronization. Full mode may last for an extended period, during which newly inserted cards will wait; it is recommended to run this between shooting sessions.
- Online mode uses strict pull: no remote ledger directory is created, but segments are re-downloaded and the local mirror/cache is updated. Sidecar verification is always enforced, ignoring `ledger.verify_segments: false`. If the remote ledger root does not exist and the local mirror is also empty, treat it as an empty ledger. If the local mirror already contains segments but the remote ledger root is missing, report `incomplete` instead of deriving `safe` from the local mirror.
- Issue a warning and perform at least `incomplete` when outbox is non-empty, as the remote ledger may lack local events; do not push automatically, maintaining read-only status.

---

## 7. Detailed Workflow

```text
Load configuration, initialize logs, acquire operation lock
  → Parse mount points / Identify camera card / Read card identity
  → Online: Strictly fetch the ledger; offline: Skip
  → Scan media within the sync range + media outside the full-card range / sidecars
  → full: Full SHA-256 per file
    quick: Read verified entries in the list, do not read content
  → Compare ledger status file by file
  → Online: List NAS photo directories, confirm existence and size of locations
  → Verify card identity / mount point
  → Summarize judgment, output report, return exit code
```

Key step boundaries:

- **Scan Card**: Requires two ranges. The sync range reuses sync scanner rules to ensure consistency with `sync` regarding extensions, case sensitivity, system directory skipping, and depth rules; the full-card range traverses the entire card to identify supported media, sidecars, and unknown extensions, excluding paths already in the sync range, leaving the remainder as `out_of_scope`. Always include videos; do not read EXIF or content, only stat; do not follow symbolic links; skip system directories during full-card traversal.
- **Compute Content Identity**: In full mode, record size/mtime snapshots for each file, calculate SHA-256 by block reading, and verify snapshots after reading; inconsistent records are marked as `changed_during_scan`, open/read failures as `unreadable`. Do not copy to local cache, do not stage, do not upload. In quick mode, do not read content, only judge list entries according to Section 4.2 conditions; do not infer using L1 metadata, do not read EXIF.
- **Compare Ledger**: One hash may have multiple locations; existence at any location with matching size is sufficient. Size verification uses `size` from ledger events; if events lack `size`, only verify existence. Location comparison is case-sensitive by default; when the backend declares case insensitivity, comparisons are made accordingly. If multiple remote files differ only in case, mark them as `unknown` / `incomplete`, without guessing. If listing remote directories fails, do not classify files as `missing_on_nas`; instead, treat the whole as `incomplete` to avoid misreporting "NAS temporarily unreachable" as "file loss".
- **Verify Source Card**: Recheck mount point existence and card identity recognition; if `card_id` / capacity differs from initial values, or the mount point disappears, treat the whole as `incomplete`, do not return `safe`; no automatic resynchronization or unmounting.
- **Summarize Output**: Count occurrences of each Status, select a conclusion based on priority; machine outputs complete results, humans output a summary first then list limited issue entries by Status; logs are fixed in English to avoid polluting stdout.

---

## 8. Boundaries and Failure Matrix

| Scenario | Determination | Description |
|---|---|---|
| All files uploaded, NAS location exists, sizes match | `safe` | Default full + online |
| A file hash is not in the ledger | `not_safe` / `not_uploaded` | Requires `sync` |
| A file `forgotten` | `not_safe` / `forgotten` | Requires `sync` re-upload |
| A file `ignored` and no location | `safe` / `ignored` | Default allow; `--strict-ignored` when `not_safe` |
| NAS file deleted, ledger still has uploaded | `not_safe` / `missing_on_nas` | `restore` or resync |
| NAS file manually renamed/moved | `not_safe` / `missing_on_nas` | `reconcile` / `audit --hash --adopt` retry after fix |
| NAS same-name file size inconsistent | `not_safe` / `remote_size_mismatch` | May be truncated/replaced; requires audit |
| Card file content changed but same name and size | `not_safe` / `not_uploaded` | New content not uploaded |
| File modified during hashing | `incomplete` / `changed_during_scan` | Retry after stopping writes |
| File read failed/Permission error | `incomplete` / `unreadable` | Possible card failure; do not format |
| Card removed mid-operation | `incomplete` / `source_changed` | Retry after reinserting |
| NAS unreachable | `incomplete` / `nas_unreachable` | Check network/host keys, or use `--offline` |
| Incomplete ledger segment fetch | `incomplete` / `ledger_incomplete` | Do not guess; retry after fixing |
| NAS ledger root missing but local mirror has segments | `incomplete` / `ledger_incomplete` | `detail` indicates the remote ledger root is missing; the ledger is the truth, so restore/rebuild it first |
| Compromised NAS forges ledgers, sidecars, and files of the same size | Possible false positive `safe` | No trusted backup proof provided |
| Outbox has unpushed events | `incomplete` / `outbox_pending` | Run `status` to push outbox first |
| Sidecar file exists | Warning | Do not block `safe` but explicitly do not overwrite |
| Unknown extension exists | Warning | Do not participate in the conclusion |
| 0-byte media | Warning | Do not block `safe` |
| Professional video directory outside the card | `not_safe` / `out_of_scope` | This tool does not synchronize this directory |
| `media.include_videos: false` and contains videos | `not_safe` / `not_uploaded` | Videos are not backed up; configuration needs adjustment |
| quick manifest missing/invalid/permission error | `incomplete` / `unverified` | Run full again |
| quick replace with same size and mtime | Possible `likely_safe` | full re-hashed to `not_uploaded` |
| offline and `present=1` | `likely_safe` | NAS not actually checked |
| offline and `present=NULL` | `incomplete` / `presence_unknown` | Reconcile first or verify online |
| Multiple camera cards and no path specified | `error` | Explicit `PATH` required |
| Not a camera card | `error` | No security conclusion for ordinary USB drives |
| Empty DCF card (recognized as a camera card, 0 media) | `safe` | No content to lose |
| File names differ only in case | Handled by backend capabilities; ambiguity → `incomplete` | Do not guess |
| Monthly directory/tiled mixed storage, multi-device ledger | Normal | Location comes from the ledger, independent of layout |
| Event lacks `size` / `kind` | Verify existence only / Process by photo | Consistent with ledger compatibility rules |

---

## 9. Performance, Resources, and Security Invariants

Full mode reads the entire card once; throughput depends on the card reader; no copy to local cache, no write to NAS, no additional disk space used; only a file list (path, size, hash, Status) is kept in memory; remote directory listing is typically much faster than hashing; quick mode performs only stat and list queries; full mode processes files sequentially, not in parallel, to avoid card reader contention and complexity.

Read-only and security invariants:

1. The source card is opened read-only only; no writes, deletions, renames, or formatting are ever performed.
2. Unmount, eject, mount/umount are never invoked.
3. No ledger events are appended, ledger segments are not modified, and outbox entries are not deleted.
4. `reconcile` is not run, and verification results are not written back to `present`, `checked_ts`, or the list `verified_ts`; replaying existing events to update the local cache during ledger fetching is exempt from this restriction.
5. Local ledger mirrors and SQLite caches can be refreshed (this is a cache, not the truth); quick mode allows schema initialization when opening the list, but does not update business fields in the list.
6. File-by-file verification does not read EXIF; card identification reads only a small sample of the header for determination, and GPS data is not output to reports or logs.
7. Photo content, GPS data, or keys are not written to logs or machine output.
8. Any exceptions are converted into structured results; tracebacks are not directly exposed to users.

Full-mode hashing uses an independently secured open path and snapshot review path, rather than reusing the bulk-hash entry point that swallows exceptions and fails to detect file changes; source files are opened with `O_NOFOLLOW` and reviewed against scan snapshots to verify consistency before and after reading, preventing path replacement after scanning. Specific file security primitives are detailed in [`../security-hardening.md`](../security-hardening.en.md) SEC-06.

Known residual risks: Full-mode hashing captures the content "at the time of reading"; if a file is modified during reading, it will be detected, but in extreme cases mixed content may still be read; by default, only NAS file existence and size are verified, not remote content hashes; quick mode trusts entries in the list that were previously fully hashed and have unchanged metadata; manually retained size/mtime modifications cannot be detected; even after normal list permissions, malicious rewriting by the same user cannot be detected solely based on permission bits; sidecar files are outside the scope of assurance; if the ledger itself is accidentally deleted or corrupted, verification conclusions will also be distorted; a compromised NAS or someone with write access to the ledger can forge the ledger, sidecars, and photos; `safe` is meaningful only under the premise of a trusted NAS.

---

## 10. Architectural Design and Implementation Entry Points

`verify-card` is a read-only orchestrator, placed in the `sync/` layer: it requires media, source, storage, target, and ledger, but does not create configuration, initialize logs, or assemble real components. Note that `sync/verify.py` handles rolling verification during synchronization, which is unrelated to this functionality; the verification process resides in `sync/card_verify.py`. The pure model is in `core/verify.py`, full card scanning is in `media/scanner.py`, strict pull is in `ledger/client.py`, assembly is in `app/runtime.py`, the CLI facade is in `app/services.py`, and commands and output are in `cli/commands/verify.py` / `cli/commands/verify_output.py`. See [`../architecture.md`](../architecture.en.md) for the complete package structure and dependency directions; specific function signatures are subject to the code.

---

## 11. Decision Log Summary

- Default full: The cost of false positives for safety is unacceptable; it's worth reading the card once before formatting.
- `likely_safe` does not return 0: To prevent scripts from mistaking unproven safety for safety.
- `ignored` does not block `safe` by default: `ignore` is an explicit user decision; use `--strict-ignored` when strict conclusions are required.
- Sidecars do not block `safe`: This tool explicitly does not copy sidecars; blocking would render many cards permanently unsafe.
- `out_of_scope` blocks `safe`: This tool does not back up these media types and cannot vouch for users.
- Verify remote NAS size: Low cost, can detect truncation/replacement.
- Do not verify remote NAS hash by default: High cost, and cannot defend against compromised NAS; handled by `audit --hash`.
- Do not add a verify-card remote full-hash mode: Same cost/trust boundary as `audit --hash`.
- Scan the entire card to find out-of-range media: Professional video directories must be detected, otherwise safety may be falsely reported.
- Do not update inventories `verified_ts` / `present`: Keep them read-only.
- When no path is specified, process only the unique camera card: Reduce ambiguity with multiple cards.
- Do not provide a one-click switch to bypass out-of-range checks: Prevent users from circumventing the most important safety checks.
- Machine output includes all issues: Machine consumers need the complete list; human output is truncated afterward.
- Introduce `schema_version`: The new command schema is more complex, facilitating future evolution.
- Holds a blocking operation lock: mutually exclusive with sync/maintenance commands to prevent concurrent card reads and cache writes.
- 0-byte media warning without blocking: no content is at risk of being lost, but an exception is reported.

---

## 12. Testing and Acceptance Entry

Automated tests cover full/quick/offline scenarios, ledger status matrices, remote sizes, ignored policies, out-of-range media, sidecars, read failures, source card changes, strict pull errors, read-only immutability, and CLI output; test stratification and access controls are detailed in [`../testing.md`](../testing.en.md). This document does not maintain a list of test files, test counts, or coverage metrics.

Real-device acceptance has been completed on actual camera cards for the full/quick/offline main paths, confirming read-only behavior, no card writes, and no ledger writes; destructive branches (NAS deletions, mid-process card removals, etc.) are covered by temporary directories and automated tests and were not executed on real data. Detailed acceptance gaps and subsequent hardware scenarios are described in [`../roadmap.md`](../roadmap.en.md); user operations and output explanations can be found in [`../../user/commands.md`](../../user/commands.en.md) and [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.en.md).

---

## 13. One-Sentence Summary

`verify-card` is a "read-only security check before formatting": by default, it performs an on-site full hash of each supported media file on the card, comparing each file against the NAS ledger and remote location; it only returns `safe` if all proofs of existence and consistency are satisfied. It neither repairs, uploads, writes to the card, nor writes to the ledger, while `quick` / `offline` provide only limited conclusions with explicit annotations. Online conclusions assume a trusted NAS ledger and directory state; a compromised NAS cannot provide credible backup proof.
