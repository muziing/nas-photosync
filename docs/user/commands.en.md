# Command Reference

> Document type: Command reference
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01

The command entry point is `nasphotosync`. After installing from PyPI you can run
it directly; in a source checkout use `uv run nasphotosync ...` or activate the
virtual environment first. Use this page after installation to look up commands,
options, output, and exit codes; for first-time setup follow
[`quickstart.en.md`](quickstart.en.md) first.

## Find a command by task

| I want to... | Start with | Details |
|---|---|---|
| Check configuration and NAS connectivity | `nasphotosync doctor` | Section 16 |
| See whether a camera card is detected (no NAS access) | `nasphotosync inspect` | Section 4 |
| Preview target names and candidate counts offline | `nasphotosync preview` | Section 19 |
| Wait for a card and sync once | `nasphotosync watch` | Section 3 |
| Sync immediately on demand | `nasphotosync sync` | Section 2 |
| Do an online read-only rehearsal without uploading | `nasphotosync sync --dry-run` | Section 2 |
| Decide whether a card is safe to format | `nasphotosync verify-card` | Section 17 |
| Inspect ledger status or repair the local cache | `status` / `ledger pull` / `rebuild` | Sections 5–8 |
| Allow deleted photos to be uploaded again | `nasphotosync restore` | Section 10 |
| Install udev/systemd integration | `nasphotosync system ...` | Section 18 |
| Test sound or desktop notifications | `nasphotosync feedback-test` | Section 20 |

```bash
# Show top-level commands and global options; add --lang en to switch the help language
nasphotosync --help
```

To view help for a specific subcommand, put `--help` after the subcommand, for example `nasphotosync sync --help` or `nasphotosync ledger pull --help`; `nasphotosync --help sync` only shows top-level help and does not parse the trailing `sync`.

Help at every level ends with the project's online documentation, source code, and license identifier: the Chinese UI points to <https://nas-photosync.muzing.top/>, the English UI points to <https://nas-photosync.muzing.top/en/>, the source code is at <https://github.com/muziing/nas-photosync>, and the license identifier is `GPL-3.0-or-later`.

With no subcommand it is equivalent to `sync`:

```bash
# Without a subcommand it runs sync by default; use status for a read-only check
nasphotosync          # same as nasphotosync sync
```

---

## 1. Global options

| Option | Description |
|---|---|
| `--version` | Show the version, copyright, license identifier, and warranty notice and exit; the first line stays `nasphotosync X.Y.Z` |
| `--license` | Show the license summary, copyright notice, short GPL notice, and full license link and exit |
| `--config PATH` | Configuration file; defaults to `~/.config/nas-photosync/config.yaml` |
| `--lang LANG` | Interface language: `auto` follows the environment/system, `en` English, `zh-Hans` Simplified Chinese |

For `watch`, `--config` may appear before or after the subcommand; for other
commands it goes before the subcommand:

```bash
# --config before the subcommand; works for every command
nasphotosync --config ~/nas-photosync.yaml status
# watch accepts it before or after the subcommand; pick either form
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--lang` must appear before the subcommand. The language priority is:
`--lang` > `NASPHOTOSYNC_LANG` > configuration `language` > environment locale >
system language > English. `--help` never reads the configuration file, so use
`--lang` or the environment variable to switch the help language:

```bash
# --lang must come before the subcommand; --help never reads the config file
nasphotosync --lang en --help
```

`--version` and `--license` print their output and exit during argument parsing;
like `--lang`, they must come before the subcommand. They do not read the
configuration file, access the NAS, or run the default `sync`. The legal wording
in `--license` remains in canonical English; the full terms are in the repository
`LICENSE` and at <https://www.gnu.org/licenses/gpl-3.0.html>.

```bash
# Show version, copyright, and warranty notice
nasphotosync --version
# Show the short GPL notice and full license link
nasphotosync --license
```

Commands with `--json` emit exactly one JSON object on stdout when they produce a result (logs still go to stderr and the log file); if argument parsing, configuration loading, or blocking lock acquisition fails before output, the error goes only to stderr and stdout may be empty. `sync --json` lock contention is the exception and still emits JSON with `status: lock_busy`.

---

## 2. `sync`: sync once

```bash
nasphotosync sync [DEVICE] [options]
nasphotosync [options]           # same as sync
```

Without a device, it enumerates candidate volumes and detects the camera card
automatically.

| Option | Description |
|---|---|
| `DEVICE` | Device name such as `sda1` or `mmcblk0p1` |
| `--mount-point PATH` | Use the given mount point and skip volume enumeration |
| `--full-hash` | Force a full SHA-256 for every photo |
| `--no-fast-path` | Same as `--full-hash` |
| `--verify-sample N` | Number of trusted photos to spot-check this run; 0 disables; must be a non-negative integer up to `2147483647` |
| `--dry-run` | Online read-only rehearsal: reads the latest NAS ledger and checks target writability, previews source → target; no hashing, upload, manifest writes, or NAS writes (no outbox push, no remote directory creation). For a fully offline preview use `preview` |
| `--json` | Emit machine-readable JSON on stdout; logs still go to stderr and the log file |

Examples:

```bash
# Detect the camera card and sync; equivalent to nasphotosync without a subcommand
nasphotosync sync

# Use a specific device name (Linux example)
nasphotosync sync sda1

# Use a specific mount point and skip enumeration; Linux and Windows path forms differ
nasphotosync sync --mount-point /media/user/SD_CARD
nasphotosync sync --mount-point E:\

# Force a full SHA-256 for every photo; --no-fast-path is an alias
nasphotosync sync --full-hash
# Spot-check 200 trusted entries this run; 0 disables, defaults in configuration.md section 8.3
nasphotosync sync --verify-sample 200
# Online read-only rehearsal: read the latest NAS ledger and check target writability; no hash/upload/writes
nasphotosync sync --dry-run
```

`--mount-point` and `DEVICE` cannot be used together.

### 2.1 Machine-readable output (`sync --json`)

```bash
# Emit one JSON object; useful for scripts or scheduled tasks, logs stay on stderr/file
nasphotosync sync --json
# Specify a mount point and emit JSON; --mount-point and DEVICE cannot be combined
nasphotosync sync --mount-point /media/user/SD_CARD --json
```

When the command returns a result normally, stdout contains exactly one JSON object; logs still go to stderr and the log
file. `--json` does not change the exit code or ledger behavior:

```json
{
  "status": "success",
  "uploaded": 3,
  "failed": 0,
  "verified": 3,
  "size_only": 0,
  "mount_point": "/media/user/SD_CARD",
  "detail": "",
  "exit_code": 0
}
```

| Field | Type | Description |
|---|---|---|
| `status` | string | Sync status enum, see below |
| `uploaded` | int | Successfully uploaded photos |
| `failed` | int | Failures (hash, staging, source change and upload failures) |
| `verified` | int | Photos verified with SHA-256 |
| `size_only` | int | Photos verified by size only |
| `mount_point` | string \| null | Mount point actually processed; `null` when no card was detected |
| `detail` | string | English technical detail, may be empty |
| `exit_code` | int | Matches the process exit code |

`status` values: `success`, `no_photos`, `not_camera_card`, `mount_not_found`,
`nas_unreachable`, `host_key_missing`, `target_unwritable`,
`target_unsupported`, `local_cache_full`, `source_changed`, `upload_failed`,
`error`, `lock_busy`.

A lock conflict uses the same fields with `status: lock_busy`: `exit_code` is 1
in manual mode and 0 for udev (benign skip). JSON field names and exit codes are
never translated; non-ASCII characters use `\uXXXX` escapes and decode back to
the original text.

---

## 3. `watch`: wait for one card and sync once

```bash
# Use watch --help to see all options in the installed version
nasphotosync watch --help
```

| Option | Description |
|---|---|
| `--timeout SEC` | Wait timeout; 0 means no limit; must be a finite non-negative number up to `315360000` seconds; defaults to `source.watch.timeout_sec` |
| `--interval SEC` | Polling interval; must be a finite positive number up to `315360000` seconds; defaults to `source.watch.poll_interval_sec` |
| `--mount-point PATH` | Only check the given mount point, skip platform enumeration |
| `--no-eject` | Do not eject the SD card this run |
| `--full-hash` | Force a full SHA-256 |
| `--no-fast-path` | Same as `--full-hash` |
| `--verify-sample N` | Spot-check count for this run; must be a non-negative integer up to `2147483647` |
| `--dry-run` | Online read-only rehearsal: reads the latest NAS ledger and checks target writability, previews source → target; no hashing, upload, manifest writes, or NAS writes. For a fully offline preview use `preview` |
| `--loop` | Keep waiting for cards after each sync (container/NAS mode) |
| `--config PATH` | Configuration file; allowed before or after `watch` |

Examples:

```bash
# Wait for one card, sync once, then exit; a card inserted before startup is also processed
nasphotosync watch
# Wait up to 600 seconds; timeout exits with code 3
nasphotosync watch --timeout 600
# Check only the given mount point without platform enumeration
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
# Do not eject the card after this sync; overrides source.eject
nasphotosync watch --no-eject
# Online read-only rehearsal: no hash/upload/writes; use preview for fully offline mode
nasphotosync watch --dry-run
# Keep running: wait for card removal after each sync, then wait for the next card (container/NAS)
nasphotosync watch --loop --mount-point /cards
```

`--loop` waits for the card to be removed after each sync, then waits for the
next card. It is intended for NAS-local and Docker deployments. A card that
stays inserted is not synced repeatedly; remove and reinsert it to trigger a
new run.

Key behavior:

- idle waiting holds no operation lock;
- the default single-shot mode syncs once and exits; `--loop` keeps waiting for
  the next card;
- the actual sync takes the local lock; single-shot mode exits with code 1 when
  it is held, while `--loop` logs a warning and waits for the next round;
- with several valid cards, only the first by path order is processed;
- in `--loop` mode, `SIGTERM` returns 0 and `SIGINT` returns 130; the signal
  handler only sets the stop flag, and waits use short segments so the loop
  exits promptly.

`NaN`, `Infinity`, invalid characters, negative numbers, a zero interval or
oversized values for `--timeout` / `--interval` / `--verify-sample` are
rejected by argument parsing with exit code 2.

---

## 4. `inspect`: read-only detection diagnostics

```bash
# Show inspect options; PATH is a mount point or drive letter and is optional
nasphotosync inspect --help
```

No NAS access, no uploads, no database writes. When `PATH` is omitted it enumerates system candidate volumes and does not read `source.scan_roots` / `source.discovery` / `source.mount_point` from configuration; pass an explicit path in containers or custom scan-root setups.

| Option | Description |
|---|---|
| `PATH` | Mount point or drive letter; enumerates system candidate volumes when omitted |
| `--json` | Emit machine-readable JSON |
| `--verbose` | Emit more diagnostics, such as the card identity, label, volume ID, read-only state, system-disk status and discovery source |

Examples:

```bash
# Enumerate candidate volumes and show strict / balanced / manual verdicts
nasphotosync inspect
# Check only the given mount point or Windows drive letter
nasphotosync inspect /media/user/SD_CARD
nasphotosync inspect E:\
# Machine-readable JSON; --verbose adds label, volume ID, read-only state, and discovery source
nasphotosync inspect --json
nasphotosync inspect /media/user/SD_CARD --json --verbose
```

An `inspect` exit code of 1 means "no camera card detected", not a crash; exit
code 2 indicates a path or configuration error. The exit code is based on
`balanced`: even when `manual` is true, it still returns 1 if `balanced` is false.

The output reports the strict / balanced / manual verdicts, the `balanced`
rejection reason, and jpg / raw / heif / video / sidecar counts. When
`media.include_videos: false`, it also shows that videos are disabled. After
`Volume:`, a brief metadata line shows the device, transport and filesystem by
default; `--verbose` additionally shows the card identity, label, volume ID,
read-only state, system-disk status and discovery source, but does not expand
the `strict` / `manual` reasons; use `--json` for the complete reasons of all
three strategies. This metadata is read-only and best-effort (using `lsblk` on
Linux and read-only system APIs on Windows); unavailable fields are shown as
`-`, query failures never fail the command, and no NAS access is performed. See
[`supported-cards.en.md`](supported-cards.en.md) for detection rules and
supported devices.

`--json` prints a single object `{"volumes": [...]}` on stdout; each volume
contains `mount_point`, a top-level `volume` object, and the three verdict
objects `strict` / `balanced` / `manual`. The `volume` object always contains
`discovery` (`lsblk` / `fs` / `windows` / `manual`), `device`, `transport`,
`filesystem`, `label`, `volume_id`, `volume_id_kind` (`uuid` / `serial` /
`null`), `read_only`, and `system_disk`; missing fields are emitted as `null`
and keys are never omitted. Each verdict object contains `policy`, `is_camera`,
`reason`, `has_dcim`, `dcf_dirs`, `media_total`, `jpg_count`, `raw_count`,
`heif_count`, `video_count`, `sidecar_count`, `videos_enabled`, `raw_fallback`,
`exif` (`make` / `model` / `datetime_original`, or `null`), `card_id`,
`card_id_source`, `card_id_reliable`, `total_bytes`, and `free_bytes`. JSON
field names and status values are never translated.

Example `volume` object:

```json
{
  "mount_point": "/media/user/SD_CARD",
  "volume": {
    "discovery": "lsblk",
    "device": "/dev/sda1",
    "transport": "usb",
    "filesystem": "exfat",
    "label": "EOS_DIGITAL",
    "volume_id": "ABCD-1234",
    "volume_id_kind": "uuid",
    "read_only": false,
    "system_disk": false
  },
  "strict": { "...": "..." },
  "balanced": { "...": "..." },
  "manual": { "...": "..." }
}
```

---

## 5. `status`: inspect ledger state

```bash
# Push the local outbox, pull the NAS ledger, then print totals and the 10 latest records
nasphotosync status
```

It first pushes the local outbox and pulls the NAS ledger, then prints:

- `total`, `processed`, `forgotten`;
- `present`, `missing`, `unknown_presence`;
- the number of segments;
- the 10 most recent records.

It requires the NAS to be reachable; with the SFTP backend, the host key must
also be present in `known_hosts`.

### 5.1 Machine-readable output (`status --json`)

```bash
# Emit fixed-field status JSON; when the NAS is unreachable status is error and exit code is 1
nasphotosync status --json
```

When the command returns a result normally, stdout contains exactly one JSON object:

```json
{
  "status": "ok",
  "counts": {
    "total": 10,
    "processed": 8,
    "forgotten": 2,
    "present": 7,
    "missing": 1,
    "unknown_presence": 2
  },
  "segments": 3,
  "recent": [
    {
      "event": "uploaded",
      "time": "2026-12-01T09:12:30Z",
      "utc_offset": "+08:00",
      "name": "2026-12/20261201_171230_000_DSC_0001.JPG"
    }
  ],
  "detail": ""
}
```

- `status`: `ok` or `error`;
- `counts`: the same six counters as the human-readable output;
- `segments`: number of local ledger mirror segments;
- `recent`: the 10 most recent records; `event` is the ledger event name,
  `time` prefers the capture time and falls back to the event time, `utc_offset` and
  `name` may be `null`;
- `detail`: error description, an empty string on success.

When the SFTP host key is missing a JSON object is still printed: `status` is
`error`, `detail` explains why, and the exit code is 1; `counts`, `segments`
and `recent` come from the local cache without contacting the NAS.

---

## 6. `ledger`: ledger operations

### `ledger pull`

```bash
# Pull the NAS ledger into the local mirror and push the local outbox; --force re-downloads all segments
nasphotosync ledger pull
nasphotosync ledger pull --force
```

Pulls the NAS ledger into the local mirror and pushes the local outbox.
`--force` re-downloads every remote segment and is meant for repairing the
local mirror.

### `ledger import`

```bash
# Scan existing NAS photos and write adopted events; use when taking over an old photo directory
nasphotosync ledger import --from-nas
```

Scans existing photos on the NAS, emits `adopted` events and brings those photos
into the ledger; `--from-nas` is currently required. This is the right tool when taking over an existing photo
directory for the first time. `local` and SFTP compute hashes and metadata on the
target (SFTP needs GNU `find`, `sha256sum`, and `exiftool` on the NAS side; `local`
needs `exiftool` locally); `backend: webdav` has no remote shell, so it streams
each candidate to a local temporary file first, which adds download traffic and
needs temporary disk space for the largest single file. The photos root must be
an absolute path that does not start with `-` and contains no control
characters.

### `ledger export`

```bash
# Merge and export the local ledger mirror to FILE (mode 0600); replace FILE with your output path
nasphotosync ledger export --out FILE
```

Merges every `.jsonl` segment of the local ledger mirror into one file, for
backup or analysis; this command only reads the local mirror and does not take
the operation lock. The output file is mode `0600`, written safely, and any
existing output file is kept if writing fails. To bound corrupted or amplified
local mirrors, limits are 16 MiB per segment, 64 MiB total, 1,000,000 lines, and
1 MiB per line; exceeding a limit exits with code 1 and removes the temporary
output. Symlink segments are skipped.

---

## 7. `rebuild`: rebuild the cache from the local mirror

```bash
# Replay the local ledger mirror into SQLite, then try to pull remote segments and refresh present
nasphotosync rebuild
```

Replays the local ledger mirror to rebuild the SQLite cache, then tries to pull
and verify remote ledger segments from the NAS, list the photo directory, and
update `present`; it does not verify remote file content hashes. The local
replay runs even when the remote is unreachable.

---

## 8. `reconcile`: directory reconciliation

```bash
# List the NAS directory and update present / missing without reading file contents; safe daily
nasphotosync reconcile
```

Scans the NAS photo directory and refreshes the `present` / `missing` states in
the local cache. It only lists directories and never reads file contents, which
makes it suitable for a daily run.

---

## 9. `audit`: ledger audit

```bash
# Show audit options; with no flags it only lists ledger segments and state
nasphotosync audit --help
```

| Option | Description |
|---|---|
| none | List ledger segments and their state |
| `--hash` | Verify remote photo SHA-256 and check missing files, changed content, and unregistered files; backends with a remote shell compute it on the target side, while WebDAV streams files to the client |
| `--adopt` | Adopt unregistered files that pass the filters; requires `--hash`, and using it alone returns exit code 2 |
| `--media` | `all` (default), `photos` or `videos`; `photos` includes JPG/RAW/HEIF |
| `--since` | Only audit files meeting the time condition (registered locations use taken time / filename time / event time; unregistered remote files use mtime; accepts `YYYY-MM-DD` or ISO8601, naive values are UTC), for example `2026-12-01` |
| `--max-size` | Skip files larger than this size, for example `4G` or `512M` |

Filters are applied as early as possible on the target so large videos are not
hashed unnecessarily. `--adopt` only adopts files that pass the filters; the
number of filtered-out ledger locations is also reported. Metadata parsing has
the same tool prerequisites as `ledger import --from-nas` (SFTP needs
`exiftool`, `sha256sum`, GNU `find` on the NAS side; `local` needs `exiftool`
locally; WebDAV uses built-in client-side parsers). With `backend: webdav`,
there is no server-side hash, so `--hash` streams downloads files and hashes on
the client (adding download traffic); when combined with `--adopt`, each
candidate file is downloaded only once (temporary disk space must hold the
largest single file), and only unregistered files are additionally parsed
locally for metadata.

Examples:

```bash
# List ledger segments and state only; do not read photo contents
nasphotosync audit
# Recompute remote SHA-256 to check missing files, changed content, and unregistered files
nasphotosync audit --hash
# Also adopt unregistered files passing the filters (changes the ledger; run --hash first)
nasphotosync audit --hash --adopt
# Audit only videos, skipping files larger than 4G
nasphotosync audit --hash --media videos --max-size 4G
# Audit only photos since 2026-12-01
nasphotosync audit --hash --media photos --since 2026-12-01
```

---

## 10. `restore`: allow re-uploading

```bash
# Write a forgotten event for HASH so the next sync may re-upload it; replace HASH with the real hash
nasphotosync restore HASH
# Batch-restore every present=0 photo; --yes skips confirmation, so check scope with status/audit first
nasphotosync restore --missing --yes
```

| Option | Description |
|---|---|
| `HASH` | SHA-256 to restore |
| `--missing` | Restore every photo with `present=0` |
| `--yes` | Confirm a batch restore |

After a `forgotten` event is written, the next sync may upload that content
again.

---

## 11. `ignore`: ignore a photo

```bash
# Ignore a content hash (or local file) so it is never uploaded again; existing photos are kept
nasphotosync ignore HASH
nasphotosync ignore --path FILE
```

| Option | Description |
|---|---|
| `HASH` | SHA-256 to ignore |
| `--path FILE` | Hash a local file and ignore it |

Ignored content is never uploaded again.

---

## 12. Exit codes

### `sync` / `watch`

| Exit code | Meaning |
|---|---|
| 0 | Sync finished, including no new photos, empty cards, and benign skips under udev |
| 1 | Sync failed, manual `sync` lock held, or `sync` lock path unusable |
| 2 | Argument / configuration / environment error (such as an invalid target backend configuration; for `watch`: missing OpenSSH commands, missing WebDAV extra, invalid WebDAV offline configuration, or unusable lock path) |
| 3 | `watch --timeout` expired |
| 130 | Interrupted by the user with Ctrl+C |

### `inspect`

| Exit code | Meaning |
|---|---|
| 0 | At least one volume was detected as a camera card by `balanced` |
| 1 | No camera card detected |
| 2 | The path does not exist or the configuration failed to load |

### `preview`

| Exit code | Meaning |
|---|---|
| 0 | Preview succeeded, including an empty camera card |
| 1 | Not a camera card, mount point not found, or local read error |
| 2 | Argument conflict (`DEVICE` and `--mount-point` given together) or configuration load failure |

### `feedback-test`

| Exit code | Meaning |
|---|---|
| 0 | No selected channel is `unavailable`/`failed` (`ok`, `disabled`, and `not_tested` are allowed) |
| 1 | At least one selected channel is `unavailable` or `failed` |
| 2 | Argument error, configuration load/validation failure, or command-level error |

### Maintenance commands

`status`, `ledger`, `rebuild`, `reconcile`, `audit`, `restore` and `ignore`
usually return:

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | Runtime failure: lock held or lock path unusable, NAS unreachable, SFTP host key missing from `known_hosts`, ... |
| 2 | Invalid arguments, invalid target backend configuration, missing WebDAV extra, or a required capability the current backend lacks |

---

## 13. Locks and concurrency

- `sync` uses a non-blocking lock: a udev-triggered run skips benignly and
  returns 0 when another job is running, while a manual run returns 1;
- `watch` only takes the lock while actually syncing;
- maintenance commands use a blocking lock and wait for a running sync to finish;
  the read-only `ledger export` does not take the operation lock;
- the lock file is mode `0600`; a symlinked or unusable lock path fails safely
  with a readable non-zero error and no traceback;
- the current version has no multi-card concurrency or queue.

---

## 14. Logs

- most run commands that need configuration (such as `sync`, `watch`,
  `preview`, `verify-card`, `doctor`, and ledger/maintenance commands) write to
  `logging.file` when it is non-empty; when it is empty, console logs go only to
  stderr while stdout remains reserved for command output or JSON (commands
  such as `--help`, `--version`, and `--license` do not initialize logging);
- log files are always UTF-8 (no BOM, LF line endings) and log messages are
  mainly in English for cross-language search; this also applies to Task
  Scheduler and service environments without a console;
- udev and systemd timers also write to the journal;
- control characters (ESC, newline, tab, NUL, and so on) in output and logs
  are escaped as visible sequences to prevent terminal pollution or forged log
  lines;
- logs never record GPS coordinates or sensitive EXIF fields such as serial
  numbers, owner, artist, and copyright;
- `--json` output is valid JSON when it is produced successfully; field names,
  status values and warning codes are never translated;
- If capturing Chinese output in Windows PowerShell 5.1 produces garbled text,
  see section 5.1 of [`install-windows.en.md`](install-windows.en.md); prefer
  `--json` when consuming output programmatically.

```bash
# Follow the default log file; the path follows logging.file
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
# Follow the udev trigger service journal (systemd systems)
sudo journalctl -u nas-photosync-trigger@* -f
```

```powershell
# Follow the log on Windows and force UTF-8 decoding to avoid garbled text
Get-Content -Encoding UTF8 -Tail 100 -Wait "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log"
```

---

## 15. `config`: generate and migrate configuration

```bash
# Interactive setup or edit (recommended); requires a TTY
nasphotosync config init --interactive
# Non-interactive templates: choose a profile; non-container templates leave required fields empty, nas-docker prefills container paths
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
# Preview legacy migration without modifying the file
nasphotosync config migrate --dry-run
# Write the migrated v2 config and create a config.yaml.bak backup
nasphotosync config migrate
```

### 15.1 Templates and non-interactive mode

`config init` (without `--interactive`) writes a v2 template; an existing file
is left untouched and the command returns 2 unless `--force` is given. `--force`
applies the selected profile fields on top of the existing configuration, so old
fields not covered by the profile are preserved rather than reset to a blank
template; back up and remove the config file first if you want a completely
fresh template.

Templates only fix the backend and a few fields: `client-sftp` uses the default
SFTP backend, `client-local` only sets `backend` to `local`, and
`client-webdav` only sets `backend` to `webdav`; none of these non-container
templates prefills required fields such as directories, the URL, user name or
password file. `nas-docker` is a container-specific prefilled template (see
below). See section 1.1 of [`configuration.en.md`](configuration.en.md) for the
shared rules for non-container templates and the default config: required fields
are left empty, legacy placeholders (`YOUR_NAS_HOST`, `YOUR_NAS_USER`,
`https://YOUR_NAS_HOST:5006`) are treated as unconfigured, and fields with real
recommended defaults keep them (port `22`, `key_path`, `known_hosts`,
`verify_tls: true`). If required fields
are left empty, `doctor`, `watch`, and `sync` report an unconfigured error and
suggest `nasphotosync config init --interactive`.

`--profile nas-docker` is the container template: it uses `backend: local` with
fixed container paths `/photos`, `/ledger`, `/state`, `/cache`, and `/cards`, and
enables `watch.loop` while disabling eject and desktop feedback. The container's
`/config` is mounted read-only, so the interactive wizard cannot be used inside
the container; run `config init --profile nas-docker` on the NAS host, edit the
template there, and place it at `config/config.yaml`.

Configuration is saved atomically; on POSIX the file is `0600` and its directory
is `0700`, and a failed save preserves the original config. `config migrate`
writes the migrated v2 configuration by default (`--write` is an explicit
equivalent) and removes deprecated fields while keeping a `0600`
`config.yaml.bak` backup; with `--dry-run` it only reports whether migration is
needed without modifying the file. If the config file is not valid UTF-8 (for
example, saved as GBK/ANSI or UTF-16), `config init --force` and `config
migrate` report an encoding error, return exit code 2, and leave the original
file untouched; save it as UTF-8 (a BOM is accepted, no BOM is recommended) or
back it up and remove it first. See section 3 of
[`configuration.en.md`](configuration.en.md) for the v1 → v2 migration map and
loading rules.

### 15.2 Interactive configuration wizard (`--interactive`)

```bash
# Interactive wizard; Ctrl+C or EOF cancels without writing the config
nasphotosync config init --interactive
```

`--interactive` runs the configuration wizard for first-time setup and editing an
existing config:

- Requires both stdin and stdout to be an interactive TTY; non-interactive
  environments error and suggest `nasphotosync config init --profile <name>`;
- `--profile <name>` preselects the backend; without it, choose `sftp`, `local`,
  or `webdav` from a menu. `--profile nas-docker` is rejected (`/config` is mounted
  read-only in the container; generate a template on the NAS host with
  `config init --profile nas-docker`);
- See section 1.2 of [`configuration.en.md`](configuration.en.md) for the full
  behavior: field prompts and validation rules, in-place editing of an existing
  config, pre-save summary and backup, read-only connectivity probe, and next-step
  hints after saving.

Exit codes: `0` saved or unchanged; `1` cancelled or save declined; `2` error,
non-TTY, or unsupported profile (including `--profile nas-docker`).

---

## 16. `doctor`: configuration and target preflight

```bash
# Configuration and target preflight; online mode tests NAS connectivity; exit 0 means no errors (warnings allowed)
nasphotosync doctor
# Machine-readable JSON for scripts or health checks
nasphotosync doctor --json
# Do not contact the target; check local config, directories, and permissions for container health
nasphotosync doctor --offline
```

`doctor` checks the config version, target backend fields and capabilities,
photo/ledger directories for `backend: local`, state/cache directories, source
paths, host id, and `hooks.commands`. For `backend: local` it checks that photo
and ledger directories exist and are writable; SFTP/WebDAV online mode only
tests connectivity and authentication, not whether remote directories exist or
are writable. On POSIX it also checks configuration, state/cache directories and
database/manifest file permissions, ownership and symlinks, reporting warnings
for anomalies. With `backend: webdav`, it additionally checks WebDAV
configuration, the password file, TLS settings, the optional extra and safety
switches; online mode then reports a sanitized reachability or authentication
reason. `--offline` avoids contacting the target and is suitable for container
health checks. Human-readable
output displays statuses and check explanations in the interface language, while
check names, JSON fields, and JSON status values remain stable English identifiers.

Exit code: `0` when there is no error (warnings allowed), `1` when an error is
present.

---

## 17. `verify-card`: read-only card backup verification

```bash
# Show verify-card options; when PATH is omitted the single camera card is used
nasphotosync verify-card --help
```

Without a path, system candidate volumes/mount points are enumerated (it does
not read `source.scan_roots` / `source.discovery` / `source.mount_point` from
configuration; pass an explicit path in containers or custom root setups); the
command continues only when exactly one camera card is found and asks for an
explicit path when there are several. It does not modify the card, does not
modify the NAS ledger, and never uploads, deletes, formats, or ejects; local
logs, operation locks, SQLite caches, cache-permission anomaly markers (and a
default config skeleton when configuration is missing) may be created or
updated.

| Option | Description |
|---|---|
| `PATH` | Mount point or drive letter; omit to detect the only camera card |
| `--quick` | Use only fully verified, unchanged manifest entries; at most `likely_safe` |
| `--offline` | Do not contact the NAS; use the local ledger cache; at most `likely_safe`. Still loads and validates target backend configuration (e.g. WebDAV extra, password file); invalid configuration returns exit code 2 without making network requests |
| `--strict-ignored` | Treat explicitly ignored files as not backed up; default allows them |
| `--json` | Emit machine-readable JSON on stdout |
| `--verbose` | List every issue in human-readable output; default is 20 per state |

Examples:

```bash
# Full online verification: read the card and NAS ledger; exit 0 only for a safe verdict
nasphotosync verify-card
# Use an explicit mount point; required when several cards are present
nasphotosync verify-card /run/media/user/ABCD-1234
# Machine-readable JSON
nasphotosync verify-card --json
# Quick mode: trust the local manifest only, at most likely_safe, exit code 1
nasphotosync verify-card --quick
# Offline mode: no NAS access, local cache only, at most likely_safe, exit code 1
nasphotosync verify-card --offline
# Treat explicitly ignored files as not backed up for a stricter verdict
nasphotosync verify-card --strict-ignored
```

The human-readable report shows:

- the number of photos/videos in the sync scope;
- counts for backed up, not uploaded, forgotten, ignored, missing on NAS,
  remote size mismatch, out of scope, unreadable, and other states;
- warnings for sidecars, disabled videos, pending outbox segments, and that NAS
  content hashes were not recomputed;
- a final verdict (human-readable text follows the interface language; JSON
  `status` is always a fixed English value — see the table below).

### Verdict and exit codes

| Human verdict (Chinese UI / English UI) | JSON `status` | Exit code | Meaning |
|---|---|---|---|
| 可以格式化 / `SAFE TO FORMAT` | `safe` | 0 | All supported media in the sync scope are present on the NAS according to the ledger |
| 可能安全 / `LIKELY SAFE` | `likely_safe` | 1 | Limited result; not sufficient to format |
| 不安全 / `NOT SAFE` | `not_safe` | 1 | Unbacked-up files or blocking problems exist |
| 不完整 / `INCOMPLETE` | `incomplete` | 1 | Unconfirmed items or unpushed entries exist |
| 错误 / `ERROR` | `error` | 1 | Verification could not start or complete |
| — | — | 2 | Usage/configuration error: path, arguments, ambiguous multiple cards, or invalid target backend configuration |

Only JSON `status: safe` (human verdict "可以格式化" / `SAFE TO FORMAT`) returns
exit code 0. `--quick` and `--offline` return 1 even when they find no problems,
because their result is limited and never `safe`. Treat `safe` as the only
automatic "safe to format" verdict.

Scope:

- Only supported media inside the sync scan scope (usually `DCIM`) is covered;
- supported media outside `DCIM` is reported as `out_of_scope` and blocks
  `safe`;
- sidecar files are counted and warned about but do not block `safe`;
- ignored files are treated as an explicit decision not to back them up and do
  not block `safe` by default; use `--strict-ignored` for a stricter result;
- **confirmation strength**: the default mode computes a full SHA-256 of the
  card contents; online verification performs only **remote size confirmation**
  on the NAS side (presence + matching size) and does not recompute NAS-side
  content hashes (no **content hash confirmation**). Online results carry the
  `remote_content_not_hashed` warning and JSON `remote.content_hashed` is
  `false`; neither `--quick` nor online mode downloads all NAS content for a
  content-hash check. Use `nasphotosync audit --hash` for a content check
  (under the assumption that the NAS is trusted; it also cannot defend against
  a compromised NAS);
- `--quick` uses only local manifest entries with a valid `verified_ts` (and
  within `fast_skip.verified_ttl_days` when configured); content replaced with
  the same size and mtime may fool `--quick`, so use the default full mode for
  final confirmation;
- `safe` only means "consistent with the current NAS ledger and directory
  state"; **a compromised NAS can forge the ledger, `.sha256` sidecars and
  same-size files**, so this is not an independent trusted backup proof;
- in `--quick`, insecure permissions/ownership of the manifest or ledger cache
  cause trust to be refused with `manifest_permissions_untrusted` /
  `ledger_cache_permissions_untrusted` warnings; affected files degrade to
  `unverified` and the result is `incomplete`;
- online verification always strictly checks ledger segment checksums (ignoring
  `ledger.verify_segments: false`); missing or failing checksums return
  `incomplete`.

### 17.1 Machine-readable output (`verify-card --json`)

```bash
# Emit fixed-schema JSON; only status safe with exit_code 0 permits formatting
nasphotosync verify-card --json
```

When the command returns a result normally, stdout contains one JSON object; key fields:

```json
{
  "schema_version": 1,
  "status": "safe",
  "exit_code": 0,
  "mode": "full",
  "mount_point": "/run/media/user/SD_CARD",
  "counts": {"total": 1, "backed_up": 1},
  "media": {"total": 1, "jpg": 1, "raw": 0, "heif": 0, "video": 0},
  "remote": {"checked": true, "present": 1, "missing": 0, "size_mismatch": 0, "content_hashed": false},
  "warnings": ["remote_content_not_hashed"],
  "issues": [],
  "detail": ""
}
```

`status` is one of `safe`, `likely_safe`, `not_safe`, `incomplete`, `error`.
`issues` contains only non-`backed_up` files, with `path`, `size`, `kind`,
`state`, `hash`, `ledger_state`, `ledger_event`, `nas_names`, and `detail`.
The example lists only key fields; the actual JSON also includes `card_id`,
`identity_source`, `card_reliable`, `remote_checked`, `offline`,
`strict_ignored`, `manifest`, `sidecars`, and `outbox_pending`;
`remote.content_hashed` is always `false`, meaning only remote size
confirmation was performed, not remote content hash confirmation. JSON field
names and status values are never translated.

---

## 18. `system`: Linux system integration

Install or remove udev rules and systemd units in a PyPI installation that has no
repository directory. Linux only; writes require root, while `--dry-run` is
allowed for normal users. For complete install, upgrade and uninstall workflows,
see [`install-linux-desktop.en.md`](install-linux-desktop.en.md) and
[`install-linux-headless.en.md`](install-linux-headless.en.md); for
scheduled-maintenance timers see
[`ledger-and-recovery.en.md`](ledger-and-recovery.en.md).

Because `sudo` may reset `PATH`, pass the current user's command path explicitly:

```bash
# Install the udev rule and trigger service; must run through sudo to write system directories
sudo "$(command -v nasphotosync)" system install-udev
```

| Subcommand | Purpose |
|---|---|
| `system status` | Show whether the managed udev rule, trigger service, automount drop-in, protected helper and timer files are installed, and where the executable is |
| `system install-udev` | Install the udev rule and trigger service; `--automount` also enables read-only automount/unmount and installs the protected helper |
| `system uninstall-udev` | Remove the udev rule, trigger service, automount drop-in and protected helper (does not delete timers; use `system uninstall-timers`) |
| `system install-timers` | Install and enable the daily reconcile and weekly audit timers |
| `system uninstall-timers` | Stop, disable and remove the timers |

Common options:

| Option | Meaning |
|---|---|
| `--user USER` | Service run user for `install-*`; defaults to `SUDO_USER` |
| `--executable PATH` | Absolute `nasphotosync` path for `install-*` / `status`; detected automatically by default |
| `--dry-run` | For `install-*` / `uninstall-*`, show files and commands without writing or removing |
| `--automount` | For `install-udev` only: also enable read-only automount and post-sync unmount |

Behavior:

- Reinstalling is idempotent; unchanged files are not rewritten; changed files
  are backed up as `<name>.bak.<timestamp>` first;
- `install-udev --automount` mounts candidate cards read-only at
  `/run/nas-photosync/mnt/<device>` before sync and unmounts them when the
  service exits; new cards need no fstab changes. See
  [`install-linux-headless.en.md`](install-linux-headless.en.md) for details;
- managed automount configuration from older versions is migrated during
  reinstall/upgrade with a backup; safe custom configuration is preserved;
- In automount mode set `source.eject: never`; the service lifecycle owns unmount;
- Uninstall only removes paths managed by this tool and never deletes
  configuration, ledger or photos;
- Failures return 1; platform, permission or usage errors return 2.

---

## 19. `preview`: local target path preview

```bash
# Show preview options; DEVICE is optional and enumerates candidates when omitted
nasphotosync preview --help
```

A fully offline local preview: it never contacts the NAS, does not build a target
backend, and does not need OpenSSH, the WebDAV extra, a password file, or host
keys. It does not hash, upload, or modify manifest/ledger/outbox business state,
eject the card, play sounds, send desktop notifications, or run external hooks;
a missing configuration may still create a default config skeleton, and local
operation locks, logs, and cache-permission anomaly markers may be created or
updated. It holds the local blocking operation lock and runs serially with sync
or maintenance tasks.

| Option | Description |
|---|---|
| `DEVICE` | Device name such as `sda1`; uses balanced detection for that device |
| `--mount-point PATH` | Explicit mount point (manual policy), skips volume enumeration |
| `--full-hash` | Ignore local fast skip and treat every photo as a candidate for preview (no hashing) |
| `--no-fast-path` | Same as `--full-hash` |
| `--limit N` | Maximum number of candidate entries shown in human-readable output; `100` by default, `0` shows only the remaining count and summary; must be a non-negative integer up to `2147483647`; affects human output only (`--json` ignores it) |
| `--verbose` | Append key-sorted classification reason statistics to human-readable output; affects human output only and does not change JSON |
| `--json` | Emit machine-readable JSON on stdout; logs still go to stderr and the log file |

Without a device or mount point, it enumerates candidate volumes with the same
strict policy as `sync`. `DEVICE` and `--mount-point` cannot be used together.

Examples:

```bash
# Enumerate and preview target names and candidate counts fully offline
nasphotosync preview
# Preview only the given device
nasphotosync preview sda1
# Use an explicit mount point (Linux / Windows) and skip volume enumeration
nasphotosync preview --mount-point /media/user/SD_CARD
nasphotosync preview --mount-point E:\
# Show at most 20 candidates in human output and add classification reason counts
nasphotosync preview --mount-point /media/user/SD_CARD --limit 20 --verbose
# Machine-readable JSON (ignores --limit)
nasphotosync preview --json
```

The output includes the mount point, card identity, local cache/manifest
availability, fast-skip classification counts, a source → target preview (100
items by default, adjustable with `--limit`), and a target directory summary.
When the display limit is reached, the remaining hidden candidate count is still
shown. `--verbose` additionally prints key-sorted classification reason
statistics (`code=count`, codes are not translated). These counts are
diagnostic: they are not mutually exclusive and their sum is not guaranteed to
equal the total number of media files; for example, a photo that misses L0 and
then falls through to L1 may contribute to both reasons. Use
`total`/`trusted`/`candidate`/`l0`/`l1` in `counts` for authoritative totals. It
only reads existing local `cache.db` and `manifest.db`; missing or unreadable
files are neither created nor repaired, and classification degrades to “all
candidates” with warnings. Because it does not pull the latest NAS ledger,
classification is a local-state estimate and may show more candidates than an
online sync.

Differences from `sync --dry-run` / `watch --dry-run`: both are read-only
rehearsals that do not hash, upload, or write the manifest; they differ in whether
they contact the NAS and read the latest ledger.

| Command | NAS access | Description |
|---|---|---|
| `preview` | No | Fully local, no remote reads; changes are limited to local locks, logs, config skeleton, or cache-permission anomaly markers; use when offline or the NAS is unreachable |
| `sync --dry-run` / `watch --dry-run` | Yes (read-only) | Online read-only rehearsal: reads the latest ledger and checks target writability; does not write to the NAS, hash, upload, or write the manifest |

### 19.1 Machine-readable output (`preview --json`)

When the command returns a result normally, stdout contains exactly one JSON object:

```json
{
  "schema_version": 1,
  "status": "success",
  "exit_code": 0,
  "mount_point": "/run/media/user/SD_CARD",
  "card_id": "linux-uuid:ABCD-1234",
  "card_identity_source": "linux_uuid",
  "card_reliable": true,
  "offline": true,
  "layout": "monthly",
  "local_state": {
    "cache_available": true,
    "processed_hashes": 120,
    "manifest_available": true,
    "manifest_initialized": true
  },
  "counts": {"total": 24, "trusted": 24, "candidate": 0, "l0": 24, "l1": 0},
  "classification": {
    "reasons": {
      "l0": 24
    }
  },
  "candidates": [],
  "warnings": [],
  "detail": ""
}
```

`status` is one of `success`, `no_photos`, `not_camera_card`, `mount_not_found`,
`error`. `warnings` contains stable English codes (such as
`local_cache_missing`, `manifest_missing`, `manifest_uninitialized`) that are
never translated. `classification.reasons` is a key-sorted map of diagnostic
classification reason counts (still `schema_version` `1`; this only appends a
field). Early returns such as errors, empty cards, and non-camera cards also
emit an empty object `{}` so the schema stays fixed. Reason counts are not
mutually exclusive and their sum is not guaranteed to equal the totals; use
`counts` for authoritative totals. `candidates` contains all candidates
(unaffected by `--limit` or `--verbose` and not truncated to the human limit)
with `source`, `target`, and `size`. JSON field names, status values, warning
codes, reason codes, and exit codes are never translated.

---

## 20. `feedback-test`: local feedback diagnostics

```bash
# Show feedback-test options; without a channel flag both sound and notifications are tested
nasphotosync feedback-test --help
```

A fully local diagnostic command for checking why sound or desktop notifications
are not working: it never contacts the NAS, reads or writes the ledger, scans a
card, takes the operation lock, or runs external hooks. It is only run manually
and is never wired into udev, `watch`, or automatic sync flows.

| Option | Description |
|---|---|
| No channel flag | Test both sound and desktop notifications |
| `--sound` | Test only the sound channel |
| `--notification` | Test only the desktop notification channel; if given with `--sound`, both are tested |
| `--check-only` | Check configuration, desktop session, and backend command/device availability only; do not play, send, or generate WAV cache |
| `--json` | Emit fixed-schema JSON on stdout; logs still go to stderr and the log file |

- Sound diagnostics use the configured `success_pattern`; `feedback.sound.mode: off` or a `none` pattern is reported as `disabled`; the existing desktop audio → buzzer/console fallback chain and Windows `winsound` logic are reused.
- Notification diagnostics send one test notification whose title starts with `NAS PhotoSync`; it does not reuse sync results and contains no mount point or photo privacy data. The Linux `notify-send` → `gdbus` chain and Windows Toast → balloon fallback are reused.
- `--check-only` only probes configuration/session/command/device availability: it generates no WAV, plays nothing, and sends nothing; finding a command does not prove the user can actually hear or see a prompt. On Windows it only checks PowerShell availability; Toast requires a registered AUMID, so a live test may fall back to balloon notification, and `detail` notes this possibility.
- In live mode, success only means the test was handed to the selected backend (the command succeeded or the backend started); it does not guarantee the notification was actually visible, especially with Windows Toast / the notification center.

Exit codes: `0` when no selected channel is `unavailable`/`failed` (`ok`, `disabled`, and `not_tested` are allowed); `1` when at least one selected channel is `unavailable`/`failed`; `2` for argument errors, configuration load/validation failures, or command-level errors. All exceptions become structured results and never print a traceback.

### 20.1 Machine-readable output (`feedback-test --json`)

When the command returns a result normally, stdout contains exactly one JSON object with a fixed schema:

```json
{
  "schema_version": 1,
  "status": "ok",
  "exit_code": 0,
  "check_only": false,
  "channels": {
    "sound": {
      "selected": true,
      "mode": "auto",
      "status": "ok",
      "backend": "buzzer:beep",
      "detail": ""
    },
    "notifications": {
      "selected": true,
      "mode": "auto",
      "status": "unavailable",
      "backend": null,
      "detail": "no desktop session"
    }
  }
}
```

- `status`: `ok`, `failed`, or `error`; `exit_code` matches the process exit code;
- each channel always carries `selected`, `mode`, `status`, `backend`, and `detail`; channel `status` is one of `ok`, `disabled`, `unavailable`, `failed`, `not_tested`;
- unselected channels still appear in `channels` with `selected: false` and `status: "not_tested"`; errors such as a failed configuration load use the same fixed structure with `status: "error"` and `exit_code: 2`;
- `backend` is a stable English identifier (`desktop:pw-play`, `buzzer:beep`, `buzzer:console`, `windows:winsound`, `notify-send`, `gdbus`, `windows-toast`, `windows-balloon`, and so on) or `null` when unavailable; `detail` is an English technical detail, empty on success;
- JSON field names, status values, channel names, and backend identifiers are never translated; human-readable output follows the interface language.

---

**Related**: [User guide](README.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
