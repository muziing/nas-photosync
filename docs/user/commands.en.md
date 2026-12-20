# Command Reference

> Document type: Command reference
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-19

The command entry point is `nasphotosync`. After installing from PyPI you can run
it directly; in a source checkout use `uv run nasphotosync ...` or activate the
virtual environment first.

```bash
nasphotosync --help
```

With no subcommand it is equivalent to `sync`:

```bash
nasphotosync          # same as nasphotosync sync
```

---

## 1. Global option

| Option | Description |
|---|---|
| `--version` | Show the program version and exit |
| `--config PATH` | Configuration file; defaults to `~/.config/nas-photosync/config.yaml` |
| `--lang LANG` | Interface language: `auto` follows the environment/system, `en` English, `zh-Hans` Simplified Chinese |

For `watch`, `--config` may appear before or after the subcommand; for other
commands it goes before the subcommand:

```bash
nasphotosync --config ~/nas-photosync.yaml status
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--lang` must appear before the subcommand. The language priority is:
`--lang` > `NASPHOTOSYNC_LANG` > configuration `language` > environment locale >
system language > English. `--help` never reads the configuration file, so use
`--lang` or the environment variable to switch the help language:

```bash
nasphotosync --lang en --help
```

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
# Automatic detection
nasphotosync sync

# Specific device
nasphotosync sync sda1

# Specific mount point
nasphotosync sync --mount-point /media/user/SD_CARD
nasphotosync sync --mount-point E:\

# Full hash / spot check / scan only
nasphotosync sync --full-hash
nasphotosync sync --verify-sample 200
nasphotosync sync --dry-run
```

`--mount-point` and `DEVICE` cannot be used together.

### 2.1 Machine-readable output (`sync --json`)

```bash
nasphotosync sync --json
nasphotosync sync --mount-point /media/user/SD_CARD --json
```

stdout contains exactly one JSON object; logs still go to stderr and the log
file. `--json` does not change the exit code or ledger behaviour:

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
nasphotosync watch [options]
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
nasphotosync watch
nasphotosync watch --timeout 600
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
nasphotosync watch --no-eject
nasphotosync watch --dry-run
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
nasphotosync inspect [PATH] [--json] [--verbose]
```

No NAS access, no uploads, no database writes.

| Option | Description |
|---|---|
| `PATH` | Mount point or drive letter; enumerates candidate volumes when omitted |
| `--json` | Emit machine-readable JSON |
| `--verbose` | Emit more diagnostics, such as the card identity |

Examples:

```bash
nasphotosync inspect
nasphotosync inspect /media/user/SD_CARD
nasphotosync inspect E:\
nasphotosync inspect --json
nasphotosync inspect /media/user/SD_CARD --json --verbose
```

The output reports the strict / balanced / manual verdicts, rejection reasons,
and jpg / raw / heif / video / sidecar counts. When
`media.include_videos: false`, it also shows that videos are disabled.

---

## 5. `status`: inspect ledger state

```bash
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
nasphotosync status --json
```

stdout contains exactly one JSON object:

```json
{
  "status": "ok",
  "counts": {
    "total": 10,
    "processed": 8,
    "forgotten": 0,
    "present": 7,
    "missing": 1,
    "unknown_presence": 2
  },
  "segments": 3,
  "recent": [
    {
      "event": "uploaded",
      "time": "2026-12-01T09:12:30Z",
      "tz": "Asia/Shanghai",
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
  `time` prefers the capture time and falls back to the event time, `tz` and
  `name` may be `null`;
- `detail`: error description, an empty string on success.

When the SFTP host key is missing a JSON object is still printed: `status` is
`error`, `detail` explains why, and the exit code is 1; `counts`, `segments`
and `recent` come from the local cache without contacting the NAS.

---

## 6. `ledger`: ledger operations

### `ledger pull`

```bash
nasphotosync ledger pull [--force]
```

Pulls the NAS ledger into the local mirror and pushes the local outbox.
`--force` re-downloads every remote segment and is meant for repairing the
local mirror.

### `ledger import`

```bash
nasphotosync ledger import --from-nas
```

Scans existing photos on the NAS, emits `adopted` events and brings those photos
into the ledger. This is the right tool when taking over an existing photo
directory for the first time. `local` hashes in-process and invokes the local
`exiftool` with an argv list (no shell, `--` before the path); SFTP uses the
remote shell for `sha256sum` and `exiftool` (remote paths must be absolute POSIX
paths and commands use `--`); `backend: webdav` has no remote shell, so it
streams each candidate file to a local temporary file, hashes it, and parses EXIF
or container time on the client. This downloads the whole candidate set and needs
local temporary disk space for the largest single file. `ledger import --from-nas`
and `audit --hash --adopt` require an absolute photos root (POSIX `/...` or a
local absolute path) that does not start with `-` and contains no control
characters; otherwise they refuse to run.

### `ledger export`

```bash
nasphotosync ledger export --out FILE
```

Merges every `.jsonl` segment of the local ledger mirror into one file, for
backup or analysis. Export reads segments line by line and writes through a
random temporary file + `fsync` + atomic replacement with mode `0600`; symlink
segments are skipped, and if the output path is a symlink only the link itself
is replaced without writing through to its target. To bound corrupted or
amplified local mirrors, export limits each segment to 16 MiB, total output to
64 MiB, lines to 1,000,000, and each line to 1 MiB; exceeding a limit exits
with code 1, removes the temporary output, keeps any existing output file, and
logs the reason in English.

---

## 7. `rebuild`: rebuild the cache from the local mirror

```bash
nasphotosync rebuild
```

Replays the local ledger mirror to rebuild the SQLite cache, then tries to pull
the latest segments from the NAS and verify the remote files. The local replay
runs even when the remote is unreachable.

---

## 8. `reconcile`: directory reconciliation

```bash
nasphotosync reconcile
```

Scans the NAS photo directory and refreshes the `present` / `missing` states in
the local cache. It only lists directories and never reads file contents, which
makes it suitable for a daily run.

---

## 9. `audit`: ledger audit

```bash
nasphotosync audit [--hash] [--adopt] [--media all|photos|videos] \
  [--since DATE] [--max-size SIZE]
```

| Option | Description |
|---|---|
| none | List ledger segments and their state |
| `--hash` | Verify remote photo SHA-256 and check missing files, changed content, and unregistered files; backends with a remote shell compute it on the target side, while WebDAV streams files to the client |
| `--adopt` | Adopt unregistered files that pass the filters (usually with `--hash`) |
| `--media` | `all` (default), `photos` or `videos`; `photos` includes JPG/RAW/HEIF |
| `--since` | Only audit files modified on or after this date, for example `2026-12-01` |
| `--max-size` | Skip files larger than this size, for example `4G` or `512M` |

Filters are applied as early as possible on the target so large videos are not
hashed unnecessarily. `--adopt` only adopts files that pass the filters. With
`backend: webdav`, there is no server-side hash, so `--hash` streams downloads
files and hashes on the client (adding download traffic); when combined with
`--adopt`, each candidate file is downloaded only once (temporary disk space
must hold the largest single file), and only unregistered files are additionally
parsed locally for metadata.

Examples:

```bash
nasphotosync audit
nasphotosync audit --hash
nasphotosync audit --hash --adopt
nasphotosync audit --hash --media videos --max-size 4G
nasphotosync audit --hash --media photos --since 2026-12-01
```

---

## 10. `restore`: allow re-uploading

```bash
nasphotosync restore HASH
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
| 1 | Sync failed, the lock is held, or the lock path is unusable |
| 2 | Argument / configuration / environment error (such as an invalid target backend configuration, or for `watch`: missing OpenSSH commands, missing WebDAV extra, or invalid WebDAV offline configuration) |
| 3 | `watch --timeout` expired |
| 130 | Interrupted by the user with Ctrl+C |

### `inspect`

| Exit code | Meaning |
|---|---|
| 0 | At least one volume was detected as a camera card |
| 1 | No camera card detected |
| 2 | The path does not exist or the configuration failed to load |

### `preview`

| Exit code | Meaning |
|---|---|
| 0 | Preview succeeded, including an empty camera card |
| 1 | Not a camera card, mount point not found, or local read error |
| 2 | Argument conflict (`DEVICE` and `--mount-point` given together) |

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
- on POSIX, the lock parent directory is restricted to `0700` when locking; the
  lock file is opened with `O_NOFOLLOW`, verified as a regular file owned by the
  current user, and set to `0600`; a symlinked or unusable lock path fails
  safely with a readable non-zero error and no traceback;
- the current version has no multi-card concurrency or queue.

---

## 14. Logs

- `watch` and manual `sync` write to `logging.file`;
- udev and systemd timers also write to the journal;
- control characters (ESC, newline, carriage return, tab, NUL, and so on) in
  file names, paths, EXIF text, and error messages are escaped as visible
  sequences such as `\x1b`, `\n`, `\r`, `\t`, and `\x00` in both human-readable
  output and logs; ordinary paths remain readable and log/terminal spoofing is
  prevented;
- exifread debug logs filter GPS coordinates and sensitive EXIF fields such as
  serial numbers, owner, artist, and copyright;
- `--json` output is always valid JSON; control characters use standard JSON
  escapes (such as `\u001b` or `\n`) and decode back to the original text.

```bash
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
sudo journalctl -u nas-photosync-trigger@* -f
```

---

## 15. `config`: generate and migrate configuration

```bash
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
nasphotosync config migrate --dry-run
nasphotosync config migrate --write
```

`config init` writes a v2 template; an existing file is not overwritten unless
`--force` is given. Config saves use a same-directory random temporary file +
`fsync` + atomic replacement; on POSIX the file is `0600` and its directory is
`0700`. If saving with `--force` fails, the original config is preserved; a
symlink at `config.yaml` is replaced rather than followed. `config migrate`
rewrites a legacy file as v2 and removes the deprecated `source.policy`,
`audit.hash_mode`, and `destination.smb` / `destination.ftp` placeholders,
keeping a `0600` `config.yaml.bak` backup.

---

## 16. `doctor`: configuration and target preflight

```bash
nasphotosync doctor
nasphotosync doctor --json
nasphotosync doctor --offline
```

`doctor` checks the config version, target backend, photo/ledger directories,
state/cache directories, source paths, host id, and `hooks.commands`. On POSIX
it also checks the config file, config directory, state directory, cache
directory and database/manifest files (`database_permissions`,
`manifest_permissions`) for overly broad permissions (files must have no
group/other bits and directories should be `0700` or stricter), owner mismatch
and symlinks; broad permissions, owner mismatch or symlinks produce warnings. With
`backend: webdav`, it additionally checks `destination.webdav` configuration,
the user name/password file, CA/TLS combination, the `httpx` extra, and safety
switches (`verify_tls: false` or plaintext HTTP produce a warning); online mode
then reports a sanitized reachability or authentication reason. `--offline`
avoids contacting the target and is suitable for container health checks.

Exit code: `0` when there is no error (warnings allowed), `1` when an error is
present.

---

## 17. `verify-card`: read-only card backup verification

```bash
nasphotosync verify-card [PATH] [OPTIONS]
```

Without a path, candidate volumes are enumerated; the command continues only
when exactly one camera card is found and asks for an explicit path when
there are several. It only reads the card and ledger: it never writes,
deletes, formats, uploads, or ejects.

| Option | Description |
|---|---|
| `PATH` | Mount point or drive letter; omit to detect the only camera card |
| `--quick` | Use only fully verified, unchanged manifest entries; at most `likely_safe` |
| `--offline` | Do not contact the NAS; use the local ledger cache; at most `likely_safe` |
| `--strict-ignored` | Treat explicitly ignored files as not backed up; default allows them |
| `--json` | Emit machine-readable JSON on stdout |
| `--verbose` | List every issue in human-readable output; default is 20 per state |

Examples:

```bash
nasphotosync verify-card
nasphotosync verify-card /run/media/user/3465-6432
nasphotosync verify-card --json
nasphotosync verify-card --quick
nasphotosync verify-card --offline
nasphotosync verify-card --strict-ignored
```

The human-readable report shows:

- the number of photos/videos in the sync scope;
- counts for backed up, not uploaded, forgotten, ignored, missing on NAS,
  remote size mismatch, out of scope, unreadable, and other states;
- warnings for sidecars, disabled videos, pending outbox segments, and that NAS
  content hashes were not recomputed;
- a final verdict: `SAFE TO FORMAT`, `LIKELY SAFE`, `NOT SAFE`, `INCOMPLETE`,
  or `ERROR`.

### Verdict and exit codes

| Exit code | Meaning |
|---|---|
| 0 | `safe`: all supported media in the sync scope are present on the NAS according to the ledger |
| 1 | `likely_safe` / `not_safe` / `incomplete` / `error` |
| 2 | Usage/configuration error: path, arguments, ambiguous multiple cards, or invalid target backend configuration |

Only `safe` returns 0. `--quick` and `--offline` return 1 even when they find
no problems, because their result is limited. Treat `safe` as the only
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
- in `--quick`, if the manifest database, sidecars or parent directory have
  insecure permissions or ownership (recoverable anomalies quarantine and
  recreate a fresh empty manifest, invalidating forged entries), the manifest
  is rejected with the `manifest_permissions_untrusted` warning; if the local
  ledger cache (`cache.db`/WAL/SHM) has insecure permissions or an uncontrolled
  schema, it degrades to unverified with `ledger_cache_permissions_untrusted`;
  the result is `incomplete`/`unverified`;
- online verification uses a strict pull: even if `ledger.verify_segments` is
  `false`, ledger segment sidecars are verified; missing or failing checksums
  return `incomplete`.

### 17.1 Machine-readable output (`verify-card --json`)

```bash
nasphotosync verify-card --json
```

stdout contains one JSON object; key fields:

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
allowed for normal users.

Because `sudo` may reset `PATH`, pass the current user's command path explicitly:

```bash
sudo "$(command -v nasphotosync)" system install-udev
```

| Subcommand | Purpose |
|---|---|
| `system status` | Show whether managed rules/units, the automount helper and drop-in are installed and where the executable is |
| `system install-udev` | Install the udev rule and trigger service; `--automount` also enables read-only automount and post-sync unmount |
| `system uninstall-udev` | Remove the udev rule, trigger service and automount drop-in |
| `system install-timers` | Install and enable the daily reconcile and weekly audit timers |
| `system uninstall-timers` | Stop, disable and remove the timers |

Common options:

| Option | Meaning |
|---|---|
| `--user USER` | Service run user for `install-*`; defaults to `SUDO_USER` |
| `--executable PATH` | Absolute `nasphotosync` path for `install-*` / `status`; detected automatically by default |
| `--dry-run` | For `install-*` / `uninstall-*`, show files and commands without writing or removing |
| `--automount` | For `install-udev` only: also install the root-owned protected helper and the `nas-photosync-trigger@.service.d/50-automount.conf` drop-in |

Behavior:

- Reinstalling is idempotent; unchanged files are not rewritten;
- A differing file is backed up as `<name>.bak.<timestamp>` first;
- `install-udev --automount` installs the root-owned standalone helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper` (directory/file mode
  0755), then mounts candidate USB/mmc partitions read-only as root with a clean
  `PATH=/usr/sbin:/usr/bin:/sbin:/bin` at `/run/nas-photosync/mnt/<device>` before
  sync and unmounts them when the service exits; new cards need no fstab changes;
  the drop-in root prefix never executes Python from a user-writable directory;
- Reinstalling without `--automount` preserves an existing safe drop-in and
  helper; if it detects a legacy `system udev-mount`/`udev-unmount` invocation or
  a user-writable CLI path, it automatically installs the protected helper and
  rewrites the drop-in (backing up the old content as `.bak.<timestamp>`); safe
  custom drop-ins are preserved; `uninstall-udev` removes them and the empty
  directory;
- Template rendering rejects newlines, NUL and control characters and escapes
  `%` as `%%`; rendering and writes use random temporary files with atomic
  replacement;
- In automount mode set `source.eject: never`; the service lifecycle owns unmount;
- Uninstall only removes the fixed paths managed by this tool and never deletes
  configuration, ledger or photos;
- Rendered services use the absolute installed command path and do not depend on
  a repository or `.venv`;
- Failures return 1; platform, permission or usage errors return 2.

---

## 19. `preview`: local target path preview

```bash
nasphotosync preview [DEVICE] [options]
```

A fully offline local preview: it never contacts the NAS, does not build a target
backend, and does not need OpenSSH, the WebDAV extra, a password file, or host
keys. It does not hash, upload, write manifest/ledger/outbox/cache content (if
cache permissions are abnormal it only writes an internal untrusted isolation
marker and degrades to not using that cache), eject the card, play sounds, send
desktop notifications, or run external hooks.

| Option | Description |
|---|---|
| `DEVICE` | Device name such as `sda1`; uses balanced detection for that device |
| `--mount-point PATH` | Explicit mount point (manual policy), skips volume enumeration |
| `--full-hash` | Ignore local fast skip and treat every photo as a candidate for preview (no hashing) |
| `--no-fast-path` | Same as `--full-hash` |
| `--json` | Emit machine-readable JSON on stdout; logs still go to stderr and the log file |

Without a device or mount point, it enumerates candidate volumes with the same
strict policy as `sync`. `DEVICE` and `--mount-point` cannot be used together.

Examples:

```bash
nasphotosync preview
nasphotosync preview sda1
nasphotosync preview --mount-point /media/user/SD_CARD
nasphotosync preview --mount-point E:\
nasphotosync preview --json
```

The output includes the mount point, card identity, local cache/manifest
availability, fast-skip classification counts, a source → target preview (100
items by default), and a target directory summary. It only reads existing local
`cache.db` and `manifest.db`; missing or unreadable files are neither created
nor repaired, and classification degrades to “all candidates” with warnings.
Because it does not pull the latest NAS ledger, classification is a local-state
estimate and may show more candidates than an online sync.

| Command | NAS access | Description |
|---|---|---|
| `preview` | No | Fully local and read-only; use when offline or the NAS is unreachable |
| `sync --dry-run` / `watch --dry-run` | Yes (read-only) | Online rehearsal: reads the latest ledger and checks target writability; never writes to the NAS, hashes, uploads, or writes the manifest |

### 19.1 Machine-readable output (`preview --json`)

stdout contains exactly one JSON object:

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
    "processed_hashes": 1790,
    "manifest_available": true,
    "manifest_initialized": true
  },
  "counts": {"total": 737, "trusted": 737, "candidate": 0, "l0": 737, "l1": 0},
  "candidates": [],
  "warnings": [],
  "detail": ""
}
```

`status` is one of `success`, `no_photos`, `not_camera_card`, `mount_not_found`,
`error`. `warnings` contains stable English codes (such as
`local_cache_missing`, `manifest_missing`, `manifest_uninitialized`) that are
never translated. `candidates` contains all candidates (not truncated to the
human 100-item limit) with `source`, `target`, and `size`. JSON field names,
status values, warning codes, and exit codes are never translated.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
