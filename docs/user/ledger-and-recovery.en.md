# Ledger, Cache and Recovery

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-19

This page explains how NAS PhotoSync decides whether a photo "has already been
processed", and how to delete, restore, reconcile, audit and schedule
maintenance. The complete data model is designed in
[`../dev/design/ledger-design.md`](../dev/design/ledger-design.md)
(Chinese).

---

## 1. Three things to remember

1. **the ledger on the NAS is the only source of truth**: it records whether each
   content hash has been processed;
2. **the local SQLite database and the card manifest are only caches**: they can
   be deleted and rebuilt, and never hold the truth;
3. **deleting photos on the NAS does not cause them to be re-uploaded**: the
   ledger events remain; re-uploading requires an explicit `restore`.

---

## 2. Where the data lives

| Data | Default location | Purpose | Safe to delete? |
|---|---|---|---|
| NAS ledger | `destination.ledger_root` for remote backends (default `/volume1/.nas-photosync/ledger`); `destination.local.ledger_dir` for `local` | The only truth about "processed" | Not casually |
| Local ledger mirror | `~/.local/share/nas-photosync/ledger` | Local copy of the NAS ledger | Can be pulled again |
| outbox | `~/.local/share/nas-photosync/outbox` | Events not yet pushed to the NAS | **Do not delete** |
| SQLite cache | `~/.local/share/nas-photosync/cache.db` | Speeds up queries, stores state | Can be deleted and rebuilt |
| Card manifest | `manifest.db` next to `cache.db` | Local manifest for fast skip | Can be deleted; next run hashes everything |
| Photos | `destination.photos_root` | The photo content itself; `photos.layout` selects flat or `YYYY-MM` folders | Managed by the user |

The ledger identifies photos/videos by content hash and records the capture
time and time zone; GPS coordinates are used in memory only and never written
to the ledger or logs. Ledger locations are paths relative to
`destination.photos_root`; with `photos.layout: monthly` they include a
`YYYY-MM/` prefix, while old flat paths remain valid.

---

## 3. Ledger semantics

| State | Meaning | Uploaded on the next sync? |
|---|---|---|
| `processed` | Uploaded, adopted or ignored | No |
| `forgotten` | The user explicitly asked to process it again | Yes |
| `ignored` | The user explicitly ignored it | No |

The ledger is append-only: restoring does not delete the old event but appends a
`forgotten` event.

### 3.1 Verification, corruption and outbox safety

- Every ledger segment has a `.sha256` sidecar; strict pulls such as
  `verify-card` **always** verify sidecars and ignore
  `ledger.verify_segments: false`. Normal pulls explicitly report and skip
  segments with missing, malformed or mismatched checksums instead of silently
  continuing;
- Before replaying the local ledger mirror, the recorded SQLite digest and the
  local `.sha256` sidecar are verified; mismatched segments are not applied,
  `ledger pull` tries to re-download them from the NAS, and `rebuild` skips and
  reports them. Legacy mirror segments with neither digest nor sidecar are
  replayed with a warning and then get their digest recorded;
- Ledger events are strictly validated for field types, numeric ranges and
  paths (rejecting `..`, absolute paths, backslashes, control characters,
  ...). Corrupted or malicious events no longer crash the local cache: normal
  mode skips them with per-line and summary warnings while strict mode fails;
- Outbox segments are written to a same-directory temporary file, fsynced and
  atomically replaced; `flush_outbox` strictly parses the whole segment before
  pushing. Truncated or invalid segments stay in the outbox with an error and
  are never applied, pushed, moved out or used to overwrite an existing NAS
  segment with the same name;
- Each host only writes its own `ledger/<host_id>/` directory. If multiple
  hosts do not trust each other, configure separate NAS accounts/ACLs so each
  host can only write its own `<host_id>/` directory;
- Local mirror segments and sidecars preserve original newlines on read/write,
  and Windows no longer converts LF to CRLF; `flush_outbox` rejects symlinked
  or escaping outbox segments before reading/applying them, and `append`
  revalidates the serialized JSONL before pushing;
- On POSIX, state, local mirror, outbox and journal directories are initialized
  as `0700`, while SQLite/WAL/SHM, manifests, `host_id`, ledger
  segments/sidecars, outbox, journal and the lock file are `0600`; temporary
  files use random names/`O_EXCL`/`O_NOFOLLOW`, symlink segments are skipped
  during pulls, rebuilds and `ledger export`, and preset symlinks are never
  written through; if `cache.db`/WAL/SHM or its parent directory has insecure
  permissions or ownership at startup, the local cache is immediately cleared
  and a persistent untrusted marker is written; sync and online full
  verification rebuild it from the strict remote ledger and only a successful
  strict rebuild clears the marker. That run does not use untrusted local
  `processed` rows to skip uploads and does not write manifest verification
  markers;
- Per-hash state revision `rev` is capped at 1,000,000: once the limit is
  reached, `restore` / `ignore` or sync report an explicit error and either
  skip safely or return 1 instead of writing an invalid event;
- **Legacy ledger compatibility boundary**: events written before SEC-01 whose
  `name`/`src` contain a colon, backslash, control character, `..` or an
  absolute path are rejected by the new schema: normal replay warns and skips
  them, while strict pulls and `verify-card` report incomplete. Review them
  manually if needed and use `audit --hash --adopt` to re-register existing
  photos.

**Trust boundary**: these checks detect transport/storage corruption,
truncation, partial writes, accidental single-file changes and path forgery,
but the co-located `.sha256` sidecar and segment can be replaced together by
anyone with ledger write access. A compromised NAS or ledger writer can forge
valid events, sidecars and photo files; therefore neither the ledger nor
`verify-card` provides a trusted backup proof against a compromised NAS. Keep
an independent trusted copy or NAS-side snapshots for important photos.

---

## 4. Deleting NAS photos does not re-upload them

This is a core design behavior:

- you delete a bad shot in the NAS photo app;
- the file disappears from the photo directory, but the `uploaded` event remains
  in the ledger;
- the next time you insert that SD card, NAS PhotoSync sees the content hash as
  `processed` and skips the upload.

`reconcile` marks the file as `missing`, but that is reporting only and does not
change the upload decision.

If you really want it uploaded again:

```bash
nasphotosync restore <hash>
```

Restore every `missing` photo in one batch:

```bash
nasphotosync restore --missing --yes
```

---

## 5. Common commands

### Check status

```bash
nasphotosync status
```

It first pushes the outbox and pulls the NAS ledger, then shows:

| Field | Meaning |
|---|---|
| `total` | Total number of contents in the ledger |
| `processed` | Processed |
| `forgotten` | Restored, so re-upload is allowed |
| `present` | Known locations currently present |
| `missing` | Known locations currently absent |
| `unknown_presence` | Not yet reconciled |

### Pull the ledger

```bash
nasphotosync ledger pull
nasphotosync ledger pull --force    # Re-download every remote segment to repair the local mirror
```

### Initialize the ledger from existing NAS photos

```bash
nasphotosync ledger import --from-nas
```

Scans the NAS photo directory and emits `adopted` events for existing files. This
is the right tool when taking over an existing photo library for the first time.
`local` hashes in-process and invokes the local `exiftool` with an argv list (no
shell, `--` before the path); SFTP uses the remote shell for `sha256sum` and
`exiftool` (absolute POSIX paths and `--`); `backend: webdav` streams each
candidate file to a local temporary file and computes the hash and metadata on
the client, so it needs enough download bandwidth and local temporary disk space
for the largest single file.

### Rebuild the local cache

```bash
nasphotosync rebuild
```

Replays the local ledger mirror to rebuild SQLite, then tries to pull the latest
remote segments and verify the NAS files. The local replay runs even when the
remote is unreachable.

### Reconcile directories

```bash
nasphotosync reconcile
```

Scans the NAS directory and refreshes `present` / `missing`. It only lists
directories and never reads file contents, which makes it suitable for a daily
run.

### Full-hash audit

```bash
nasphotosync audit --hash
nasphotosync audit --hash --adopt
```

Verifies SHA-256 for every remote photo (`local`/SFTP compute it on the target
side; WebDAV streams the file to the client) and checks for:

- missing: in the ledger but not on the NAS;
- changed content: a same-named file whose content differs from the ledger;
- unregistered: on the NAS but not in the ledger.

`--adopt` brings unregistered files into the ledger. Under WebDAV it is combined
with `--hash` into one streaming pass: each candidate file is downloaded once
(temporary disk space must hold the largest single file); only unregistered
files are additionally parsed for metadata.

### Verify that a card is backed up (`verify-card`)

```bash
nasphotosync verify-card
nasphotosync verify-card --json
```

`verify-card` answers "is this card safe to format?" from the card side: by
default it hashes every supported media file in the sync scope and returns
`safe` only when all of them are proven processed, present on the NAS with the
same size. `--quick` and `--offline` provide limited results and never return
`safe`.

It never writes the card, appends to the ledger, updates `present`, uploads or
formats; `present` is still maintained by `reconcile`. By default it computes a
full SHA-256 of the card contents, but on the NAS side it performs only
**remote size confirmation** (location exists and size matches); it does not
download NAS content or recompute hashes (**no content hash confirmation**).
Online results carry the `remote_content_not_hashed` warning and JSON
`remote.content_hashed` is `false`. Neither `--quick` nor online mode downloads
all content for verification, and `--quick` degrades to unverified when the
manifest permissions/ownership are abnormal or `verified_ts` is invalid/stale.
A compromised NAS can forge both the ledger and files, so `safe` is not an
independent trusted backup proof. See [`commands.md`](commands.md) section 17
for the full verdict, options, JSON fields and exit codes.

### Export the local ledger

```bash
nasphotosync ledger export --out ~/nas-photosync-ledger.jsonl
```

Merges all local segments into one file for backup or analysis. The exported
file is written atomically with mode `0600`; symlink segments are skipped.

---

## 6. Scheduled maintenance (Linux)

systemd-based distributions such as Ubuntu and Debian can install two timers:

| Timer | Schedule | Purpose |
|---|---|---|
| `nas-photosync-reconcile.timer` | Daily at 03:00 | Scans the NAS directory and refreshes `present` |
| `nas-photosync-audit.timer` | Mondays at 04:00 | Computes a full SHA-256 (WebDAV streams files to the client) |

Install (PyPI users should prefer the `system` command; source checkouts can
also use `sudo scripts/install-timers.sh`):

```bash
sudo "$(command -v nasphotosync)" system install-timers
```

Inspect:

```bash
systemctl list-timers --all 'nas-photosync-*'
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

Trigger manually:

```bash
sudo systemctl start nas-photosync-reconcile.service
sudo systemctl start nas-photosync-audit.service
```

Uninstall (never deletes the ledger, photos, cache or logs):

```bash
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Scheduled jobs and insert-triggered syncs share the same local operation lock:

- a sync fails fast while a maintenance job is running;
- a maintenance job waits for a running sync to finish;
- when the machine was off at the scheduled time, `Persistent=true` catches up
  after the next boot.

---

## 7. The local cache is corrupt or lost

The SQLite cache and the card manifest can be deleted safely and rebuilt:

```bash
# First make sure no sync is running (status only reads state)
nasphotosync status

# Delete the cache (example; use the paths from your configuration)
rm ~/.local/share/nas-photosync/cache.db
rm ~/.local/share/nas-photosync/manifest.db

# Pull again and rebuild
nasphotosync ledger pull
nasphotosync rebuild
```

Result:

- already uploaded photos are not uploaded again;
- the next card insert hashes everything once because the manifest is empty;
- `present` states are only refreshed by another `reconcile`.

Do not delete `outbox_dir` unless you are sure it holds no unpushed ledger
events.

---

## 8. What if the ledger is lost?

If the NAS ledger directory is deleted by mistake, it can only be rebuilt from
the photos that are **still present** on the NAS:

```bash
nasphotosync ledger import --from-nas
```

This emits `adopted` events for the existing photos. Photos that were already
deleted have no file to scan, so their history cannot be recovered; if those
photos still exist on the SD card, the next sync treats them as new and uploads
them again. This is the one hard boundary of the ledger design. `backend: webdav`
can run this command too, but streams each existing photo to a local temporary
file to compute its hash and metadata, so it needs enough bandwidth and local
temporary disk space.

Therefore:

- never put the ledger directory on temporary storage;
- back up the NAS ledger directory (`destination.ledger_root` or `destination.local.ledger_dir`) regularly;
- keep the ledger directory separate from the photo directory to avoid deleting
  it by mistake.

---

## 9. Multiple computers

`ledger.host_id` is generated automatically by default and records where events
come from. When several computers share one NAS ledger:

- leave `host_id` empty so each machine generates its own identity; if set
  explicitly, use only 1–64 letters, digits, `.`, `_` and `-`, and never `.` or
  `..` (invalid configuration is rejected); an invalid existing `host_id` file
  is reported with a warning and regenerated, and local mirror, outbox and
  journal directories for the old identifier are not migrated or deleted
  automatically (review or clean them manually based on the warning);
- every machine pulls the same ledger, so once a photo is uploaded and recorded
  in the ledger by one machine, another machine will not upload it again;
- the current version has no cross-host lock: several computers sharing one NAS
  may sync different cards at the same time; if they process identical content
  concurrently, it may be transferred twice and produce an extra ledger event.
  A card moved to another machine before the previous machine's ledger update
  reaches the NAS may also be processed again. These cases only cost extra
  reading and transfer time; they do not cause data loss;
- concurrent writes never overwrite an existing final file and never record one
  machine's content under another machine's hash; with matching configuration,
  identical content reuses the existing file, and remote temporary files are
  isolated by host and run;
- if two machines generate the same target name with different content, the
  later upload uses a new file name with a content-hash suffix.

---

## 10. Safe-operation checklist

- [ ] Never delete the NAS ledger directory;
- [ ] Never delete the local `outbox`;
- [ ] Stop syncing before deleting the cache;
- [ ] Restore photos with `restore`, never by deleting the ledger;
- [ ] Back up the NAS ledger regularly;
- [ ] Back up the old ledger before changing `destination.ledger_root` / `destination.local.ledger_dir`;
- [ ] Before a full audit or a batch restore, confirm NAS space and network
      stability.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
