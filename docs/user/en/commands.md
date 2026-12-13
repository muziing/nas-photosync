# Command Reference

> Document type: Command reference
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-12

[简体中文](../commands.md) | **English**

The command entry point is `nasphotosync`. Inside the source directory you can run
it as `uv run nasphotosync ...`, or directly as `nasphotosync ...` after
activating the virtual environment.

```bash
cd /path/to/nas-photosync
uv run nasphotosync --help
```

With no subcommand it is equivalent to `sync`:

```bash
uv run nasphotosync          # same as nasphotosync sync
```

---

## 1. Global option

| Option | Description |
|---|---|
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
| `--verify-sample N` | Number of trusted photos to spot-check this run; 0 disables |
| `--dry-run` | Scan and classify only; preview source → target; no hashing, upload or manifest writes |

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

---

## 3. `watch`: wait for one card and sync once

```bash
nasphotosync watch [options]
```

| Option | Description |
|---|---|
| `--timeout SEC` | Wait timeout; 0 means no limit; defaults to `watch.timeout_sec` |
| `--interval SEC` | Polling interval; defaults to `watch.poll_interval_sec` |
| `--mount-point PATH` | Only check the given mount point, skip platform enumeration |
| `--no-eject` | Do not eject the SD card this run |
| `--full-hash` | Force a full SHA-256 |
| `--no-fast-path` | Same as `--full-hash` |
| `--verify-sample N` | Spot-check count for this run |
| `--dry-run` | Scan and classify only; preview source → target; no hashing, upload or manifest writes |
| `--config PATH` | Configuration file; allowed before or after `watch` |

Examples:

```bash
nasphotosync watch
nasphotosync watch --timeout 600
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
nasphotosync watch --no-eject
nasphotosync watch --dry-run
```

Key behavior:

- idle waiting holds no operation lock;
- the actual sync takes the local lock; exit code 1 when it is held;
- it syncs once and then exits;
- with several valid cards, only the first by path order is processed.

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

The output reports the strict / balanced / manual verdicts and any rejection
reasons.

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

It requires the NAS to be reachable and the host key to be present in
`known_hosts`.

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
directory for the first time.

### `ledger export`

```bash
nasphotosync ledger export --out FILE
```

Merges every `.jsonl` segment of the local ledger mirror into one file, for
backup or analysis.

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
nasphotosync audit [--hash] [--adopt]
```

| Option | Description |
|---|---|
| none | List ledger segments and their state |
| `--hash` | Compute SHA-256 for every photo on the NAS, checking missing files, changed content and unregistered files |
| `--adopt` | Adopt unregistered files on the NAS (usually together with `--hash`) |

Examples:

```bash
nasphotosync audit
nasphotosync audit --hash
nasphotosync audit --hash --adopt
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
| 1 | Sync failed, or the lock is held |
| 2 | `watch` argument / configuration / environment error (such as missing OpenSSH commands) |
| 3 | `watch --timeout` expired |
| 130 | Interrupted by the user with Ctrl+C |

### `inspect`

| Exit code | Meaning |
|---|---|
| 0 | At least one volume was detected as a camera card |
| 1 | No camera card detected |
| 2 | The path does not exist or the configuration failed to load |

### Maintenance commands

`status`, `ledger`, `rebuild`, `reconcile`, `audit`, `restore` and `ignore`
usually return:

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | Runtime failure: lock held, NAS unreachable, host key missing from `known_hosts`, ... |
| 2 | Invalid arguments |

---

## 13. Locks and concurrency

- `sync` uses a non-blocking lock: a udev-triggered run skips benignly and
  returns 0 when another job is running, while a manual run returns 1;
- `watch` only takes the lock while actually syncing;
- maintenance commands use a blocking lock and wait for a running sync to finish;
- the current version has no multi-card concurrency or queue.

---

## 14. Logs

- `watch` and manual `sync` write to `logging.file`;
- udev and systemd timers also write to the journal.

```bash
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
sudo journalctl -u nas-photosync-trigger@* -f
```
