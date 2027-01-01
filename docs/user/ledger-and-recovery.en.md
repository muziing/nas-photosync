# Ledger, Cache and Recovery

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01

This page explains how NAS PhotoSync decides whether a photo "has already been
processed", and how to delete, restore, reconcile, audit and schedule
maintenance. The complete data model is designed in
[`../dev/design/ledger-design.md`](../dev/design/ledger-design.en.md)
(Chinese). For day-to-day card sync, caching, and fast skip see
[`daily-use.en.md`](daily-use.en.md); this page focuses on safe recovery and
maintenance commands.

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
| NAS ledger | `destination.ledger_root` for remote backends (example/recommended path `/volume1/.nas-photosync/ledger`, configure it yourself); `destination.local.ledger_dir` for `local` | The only truth about "processed" | No — do not delete casually |
| Local ledger mirror | `~/.local/share/nas-photosync/ledger` | Local copy of the NAS ledger | Can be pulled again |
| outbox | `~/.local/share/nas-photosync/outbox` | Events not yet pushed to the NAS | **Do not delete** |
| SQLite cache | `~/.local/share/nas-photosync/cache.db` | Speeds up queries, stores state | Can be deleted and rebuilt |
| Card manifest | `manifest.db` next to `cache.db` | Local manifest for fast skip | Can be deleted; next run hashes everything |
| Photos | `destination.photos_root` for remote backends; `destination.local.photos_dir` for `local` (falls back to `photos_root` when empty and `destination.photos_root` is configured) | The photo content itself; `photos.layout` selects flat or `YYYY-MM` folders | Managed by the user |

The ledger identifies photos/videos by content hash and records the local
capture time, UTC offset, and absolute UTC instant; GPS coordinates are used in
memory only and never written to the ledger or logs. Ledger locations are paths
relative to the current destination backend photo root: `destination.photos_root`
for remote backends, and `destination.local.photos_dir` for `local` (falling
back to `destination.photos_root` when empty and that key is configured); with
`photos.layout: monthly` they include a `YYYY-MM/` prefix, while old flat paths
remain valid.

---

## 3. Ledger semantics

The ledger has only two persistent states: `processed` and `forgotten`. `ignored`
is a semantic marker for a `processed` entry whose latest event was an explicit
ignore, not a separate persistent state.

| Event/state | Meaning | Uploaded on the next sync? |
|---|---|---|
| `uploaded` / `adopted` → `processed` | Uploaded or adopted | No |
| `ignored` → still `processed` | Explicitly ignored by the user | No |
| `forgotten` | The user explicitly asked to process it again | Yes |

The ledger is append-only: restoring does not delete the old event but appends a
`forgotten` event.

### 3.1 Verification, corruption and outbox safety

- Every ledger segment has a `.sha256` checksum file by default (newly pushed
  segments omit it when `ledger.verify_segments: false`). Normal pulls report and
  skip segments with missing, malformed or mismatched checksums; strict pulls
  such as `verify-card` always require and verify sidecars, ignore
  `ledger.verify_segments: false`, and fail with `incomplete` when sidecars are
  missing;
- The local ledger mirror verifies checksums before replay; mismatched segments
  are not applied, `ledger pull` tries to re-download them, and `rebuild` skips
  and reports them. Legacy mirror segments without checksum data are replayed
  with a warning and then recorded with a checksum;
- Ledger events are validated for field types, ranges and paths (rejecting
  `..`, absolute paths, backslashes, control characters, etc.). Corrupted or
  invalid events do not crash the cache: normal mode skips them with summary
  warnings, strict mode fails;
- Outbox content is written atomically and validated as a whole before pushing;
  truncated or invalid segments stay in the outbox with an error and are never
  applied, pushed, moved out, or used to overwrite existing NAS segments;
- Each host writes only its own `ledger/<host_id>/` directory. When multiple
  hosts do not trust each other, use separate NAS accounts or ACLs so each host
  can only write its own directory;
- Permission or ownership anomalies in the local manifest or ledger cache are
  handled at startup: untrusted caches are rejected, rebuilt from the strict NAS
  ledger when needed, and fast skip is disabled for that run (see
  [`daily-use.en.md`](daily-use.en.md) section 2);
- Legacy ledger events containing paths rejected by current rules (such as
  colon, backslash, control characters or `..`) are skipped with warnings in
  normal replay and reported incomplete by strict pulls and `verify-card`.
  Review them manually and use `audit --hash --adopt` to re-register existing
  photos if needed.

**Trust boundary**: these checks detect transport/storage corruption,
truncation, partial writes, accidental single-file changes and path forgery,
but the co-located `.sha256` sidecar and segment can be replaced together by
anyone with ledger write access. A compromised NAS or ledger writer can forge
valid events, sidecars and photo files; therefore neither the ledger nor
`verify-card` provides a trusted backup proof against a compromised NAS. Keep
an independent trusted copy or NAS-side snapshots for important photos.

### 3.2 Upgrading from a V1 ledger to V2

The V2 ledger no longer stores IANA time zone names and keeps no V1/V2 dual
reader; new versions explicitly reject V1 ledger segments. Before upgrading to
a version that uses the V2 ledger, stop sync and maintenance jobs, then run the
one-off migration tool `devtools/migrations/migrate_ledger_v1_to_v2.py` from a
source checkout (it is not shipped in the PyPI wheel or container image).

1. Make sure the local outbox has been pushed; if it still contains unpushed V1
   segments, append `--outbox-root <outbox directory>` (for example
   `~/.local/share/nas-photosync/outbox`) to the same migration command.
2. For the `local` backend, migrate the configured ledger directory directly.
   For `sftp` / `webdav`, copy the NAS ledger directory to a local directory
   first, then replace the NAS ledger root after migration and keep the original
   V1 directory as a backup.
3. Validate with a dry run first, then write with `--apply`; the tool keeps a
   timestamped V1 backup and atomically switches the migrated directory into
   place:

```bash
# Replace /path/to/ledger with the real ledger directory or local copy
uv run python devtools/migrations/migrate_ledger_v1_to_v2.py /path/to/ledger
uv run python devtools/migrations/migrate_ledger_v1_to_v2.py /path/to/ledger --apply
```

4. Back up and move aside the local `cache.db` and `ledger/` mirror (do not
   delete `outbox/` or `host_id`), then run `nasphotosync ledger pull --force`
   to pull the V2 ledger again and rebuild the cache. An old V1 SQLite cache is
   discarded and rebuilt on open even if kept, but the local V1 mirror is not
   converted automatically.

The migration keeps the old event `taken_at` as `captured_at_utc`, derives
`utc_offset_minutes` from the difference between the old `exif_time` and
`taken_at`, and marks `offset_source` as `legacy_v1`. It does not change the set
of processed hashes, so photos do not need to be uploaded again.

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

If you really want it uploaded again (this changes the NAS ledger; confirm `<hash>` first):

```bash
# Append a forgotten event for the content hash so a future sync may re-upload it; deleted files are not restored
nasphotosync restore <hash>
```

Restore every `missing` photo in one batch (**batch ledger write**; run `nasphotosync status` or `reconcile` first to check scope):

```bash
# --missing selects every photo with present=0; --yes skips the confirmation prompt
nasphotosync restore --missing --yes
```

When the NAS already has a same-named file with different content, the program
never overwrites it; it saves the new upload as
`original-name__<first 8 chars of content hash>.ext` instead. Re-uploading
identical content reuses the existing file.

---

## 5. Common commands

This table lists only common operation entry points; see the matching sections
of [`commands.en.md`](commands.en.md) for options, output fields and full
semantics.

| Operation | Command | Reference |
|---|---|---|
| Check status | `nasphotosync status` | [`commands.en.md`](commands.en.md) section 5 |
| Pull or repair the local mirror | `nasphotosync ledger pull` (with `--force` if needed) | [`commands.en.md`](commands.en.md) section 6 |
| Initialize the ledger from existing NAS photos | `nasphotosync ledger import --from-nas` | [`commands.en.md`](commands.en.md) section 6 |
| Rebuild the local cache | `nasphotosync rebuild` | [`commands.en.md`](commands.en.md) section 7 |
| Reconcile directories | `nasphotosync reconcile` | [`commands.en.md`](commands.en.md) section 8 |
| Full-hash audit | `nasphotosync audit --hash` (`--adopt` registers unregistered files) | [`commands.en.md`](commands.en.md) section 9 |
| Verify that a card is backed up | `nasphotosync verify-card` | [`commands.en.md`](commands.en.md) section 17 |
| Export the local ledger | `nasphotosync ledger export --out FILE` | [`commands.en.md`](commands.en.md) section 6 |
| Allow re-upload | `nasphotosync restore <hash>` (or `--missing --yes`) | [`commands.en.md`](commands.en.md) section 10 |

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
# Install and enable the daily reconcile and weekly audit timers; needs root; does not modify photos or ledger content
sudo "$(command -v nasphotosync)" system install-timers
```

Inspect:

```bash
# Show next/last run times; expect two nas-photosync-* timers
systemctl list-timers --all 'nas-photosync-*'
# Show the latest daily reconcile log
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
# Show the latest weekly audit log
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

Trigger manually:

```bash
# Run one directory reconcile now (only refreshes present/missing; does not read file contents)
sudo systemctl start nas-photosync-reconcile.service
# Run one full hash audit now (WebDAV streams downloads; expect time and traffic)
sudo systemctl start nas-photosync-audit.service
```

Uninstall (never deletes the ledger, photos, cache or logs):

```bash
# Stop, disable, and remove both timers and services; the ledger, photos, cache, and logs are kept
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Scheduled jobs and insert-triggered syncs share the same local operation lock:

- a sync fails fast while a maintenance job is running;
- a maintenance job waits for a running sync to finish (the read-only `ledger export` does not take the operation lock);
- when the machine was off at the scheduled time, `Persistent=true` catches up
  after the next boot.

---

## 7. The local cache is corrupt or lost

The SQLite cache and the card manifest can be deleted safely and rebuilt:

```bash
# Check current state first; status only reads state and does not stop other running sync/maintenance jobs
nasphotosync status

# Delete the local SQLite cache and card manifest (example paths; use state.dir/config); never delete ledger/ or outbox/
rm ~/.local/share/nas-photosync/cache.db
rm ~/.local/share/nas-photosync/manifest.db

# Pull the NAS ledger again and push the local outbox, then rebuild the cache from the local mirror
nasphotosync ledger pull
nasphotosync rebuild
```

Result:

- already uploaded photos are not uploaded again;
- the next card insert hashes everything once because the manifest is empty;
- `present` states can be refreshed by `reconcile`; when the remote is reachable,
  `rebuild` also pulls the remote directory and refreshes `present`.

Do not delete `outbox_dir` unless you are sure it holds no unpushed ledger
events.

---

## 8. What if the ledger is lost?

If the NAS ledger directory is deleted by mistake, it can only be rebuilt from
the photos that are **still present** on the NAS:

```bash
# Scan photos still present on the NAS and emit adopted events; deleted photos cannot be recovered this way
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
- back up the NAS ledger directory (`destination.ledger_root` or
  `destination.local.ledger_dir`) regularly; a merged `ledger export --out FILE`
  file is created with `0600` permissions and is suitable as backup input or for
  analysis;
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

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
