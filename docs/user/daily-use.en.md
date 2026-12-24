# Daily Use

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-23

This page covers everyday operation after installation: the sync flow, fast
skip, cache, status and logs, ejecting and concurrency limits. For installation,
configuration and the first sync see [`quickstart.en.md`](quickstart.en.md);
options are documented in [`commands.en.md`](commands.en.md), fields in
[`configuration.en.md`](configuration.en.md), and sound/notifications in
[`notifications.en.md`](notifications.en.md).

---

## 1. The normal sync flow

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

On first use, on a new machine, or after deleting the local manifest, the first
sync computes a full SHA-256 for every photo and builds the card manifest; later
inserts of the same card take the fast-skip path.

See section 8.1 of [`configuration.en.md`](configuration.en.md) for the
`photos.layout` directory layout and advice. `nasphotosync preview` is a fully
offline local preview; see sections 19 and 3 of
[`commands.en.md`](commands.en.md) for how it differs from the online read-only
`sync --dry-run` / `watch --dry-run` rehearsal.

---

## 2. Fast skip

With the default `fast_skip.known: auto`, the local card manifest is used to skip
processed photos, avoiding a full read of the SD card every time.

Three things users should know:

1. **new photos still get a full SHA-256**, and the content hash remains the
   identity in the ledger;
2. **the manifest and cache can be deleted**; the next run hashes everything
   again and nothing is missed;
3. **when stricter checking is needed**, request a full hash explicitly.

Common commands:

```bash
# Force a full SHA-256 for every photo (--no-fast-path is an equivalent alias)
nasphotosync sync --full-hash

# Additionally spot-check 200 trusted photos this run
nasphotosync sync --verify-sample 200
```

To disable fast skip persistently, set `fast_skip.known` to `"off"`; see section
8.3 of [`configuration.en.md`](configuration.en.md) for the field and default.

**Trust boundary and residual risks**:

- Fast skip is intended for a **single-user trusted machine with an SD card
  written normally by a camera**. New photos and ambiguous paths still get a
  full SHA-256; only manifest entries with a valid full-hash confirmation are
  trusted, and `fast_skip.verified_ttl_days` can limit how long entries stay
  trusted;
- if a file at the same path, size and mtime is replaced with different content,
  fast skip may treat it as an old photo. A normal camera never writes cards
  this way; rolling verification detects the mismatch and falls back to a full
  hash for the card;
- the local manifest and ledger cache are private to the current user. On
  permission or ownership anomalies the program refuses to trust them, rebuilds
  from the strict NAS ledger, and disables fast skip for that run; `doctor` and
  `verify-card --quick` report corresponding warnings;
- if the same user account is compromised, or a compromised NAS forges the
  ledger and files, neither local fast skip nor `verify-card` provides an
  independent trusted backup proof.

Recommendations:

- before formatting an SD card, sync first and then run
  `nasphotosync verify-card`; format only on the `SAFE TO FORMAT` verdict
  (Chinese UI: "可以格式化") with exit code 0. See section 17 of
  [`commands.en.md`](commands.en.md) for full rules, options and verdicts;
- if you suspect something was skipped or the card/machine was tampered with,
  run `sync --full-hash` (or `--no-fast-path`, or persistently set
  `fast_skip.known: "off"`) rather than deleting the ledger.

See [`../dev/design/fast-skip-design.md`](../dev/design/fast-skip-design.en.md)
(Chinese) for the algorithm and detailed boundaries.

---

## 3. Local cache and post-upload verification

With the default `transfer.strategy: auto`, new photos are first copied to the
local SSD cache and then uploaded, computing SHA-256 while copying so each
candidate file is read from the card only once. Cache files are written to a
temporary file, synced and verified, then atomically renamed; photos already
recorded in the ledger or with duplicate content do not keep a final cache
file; temporary NAS files are removed best-effort after a failed upload,
verification or rename, and leftovers are cleaned on the next sync.

- batches are split automatically beyond `cache.max_size_gb`, and
  `cache.min_free_gb` is always kept free; cleanup is per batch, and failures,
  unverified uploads or a changed source card keep that batch with a logged
  reason;
- cache sessions older than `cache.retention_days` are removed at the start of
  the next sync;
- an existing file on the NAS is never overwritten: identical content is
  reused, while different content gets a new name with a content-hash suffix.

The cache directory defaults to `~/.cache/nas-photosync`; point `cache.dir` at
another SSD, or use `transfer.strategy: direct` to upload directly from the
card. See sections 6 and 7 of [`configuration.en.md`](configuration.en.md) for
fields and defaults.

Post-upload verification defaults to `transfer.verify.mode: size`: only a
verified file is renamed and written to the ledger; a failure leaves no final
file and is retried next time. For a stronger guarantee, switch to `hash` or
`sample`: `local`/SFTP compute hashes on the target side, while WebDAV streams
the file to the client. See section 6 of
[`configuration.en.md`](configuration.en.md) for costs and values.

---

## 4. Status, logs, concurrency and retries

| Topic | Key point | Details |
|---|---|---|
| Status and logs | Logs are mainly in English; interface text follows `language`; `status` pushes the outbox then pulls the ledger | [`commands.en.md`](commands.en.md) section 5 (status fields), section 14 (log paths and journal) |
| Concurrency and multiple cards | No multi-card queue or concurrency; when the lock is held a manual `sync` returns 1 and udev skips benignly | [`commands.en.md`](commands.en.md) section 13; one NAS with several computers in [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) section 9 |
| Failures and retries | Retrying after an interruption is safe: uploaded photos are not re-uploaded and leftover `.temp` files are cleaned; do not rush to delete the cache or ledger | [`troubleshooting.en.md`](troubleshooting.en.md) section 7; ledger and recovery in [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) |

---

## 5. Ejecting the SD card

`source.eject` controls post-sync ejection by the program, and
`watch --no-eject` overrides it for one run:

| Value | Linux | Windows |
|---|---|---|
| `auto` (default) | Try `udisksctl unmount`, usually without root; fails without udisks2 | No automatic eject |
| `always` | Try platform tools, falling back to `sudo umount` (needs permission) | No automatic eject |
| `never` | Do not eject | Do not eject |

With `system install-udev --automount`, the systemd service lifecycle owns
mounting and unmounting; prefer `source.eject: "never"`. See section 5 of
[`configuration.en.md`](configuration.en.md) for the field values, and
[`install-linux-headless.en.md`](install-linux-headless.en.md) and
[`install-linux-desktop.en.md`](install-linux-desktop.en.md) for platform setup;
see section 12 of [`troubleshooting.en.md`](troubleshooting.en.md) for eject
failures.

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
