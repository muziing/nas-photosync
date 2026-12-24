# NAS PhotoSync's known-photo fast skip design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-24
> Audience: Maintainers, contributors, and developers who need to understand the fast skip algorithm and trust boundaries
>
> Related documentation:
> [`ledger-design.md`](ledger-design.en.md) (ledger and processed semantics),
> [`verify-card-design.md`](verify-card-design.en.md) (pre-formatting read-only verification),
> [`upload-safety-design.md`](upload-safety-design.en.md) (staging inline hashing and direct upload),
> [`docker-deployment-design.md`](docker-deployment-design.en.md) (container card identifiers),
> [`../security-hardening.md`](../security-hardening.en.md) (SEC-12 trust boundaries),
> [`../../user/daily-use.md`](../../user/daily-use.en.md) (user-visible fast skip behavior),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields)

---

## 1. Background and Issues

NAS PhotoSync uses file-content SHA-256 as the photo identity. The original workflow scans the SD card file list, computes a full SHA-256 for all matching photos, compares it against the ledger `processed` set, and then copies and uploads only new photos. Full SHA-256 requires reading every byte of the file; the actual bottleneck is sequential SD card reads, not CPU hash computation. For a card with thousands of old photos and only a few new ones, most time is spent repeatedly reading photos that have already been uploaded.

The core optimization goal is to reduce content reads for existing photos to near zero. The "second card read" for candidate photos has been eliminated when local cache is enabled: hash is computed inline during copying to the local SSD, and the same file is read in full from the card only once; direct upload mode still retains the two-pass process of hashing first then reading, see [`upload-safety-design.md`](upload-safety-design.en.md).

Available weak signals include: filenames typically increment monotonically; file sizes usually no longer change after camera write; mtime often equals capture or write time; EXIF/container capture times are written inside the file; paths and metadata typically remain stable when the same card is repeatedly inserted. This information cannot replace SHA-256, but can serve as the basis for "high-confidence candidate exclusion."

---

## 2. Goals and Non-Goals

Goals: When a card is reinserted, processed photos should avoid reading file contents whenever possible; new photos should continue to use the full SHA-256 hash as ledger identity; ledger semantics, event formats, and recovery logic must remain unchanged; support random alternating insertion of multiple SD cards, processing only one at a time; default automatic policy with automatic fallback to full hashing when necessary; local manifests can be deleted and rebuilt without causing missed transfers due to corruption; provide user-initiated full checksum verification and rolling verification to reduce residual risk.

Non-Goals: Do not write local information such as SD card paths or mtime into the NAS ledger; do not enable cross-machine manifest sharing, accepting a full hash once when switching computers; do not guarantee zero missed transfers in adversarial scenarios where "all metadata is deliberately retained"; do not introduce dedicated fast fingerprints based on format branches; do not alter the semantics of `reconcile` / `audit --hash`; do not introduce new Python runtime dependencies.

---

## 3. Core Principles

### 3.1 SHA-256 Remains the Sole Content Identity

The fast path only determines "whether hashing is required," generating no new photo identities nor rewriting the ledger. New photos and photos with content changes must ultimately pass through a full SHA-256 calculation before entering the ledger.

### 3.2 Metadata Is Used Only for Exclusion, Not for Creating New Facts

File names, sizes, mtime, and media timestamps can only indicate "it is very likely an old photo already in the ledger." They cannot prove that two files have identical content, nor can they replace content hashes.

### 3.3 Asymmetry in Error Directions

| Error Direction | Result | Severity |
|---|---|---|
| Old photo misidentified as new | Uploaded once more; deterministic filename + non-overwriting placement, resulting in idempotence | Low |
| New photo misidentified as old | Photos are not uploaded; they are absent from the NAS and not recorded in the ledger. | High |

Design principle: **Prefer over-calculating hashes rather than under-calculating them.** When insufficient evidence exists, full hash calculation must be performed.

### 3.4 Time signals are more reliable than filenames

Filenames can be reused due to scenarios such as wrapping, resetting, multiple folders, or card changes; although mtime and media timestamps may also degrade, their combined use with filename and size significantly reduces the probability of false matches. Therefore, the design prioritizes using "multiple independent signals matching simultaneously" over relying on a single filename boundary.

---

## 4. Three-level determination

### 4.1 Hierarchical structure

| Layer | Determination basis | Content read | Trustworthiness | Usage Scenarios |
|---|---|---|---|---|
| L0 | Exact match in local manifest: Card, relative path, size, and mtime all match historical records, with a historical hash of `processed` and an entry bearing a valid, unexpired `verified_ts` | None | Very high | Daily main path |
| L1 | Ledger metadata match: basename + size is unique, hash belongs to this card's history, and media timestamp matches | Media header only | High | Missing manifest entries, file path changes, upgrade compatibility |
| L2 | Complete SHA-256 | All | Highest | Candidate files and all fallbacks |

### 4.2 L0: Local Manifest Exact Hit

L0 relies on the local card manifest. The manifest records "which content hash once corresponded to a certain relative path on a certain card." If the path, size, and mtime have not changed, and the hash remains `processed`, with the entry carrying a valid, unexpired full hash confirmation timestamp `verified_ts`, the file is considered unchanged and content reading is skipped directly.

The risk of L0 is "a new file appearing under the same path, but with identical size and mtime." This almost never occurs during normal camera writes to cards; however, if a file is modified in place by external tools while preserving all metadata, this constitutes a known residual risk, which is handled by rolling checksums, `--full-hash` / `--no-fast-path` or `fast_skip.known: off` fallbacks.

SEC-12 tightens local trust boundaries: without `verified_ts`, timestamps that cannot be resolved, are obviously ahead of the current time, or exceed `fast_skip.verified_ttl_days` cannot proceed via L0; manifest/ledger cache SQLite, WAL/SHM sidecars, and parent directories must be private, correctly owned, and not symbolic links; permission/owner/schema anomalies trigger alerts, tightening, or isolated rebuilds, disabling fast skip for this run and reverting to full hashing. Untrusted ledger caches write persistent markers, overriding dry-run, read-only opens, `verify-card` and subsequent open commands, clearing only after strictly successful pull/rebuild and schema review. See [`../security-hardening.md`](../security-hardening.en.md) SEC-12 for specific implementation controls.

### 4.3 L1: Ledger Metadata + Media Header

L1 is used when L0 misses, and must satisfy all of the following:

- The basename in the current file is unique, preventing multiple folders with the same name.
- `(basename, size)` uniquely corresponds to one `processed` hash in the ledger.
- This hash must appear in the **local card manifest**, not just on other cards.
- The media capture time can be read (photo EXIF, HEIF embedded Exif, video container time) and matches the ledger record.
- The time signal has not degraded.

When satisfied, only the media header is read, not the full file. L1 is a fallback second layer, mainly used for scenarios where the manifest is missing information, files have been moved but their content remains unchanged, or compatibility after version upgrades. Manifest entries written by L1 `verified_ts` are empty and will not be skipped as exact L0 hits on the next run; they can only proceed with L1 metadata matching until rolling checksums or other full-hash paths confirm the content. L1 likewise does not provide proof against tampered cards or tampered local accounts.

### 4.4 L2: Full SHA-256

The following situations all enter L2: no L0/L1 hit; card unknown or manifest uninitialized; unreliable card identifier; ambiguous metadata; same basename appearing multiple times on the current card; missing, failed to read, or degraded media timestamps; manifest hash not in `processed`; manifest entry lacking valid `verified_ts` or exceeding TTL; abnormal manifest/cache permissions or ownership; user-specified `--full-hash` / `--no-fast-path` or configured `fast_skip.known: off`; inconsistent results found by rolling checksum; any internal exception.

L2 still follows existing logic: compute SHA-256; if already in the ledger, do not upload; otherwise, read media timestamp, resolve the capture-time offset, rename, and upload. When local caching is enabled, L2 hashes are computed inline when copying candidate photos to the local SSD; in direct-transfer mode, hashing still occurs card-by-card on the card itself.

### 4.5 Decision Flow

```text
Scan all photos (read-only directories and stat)
  → Determine card identifier and load the card's manifest
  → Check if metadata is degraded and if the card is reliable
  → Evaluate each file individually:
      L0 hit → trusted
      L1 hit → trusted, marked for verification
      Otherwise  → candidate
  → Rolling checksum sampling
      All consistent → Continue
      Any inconsistency → Roll back the entire card to L2
  → Temporarily store candidates locally and compute SHA-256 inline
      (Changed to calculation on the card when transfer.strategy: direct)
  → Filter out processed and duplicate content; perform disk write verification only for new photos
  → Upload new photos and update the ledger
  → Update the manifest
```

---

## 5. Isolation of Multiple SD Cards

### 5.1 Card Identification

The fast path must be able to distinguish between different SD cards; otherwise, identically named files on different cards may collide with each other. Priority should be given to platform-stable identifiers: Linux filesystem UUID; Windows volume serial number, supplemented by volume label and total capacity. If reliable identifiers cannot be obtained, treat the card as unknown and perform a full hash this time. Reading the Linux filesystem UUID inside a container requires read-only mounting `/run/udev`; if not mounted, the identifier is always "unknown," rendering fast skip completely ineffective. See [`docker-deployment-design.md`](docker-deployment-design.en.md) for details.

### 5.2 Isolation Rules

- L0 lookup keys include `card_id`.
- L1 matches only hashes that have appeared in the local card's manifest, rather than directly matching against the global ledger by basename.
- First time encountering a card: perform a full hash and establish a manifest.
- If the card is formatted or its volume serial number changes: treat it as a new card and perform a full hash once.
- If the same `card_id` shows significantly inconsistent capacity: treat it as a cloned/abnormal card and fall back to full hashing.

### 5.3 Case Insensitivity for Cross-Platform Manifest Keys

To ensure that the same manifest can still benefit from L0 after being copied between Windows and Linux, manifest reading and writing use case-insensitive matching: first attempt exact match, then perform NOCASE lookup; when an existing row is hit, update that row instead of creating duplicate entries that differ only in case; rolling checksum path filtering is also case-insensitive. During scanning, if the same batch of photos contains relative paths that differ only in case (which can only occur on case-sensitive filesystems), these photos will never go through L0 and will fall back to re-hashing. Camera cards use FAT/exFAT, where two files differing only in case cannot exist in the same directory; therefore, this matching will not confuse two photos. If the manifest already contains multiple lines differing only in case (historical anomaly data), treat them as misses and re-hash this time.

### 5.4 Random Alternation Among Multiple Cards

Random alternating across multiple cards does not increase the probability of missed transfers; it only affects cache hits: the first insertion of each card requires a full hash; subsequent insertions of that card use L0; filename collisions between different cards do not affect each other.

---

## 6. Metadata Degradation and Safety Backup

The value of fast paths comes from the distinctiveness of metadata. If the metadata itself degrades, the corresponding path must be actively disabled.

| Degradation or Exception | Handling |
|---|---|
| Large numbers of identical or unreliable mtimes | Disable L0 |
| Missing media timestamps, large numbers of identical timestamps, obvious default timestamps | Disable L1 |
| Highly repetitive file sizes, e.g., fixed-size formats | Disable L1; perform a full-card rollback if necessary |
| Unreliable card identifiers | Perform a full hash |
| Same basename repeated on the current card | Route this file to L2 |
| Ambiguous ledger metadata | Route this file to L2 |
| The manifest hash is not `processed` | Route this file to L2 |
| Arbitrary read exception | Route this file to L2 |

This check does not need to be extremely precise: it is better to disable one extra fast-skip layer than risk missing transfers. The degradation threshold is an engineering parameter and should be adjusted based on actual card data.

---

## 7. Local Manifest and Rolling Verification

### 7.1 Role of the Manifest

The local manifest is a deletable, rebuildable cache, not the source of truth: it records card information, file metadata, content hashes, and verification Status; it is not written to the NAS and does not contain sensitive information such as GPS data; deletion or corruption will only trigger a full rehash on the next run, not cause missed transfers; it is stored separately from the ledger cache to avoid clearing the manifest when `rebuild`. Hashes in the manifest are trusted by L0 only after cross-validation with the ledger `processed` set and once the entry has been fully calculated using SHA-256 (`verified_ts` available). See security baselines SEC-06/SEC-12 for handling private permissions, owners, symbolic links, and schema anomalies.

### 7.2 Why Rolling Verification Is Needed

Both L0 and L1 rely on "metadata inference." Even at low probabilities, misjudgments can occur. Rolling verification serves to transform misjudgments from "permanent missed transfers" into "delayed discovery": during each sync, a small sample of trusted files undergoes a full SHA-256 calculation; unverified files are prioritized first, followed by the oldest unverified entries; if verification matches, the verification time is updated; if it does not match, the entire card rolls back to a full rehash and an alert is logged; files skipped via L1 are first marked as "unverified" pending later confirmation. Based on an estimate of 2,000 photos with 50 verified per check, approximately 40 synchronizations can cover the entire card. Users can also perform immediate confirmation at any time using full-mode.

### 7.3 Full Mode

`--full-hash` bypasses L0/L1, computes full SHA-256 hashes for all photos scanned this time, and still performs normal deduplication and upload; `--no-fast-path` is a synonymous alias. Fast skip can also be permanently disabled: `fast_skip.known: "off"`. Suitable scenarios: establishing a baseline before first using fast skip; long periods without full verification; preparing to format the SD card after syncing; suspecting metadata anomalies; requiring more comprehensive security checks. If users habitually "format the camera card immediately after syncing," it is recommended to run full mode once before formatting, preferably using the default full mode `verify-card`; this is the most practical operational habit for reducing residual risk to near zero.

### 7.4 Trust Boundaries and Residual Risk

Applicable scenarios: a single user's trusted local device, FAT/exFAT SD cards written by a standard camera, and cards that have not been maliciously modified; the local status directory/manifest is exclusively owned by the current user. Under these conditions, L0/L1 are used only to skip full card reads during routine repeated insertions, while new photos and all ambiguous paths still follow the full SHA-256 process.

Scenarios explicitly not defended against:

| Risk Scenario | Impact | Mitigation |
|---|---|---|
| Files with the same path, size, and mtime are replaced (including those with deliberately preserved media timestamps). | L0/L1 may misidentify them as old photos, resulting in missed transfers. | Rolling verification detects this and triggers a full-card rollback; forced full sync; use default full mode before formatting `verify-card`. |
| The local manifest or SQLite is tampered with by other users on the same device. | It may forge `processed` hits, locations, or verification times. | Private permissions, owners, and symbolic link checks; in case of anomalies, isolate and rebuild a controlled schema, write an untrusted flag, and skip uploading using untrusted cache for this session. |
| Local manifest entries were inferred from L1 writes but never fully hashed. | Permanent trust based on L0 should be avoided. | L0 requires valid `verified_ts`; L1 entries continue to match as L1 or wait for rolling verification. |
| Old manifest entries that have not been verified for a long time. | Risks accumulate over time. | Optional `fast_skip.verified_ttl_days` limits the verification time window; for sensitive scenarios, 30–90 days is recommended. |
| The same user account has been compromised. | The card, manifest, and ledger caches can all be modified simultaneously. | Exceeds the capabilities of local fast skip; use independent trusted backups or offline cold backups. |

Verified but not yet adopted measures: Do not add extra metadata such as inode/device to manifest files, because camera cards are mostly FAT/exFAT, and inodes are temporarily synthesized by the OS, making them unstable across mount points/platforms; do not add fingerprint content in file headers, because it would require extra reading of each photo's header, undermining L0's performance goal of "zero content reads," and local malicious attackers could still forge it; do not introduce new sampling ratio configurations, because the existing absolute number `fast_skip.verify_sample` can be directly configured based on card size, and ratios on small cards tend to round down to 0; continue reusing existing switches for forced full sync, without introducing new commands or migrations.

Known absolute boundary: If a new file is identical to a historical file in path, size, mtime, and media time, a pure metadata-based approach cannot detect it; full mode relying on `--full-hash`, rolling checksums, or `verify-card` must be used instead.

---

## 8. Estimation of Missed Transmission Probability

The following is an engineering estimate based on empirical distribution, not a formal proof. A single misjudgment requires all of the following conditions to be met simultaneously:

```text
P_miss ≈ p_name × p_size × p_time
```

| Parameter | Meaning | Pessimistic Value | Basis |
|---|---|---:|---|
| `p_name` | Path/basename of the new photo conflicts with historical records on the same card | Normal 0; wrap-around window 1; long-term amortization 1e-3 | Camera IDs typically increase monotonically, reusing only upon wrap-around/reset |
| `p_size` | Byte size exactly equals that old record | 5e-4 | Conservative assumption that the historical size set covers all possible values; actual distribution is sparser |
| `p_time` | mtime or media time exactly matches | Effective signal 1e-8; invalid 1 | FAT/exFAT mtime commonly has 2-second precision, EXIF time has 1-second precision, making cross-year comparisons challenging |

Scenario Estimate:

| Scenario | `p_name` | `p_size` | `p_time` | Single-file miss | Description |
|---|---:|---:|---:|---:|---|
| Normal sequential naming, time valid | 0 | 5e-4 | 1e-8 | 0 | New name not in ledger, necessarily L2 |
| Long-term amortization, time valid | 1e-3 | 5e-4 | 1e-8 | 5e-15 | Far below typical failure rate |
| Wrap-around window, time valid | 1 | 5e-4 | 1e-8 | 5e-12 | 1000‑file window expectation extremely low |
| Long-term amortization, time invalid and undetected | 1e-3 | 5e-4 | 1 | 5e-7 | 10,000 files per year expected about 0.005 times |
| Wrap-around window, time invalid and undetected | 1 | 5e-4 | 1 | 5e-4 | 1000‑file window expectation 0.5 files |
| Size quantization, time valid | 1 | 1 | 1e-8 | 1e-8 | Requires disabling or adding content fingerprint |
| Manual preservation of all metadata | 1 | 1 | 1 | 1 | Metadata scheme cannot guarantee |

Engineering explanation: Under normal use, large numbers of photos will not hit `p_name` because new filenames are not in the ledger; wrap‑around/reset risks are sudden rather than uniformly distributed; time signals are critical—so long as either mtime or media time is valid, wrap‑around window risk drops to an extremely low level; rolling verification turns "permanent miss" into "delayed discovery"; the absolute worst case is manual crafting or tools deliberately preserving all metadata, which can only be addressed by full‑scale hashing. Historical deployment statistics snapshots have been removed from this document and do not serve as evidence for current library size or implementation semantics.

---

## 9. Alternatives and Trade-offs

| Solution | Principle | Speed | Security | Complexity | Conclusion |
|---|---|---|---|---|---|
| Full SHA-256 | Read all photos | Slow | Highest | Low | Baseline and fallback |
| Filename boundaries | Infer prefix by number/time | Fastest | Low | Low | Suitable only for sorting, not for skipping |
| Ledger metadata + media header | File-by-file metadata matching | Very fast | High | Medium | L1 Layer |
| Local manifest + metadata | Skip unchanged files directly | Fastest | Very high | Medium | L0 Layer, main scheme |
| Fast content fingerprinting | Hash only the beginning and end + size | Fast | Very high | Medium-high | Optional across machines; not implemented currently |
| Random sampling | Sample a subset of old photos for verification | Fast | Not guaranteed | Low | Self-check only; not used as assurance |
| Parallel hashing / card reader swapping | Improve sequential read throughput | Medium | Highest | Low | Supplementary measures do not resolve read amplification. |

Key trade-offs: Filename boundaries, while fastest, are unsafe in wrap-around, gaps, multiple folders, and card-swapping scenarios; random sampling cannot prove no missed transfers and is only suitable for detecting systemic errors; L0 + L1 + rolling checksum offers a balanced compromise among speed, complexity, and safety; full mode is retained as the ultimate, provable fallback.

---

## 10. Module Responsibilities and Implementation Entry Points

Key modules: `source/cardid.py` reads stable card identifiers; `storage/manifest.py` manages local manifests, validation status, rolling checksum selection, and permission exception degradation; `storage/sqlite.py` provides private permission/owner verification and read-only pre-checks; `sync/fastskip*.py` implements L0/L1 classification, degeneration detection, `verified_ts` and permission trust judgments; `media/scanner.py` scans files and performs lightweight media time reading, using complete SHA-256 with `media/hashing.py` secure hash primitives; `sync/planning.py` centrally constructs fast skip schedules and previews target path resolution; `sync/staging.py` / `hashing.py` / `upload.py` handle candidate staging, inline hashing, or direct transfer; `sync/verify.py` executes rolling checksums and inconsistency rollbacks; `sync/manifest_sync.py` writes back manifests. See [`../architecture.md`](../architecture.en.md) for the complete package structure.

This design does not alter ledger formats or recovery semantics, nor does it change upload methods. User-visible configuration fields and behaviors are documented in [`../../user/configuration.md`](../../user/configuration.en.md) and [`../../user/daily-use.md`](../../user/daily-use.en.md).

---

## 11. Current Boundaries and Future Directions

Coverage: Linux/Windows real-card fast skip, rolling checksums, full mode, dry-run, `preview` offline classification, cross-card isolation, degeneration rollback, and manifest corruption recovery all have testing and real-device evidence; detailed acceptance criteria can be found in [`../test-plans/`](../test-plans/README.en.md) and [`../roadmap.md`](../roadmap.en.md).

Remaining areas to evaluate: specialized strategies for RAW or fixed-size formats; finer-grained phase timing and long-term performance baselines; future multi-machine shared manifest scenarios will require reassessment of the trade-offs between mtime and fast fingerprints.

Known hard boundaries: When new and historical files have identical paths, sizes, mtime, and media times, pure metadata schemes cannot distinguish them; on case-sensitive file systems, files differing only in path case are excluded from L0 and rehashed; when local manifest/cache private permissions are compromised or an attacker already holds current user privileges, local trust assumptions no longer hold. In such scenarios, reliance must be placed on forced full scans, rolling checksums, or future stronger content fingerprints.
