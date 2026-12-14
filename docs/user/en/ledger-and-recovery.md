# Ledger, Cache and Recovery

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-13

[简体中文](../ledger-and-recovery.md) | **English**

This page explains how NAS PhotoSync decides whether a photo "has already been
processed", and how to delete, restore, reconcile, audit and schedule
maintenance. The complete data model is designed in
[`../../dev/design/ledger-design.md`](../../dev/design/ledger-design.md)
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
| NAS ledger | `ledger.remote_path`, default `/volume1/.nas-photosync/ledger` | The only truth about "processed" | Not casually |
| Local ledger mirror | `~/.local/share/nas-photosync/ledger` | Local copy of the NAS ledger | Can be pulled again |
| outbox | `~/.local/share/nas-photosync/outbox` | Events not yet pushed to the NAS | **Do not delete** |
| SQLite cache | `~/.local/share/nas-photosync/cache.db` | Speeds up queries, stores state | Can be deleted and rebuilt |
| Card manifest | `manifest.db` next to `cache.db` | Local manifest for fast skip | Can be deleted; next run hashes everything |
| Photos | `photos.root` | The photo content itself; `photos.layout` selects flat or `YYYY-MM` folders | Managed by the user |

The ledger uses SHA-256 as the photo identity. Photo EXIF time, video container
time and the time zone are written to the ledger, with `kind` distinguishing
`photo` and `video`; GPS coordinates are used in memory only and never hit the
disk. Ledger locations are paths relative to `photos.root`; with
`photos.layout: monthly` they include a `YYYY-MM/` prefix, while old flat paths
remain valid. Events written by older versions without `kind` are read as
`photo`; `time_source=container` requires all hosts sharing the ledger to be
upgraded together.

---

## 3. Ledger semantics

| State | Meaning | Uploaded on the next sync? |
|---|---|---|
| `processed` | Uploaded, adopted or ignored | No |
| `forgotten` | The user explicitly asked to process it again | Yes |
| `ignored` | The user explicitly ignored it | No |

The ledger is append-only: restoring does not delete the old event but appends a
`forgotten` event.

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

Computes SHA-256 for every photo on the NAS and checks for:

- missing: in the ledger but not on the NAS;
- changed content: a same-named file whose content differs from the ledger;
- unregistered: on the NAS but not in the ledger.

`--adopt` brings unregistered files into the ledger.

### Verify that a card is backed up (`verify-card`)

```bash
nasphotosync verify-card
nasphotosync verify-card --json
```

`verify-card` answers "is this card safe to format?" from the card side, one
file at a time, instead of only reporting ledger totals:

- the card file hash is `processed` in the ledger, and a matching NAS
  location exists with the same size → `backed_up`;
- the hash is not in the ledger → `not_uploaded`;
- the ledger state is `forgotten` → `forgotten`, which blocks `safe`;
- the ledger has a location but the file is not on the NAS → `missing_on_nas`;
- the file was explicitly ignored and has no NAS location → `ignored`; this is
  accepted by default and does not block `safe`, unless `--strict-ignored` is
  used;
- supported media outside `DCIM`, read errors, source card changes, or an
  unreachable NAS block the result or mark it `incomplete`.

It never appends to the ledger, updates `present`, uploads, or formats;
`present` is still maintained by `reconcile`. The default mode hashes the card
content now; `--quick` and `--offline` provide limited results. See
[`commands.md`](commands.md) section 17 for details.

### Export the local ledger

```bash
nasphotosync ledger export --out ~/nas-photosync-ledger.jsonl
```

Merges all local segments into one file for backup or analysis.

---

## 6. Scheduled maintenance (Linux)

systemd-based distributions such as Ubuntu and Debian can install two timers:

| Timer | Schedule | Purpose |
|---|---|---|
| `nas-photosync-reconcile.timer` | Daily at 03:00 | Scans the NAS directory and refreshes `present` |
| `nas-photosync-audit.timer` | Mondays at 04:00 | Computes a full SHA-256 on the NAS |

Install:

```bash
sudo scripts/install-timers.sh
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
sudo scripts/uninstall-timers.sh
```

Scheduled jobs and insert-triggered syncs share the same local `flock`:

- a sync fails fast while a maintenance job is running;
- a maintenance job waits for a running sync to finish;
- when the machine was off at the scheduled time, `Persistent=true` catches up
  after the next boot.

---

## 7. The local cache is corrupt or lost

The SQLite cache and the card manifest can be deleted safely and rebuilt:

```bash
# Stop any running sync first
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
them again. This is the one hard boundary of the ledger design.

Therefore:

- never put the ledger directory on temporary storage;
- back up `ledger.remote_path` regularly;
- keep the ledger directory separate from the photo directory to avoid deleting
  it by mistake.

---

## 9. Multiple computers

`ledger.host_id` is generated automatically by default and records where events
come from. When several computers share one NAS ledger:

- leave `host_id` empty so each machine generates its own identity;
- every machine pulls the same ledger, so a photo uploaded by one machine is not
  re-uploaded by another;
- the current version has no cross-host lock: syncing the same card from two
  machines at once may still duplicate uploads, producing extra files and
  ledger events; avoid it;
- concurrent writes never overwrite an existing final file and never record one
  machine's content under another machine's hash; remote temporary files are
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
- [ ] Back up the old ledger before changing `ledger.remote_path`;
- [ ] Before a full audit or a batch restore, confirm NAS space and network
      stability.
