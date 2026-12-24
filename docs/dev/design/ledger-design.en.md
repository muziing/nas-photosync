# NAS PhotoSync Ledger and Recovery Design

> Document type: Functional design / Data model
> Status: Implemented
> Last updated: 2026-12-24
> Scope: NAS-side ledgers, local caches, deletion semantics, reconstruction/auditing, multi-machine scaling
> Audience: Maintainers, contributors, and developers who need to understand ledger invariants and recovery semantics
>
> Related documentation:
> [`fast-skip-design.md`](fast-skip-design.en.md) (fast skip and local manifests),
> [`upload-safety-design.md`](upload-safety-design.en.md) (upload security and non-overwrite),
> [`verify-card-design.md`](verify-card-design.en.md) (read-only backup verification),
> [`../security-hardening.md`](../security-hardening.en.md) (security baseline),
> [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.en.md) (user-side ledger and recovery operations),
> [`../../user/commands.md`](../../user/commands.en.md) (commands and exit codes)

---

## 0. Quick Overview

**In a nutshell**: Photo files are stored in the NAS photo directory; on the NAS, only append-only ledger records track whether "each content hash has been processed"; the local SQLite is merely a deletable, rebuildable cache. Deleting photos from the NAS does not delete ledger events, so retransmission will not occur; when retransmission is required, `restore` must be explicitly executed.

- **Issues**: Repeated card insertion does not trigger retransmission, deleted photos do not flow back, local cache corruption or device changes allow reconstruction, multiple devices share the "processed" status, and GPS data is not saved in the ledger.
- **Core Model**: Idempotent ledger (append-only on NAS, sole source of truth), current state of the photo directory (updated with each scan), and history & metadata (fields attached to events) are kept separate; Status is limited to `processed` and `forgotten`.
- **Data Path**: SD card → SHA-256 → comparison with local `processed` set → upload photos to NAS photo directory → append event to ledger → update cache; Events are first written to the local outbox and then pushed to `ledger/<host_id>/`; the local mirror is merely a copy of already-pushed segments.
- **Recovery Boundaries**: Deleting photos from the NAS does not delete ledger events; after losing the ledger, recovery is only possible from existing NAS photos, and records of deleted photos cannot be recovered; multiple devices write independently without cross-host concurrency coordination, and `claim` remains unimplemented.
- **Implementation and Acceptance**: `ledger/client.py`, `storage/ledger_store.py`, `core/events.py`, `sync/import_nas.py`, `sync/remote_scan.py`; testing and real-device acceptance are detailed in [`../testing.md`](../testing.en.md), [`../test-plans/`](../test-plans/README.en.md) and [`../security-hardening.md`](../security-hardening.en.md).

---

## 1. Problems to Be Solved

### 1.1 Preventing Duplicate Uploads

The same SD card may be inserted repeatedly. Determining whether "this photo has already been uploaded" cannot rely solely on filename: filenames may duplicate, photos may be renamed on the NAS, and identical content may appear under different filenames. Therefore, NAS PhotoSync uses the SHA-256 hash of the file content as the photo's identity.

### 1.2 No Retransmission After Deleting Unwanted Photos

When a user deletes an unwanted photo in the NAS photo app, the file disappears from the photo directory, but the original file remains on the SD card. During the next card insertion, reupload should not occur simply because "the file cannot be found on the NAS."

### 1.3 Local Database Can Be Rebuilt After Corruption

The local SQLite is merely a cache to accelerate queries. It may become corrupted, accidentally deleted, or absent after switching computers. Rebuilding the cache must not cause previously uploaded photos to be uploaded again.

### 1.4 Multiple Computers Should Not Operate Independently

When multiple computers run NAS PhotoSync, each computer should know which photos have already been processed by other computers, rather than relying solely on its own local database.

### 1.5 Do Not Store GPS in the Ledger

The ledger is a plaintext, append-only file that is replicated across multiple locations. The location data of photos is sensitive information and should not be permanently stored in the ledger due to the synchronization feature.

### 1.6 Design Goals and Non-Goals

Goals: Whether a photo has been processed is an independent, long-term historical fact; the NAS ledger is the single source of truth shared across machines; the local cache can be deleted at any time and rebuilt from the ledger; deleting photos on the NAS will not automatically trigger retransmission; explicit restore and explicit ignore are supported; directory reconciliation and full-content verification of NAS photos are possible; the NAS does not need to run Python, only requiring SSH, accessible WebDAV services, or a writable mount directory.

Non-Goals: Not responsible for snapshots or offsite backups of photo datasets; does not perform reverse synchronization from NAS to local; currently does not manage multiple photo root directories; does not store GPS or map data in the ledger; does not provide a web interface on the NAS side.

---

## 2. Core Model

### 2.1 Three Responsibilities Must Be Separated

A straightforward but problematic approach would be to put all three tasks into a single `photos` table in the local SQLite:

| Responsibility | Content | Can Be Rebuilt From Other Data | Requirements |
|---|---|---|---|
| **Idempotent Ledger** | Whether this content hash has been processed | No | Long-term storage, cross-machine sharing, append-only |
| **Current State of the Photo Directory** | What files are currently on the NAS | can | be obtained by scanning the directory each time |
| **History and Metadata** | Upload time, original filename, EXIF | some can | facilitate querying but are not the basis for decision-making |

If these three are mixed together, the fact that something has been "processed" will be lost if the local database is corrupted; if a rebuild uses "scanning the NAS directory" to restore, discarded photos already deleted from the NAS will not be in the directory, resulting in retransmission the next time a card is inserted. Therefore, they are separated: the ledger is an append-only JSONL segment on the NAS, representing the sole truth about what has been "processed"; the current directory state is obtained by on-site scanning every `reconcile` / `audit`, and is not stored long-term; history and metadata are recorded as ancillary fields of ledger events. The photo files themselves remain the true source of content on the NAS, with the ledger only answering whether "this content has been processed."

### 2.2 Core Invariants

> **"Processed" is a historical fact and cannot be inferred from the current state of the NAS directory.**

This invariant directly determines two things: deleting photos from the NAS does not delete ledger events, so when a card is inserted, seeing that hash still returns `processed`, allowing it to be skipped; after the ledger is lost, only "existing photos" can be recovered, not records of deleted photos—this is the sole hard boundary of this scheme.

### 2.3 Photo Bytes Are Synchronized Only in One Direction

SD Card → NAS: Upload, one-way. NAS → Local: Only synchronize the ledger and index; do not download photos back. If in the future you need to sync NAS photos back to multiple computers, use tools like Syncthing or rsync instead of including them in NAS PhotoSync.

### 2.4 Terminology

| Terminology | Meaning |
|---|---|
| Content Hash | SHA-256 of the file bytes, 64-bit lowercase hexadecimal |
| Processed (`processed`) | This hash has been uploaded, accepted, or ignored by the user and will not be uploaded again |
| Forgotten (`forgotten`) | The user explicitly requests reprocessing; upload is allowed on the next sync |
| Location | The filename under which a given hash appeared in the photo root directory |
| Segment | An append-only JSONL file containing several ledger events |
| outbox | A segment that has not yet been successfully pushed to the NAS locally |
| Local Mirror | A local copy of a segment that has been pushed to the NAS |
| `present` | Reconciliation Result: Whether the known location currently exists on the NAS, for reporting purposes only |

---

## 3. Overall Architecture and Data Flow

Responsibilities of ledger-related modules: `ledger/client.py` handles segment pulling, pushing, outbox retries, and local mirroring; `storage/ledger_store.py` is a deletable, rebuildable SQLite cache; `core/events.py` defines the event model and strict validation; `sync/import_nas.py` and `sync/remote_scan.py` generate ledgers from existing photos on the NAS; `target/` provides a unified backend contract. See [`../architecture.md`](../architecture.en.md) for the complete package structure and dependency directions.

The core data flow for a single upload:

```text
SD card file
  → SHA-256 (content address)
  → Compare with local processed set
  → New photos
  → EXIF/container timestamp + time zone
  → Deterministic remote filename
  → Upload to NAS photo directory
  → Append uploaded event to ledger
  → Local cache update
```

Ledger synchronization and photo upload are two independent access paths: photos are written to the photo root via the current `TargetBackend`; the ledger is written to the ledger root through the same backend, and the photo app does not index the ledger directory. Storage responsibility relationships:

```text
SD card (read-only)
  └─Scan/Hash──► Sync pipeline ──Upload/Verify──► NAS photo directory
                       │                          ▲
                       ├─ Append events → outbox ──Push─┼──► NAS ledger root (append-only segment, single source of truth)
                       ├─ Local mirror / SQLite cache ─┘ (can be deleted and rebuilt, used only for acceleration)
                       └─ Card manifest (L0 fast skip, requires cross-validation with ledger processed)
```

The target-side dependencies vary depending on the backend:

| Scenario | Dependency |
|---|---|
| `backend: local` | No SSH commands required; photos and the ledger directory are readable and writable on the local machine |
| SFTP performs normal synchronization | Remote `ssh`, `sftp`, `find`, `mkdir`, `cat`, `mv` |
| SFTP `reconcile` / `audit --hash` | `find`, `sha256sum`; optional `nice`, `ionice` |
| SFTP `ledger import --from-nas` / `audit --hash --adopt` | Additional requirement for `exiftool` |
| `backend: webdav` | Accessible NAS WebDAV service and client; optional dependency `httpx`; no remote shell, auditing/importing/adoption via streaming download with hash calculation and metadata parsing performed on the client side |

SFTP's `list_files` uses NUL-delimited output, thus requiring GNU find; both the ledger directory and the photo directory must be readable and writable by the user executing SSH. WebDAV lists directories recursively via `PROPFIND Depth: 1`, and ledger segments use temporary files `PUT` + `MOVE Overwrite: T` for atomic replacement. See [`backend-architecture.md`](backend-architecture.en.md) for differences in backend capabilities.

---

## 4. Storage Layout

### 4.1 NAS

```text
/volume1/
├── .nas-photosync/                         # Ledger root, located outside the photo directory
│   └── ledger/
│       ├── host-a/
│       │   ├── 20261205T100552Z-3f9a2c1b.jsonl
│       │   └── 20261205T100552Z-3f9a2c1b.jsonl.sha256
│       └── host-b/
│           └── ...
└── Photos/
    ├── 20261201_171230_000_DSC_1607.JPG         # flat layout
    └── 2026-12/                                 # monthly layout
        └── 20261201_171230_000_DSC_1607.JPG
```

Rules: The ledger is placed outside the directory managed by the photo application; `photos.layout` determines whether to use a flat or monthly directory structure, and both layouts allow coexistence; each host writes only its own `ledger/<host_id>/`, merging all host directories during reading; once a segment file is successfully pushed, it is never modified again; each segment includes a `.sha256` sidecar; the maximum size of a single segment is controlled by `ledger.segment_max_events`; recommended permissions for the ledger directory are `700`, owned by the user executing the sync.

### 4.2 Local

```text
~/.local/share/nas-photosync/
├── cache.db                 # Ledger SQLite cache, which can be deleted and rebuilt
├── manifest.db              # Card manifest SQLite, default in the same directory as cache.db
├── ledger/                  # Local mirror of pushed segments
├── outbox/                  # Segments not yet successfully pushed to NAS
├── journal/                 # Upload batch journal (auxiliary Status)
├── host_id                  # Local stable ID
├── nas-photosync.lock       # Local operation lock
└── logs/                    # Logs (actual path determined by configuration)
```

The status directory, SQLite/manifest, ledger mirror, outbox, journal, and lock paths are derived from or overridden by `state.*`; the log path is controlled by `logging.file`; the backend target directory for `local` is controlled by `destination.local.*` and does not change with `state.dir`. The local mirror is not decorative: when NAS is temporarily unavailable, it can sustain `rebuild` and partial auditing, and also serves as a second copy of the ledger.

Local sensitive file permissions, `O_NOFOLLOW`, atomic writes, and symbolic link protection are uniformly provided by `core/fsutil.py`; see [`../security-hardening.md`](../security-hardening.en.md) SEC-06 for the security baseline. `host_id` is first generated when the configuration is empty, formatted as `<hostname>-<8random hex digits>`, and written to `host_id` for subsequent reuse; it must satisfy `[A-Za-z0-9._-]{1,64}` and not be `.`/`..`. An explicit illegal value in the configuration results in an error; an illegal/empty/unreadable local file triggers an alert and re-generation. Re-generation switches to a new directory, and the old identifier's corresponding local mirror, outbox, and journal are neither automatically migrated nor deleted.

### 4.3 Segment naming and atomic writing

Segment filenames take the form `<UTCtimestamp>-<random suffix>.jsonl`. The local outbox generation process:

```text
Generate complete JSONL content
  → Create a random temporary file (0600) in the same outbox directory
  → Write and flush + fsync
  → Atomically replace with <name>.jsonl
  → Do best-effort fsync on directory entries
```

If any step fails, temporary files are cleaned up and the target segment is retained or not created, leaving no truncated `*.jsonl`. `append` When writing outbox fails, these events will not be applied to the local cache.

Push/evict outbox process:

```text
flush_outbox reads outbox/<host_id>/<name>.jsonl
  → Strict full-segment parsing: non-empty, trailing newline, JSON line by line + event schema validation
  → Failure: logs ERROR, keeps the segment in outbox, does not apply, push, or evict
  → Success: applies to local cache
  → Writes remote temporary file via destination backend
  → Atomically renames to <name>.jsonl
  → If verify_segments=true, writes <name>.jsonl.sha256
  → Moves into local mirror ledger/<host_id>
  → Records ledger_segments (including sha256) and writes to local sidecar
  → Deletes outbox files
```

The reader only matches `*.jsonl`, so temporary files are not treated as complete segments. Segments are first written to temporary files then renamed to avoid reading partial segments. Local mirror pull/strict pull writes use the same directory random temporary files + `fsync` + atomic replacement as the sidecar. `ledger export` Streams line-by-line and writes atomically with private permissions, skipping symbolic link segments. `flush_outbox` strict parsing is performed before cache application and remote push, ensuring truncated segments are neither consumed nor overwrite remote segments of the same name.

Local mirror writes maintain both `ledger_segments.sha256` and the sidecar in the same directory; if the old mirror lacks either, it replays via compatible paths and logs warnings, adding summaries afterward, but rejects replay if summary/sidecar exist and are inconsistent. Unified `newline=""` is used for local mirror segment/sidecar read/write; Windows writes keep LF, and summaries match actual disk bytes; validates candidate summaries against original bytes, LF normalization, and CRLF forms to accommodate old Windows mirrors or remote sidecars with differing line endings.

### 4.4 Path Validation and Trust Boundaries

Remote ledger lists are considered untrusted input, and local mirrors and outbox also follow defense-in-depth containment constraints:

- `LedgerClient` enforces unified ledger segment relative path validation, accepting only normalized POSIX relative paths of the form `<host_id>/<segment>.jsonl`; absolute paths, empty segments, `.`, `..`, NUL/control characters/ surrogates, backslashes, extra levels, and non-`.jsonl` suffixes are rejected; segment names must also be ≤255 UTF-8 bytes and comply with cross-platform filename rules.
- Ordinary `pull` log ERRORs for invalid entries and skip them; strict pull fails outright. After concatenating local mirror, temporary files, and outbox paths, an inclusive check is performed: out-of-bounds symbolic links or paths will not be written, overwritten, or moved.
- SFTP `list_files` uses NUL-delimited output and parses strictly, rejecting incomplete structures, absolute paths, `..`, backslashes, control characters, surrogates/illegitimate bytes, or `U+FFFD` entries; WebDAV and local backend listing results are similarly validated by the ledger client.
- Directory enumeration of local mirrors, outboxes, and journals skips symbolic link directories/files and non-regular files; segments and sidecars are uniformly read via secure regular file open primitives.

This boundary only prevents path traversal and out-of-bounds writes/moves; it does not guarantee content integrity. Permission/owner/schema anomalies in the local SQLite cache trigger isolated reconstruction and persistence of untrusted flags, cleared only after successful strict pull/reconstruction and schema review; see [`../security-hardening.md`](../security-hardening.en.md) SEC-05/SEC-06/SEC-12 for details.

### 4.5 Ledger Integrity and Threat Boundaries

Implemented integrity checks:

- **Strict event schema validation**: Remote/local segments are validated line-by-line per Section 5.2; event objects are re-validated before writing to SQLite. Non-strict mode skips illegal lines and aggregates warnings; strict mode results in failure.
- **Remote segment validation**: Strict pull always requires and validates `.sha256` sidecars; even if configured with `ledger.verify_segments: false`, this switch is ignored and an alert (fail-closed) is logged. Ordinary pull validates sidecars when the switch is true; missing, malformed, or inconsistent digests log ERRORs, skip the segment, and output a summary.
- **Local mirror replay**: Reuses pre-existing digest records and same-directory sidecars before local segment validation; inconsistencies trigger skipping and attempts to re-download validation from remote; `rebuild` prevents bad segments from entering the cache.
- **Outbox atomicity and strict consumption**: Segments containing truncated or illegal events remain in the outbox; they are neither applied, pushed, nor removed.
- **Local write isolation**: Only push paths belonging to the local `ledger.host_id` subdirectory are allowed; writes to other host directories are denied.
- **Resource limits**: Ledger segments, outboxes, single lines, sidecars, journals, and exports all have size/line-count caps; exceeding limits causes safe failure or skipping without silently truncating and continuing; specific thresholds are outlined in security baseline SEC-10.
- **Revision limit safety failure**: After reaching `MAX_REV`, explicitly throws a revision number limit error, causing the caller to fail safely without constructing out-of-bounds events.

Hash chain/signature/HMAC assessment and decision-making:

| Solution | Defensible | Main Costs/Limitations | Conclusion |
|---|---|---|---|
| Per-host segment hash chain | Segment loss, out-of-order segments, and local tampering are relatively obvious | Breaks compatibility with existing segments; an attacker who can write to a host's directory can rewrite the entire chain; multiple hosts require their own chains and local anchors | Not introduced for now |
| Asymmetric signatures | A host holding the private key produces non-falsifiable events | Requires key generation/distribution/backup/rotation/revocation; old segments are unsigned; shared accounts across multiple hosts still require permission isolation | Future candidate |
| Shared-key HMAC | Detects ledger rewriting without knowing the key | Still requires cross-host key distribution/rotation; old segments cannot be traced; protection weakens when both the same host's key and the ledger can be read | Not introduced for now |
| **Selected Minimal Solution**: Segment sidecar + Local digest/sidecar + Strict mode enforced validation + Per-host directory write isolation | Transmission/storage corruption, truncation, partial writes, unexpected single-file modifications, path forgery, accidental cross-host writes | The same write-permission holder can replace both the in-directory sidecar and the segment; cannot defend against a compromised NAS or an attacker with ledger write permissions | Implemented |

Threat boundary: the ledger directory, sidecars, and photo directory on the NAS are assumed to be maintained by a trusted sync account or administrator. A compromised NAS, a local user or another host with ledger write access can replace segments and sidecars, forge schema-valid events, or even forge photo files. Therefore ledger integrity hardening cannot provide cryptographic proof against a malicious ledger writer; `verify-card` and the ledger can only prove consistency with the ledger and file state on the currently trusted NAS. When multiple hosts do not trust one another, configure a separate account/ACL per host at the NAS or filesystem layer and grant write access only to its corresponding `<host_id>/` directory. The ledger accepts only v2 events; invalid fields, out-of-range values, and unsafe paths are rejected, while V1 compatibility is handled by a one-off migration tool.

---

## 5. Ledger Data Model

### 5.1 Event Types

The ledger only appends events and does not modify history.

| Event | Meaning | With filename | Impact on status |
|---|---|---|---|
| `uploaded` | Local upload successful and confirmed | Yes | `processed` |
| `adopted` | Detected existing photos on NAS; supplementary registration | Yes | `processed` |
| `ignored` | User explicitly chooses not to upload | Optional | `processed` |
| `forgotten` | User explicitly requests "treated as if unprocessed" | No | `forgotten` |

Deleting photos does not require an event. `uploaded` Events themselves serve as records of "processed" items, and the event remains even after the file is deleted. Only `uploaded` and `adopted` add locations to the location table; `ignored`, even with a filename, does not become a "known location."

### 5.2 Event Format

One JSON object per line, for example:

```json
{
  "v": 2,
  "event": "uploaded",
  "hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "algo": "sha256",
  "rev": 1,
  "host": "host-a",
  "ts": "2026-12-05T10:05:52Z",
  "name": "20261201_171230_000_DSC_1607.JPG",
  "size": 7915202,
  "src": "DSC_1607.JPG",
  "captured_local": "2026-12-01T17:12:30",
  "captured_at_utc": "2026-12-01T09:12:30Z",
  "utc_offset_minutes": 480,
  "time_source": "exif",
  "offset_source": "exif_offset",
  "kind": "photo"
}
```

Field descriptions:

| Field | Required | Description and strict validation |
|---|---|---|
| `v` | Yes | Schema version; must be a non-`bool` integer and is currently 2 |
| `event` | Yes | `uploaded` / `adopted` / `ignored` / `forgotten` |
| `hash` | Yes | SHA-256, 64-bit lowercase hexadecimal |
| `algo` | Yes | Currently can only be `sha256` |
| `rev` | Yes | Status version number, non-`bool` integer, range `1..1_000_000` |
| `host` | Yes | Host ID, `[A-Za-z0-9._-]{1,64}` and not `.`/`..` |
| `ts` | Yes | UTC ISO8601 (with zero-offset timezone), ≤64 characters |
| `name` | `uploaded`/`adopted` required; `ignored` optional; `forgotten` prohibited | Canonical relative POSIX path: absolute paths, empty segments, `.`/`..`, `\`, `:`, NUL/control characters/ surrogate pairs are rejected; each segment ≤255 UTF-8 bytes, total length ≤1024 bytes |
| `size` | No | Non-negative integer (excluding `bool`) and ≤ `2^63-1`; `0` valid |
| `src` | No | Original filename basename, ≤255 UTF-8 bytes, separators, `:`, control characters, `.`/`..` are rejected |
| `captured_local` | `uploaded`/`adopted` required | Local naive ISO time used for display and naming; strings with a timezone are rejected |
| `captured_at_utc` | `uploaded`/`adopted` required | Normalized absolute capture instant in UTC |
| `utc_offset_minutes` | `uploaded`/`adopted` required | UTC offset in minutes at capture time, range `-720..840`; must be consistent with the local and UTC times |
| `time_source` | `uploaded`/`adopted` required | `exif` / `container` / `mtime` |
| `offset_source` | `uploaded`/`adopted` required | `exif_offset` / `gps_clock` / `timezonefinder` / `session` / `user_rule` / `default` / `legacy_v1` |
| `kind` | No | `photo` or `video`; defaults to `photo` when omitted |
| `note` | No | Remarks or reasons, ≤512 characters and no control characters |

Deserialization performs no implicit string/integer coercion: type errors, missing required fields, out-of-range values, and unsafe paths are rejected. V2 events no longer store IANA time zone names; old programs reject V2 and new programs explicitly reject V1. During segment replay, non-strict mode skips invalid lines and logs per-line WARNING plus a summary ERROR; strict mode fails on any invalid line or non-UTF-8 segment.

Compatibility boundary: Legacy events written before SEC-01 that contain colons, backslashes, control characters, `..`/absolute paths, or other characters not conforming to the new path rules in `name` or `src` will be rejected by the new schema and fall outside the "existing valid ledger" compatibility range. Normal playback will warn and skip them, while strict fetching/`verify-card` will treat the entire segment as invalid. If historical data must be restored, manually review and correct the ledger first, or use `audit --hash --adopt` to retroactively register existing photos; do not rely on silently accepting dangerous paths.

### 5.3 There are only two Statuses

For upload decisions, there is no need to distinguish between "locally uploaded" and "already present on NAS". All events are merged into two statuses: `processed` (already processed, no longer uploaded) and `forgotten` (explicitly requested for reprocessing by the user, allowed to upload). `uploaded`, `adopted`, `ignored` → `processed`; `forgotten` → `forgotten`; hashes with no records → unprocessed, allowed to upload.

### 5.4 rev Rules

`rev` denotes "status version" and does not increment with every event:

- First write of a new hash: `rev = 1`.
- Multiple location events under the same status can share the same `rev`; only the location count increments.
- When the status changes (`processed` ↔ `forgotten`): `rev =  current maximum rev + 1`.
- During merging, the event with the highest `rev` determines the status.
- If `rev` is the same but statuses differ, dictionary order based on `(ts, host)` prevails, with the later event winning.
- Location information is merged independently: all `uploaded` / `adopted` events' `(hash, name)` entries go into the location table, even if the event is not a final status event.
- The legal range for `rev` is `1..1_000_000`; explicit safe failure occurs upon reaching the upper limit.

This ensures that even when multiple devices have clock skew, the relative order of `forgotten` and `uploaded` will not be reversed due to differing event arrival sequences.

### 5.5 A hash can have multiple locations

Currently, only one photo root is managed. If the same content appears twice under the root directory (e.g., flat old files and monthly new files), the ledger still performs deduplication by hash: `photos` records the status by hash; `photo_locations` records all `(hash, name)` where that hash has appeared, with `name` being the path relative to the photo root directory. When one of the files is deleted, `reconcile` may still mark that hash as `present = 1`, as long as it still exists at the other location.

### 5.6 EXIF Time, Time Zone, and GPS

The ledger describes capture time with three consistency-checked fields, `captured_local`, `utc_offset_minutes`, and `captured_at_utc`, and records the origins of the time and offset in `time_source` and `offset_source`. IANA time zone names exist only in the configured default inference policy and inside the optional Timezone Finder; they are not written to the ledger, so time zone database updates cannot change historical absolute instants.

Offset source priority: explicit EXIF `OffsetTime*` → difference between GPS UTC time and the local clock → Timezone Finder provided by the optional `nas-photosync[timezone]` extra → inheritance within an adjacent same-camera session → configured default `timezone`. When EXIF or container time is unavailable, use file mtime and record `time_source=mtime`; the video container `mvhd` is absolute UTC and is not reinterpreted by time zone inference from other photos.

**V1 → V2 migration.** The project is still in 0.x and keeps no dual V1/V2 reader. The one-off tool `devtools/migrations/migrate_ledger_v1_to_v2.py` (not distributed in release packages; operates on a locally mounted directory) reads a V1 ledger root (and optionally an outbox), verifies segment sidecars, keeps `taken_at` unchanged as `captured_at_utc`, converts `exif_time` to `captured_local`, derives the offset from their difference, and marks `offset_source` as `legacy_v1`. The tool defaults to a dry run; `--apply` keeps a timestamped V1 backup and atomically switches to the V2 directory. The local SQLite cache can be deleted and rebuilt directly.

**GPS coordinates are not recorded.** GPS is used in memory only when inferring the time zone. The ledger is a plaintext, append-only file that is replicated across NAS, local mirrors, multiple machines, and backups; once coordinates are written, they are very difficult to truly delete. Logs likewise do not print precise coordinates.

---

## 6. Local SQLite Cache

### 6.1 Positioning

`cache.db` is merely a deletable, rebuildable cache, not the source of truth. All states can be recovered from the ledger.

### 6.2 Table Structure

```sql
CREATE TABLE ledger_segments (
    path        TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    sha256      TEXT,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE photos (
    hash         TEXT PRIMARY KEY,
    algo         TEXT NOT NULL DEFAULT 'sha256',
    state        TEXT NOT NULL,     -- processed | forgotten
    rev          INTEGER NOT NULL,
    last_event   TEXT NOT NULL,     -- uploaded | adopted | ignored | forgotten
    size         INTEGER,
    src_name     TEXT,
    captured_local     TEXT,
    captured_at_utc    TEXT,
    utc_offset_minutes INTEGER,
    time_source        TEXT,
    offset_source      TEXT,
    kind         TEXT,
    host         TEXT,
    event_ts     TEXT NOT NULL,
    present      INTEGER,           -- 1 / 0 / NULL
    checked_ts   TEXT
);

CREATE TABLE photo_locations (
    hash    TEXT NOT NULL,
    name    TEXT NOT NULL,
    source  TEXT NOT NULL,          -- uploaded | adopted
    PRIMARY KEY (hash, name)
);

CREATE INDEX idx_photos_state ON photos(state);
CREATE INDEX idx_photos_src_size ON photos(src_name, size);
CREATE INDEX idx_locations_name ON photo_locations(name);
```

When a same-version old cache lacks newly added columns, simple local migration fills in the gaps; when V1 time columns (`tz` or `taken_at`) are detected, the old cache is discarded with a notice to rebuild from the V2 ledger; if the database is corrupted, a unified SQLite layer backup is restored. Isolated reconstruction and distrust flags for permission/owner/schema anomalies are covered in security baseline SEC-12.

### 6.3 Hot Path and `present`

Determining whether an upload is needed requires only `SELECT hash FROM photos WHERE state = 'processed'`; the result is loaded into a Python set. `present` indicates whether a known location currently exists, not the ledger state: `1` means at least one known location exists; `0` means all known locations do not exist; `NULL` means there is no location information. It is primarily updated by `reconcile`; after a successful upload, newly written `uploaded` events first set `present` to 1. `present` is used only for reporting and `restore --missing`, and does not participate in determining "whether to upload."

### 6.4 Handling After Cache Corruption

Delete `cache.db` then run `nasphotosync rebuild`. `rebuild` will replay from the local ledger mirror and forcibly pull remote segments when accessible via NAS, scanning the photo directory to update `present`.

---

## 7. Complete Workflow for a Single Card Insertion

```text
1. The CLI obtains a local operation lock (sync is non-blocking; udev lock conflicts are gracefully skipped, returning 0)
2. Read configuration, parse mount points/candidate volumes, and locally identify the camera card (do not access NAS for non-camera cards)
3. Scan the DCIM media list; return NO_PHOTOS directly for empty cards (still follows the unified exit)
4. Check the target-end host key (always passes locally)
5. Flush any leftover outbox from the previous run if not in dry-run mode; pull new segments from the target end and apply them to the local cache
6. Preflight checks for writeability of the target photo directory and backend capabilities
7. Read the card's stability identifier, check for cloned cards, and issue full-hash warnings
8. Classify trusted/candidate (L0/L1/L2); dry-run previews here and returns
9. Roll over and verify a sample of trusted items; if inconsistencies are found, revert the entire card and perform a full hash
10. Temporarily store candidates in the local cache and compute SHA-256 inline (or compute on the card in direct-transfer mode)
11. Filter out processed/duplicate content, read media timestamps, and resolve capture-time offsets
12. Generate deterministic remote filenames, upload to the NAS photo directory, and verify
13. Generate an uploaded event for each photo that truly succeeds
14. Write to the local outbox → Apply cache → Push to NAS → Move into local mirror
15. At the unified exit, close the cache/list and attempt unmounting via source.eject (non-dry-run)
```

Order guarantees: Local identification and scanning precede NAS access; pulling the ledger precedes determining new photos; uploading and verification success precede writing the ledger; writing the local outbox precedes pushing to NAS. If a crash occurs after successful upload but before the event is written, the same photo will be re-uploaded next time; deterministic filenames, temporary files, and non-overwriting renames ensure idempotency of repeated uploads. `sync/watch --dry-run` is an online read-only dry run that does not push outbox, create remote directories, hash, upload, write lists, or unmount; complete offline preview is provided by `preview`.

Lock behavior: `sync` uses non-blocking locks; udev conflicts are gracefully skipped, while manual conflicts result in failure; `watch` holds no lock during idle periods and is non-blocking during synchronization phases; most maintenance/diagnostic commands block and wait; `ledger export`, `config`, `doctor`, `inspect`, `system` do not hold locks. The kernel automatically releases locks when the process exits or crashes. Secure opening of lock files and tightened permissions are documented in security baseline SEC-06.

Idempotency: The remote filename is determined by "capture time + original filename"; a counter is used for inserting multiple files with the same name within the same millisecond; uploads first write to a temporary file and are moved to the final name after verification; only transmission results that pass verification generate `uploaded` events; if the final name already exists, it is not overwritten—content is reused if identical, otherwise a candidate name with a hash suffix is used; ledger events are merged according to `(rev, ts, host)`, ensuring safe repeated application/repeated push.

Unmount behavior: The unified exit attempts unmounting via `source.eject` when a camera card is detected and dry-run is false, including empty cards, no new photos, and successful uploads; no unmounting occurs under `never` or `--no-eject`; Windows performs no operation; upon unmount failure, only WARNING is logged without altering synchronization results or the exit code.

---

## 8. Delete, Ignore, Restore

### 8.1 Deleting discarded photos in the NAS photo app

After the photo app deletes a file, the file disappears from the directory; the next `reconcile` marks the corresponding location as non-existent (`present=0`), but `photos.state` remains `processed` and will still be skipped on the next card insertion. No "delete event" is needed, nor is it necessary to synchronize deletions to other machines; other machines pulling the ledger see `processed` and similarly skip it.

### 8.2 reconcile determination

`reconcile` scans only filenames, not contents: scanning the photo root yields the current set of relative paths; if any known location exists → `present=1`; if all known locations are absent → `present=0`; if there are no locations at all → `present=NULL`. It only updates `present`, leaving `state` unchanged.

### 8.3 Explicit restore and ignore

`restore <hash>` appends a `forgotten` event (with an incremented status version), allowing upload on the next card insertion; upon successful upload, a `uploaded` event is appended. Batch restoring `present=0` photos uses `restore --missing --yes` and must include `--yes` to prevent accidental operations. Writing `ignore <hash>` or `ignore --path FILE` generates a `ignored` event with status `processed` and prevents future uploads; when `--path` is present, SHA-256 is calculated locally and the filename is written into the event's `name` field, but ignored photos do not become known locations.

| Operation | Does it change status? | Does it allow retransmission? | Typical use case |
|---|---|---|---|
| Deleting files in the NAS photo app | No | No | Delete discarded photos |
| `ignore` | Change to `processed` | No | Explicitly do not want to upload |
| `restore` | Change to `forgotten` | Yes | Want to re-upload after deletion |

See [`../../user/commands.md`](../../user/commands.en.md) and [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.en.md) for user commands, parameters, and exit codes.

---

## 9. Reconstruction, Reconciliation, and Auditing

### 9.1 Costs of Three Operations

| Operation | What to do | Cost | Whether state changes |
|---|---|---|---|
| `rebuild` | Clear local cache and replay local ledger mirror | Seconds-level | No |
| `reconcile` | Scan NAS directory and update `present` | Read-only directory, seconds-level | No |
| `audit --hash` | Verify remote photo SHA-256 | Calculated on the target side for local/SFTP; WebDAV streaming download, depending on bandwidth | No; `--adopt` will append events |

### 9.2 rebuild

`rebuild` Clears the local cache table, scans all `*.jsonl` under the local mirror, and replays events to rebuild the cache; if the NAS is reachable, it forcibly pulls remote segments and scans the photo directory to update `present`. It does not change the ledger status, only rebuilding the local view from the ledger. When the local mirror is incomplete, you can first run `ledger pull --force`.

### 9.3 reconcile

`reconcile` Pulls the ledger from the NAS, lists relative paths under the photo root, compares them with the location table, updates `present`, and reports present/missing counts. It does not read file contents or compute hashes, making it suitable for daily scheduled runs.

### 9.4 audit

Quick audit `audit` pulls the ledger, lists segments, and displays cache status; bad rows are skipped with alerts during replay, and bad segments are skipped due to sidecar verification failure; it does not read photo contents. Full audit `audit --hash` verifies remote photo SHA-256: local/SFTP computes on the target end to avoid pulling photos back to the PC; WebDAV has no server-side hash and streams downloads to the client for computation. Check results: known-location files missing → `missing`; known locations exist but hashes differ → `content changed`; exists on NAS but not in ledger → `unknown`; ledger has it, NAS lacks all locations → content has been deleted (normal, still skipped). Full audit supports media/time/size filtering, does not change status, nor update `present`.

### 9.5 adopt

`audit --hash --adopt` After discovering `unknown` files, it only generates `adopted` events for relative paths determined unregistered by the audit and passing filter conditions, adding unregistered files to the ledger; registered paths will not have duplicate events appended. This operation appends events but does not delete or rewrite existing ones. local/SFTP reuses hashes already computed in the audit phase, parsing metadata and generating events only for unknown paths; local calls its native `exiftool` via argv list, SFTP calls `exiftool` through a remote shell. When WebDAV lacks a remote shell, it merges into a single streaming scan: each candidate file is downloaded only once, all files compute SHA-256, and only unknown paths in the ledger additionally parse metadata and generate adopted events. `ledger import --from-nas` still performs full reconstruction of the photo root, differing semantically from `audit --hash --adopt` which targets only unknown paths. Authentication/permission/network errors abort without writing events; 404 files that disappear independently are skipped with logs recorded; local temporary files are deleted one by one.

### 9.6 Recovery Boundaries After Ledger Loss

`ledger import --from-nas` The ledger can be rebuilt from existing photos on the NAS: scan the photo root, compute SHA-256, read media timestamps, generate `adopted` events, push new segments, and update the local cache. However, it cannot recover records of photos that have already been deleted. Therefore, a copy of the ledger is maintained separately on both the NAS and locally; ZFS snapshots and off-site backups of the photo dataset are managed by the NAS system and fall outside the scope of NAS PhotoSync. If both the NAS and local mirrors are lost simultaneously, only the ledger for "existing photos" can be rebuilt, and deleted photos may be re-uploaded. This is the sole hard boundary of this solution.

---

## 10. Single Photo Root and Multi-Machine Scaling

Currently, only one photo root is managed: `destination.photos_root` is fixed as the sole upload target; multi-root configuration is not introduced; ledger events record only relative paths to the photo root `name`, not `root`. If multiple photo libraries are indeed needed in the future, the `root` field will be added in a future schema version.

Multi-machine formats and directory structures have been reserved: each machine has a stable `host_id`, writing only its own `ledger/<host_id>/`; upon startup, it pulls all host segments and merges them into the local cache; uploads use deterministic filenames, temporary files, and no overwriting or renaming; `rev` merges according to state versions, and when multiple machines concurrently modify the same hash, deterministic merging occurs per `(rev, ts, host)`. The same physical card will not be inserted into two machines simultaneously; typical deployment involves inserting only one card into one machine at a time—after the previous jump's ledger syncs to the NAS, the subsequent jump directly skips processed content. When multiple machines simultaneously sync different cards, or when the same card is swapped before the previous jump's ledger segment has been pushed, identical content may be transmitted repeatedly, generating duplicate events, but never two distinct states; with consistent configurations, identical content reuses existing final files. If two machines use different default time zones, directory layouts, or similar configuration, the same photo may generate different filenames and produce two files with identical content; multi-machine deployments should keep such settings consistent.

`claim` Atomic placeholders are not yet implemented and represent an optional enhancement for the future, intended only to reduce redundant work during multi-machine concurrency, not a prerequisite for data correctness.

---

## 11. CLI, Configuration, and Operations Boundaries

User commands, parameters, and exit codes follow [`../../user/commands.md`](../../user/commands.en.md), [`../../user/daily-use.md`](../../user/daily-use.en.md), and [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.en.md). Configuration fields directly related to ledger semantics include: `destination.photos_root`, `photos.layout`, `destination.ledger_root`, `state.ledger_dir` / `state.outbox_dir`, `ledger.host_id`, `ledger.verify_segments`, `ledger.segment_max_events`, `state.database`, `audit.nice` / `audit.ionice_class`. See [`../../user/configuration.md`](../../user/configuration.en.md) for complete fields, default values, and migration mappings; see [`../development.md`](../development.en.md) for implementation-side loading, merging, derivation, and validation.

Security conventions: SSH host key verification and batch mode must remain enabled; explicit disabling will be rejected; strict validation of `host_id` against remote list paths; private permissions for local data directories; the ledger does not record GPS, and logs do not print coordinates; the ledger directory is placed outside the photo application management directory. See [`../security-hardening.md`](../security-hardening.en.md) for the complete security baseline.

Scheduled maintenance is performed on the machine running NAS PhotoSync; the NAS does not require cron or Python. Default timers: daily `reconcile`, weekly `audit --hash`; using `Persistent=true` with random delays, catching up after missed times to avoid concurrent starts with other tasks. Scheduled tasks and card-insertion syncs share a local operation lock: sync fails quickly when encountering other tasks, while maintenance waits for sync to finish to avoid I/O contention with uploads. Installation, uninstallation, log viewing, and manual triggering are detailed in the user ledger recovery documentation.

---

## 12. Failure Modes and Guarantees

| Failure points | Result |
|---|---|
| Crash before upload | No event; re-upload next time |
| Upload successful, crash before writing event | Re-upload the same file next time; reuse if the final name exists and content is consistent, without overwriting |
| Verification failed after upload | Do not rename or write event; retry next time, unaffected by existing target file |
| Crash after writing outbox and before pushing to NAS | Retain outbox; flush on next startup |
| Push successful, crash before moving into local mirror | Pull this segment from NAS next time; repeated application of events is idempotent |
| NAS temporarily unreachable | Synchronization fails during ledger-pulling phase; do not upload, play failure alert sound |
| A certain segment is corrupted | Error in strict mode with determination of incompleteness; log ERROR/summary and skip in normal mode, no silent consumption |
| outbox segment truncated or contains illegal events | Strict full-segment parsing fails; retain segment in outbox, do not apply, push, remove, or overwrite remote segment with the same name |
| Local mirror digest/sidecar mismatch | Skip this segment and log ERROR; `pull` attempt to re-download the checksum from the remote end, `rebuild` do not write the bad segment to the cache |
| Local mirror missing digest and sidecar (old version) | Log a warning then perform compatible replay, followed by retroactively adding the digest and local sidecar |
| Local cache corruption | Delete `cache.db`, run `rebuild` |
| Local mirror corruption | Run `ledger pull --force` to pull again from NAS |
| Both NAS and local mirrors lost | Can only `ledger import --from-nas` rebuild existing photos; deleted records are lost |
| Photo app renames files | `reconcile` reports missing; `audit --hash` can be identified by content and renamed via `--adopt` |
| Two machines concurrently sync different cards, or the same card is switched between machines before ledger synchronization | Final files are atomic and not overwritten; temporary files are isolated via `host_id` + `run_id`; duplicate transfers may occur and generate duplicate events, but existing files will not be damaged or overwritten |

---

## 13. Summary of Key Design Decisions

- Use SHA-256: Content addressing requires long-term stability and is better suited for deduplication and integrity verification than MD5.
- Ledger on NAS, append-only: The NAS serves as a cross-machine shared point; append-only prevents concurrent writes from overwriting history.
- Local SQLite acts only as cache: The database can be deleted and rebuilt, reducing corruption and migration costs.
- Delete photos without deleting events: "Processed" is a historical fact; deleting files should not trigger retransmission.
- Restoration must be performed explicitly: This avoids automatic retransmission due to accidental deletion or temporary invisibility.
- Single photo root: The current scope is simple and clear; multiple roots are reserved for a future schema version.
- The ledger does not record GPS: The ledger will be replicated and stored long-term, posing a high risk of coordinate leakage.
- Synchronization fails quickly; maintenance tasks wait: This prevents udev task accumulation while ensuring auditing does not contend for I/O with uploads.
- Uploads use temporary files + no overwrite/rename: Interruptions leave no half-written target files, and repeated executions are idempotent without overwriting existing content.
- Photo bytes undergo one-way synchronization only: Reverse synchronization is handled by dedicated tools to avoid feature bloat.
- Do not introduce ledger hash chains, signatures, or HMACs: preserve V2 segments and multi-host writes; a same-directory sidecar cannot defend against an attacker with ledger write access, so the threat boundary is explicitly documented.
- Outbox atomic writes + strict full-segment validation before push: This prevents crashes from leaving truncated segments and avoids silent consumption of bad segments or overwriting existing remote events.
- Strict pull ignores `verify_segments: false`: Verification paths must not bypass integrity checks due to misconfiguration.
- Each host writes only its own `ledger/<host_id>/`: When multiple hosts share a ledger, at least isolate local write targets; untrusted hosts should be further isolated by NAS ACLs.

---

## 14. Testing and Acceptance Entry Point

Automated tests cover event serialization and strict schema, state machines, rev merging, multi-location scenarios, bad rows/bad segments, outbox atomicity and strict consumption, sidecar validation, local mirror replay, cache corruption reconstruction, no retransmission after deletion, restore/ignore/audit/rebuild, lock behavior, and end-to-end simulation of NAS workflows; test stratification and access controls are detailed in [`../testing.md`](../testing.en.md). This document does not maintain test file inventories, test counts, or historical deployment baselines.

Real SD cards and NAS isolated directories have been verified for ledger uploads, no retransmission after deletion, restoration, ignoring, auditing, import/export, reconstruction, and lock behavior; detailed real-device steps and results are available in [`../test-plans/`](../test-plans/README.en.md) and corresponding design documents. Unfinished hardware/environment gaps are listed in [`../roadmap.md`](../roadmap.en.md).
