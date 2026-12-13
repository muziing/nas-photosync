# Configuration Reference

> Document type: Configuration field reference
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-13

[简体中文](../configuration.md) | **English**

This page is the authoritative description of the NAS PhotoSync configuration
file. Platform installation steps are in
[`install-linux-desktop.md`](install-linux-desktop.md),
[`install-linux-headless.md`](install-linux-headless.md) and
[`install-windows.md`](install-windows.md).

---

## 1. Configuration file location

| Platform | Default path |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<username>\.config\nasphotosync\config.yaml` |

The configuration file is created automatically on the first run. You can also
point at it explicitly:

```bash
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--config` may appear before or after the subcommand; `watch` accepts both
positions.

---

## 2. Minimal working configuration

Most users only need to change the `nas` section, the photo destination and the
ledger path:

```yaml
nas:
  host: "192.168.1.10"
  port: 22
  username: "photos"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"

photos:
  root: "/volume1/Photos"
  layout: flat          # flat | monthly

ledger:
  remote_path: "/volume1/.nas-photosync/ledger"

timezone: "Asia/Shanghai"
```

Leave the remaining fields at their defaults. See section 7 for the complete set
of defaults.

---

## 3. Loading and merging rules

- the configuration file is YAML;
- it is deep-merged with the built-in defaults, so new fields are filled in
  automatically;
- some fields are validated: invalid values fall back to the default and log a
  warning;
- fields without explicit validation are used as-is by the code path;
- no reinstall is needed after editing: the next run picks up the changes.

**0.3.0 configuration migration**: the photo destination moved out of `nas` into
a new `photos` section, and a layout option was added:

| Old field | New field |
|---|---|
| `nas.remote_path` | `photos.root` |
| — | `photos.layout` (`flat` or `monthly`) |

`nas.remote_path` is no longer read and is not migrated automatically. After
upgrading, update your local configuration:

```yaml
photos:
  root: "/volume1/Photos"
  layout: flat
```

`photos.layout: monthly` puts new photos under `YYYY-MM` directories, for example
`/volume1/Photos/2026-12/`. Existing flat files are not moved automatically.

**0.2.0 configuration migration**: fast-skip fields moved out of `performance`:

| Old field | New field |
|---|---|
| `performance.fast_skip_known` | `fast_skip.known` |
| `performance.verify_sample` | `fast_skip.verify_sample` |
| `performance.full_hash_interval_days` | `fast_skip.full_hash_interval_days` |

The old fields are no longer read; delete them if you never customised them.

**0.3.0 configuration migration**: `performance.parallel_uploads` was removed.
It never had any effect (SFTP batch uploads are always scheduled serially) and
has no replacement; the old key is ignored.

---

## 4. Fields you must change, and common fields

### 4.1 `nas`: NAS and SSH

| Field | Default | Description | Must change? |
|---|---|---|---|
| `nas.host` | `YOUR_NAS_HOST` | NAS host name or IP | Yes |
| `nas.port` | `22` | SSH port | Only for non-22 ports |
| `nas.username` | `YOUR_NAS_USER` | SSH user name | Yes |
| `nas.key_path` | `~/.ssh/id_ed25519` | Private key path | Only if the path differs |
| `nas.known_hosts` | `~/.ssh/known_hosts` | Host key file | Only if customised |
| `nas.strict_host_key_checking` | `true` | Enforce strict host key checking | Do not disable |
| `nas.batch_mode` | `true` | Disable interactive password prompts | Keep `true` |

Notes:

- the `nas` section only describes the connection; it no longer contains the
  photo directory;
- `strict_host_key_checking: false` lowers security and is not recommended for
  automated syncing;
- `batch_mode: false` can leave services or background jobs stuck on a password
  prompt; do not change it;
- on Windows, prefer `C:/Users/...` or a single-quoted `C:\Users\...`.

### 4.2 `photos`: photo destination and layout

| Field | Default | Values | Description |
|---|---|---|---|
| `photos.root` | `/volume1/Photos` | POSIX path on the NAS | Photo upload root |
| `photos.layout` | `flat` | `flat` / `monthly` | Target directory layout |

`photos.root` is a POSIX path on the NAS, not a local path. NAS PhotoSync tries
to create missing target directories; you only need the file system to be
writable and the SSH user to have permission.

`photos.layout` values:

| Value | Target path | Description |
|---|---|---|
| `flat` | `.../20261201_171230_000_DSC_1607.JPG` | Default; keeps the old behavior |
| `monthly` | `.../2026-12/20261201_171230_000_DSC_1607.JPG` | Group by capture month |

`monthly` uses the photo's local capture time:

- EXIF time first, file mtime as a fallback;
- never the UTC `taken_at` in the ledger, so an early-morning photo does not
  fall into the previous month;
- the directory is always `YYYY-MM`; no custom template is provided yet.

Changing the layout only affects future uploads. Existing flat files are not
moved and both layouts may coexist; the ledger decides by content hash, so
nothing is uploaded twice.

### 4.3 `storage`: ejecting after a sync

| Field | Default | Values | Description |
|---|---|---|---|
| `storage.eject_after_sync` | `auto` | `auto` / `always` / `never` | Whether to eject the SD card after a sync |

| Value | Linux behavior | Windows behavior |
|---|---|---|
| `auto` | Only tries `udisksctl unmount` | Never ejects |
| `always` | Tries platform capabilities; on Linux may fall back to `sudo umount` | Never ejects |
| `never` | Never ejects | Never ejects |

`watch --no-eject` overrides this for the current run without editing the
configuration file.

---

## 5. Runtime behavior and feedback

### 5.1 `watch`: local wait mode

| Field | Default | Values | Description |
|---|---|---|---|
| `watch.poll_interval_sec` | `1.0` | Seconds greater than 0 | Interval for polling candidate mount points |
| `watch.settle_sec` | `2.0` | Seconds greater than or equal to 0 | Wait time for the mount to settle after detecting a card |
| `watch.timeout_sec` | `0` | Seconds greater than or equal to 0 | Timeout waiting for a valid card; 0 means no limit |

The `--interval` and `--timeout` options override these for the current run.
`watch` syncs once and does not stay resident.

### 5.2 `logging`: logs

| Field | Default | Description |
|---|---|---|
| `logging.level` | `INFO` | Log level: `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | Log file |
| `logging.max_size_mb` | `10` | Maximum size of a single log file in MB |
| `logging.backup_count` | `5` | Number of rotated logs to keep |

`DEBUG` prints more detection and upload detail; it is useful for
troubleshooting but should not be left on permanently.

### 5.3 `sound`: audible feedback

| Field | Default | Values | Description |
|---|---|---|---|
| `sound.mode` | `auto` | `auto` / `desktop` / `buzzer` / `off` | Sound backend |
| `sound.volume` | `0.8` | `0.0`–`1.0` | Desktop audio volume |
| `sound.success_pattern` | `rising` | `rising` / `falling` / `double` / `none` | Success chime |
| `sound.failure_pattern` | `falling` | `rising` / `falling` / `double` / `none` | Failure chime |

Platform behavior:

- **Linux**: `auto` prefers desktop audio and falls back to the buzzer;
  `desktop` uses desktop audio only; `buzzer` uses the buzzer only; `off` is
  silent;
- **Windows**: `auto` and `buzzer` use `winsound.Beep`; `desktop` does not play
  system sounds, so `auto` or `buzzer` is recommended.

Chime patterns:

| Pattern | Tones |
|---|---|
| `rising` | 800 → 1000 → 1200 → 1500 Hz |
| `falling` | 1200 → 1000 → 800 → 600 Hz |
| `double` | Two short beeps |
| `none` | No sound |

### 5.4 `notifications`: desktop notifications

| Field | Default | Description |
|---|---|---|
| `notifications.mode` | `auto` | `auto` / `always` / `off` |
| `notifications.timeout_sec` | `6` | Seconds the notification stays visible |
| `notifications.notify_no_photos` | `true` | Notify when there are no new photos |
| `notifications.notify_started` | `true` | Notify when a sync starts |
| `notifications.notify_ejected` | `true` | Notify after the card is actually ejected |
| `notifications.show_mount_point` | `true` | Include the mount point in the notification body |

Platform behavior:

- **Linux**: `auto` sends only when a desktop session is detected; `always`
  forces an attempt; `off` disables notifications;
- **Windows**: both `auto` and `always` send through PowerShell; `off` disables
  them;
- benign skips such as ordinary USB drives never send notifications;
- when the AUMID is not registered, Windows may drop the toast and the program
  falls back to a balloon notification.

### 5.5 `timezone`: default time zone

| Field | Default | Description |
|---|---|---|
| `timezone` | `Asia/Shanghai` | IANA time zone used when neither GPS nor same-day photos can tell |

Priority:

1. when a photo carries GPS coordinates, infer the capture time zone from them;
2. GPS time zones of other photos taken the same day on the same card can serve
   as a reference;
3. otherwise fall back to `timezone`.

GPS coordinates are used in memory only and are never written to the ledger or
the logs.

### 5.6 `language`: interface language

| Field | Default | Values | Description |
|---|---|---|---|
| `language` | `auto` | `auto` / `en` / `zh-Hans` | Language for CLI help, status output and notifications |

- `auto` means "do not override"; the language is derived from the environment
  and system settings;
- priority: `--lang` > `NASPHOTOSYNC_LANG` > `language` > environment variables
  such as `LC_ALL` > system UI language > English;
- Traditional Chinese currently falls back to Simplified Chinese; a separate
  `zh-Hant` translation is planned;
- only user-facing text is affected; `--json` output, configuration keys, exit
  codes and the ledger format are language-independent.

---

## 6. Performance and advanced fields

### 6.1 `performance`: local cache and performance

| Field | Default | Description |
|---|---|---|
| `performance.use_local_cache` | `true` | Copy new photos to a local SSD before uploading |
| `performance.cache_dir` | `~/.cache/nas-photosync` | Local cache directory; an SSD is recommended |
| `performance.max_cache_size_gb` | `20` | Local cache limit; batches are split when exceeded |
| `performance.cache_min_free_gb` | `5` | Free disk space to keep during copying (GB) |
| `performance.cache_retention_days` | `7` | Days to keep failed or unverified cache sessions; `0` disables cleanup |
| `performance.cleanup_on_success` | `true` | Clean up this run's cache after a successful upload |

The effective cache limit is calculated as:

```text
min(max_cache_size_gb, free space - cache_min_free_gb)
```

If the result is zero or negative, the sync fails before copying anything, so
the disk cannot be filled up.

Notes:

- the local cache is only an accelerator; it is kept after a failed upload so
  the retry can reuse it;
- the cache is cleaned only when every upload succeeded and passed `size` or
  `hash` verification; it is kept (with a logged reason) when
  `upload.verify.mode: off`, when uploads failed, or when the source card changed;
- cache sessions older than `cache_retention_days` are removed at the start of
  the next sync; the current session is never removed;
- with `use_local_cache` off, photos are read from the SD card and uploaded
  directly, which is usually slower and creates no cache directory.

### 6.2 `fast_skip`: fast skip and source-card spot checks

| Field | Default | Description |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` enables fast skip, `off` disables it |
| `fast_skip.verify_sample` | `50` | Number of trusted photos spot-checked per run |
| `fast_skip.full_hash_interval_days` | `0` | Warn when no full hash has run for this many days; 0 disables the warning |

Notes:

- `known: "off"` is equivalent to a full SHA-256 every time;
- `verify_sample` only changes how many source photos are spot-checked, not the
  ledger semantics;
- `full_hash_interval_days` only warns; it never triggers a full hash.

How fast skip works and where its boundaries are is described in
[`../../dev/design/fast-skip-design.md`](../../dev/design/fast-skip-design.md)
(Chinese).

### 6.3 `upload`: upload safety, timeouts and temporary files

| Field | Default | Values | Description |
|---|---|---|---|
| `upload.verify.mode` | `size` | `off` / `size` / `hash` / `sample` | Post-upload verification mode |
| `upload.verify.sample_percent` | `10` | 0–100 | Percentage hashed in `sample` mode |
| `upload.timeout.mode` | `auto` | `auto` / `fixed` | How per-file timeouts are computed |
| `upload.timeout.base_sec` | `300` | Seconds greater than 0 | Base budget in `auto`, fixed timeout in `fixed` |
| `upload.timeout.min_speed_mib_s` | `2.0` | MiB/s greater than 0 | Assumed minimum throughput in `auto` |
| `upload.timeout.max_sec` | `21600` | Seconds greater than 0 | Per-file timeout cap in `auto` |
| `upload.temp.max_age_hours` | `72` | Hours greater than or equal to 0 | Stale remote `.temp` cleanup; 0 disables it |
| `upload.remote_fsync` | `auto` | `auto` / `off` | Whether to try `sync -f` on the NAS |

Verification modes:

| Value | Behaviour | Cost |
|---|---|---|
| `off` | Trust the transfer command exit code only | Lowest |
| `size` | Compare the remote file size (default) | Low |
| `hash` | Run SHA-256 on the NAS and compare with the content hash | Highest |
| `sample` | Compare size for all, hash a deterministic percentage | Medium |

Notes:

- `size` detects truncation and empty files but not “same size, different
  content”; use `hash` when strong consistency is required;
- verification happens before the temporary file is renamed; a failure never
  creates the final file or writes an `uploaded` event;
- `hash` depends on `sha256sum` on the NAS and adds noticeable I/O for large
  videos;
- `sample` uses the content hash for deterministic sampling, so retries check
  the same files;
- `remote_fsync: auto` tries `sync -f` and silently skips it when the NAS does
  not support it;
- an existing final file is never overwritten: identical content is reused,
  different content gets a new name with a content-hash suffix. See
  [`../../dev/design/upload-safety-design.md`](../../dev/design/upload-safety-design.md)
  (Chinese).

Timeout calculation:

- `auto` (default) adds a size-based budget:
  `base_sec + file size / min_speed_mib_s`, clamped between `base_sec` and
  `max_sec`. For example, an 8 GiB video at 2 MiB/s gets about 4396 seconds
  instead of the old fixed 300 seconds;
- `fixed` uses `base_sec` for every file and ignores `min_speed_mib_s` and
  `max_sec`;
- the batch timeout is derived from the per-file budgets with extra slack and
  has no separate setting;
- if `max_sec` is below `base_sec`, it is raised to `base_sec`;
- on a slow link, lower `min_speed_mib_s` and raise `max_sec`.

Temporary files and interruption recovery:

- uploads are written to `.temp` on the NAS and renamed only after verification;
- a failed verification or rename removes the temporary file; leftovers from a
  previous interruption are cleaned at the start of the next sync;
- `upload.temp.max_age_hours` controls age-based cleanup and only touches
  `.temp`; it is skipped when the NAS lacks `find -mmin`;
- successful uploads leave no batch journal; failed batches keep a local
  journal for about 14 days for precise cleanup and diagnostics;
- after an interruption, just run the sync again: already renamed files are
  reused by content hash and photos already in the ledger are skipped, so no
  duplicate final files are created.

### 6.4 `ledger`: the NAS ledger

| Field | Default | Description |
|---|---|---|
| `ledger.remote_path` | `/volume1/.nas-photosync/ledger` | Ledger root directory on the NAS |
| `ledger.local_dir` | `~/.local/share/nas-photosync/ledger` | Local ledger mirror |
| `ledger.outbox_dir` | `~/.local/share/nas-photosync/outbox` | Segments not yet pushed to the NAS |
| `ledger.host_id` | `""` | Host identity; generated automatically when empty |
| `ledger.verify_segments` | `true` | Verify segment `.sha256` files when pulling |
| `ledger.segment_max_events` | `500` | Maximum events per ledger segment |

Notes:

- keep `remote_path` in a hidden directory outside the photo directory, for
  example `.nas-photosync/ledger`;
- `local_dir` is a local mirror of the NAS ledger and can be pulled again;
- `outbox_dir` holds events that have not been pushed yet: **do not delete it
  casually**;
- `host_id` only matters when several machines share one ledger; leaving it
  empty so that it is generated is usually fine;
- the two segment-related fields are advanced settings; keep the defaults.

Ledger semantics and recovery are described in
[`ledger-and-recovery.md`](ledger-and-recovery.md).

### 6.5 `database`: local SQLite cache

| Field | Default | Description |
|---|---|---|
| `database.path` | `~/.local/share/nas-photosync/cache.db` | Local SQLite cache |
| `database.manifest_path` | `""` | Card manifest path; empty means `manifest.db` next to the cache |

Notes:

- the SQLite cache is not a source of truth; it can be deleted and rebuilt from
  the ledger;
- the card manifest powers fast skip; after deleting it, the next insert hashes
  everything once;
- when `database.path` is customised, the manifest follows it into the same
  directory by default.

### 6.6 `audit`: NAS-side auditing

| Field | Default | Description |
|---|---|---|
| `audit.nice` | `19` | `nice` value for hashing on the NAS |
| `audit.ionice_class` | `3` | `ionice` class for hashing on the NAS |

These values are only passed to the NAS-side command by
`nasphotosync audit --hash`, to reduce the impact on other NAS services. Keep
the defaults on headless Linux.

---

## 7. Complete default configuration

The following matches the code defaults and is provided for reference; there is
no need to copy it in everyday use.

```yaml
nas:
  host: "YOUR_NAS_HOST"
  port: 22
  username: "YOUR_NAS_USER"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"
  strict_host_key_checking: true
  batch_mode: true

photos:
  root: "/volume1/Photos"
  layout: "flat"

ledger:
  remote_path: "/volume1/.nas-photosync/ledger"
  local_dir: "~/.local/share/nas-photosync/ledger"
  outbox_dir: "~/.local/share/nas-photosync/outbox"
  host_id: ""
  verify_segments: true
  segment_max_events: 500

storage:
  eject_after_sync: "auto"

database:
  path: "~/.local/share/nas-photosync/cache.db"
  manifest_path: ""

logging:
  level: "INFO"
  file: "~/.local/share/nas-photosync/logs/nasphotosync.log"
  max_size_mb: 10
  backup_count: 5

watch:
  poll_interval_sec: 1.0
  settle_sec: 2.0
  timeout_sec: 0

sound:
  mode: "auto"
  volume: 0.8
  success_pattern: "rising"
  failure_pattern: "falling"

notifications:
  mode: "auto"
  timeout_sec: 6
  notify_no_photos: true
  notify_started: true
  notify_ejected: true
  show_mount_point: true

timezone: "Asia/Shanghai"

upload:
  verify:
    mode: "size"
    sample_percent: 10
  timeout:
    mode: "auto"
    base_sec: 300
    min_speed_mib_s: 2.0
    max_sec: 21600
  temp:
    max_age_hours: 72
  remote_fsync: "auto"

fast_skip:
  known: "auto"
  verify_sample: 50
  full_hash_interval_days: 0

performance:
  use_local_cache: true
  cache_dir: "~/.cache/nas-photosync"
  max_cache_size_gb: 20
  cache_min_free_gb: 5
  cache_retention_days: 7
  cleanup_on_success: true

audit:
  nice: 19
  ionice_class: 3
```

---

## 8. Common changes

### Keep the SD card mounted

```yaml
storage:
  eject_after_sync: "never"
```

### Keep only the failure chime

```yaml
sound:
  success_pattern: "none"
  failure_pattern: "falling"
```

### Go completely silent / turn notifications off

```yaml
sound:
  mode: "off"

notifications:
  mode: "off"
```

### Fewer notifications on insert

```yaml
notifications:
  notify_started: false
  notify_ejected: false
```

### Put the cache on another SSD

```yaml
performance:
  cache_dir: "/mnt/ssd/nas-photosync-cache"
```

### Change the NAS photo directory

Change `photos.root`. The ledger directory `ledger.remote_path` usually does
not need to follow; if you really want to move it, back up the old ledger first
and read [`ledger-and-recovery.md`](ledger-and-recovery.md).

### Switch to monthly folders

```yaml
photos:
  root: "/volume1/Photos"
  layout: monthly
```

New uploads go into `YYYY-MM` subdirectories. Existing flat files are not moved
automatically; to migrate them, stop syncing, back up the ledger, then use a
migration script or move files manually and repair the ledger locations.

### Disable fast skip

```yaml
fast_skip:
  known: "off"
```

Every run then computes the full SHA-256: slower, but stricter.

### Slow link or large videos

```yaml
upload:
  timeout:
    min_speed_mib_s: 1.0
    max_sec: 28800
```

This assumes 1 MiB/s and allows up to 8 hours per file. For a fixed timeout on
every batch:

```yaml
upload:
  timeout:
    mode: "fixed"
    base_sec: 1800
```

### Shorten remote temporary file retention

```yaml
upload:
  temp:
    max_age_hours: 24
```

Set it to `0` to disable age-based cleanup; journals from failed batches still
trigger precise cleanup on the next sync.

---

## 9. Common YAML pitfalls

- **`off` is parsed as a boolean**: `mode: off` may become `false`; write
  `mode: "off"`;
- **Windows backslashes**: use forward slashes `C:/Users/...` or single quotes
  `'C:\Users\...'`;
- **`~` expansion**: `~` in the configuration expands to the current user's home
  directory;
- **Indent with spaces**: never use tabs;
- **Never commit sensitive configuration**: `config.yaml` contains the NAS
  address, user name and paths.

---

## 10. Verifying changes

```bash
# Check that the configuration loads and the ledger state is healthy
nasphotosync status

# Read-only card detection check
nasphotosync inspect

# Scan only, no upload, to validate configuration and detection
nasphotosync watch --dry-run
```

If a command reports a configuration error, check YAML indentation, quoting and
whether the paths exist.
