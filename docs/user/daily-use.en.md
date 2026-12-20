# Daily Use

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-18

This page covers everyday operation after installation: the first sync, repeated
card inserts, fast skip, logs, ejecting and concurrency limits. Options are
documented in [`commands.md`](commands.md), fields in
[`configuration.md`](configuration.md).

---

## 1. First sync

Work through these steps in order:

```bash
# 1. Insert the camera card
# 2. Read-only detection check, no NAS access
nasphotosync inspect

# 3. Scan only, no upload, to confirm the candidate count (fully offline, no NAS access)
nasphotosync preview

# 4. Sync for real
nasphotosync watch
```

`watch` waits for one card, syncs once after detection, then exits. On a Linux
desktop you can also use the udev auto-trigger, see
[`install-linux-desktop.md`](install-linux-desktop.md).

On the first run, with no local card manifest, every photo gets a full SHA-256
and the manifest is built. This is expected; inserting the same card again later
takes the fast-skip path.

---

## 2. The normal sync flow

```text
insert card → mount → detect camera card → scan file list
            → fast-skip processed photos → hash only new photos with SHA-256
            → copy to local cache (optional) → upload to NAS
            → write ledger → update manifest → chime/notification → eject by policy
```

After a sync:

- new photos: the success chime plays and a "sync complete" notification is
  sent;
- no new photos: whether to notify depends on `notify_no_photos`;
- empty camera card: treated as no photos;
- ordinary USB drive: benign skip, no upload, no chime, no notification;
- failure: the failure chime plays and a notification carries the reason and log
  path.

### 2.1 Target directory layout

`photos.layout` controls the directory structure on the NAS:

| Value | Example |
|---|---|
| `flat` (default) | `/volume1/Photos/20261201_171230_000_DSC_1607.JPG` |
| `monthly` | `/volume1/Photos/2026-12/20261201_171230_000_DSC_1607.JPG` |

`monthly` groups by the photo's local capture time: EXIF first, file mtime as a
fallback. Changing the layout only affects future uploads; existing files are
not moved. Both layouts may coexist, and `reconcile`, `audit` and restore
operations handle them recursively.

> **Choose the layout when you first set up the library, and avoid changing it
> frequently.** This tool does not provide a way to migrate or reorganize
> existing files: changing `photos.layout` only changes the path of future
> uploads, and existing files stay where they are. Repeated switching leaves the
> library with a long-term mixture of flat files and monthly directories.
> Mixing is safe and does not affect sync, deduplication, reconcile, audit or
> restore, but if you want one uniform layout, decide at the start based on the
> expected library size and your photo app's preferences. Do not manually move
> NAS files to simulate a migration: the ledger keeps the old locations, and
> `audit` / `reconcile` will report them as missing or unknown.

`nasphotosync preview` is a **fully offline** local preview: it prints a
per-item `source -> target` preview and a target directory summary without
contacting the NAS, building a target backend, or requiring SSH/WebDAV
credentials. It does not hash, upload, write manifests/ledgers/outbox/cache,
play sounds, send notifications, or eject the card. It only reads existing local
cache and manifest files; when they are missing or unreadable, classification
falls back to all candidates with warnings. If cache permissions are abnormal it
only writes an internal untrusted isolation marker and degrades to not using the
cache. The result is therefore a local estimate and may show more candidates
than an online sync.

`sync --dry-run` and `watch --dry-run` are **online read-only rehearsals**: they
read the latest NAS ledger and check target writability, but still do not hash,
upload, or write the manifest, and never write to the NAS (no outbox push, no
remote directory creation). `read_only=True` only skips remote directory
creation; local mirror/cache may still be updated. If the local ledger cache is
untrusted, dry-run clears and strictly rebuilds it first and keeps the untrusted
marker on failure. They still fail when the NAS is unreachable or the SFTP host
key is missing; use `nasphotosync preview` in that case.

---

## 3. Fast skip

With the default `fast_skip.known: auto`, the local card manifest is
used to skip processed photos, avoiding a full read of the SD card every time.

Three things users should know:

1. **new photos still get a full SHA-256**, and the content hash remains the
   identity in the ledger;
2. **the manifest and cache can be deleted**; the next run hashes everything
   again and nothing is missed;
3. **when stricter checking is needed**, request a full hash explicitly.

Common commands:

```bash
# Force a full SHA-256 for every photo
nasphotosync sync --full-hash

# Equivalent alias
nasphotosync sync --no-fast-path

# Additionally spot-check 200 trusted photos this run
nasphotosync sync --verify-sample 200

# Disable fast skip (configuration, persists)
# fast_skip:
#   known: "off"
```

**Trust boundary and residual risks**:

- Fast skip (L0/L1) is intended for a **single-user trusted machine with an SD
  card written normally by a camera**. New photos and ambiguous paths still get
  a full SHA-256; L0 only trusts manifest entries with a valid full-hash
  confirmation timestamp (`verified_ts`), and metadata-inferred L1 entries are
  not promoted to L0 on the next run;
- if a file at the same path with the same size and mtime is replaced by
  different content (or EXIF time is deliberately preserved), L0/L1 may
  mistakenly treat it as an old photo and skip uploading it. A normal camera
  does not write cards this way; this is the known residual risk of pure
  metadata skipping. Rolling verification detects the mismatch and falls back
  to a full hash for the card;
- the local card manifest (`manifest.db`), ledger cache (`cache.db` and
  WAL/SHM) and parent directory must be private to the current user (POSIX
  `0700`/`0600`, matching owner, symlinks refused). Even when the manifest is
  fine or `state.manifest` points elsewhere, any database with insecure
  permissions is warned about; opening it deletes the old cache database and
  recreates a fresh controlled schema (removing injected triggers and forged
  entries). The ledger cache records a persistent untrusted marker; sync and
  online full verification rebuild from the strict remote ledger (including
  dry-run; rebuild/verify failure fails closed and keeps the marker) and only a
  successful strict rebuild with schema recheck clears the marker. Fast skip is
  disabled for that run (everything falls back to a full hash), and this run's
  staged/hashed results are not written to the manifest as verified; read-only
  commands such as `preview` refuse a marked/permission-anomalous cache and
  degrade to no cache/manifest;
- `doctor` checks database and manifest file permissions; `verify-card --quick`
  refuses to trust the manifest when its permissions are insecure or
  `verified_ts` is invalid/stale with `manifest_permissions_untrusted` warnings,
  and degrades to unverified with `ledger_cache_permissions_untrusted` when the
  local ledger cache permissions are insecure;
- to limit how long old manifest entries remain trusted, set
  `fast_skip.verified_ttl_days` (default `0` disables the window for
  compatibility; 30–90 days is a reasonable stricter choice, making expired
  entries ineligible for L0 and unverified in quick mode; values above 36500
  days are clamped to the maximum with a warning);
- if the same user account is compromised, or a compromised NAS forges the
  ledger and files, neither local fast skip nor `verify-card` provides an
  independent trusted backup proof.

Recommendations:

- the first use, a new machine, or a deleted manifest naturally results in one
  full hash;
- before formatting an SD card, sync first and then run
  `nasphotosync verify-card`; format only on `SAFE TO FORMAT`;
- if you suspect something was skipped or the card/machine was tampered with,
  run `sync --full-hash` (or `--no-fast-path`, or persistently set
  `fast_skip.known: "off"`) rather than deleting the ledger.

How fast skip works and the residual risks are described in
[`../dev/design/fast-skip-design.md`](../dev/design/fast-skip-design.md)
(Chinese).

### 3.1 Read-only verification before formatting

After syncing and before formatting the card in the camera, run:

```bash
nasphotosync verify-card
```

By default it reads every supported media file in the sync scope, computes a
full SHA-256, and checks each file against the ledger and the NAS location.
Only when every file is safely backed up does it print `SAFE TO FORMAT` and
return 0:

```bash
nasphotosync verify-card --json
nasphotosync verify-card --quick      # quick self-check, at most likely_safe
nasphotosync verify-card --offline    # use the local cache when the NAS is unreachable
```

Key points:

- Only `safe` returns 0; `--quick` / `--offline` return 1 even when they find
  no problems, because they are limited results;
- supported media outside `DCIM`, or videos not synced when
  `media.include_videos: false`, block `safe`;
- sidecar files produce warnings but do not block `safe`;
- ignored files are allowed by default; use `--strict-ignored` for a stricter
  result;
- **confirmation strength**: the default full mode computes a full SHA-256 of
  **the card contents**; online verification performs only **remote size
  confirmation** on the **NAS side** (presence + size match) and does not
  download NAS contents to recompute hashes, so results carry the
  `remote_content_not_hashed` warning. Neither `--quick` nor online mode
  downloads all NAS content for a content-hash check; use `audit --hash` when a
  NAS content consistency check is needed (it also cannot defend against a
  compromised NAS);
- `--quick` relies only on the local manifest and metadata, performs no content
  hashing, and never returns `safe`; if content with the same size and mtime is
  replaced, `--quick` may misclassify it, so use the default full mode for the
  final confirmation;
- a compromised NAS can forge the ledger, `.sha256` sidecars and same-size
  files together, so `safe` is only meaningful against a trusted NAS and is not
  a trusted backup proof independent of the NAS;
- the command is read-only: it never writes the card, uploads, appends to the
  ledger, formats, or ejects.

See [`commands.md`](commands.md) section 17 for parameters, JSON fields, and
exit codes.

---

## 4. Local cache

With the default `transfer.strategy: auto`:

- new photos are copied to the local SSD cache before uploading to the NAS;
- SHA-256 is computed while copying, so each candidate file is read from the
  card only once;
- photos already recorded in the ledger, or with duplicate content, are only
  hashed and their temporary files are deleted right away;
- cache files are written to a temporary file, synced and verified before an
  atomic rename, so a power loss cannot leave a partial final file;
- batches are split automatically beyond `cache.max_size_gb`, and
  `cache.min_free_gb` is always kept free for the system; the sync fails before
  copying when there is not enough space;
- the cache is cleaned up according to `cache.cleanup_on_success` only after every
  upload succeeded and passed the configured post-upload verification; failures,
  unverified uploads and a changed source card keep the cache with a logged reason;
- cache sessions older than `cache.retention_days` are removed at the start of
  the next sync;
- upload timeouts are derived from file size and the log records the elapsed
  time and average throughput per file or batch;
- temporary files on the NAS are removed best-effort after a failed upload,
  verification or rename, and leftovers from an earlier interruption are
  cleaned at the start of the next sync;
- an existing file on the NAS is never overwritten: identical content is
  reused, while different content gets a new name with a content-hash suffix.

The cache directory defaults to `~/.cache/nas-photosync`. If the system disk is
short on space, point `cache.dir` at another SSD.

Disable the local cache:

```yaml
transfer:
  strategy: direct
```

Photos are then read from the SD card and uploaded directly: usually slower, but
it uses less local disk.

### 4.1 Post-upload verification

The default is `transfer.verify.mode: size`:

- after uploading to a temporary file on the NAS, the remote size is compared;
- only a verified file is renamed to its final name and written to the ledger;
- a failed verification leaves no final file and writes no `uploaded` event;
  the next run retries.

For a stronger guarantee, use `hash`:

```yaml
transfer:
  verify:
    mode: hash
```

`hash` verifies SHA-256 of every remote file: `local` and SFTP compute it on the
target side, which adds noticeable NAS I/O for large videos; WebDAV has no
server-side hash and streams the file to the client, adding download traffic and
time. `sample` compares size for all files and hashes a deterministic
percentage, which is a middle ground. See section 6 (`transfer`) of
[`configuration.md`](configuration.md) for all values.

---

## 5. Status and logs

Logs are always in English to simplify cross-language troubleshooting;
only interface text follows `language`.

```bash
# Ledger cache status
nasphotosync status

# File log
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# udev service log (Linux; includes automount/unmount helper output)
sudo journalctl -u nas-photosync-trigger@* -f

# Scheduled maintenance logs (Linux)
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

`status` shows:

| Field | Meaning |
|---|---|
| `total` | Total number of contents in the ledger |
| `processed` | Processed and no longer uploaded |
| `forgotten` | Explicitly restored, so re-upload is allowed |
| `present` | Known locations currently present on the NAS |
| `missing` | Known locations currently absent from the NAS |
| `unknown_presence` | Locations not yet reconciled |

`present` / `missing` are reporting only and never affect the "upload or not"
decision; that decision is based on the `processed` state in the ledger.

---

## 6. Ejecting the SD card

If a headless Linux server was set up with `system install-udev --automount`,
the systemd service lifecycle exclusively owns mounting and unmounting:

- before sync, the helper mounts candidate partitions read-only at
  `/run/nas-photosync/mnt/<device>`;
- when the service exits, it unmounts them whether the sync succeeded, found no
  new photos, saw a non-camera card, or failed;
- this service-side unmount does not go through `source.eject` and does not send
  the program's "SD card ejected" notification; set `source.eject: "never"` to
  avoid a redundant attempt;
- if you want the card to stay mounted after sync, do not use `--automount`.

Without automount, the program ejects according to `source.eject` (default
`auto`):

- Linux desktop: tries `udisksctl unmount`;
- headless Linux: the card is mounted by fstab/systemd mount or udisks; without
  usable udisks2, `auto` may fail, so prefer `never` or use `--automount`;
- Windows: never ejects.

To keep the card mounted:

```yaml
source:
  eject: "never"
```

Or for a single run:

```bash
nasphotosync watch --no-eject
```

After the program actually ejects the card, if `notify_ejected` is `true`, a
notification explains how to turn this behavior off. Automount service cleanup
does not send this notification.

---

## 7. Concurrency and multiple cards

The current version **does not support a multi-card queue or concurrency**:

- while a sync runs, a new udev trigger logs a WARNING and exits without
  queueing;
- a manual `sync` returns 1 when the lock is held;
- `watch` logs a warning and returns 1 when the lock is held;
- with several valid cards inserted at once, `watch` processes only the first by
  path order and logs and ignores the rest.

Maintenance commands (`status`, `reconcile`, `audit`, ...) wait for the running
sync to finish, so they never compete with uploads for I/O.

When several computers share one NAS, each machine uses its own `host_id` and
they may run at the same time. The current version has no cross-host lock: when
different computers sync different cards concurrently, identical content may be
transferred twice and produce an extra ledger event; a card moved to another
computer before the previous computer's ledger update reaches the NAS may also
be processed again. Concurrent writes never overwrite an existing final file;
with matching configuration, identical content reuses the existing file, and if
two machines produce the same name with different content, the later upload
uses a new name with a content-hash suffix. These cases only add reading and
transfer time and do not affect data safety, so staggering syncs is usually
unnecessary.

The multi-card queue is not implemented in the current version; do not rely on
it.

---

## 8. Failures and retries

Common failures:

- the NAS is unreachable, or SSH/WebDAV authentication or TLS verification fails;
- the SFTP host key is missing from `known_hosts`;
- an upload is interrupted;
- the local cache runs out of space.

Suggested handling:

1. read the reason in the log and the notification;
2. confirm the ledger state with `nasphotosync status`;
3. fix the network, key or space problem;
4. run the same command again; photos already uploaded are never re-uploaded.

Retrying after an interruption is safe: already renamed files are reused by
content hash, photos already in the ledger are skipped, and leftover `.temp`
files are cleaned automatically. After a failed upload, do not rush to delete
the local cache or the ledger; the retained cache helps the retry. See
[`ledger-and-recovery.md`](ledger-and-recovery.md) for details on the ledger and
recovery.

---

## 9. Quick reference

```bash
# Wait for one card and sync
nasphotosync watch

# Enumerate automatically and sync
nasphotosync sync

# Specific mount point
nasphotosync watch --mount-point /media/user/SD_CARD

# Detection diagnostics only
nasphotosync inspect

# Local read-only preview (no NAS access)
nasphotosync preview

# Online read-only rehearsal (reads the latest NAS ledger without writing)
nasphotosync sync --dry-run

# Full hash
nasphotosync sync --full-hash

# Spot-check 200 photos
nasphotosync sync --verify-sample 200

# Ledger state
nasphotosync status

# Restore one photo
nasphotosync restore HASH

# Ignore one photo
nasphotosync ignore --path /path/to/photo.jpg
```

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
