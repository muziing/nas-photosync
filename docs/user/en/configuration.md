# Configuration Reference

> Document type: configuration reference
> Status: current (v2)
> Platforms: Linux / Windows
> Last updated: 2026-12-14

[简体中文](../configuration.md) | **English**

This page is the authoritative reference for the **v2** configuration. v2 is
grouped by `source`, `destination`, `transfer`, `state`, `cache`, and
`feedback`. Legacy files are migrated in memory; persist the migration with
`nasphotosync config migrate --write`.

For installation steps see [`install-nas.md`](install-nas.md),
[`install-linux-desktop.md`](install-linux-desktop.md),
[`install-linux-headless.md`](install-linux-headless.md), and
[`install-windows.md`](install-windows.md).

---

## 1. Location

| Platform | Default path |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<user>\.config\nas-photosync\config.yaml` |

The file is created on first run. You can also pass `--config` explicitly.

Generate a template:

```bash
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile nas-docker
```

Migrate a legacy file:

```bash
nasphotosync config migrate --dry-run
nasphotosync config migrate --write
```

A `config.yaml.bak` backup is kept.

---

## 2. Minimal configuration

### 2.1 SSH/SFTP

```yaml
config_version: 2

destination:
  backend: sftp
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "192.168.1.10"
    port: 22
    username: "photos"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat

timezone: "Asia/Shanghai"
```

### 2.2 Local directory or mounted share

```yaml
config_version: 2

destination:
  backend: local
  local:
    photos_dir: "/mnt/nas/Photos"
    ledger_dir: "/mnt/nas/.nas-photosync/ledger"

photos:
  layout: flat
```

`backend: local` covers running directly on the NAS, Docker bind mounts, and
SMB/WebDAV/NFS shares already mounted by the operating system.

---

## 3. Loading and migration

- YAML is deep-merged with v2 defaults;
- legacy top-level keys are migrated in memory with a warning;
- run `config migrate --write` to persist the v2 format;
- invalid values fall back to defaults and log a warning.

Migration map:

| Legacy | v2 |
|---|---|
| `nas.*` | `destination.sftp.*` |
| `photos.root` | `destination.photos_root` |
| `ledger.remote_path` | `destination.ledger_root` |
| `ledger.local_dir` | `state.ledger_dir` |
| `ledger.outbox_dir` | `state.outbox_dir` |
| `storage.eject_after_sync` | `source.eject` |
| `watch.*` | `source.watch.*` |
| `performance.use_local_cache` | `transfer.strategy` |
| `performance.cache_*` | `cache.*` |
| `database.path` | `state.database` |
| `database.manifest_path` | `state.manifest` |
| `upload.*` | `transfer.*` |
| `sound.*` / `notifications.*` | `feedback.*` |

---

## 4. `destination`

| Key | Default | Description |
|---|---|---|
| `destination.backend` | `sftp` | `sftp` or `local`; other backends are reserved |
| `destination.photos_root` | `/volume1/Photos` | NAS photo root for remote backends |
| `destination.ledger_root` | `/volume1/.nas-photosync/ledger` | NAS ledger root |

`destination.local.photos_dir` and `local.ledger_dir` are used when
`backend: local`. Use `destination.sftp.*` for SSH connection settings.

`webdav`, `smb`, and `ftp` blocks are reserved and currently rejected at
runtime. Mount the share in the OS and use `backend: local` instead.

---

## 5. `source`

| Key | Default | Description |
|---|---|---|
| `source.mount_point` | `""` | Explicit mount point; empty means discover |
| `source.scan_roots` | `[]` | Extra roots such as `["/cards"]` |
| `source.discovery` | `auto` | `auto`, `lsblk`, or `fs` |
| `source.policy` | `balanced` | `strict`, `balanced`, or `manual` |
| `source.eject` | `auto` | `auto`, `always`, or `never` |
| `source.card_id` | `auto` | `auto` or `off` |

Use `discovery: fs` and `scan_roots` in containers. Set `eject: never` on a
NAS, in containers, and for mounted network shares.

`source.scan_roots` and `source.discovery` are intended for container/NAS
deployments. With `source.watch.loop`, `watch` waits for the card to be removed
after each sync and then waits for the next card.

`source.card_id: off` skips block-device UUID reads, at the cost of disabling
fast-skip entirely: every insertion re-hashes everything. In containers, mount
`/run/udev` read-only to keep the card identity; only use `off` when the
container genuinely cannot read the UUID (see
[`install-nas-docker.md`](install-nas-docker.md) section 2).

> YAML 1.1 parses unquoted `off` / `no` as booleans. The parser treats `False`
> as `off` and `True` as `on`, so `card_id: off` and `card_id: "off"` are
> equivalent. The same applies to `sound.mode`, `notifications.mode`,
> `upload.verify.mode`, `upload.remote_fsync`, and any other field whose
> allowed values include `off`.

`source.watch` controls polling:

```yaml
source:
  watch:
    poll_interval_sec: 1.0
    settle_sec: 2.0
    timeout_sec: 0
    loop: false
    loop_interval_sec: 10.0
    removed_settle_sec: 5.0
```

---

## 6. `transfer`

| Key | Default | Description |
|---|---|---|
| `transfer.strategy` | `auto` | `auto`, `stage`, or `direct` |
| `transfer.verify.mode` | `size` | `off`, `size`, `hash`, `sample`, or `auto` |
| `transfer.verify.sample_percent` | `10` | Hash sample percentage |
| `transfer.timeout.mode` | `auto` | `auto` or `fixed` |
| `transfer.timeout.base_sec` | `300` | Base budget or fixed timeout |
| `transfer.timeout.min_speed_mib_s` | `2.0` | Assumed minimum throughput |
| `transfer.timeout.max_sec` | `21600` | Per-file upper bound |
| `transfer.temp.max_age_hours` | `72` | Stale `.temp` cleanup |
| `transfer.remote_fsync` | `auto` | `auto` or `off` |
| `transfer.require_atomic_rename` | `true` | Require atomic no-overwrite placement |

`stage` copies to the local cache first; `direct` hashes on the card and
uploads from it. `auto` currently behaves like `stage`.

`hash` verification requires target-side SHA-256; `size` only detects
truncation. `require_atomic_rename: true` refuses to run on backends that
cannot place files without overwriting.

---

## 7. `ledger`, `state`, and `cache`

`ledger` contains `host_id`, `verify_segments`, and `segment_max_events`.
`state` contains local paths for the database, manifest, ledger mirror,
outbox, journal, and lock. Empty overrides derive from `state.dir`.

`cache` contains `dir`, `max_size_gb`, `min_free_gb`, `retention_days`, and
`cleanup_on_success`.

The effective cache limit is:

```text
min(max_size_gb, free space - min_free_gb)
```

If the result is not positive, the sync fails before copying.

---

## 8. Other groups

- `photos.layout`: `flat` or `monthly`;
- `media.include_videos`: whether to scan and detect videos inside `DCIM`
  (default `true`; HEIF is always treated as a photo);
- `fast_skip`: `known`, `verify_sample`, `full_hash_interval_days`;
- `audit`: `hash_mode`, `nice`, `ionice_class`;
- `logging`: `level`, `file`, `max_size_mb`, `backup_count`;
- `feedback`: `sound` and `notifications`;
- `timezone` and `language`.

For the full default file and common scenarios, see the Chinese reference
[`../configuration.md`](../configuration.md); the key names and defaults are
identical.

---

## 9. Verify

```bash
nasphotosync doctor
nasphotosync doctor --json
nasphotosync status
nasphotosync inspect
nasphotosync watch --dry-run
```
