# Configuration Reference

> Document type: configuration reference
> Status: current (v2)
> Platforms: Linux / Windows
> Last updated: 2026-12-19

This page is the authoritative reference for the **v2** configuration. v2 is
grouped by `source`, `destination`, `transfer`, `state`, `cache`, `feedback`,
and `hooks`. Legacy files are migrated in memory; persist the migration with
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
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
```

Migrate a legacy file:

```bash
nasphotosync config migrate --dry-run
nasphotosync config migrate --write
```

A `config.yaml.bak` backup is kept.

On POSIX, the config directory is restricted to `0700` and the config file and
migration backup to `0600`; saving uses a same-directory random temporary file,
`fsync` and atomic replacement. If `config init --force` fails while saving,
the original config is preserved, and a symlink at the config path is replaced
instead of writing through it. State, cache, outbox, journal and log
directories are also restricted to `0700` when initialized, while SQLite/WAL/SHM
files, manifests, `host_id`, ledger segments/sidecars, outbox, journal, cached
photos and log files are `0600`. When an existing config is readable by
group/other, loading warns and tries to tighten it to `0600`; if tightening is
impossible (for example on a read-only mount), it only warns and continues
loading. Windows does not apply POSIX permission-bit semantics.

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
- mostly invalid values fall back to defaults and log a warning; invalid `watch`
  settings make the command exit with an error, and any entry in
  `hooks.commands` with an invalid field is disabled as a whole with a warning;
- numeric fields reject `NaN`/`Infinity`, conversion overflow and clearly
  oversized values: `watch` seconds settings fail with exit code 2, while other
  float/seconds/volume settings fall back to defaults with a warning. Integer
  settings are capped at `2147483647` and float seconds at 10 years
  (`315360000` seconds).

### 3.1 Migration map (v1 → v2)

| Legacy | v2 |
|---|---|
| `nas.*` | `destination.sftp.*` |
| `photos.root` | `destination.photos_root` |
| `photos.layout` | `photos.layout` |
| `ledger.remote_path` | `destination.ledger_root` |
| `ledger.local_dir` | `state.ledger_dir` |
| `ledger.outbox_dir` | `state.outbox_dir` |
| `ledger.host_id` / `verify_segments` / `segment_max_events` | `ledger.*` |
| `storage.eject_after_sync` | `source.eject` |
| `watch.*` | `source.watch.*` |
| `performance.use_local_cache` | `transfer.strategy` (`stage` / `direct`) |
| `performance.cache_*` | `cache.*` |
| `database.path` | `state.database` |
| `database.manifest_path` | `state.manifest` |
| `upload.*` | `transfer.*` |
| `sound.*` / `notifications.*` | `feedback.sound.*` / `feedback.notifications.*` |
| — | `config_version: 2` |

---

## 4. `destination`

| Key | Default | Description |
|---|---|---|
| `destination.backend` | `sftp` | `sftp`, `local`, or `webdav` (WebDAV requires the `nas-photosync[webdav]` extra); native `smb` and `ftp` are not supported |
| `destination.photos_root` | `/volume1/Photos` | NAS photo root for remote backends |
| `destination.ledger_root` | `/volume1/.nas-photosync/ledger` | NAS ledger root |

### 4.1 `destination.local`

| Key | Default | Description |
|---|---|---|
| `destination.local.photos_dir` | `""` | Local/container photo directory |
| `destination.local.ledger_dir` | `""` | Local/container ledger directory |

With `backend: local`, these two directories take precedence; when empty they
fall back to `destination.photos_root` / `destination.ledger_root`. Setting them
explicitly avoids confusion between container paths and NAS logical paths.

For `ledger import --from-nas` and `audit --hash --adopt`,
`destination.photos_root` (remote backends) and
`destination.local.photos_dir` (`local` backend) must be absolute paths (POSIX
`/...` or a local absolute path), must not start with `-`, and must not contain
control characters/NUL. `local` invokes `exiftool` with an argv list and `--`
before the path; SFTP remote shell commands likewise require absolute POSIX paths
and use `--`.

### 4.2 `destination.sftp`

| Key | Default | Description |
|---|---|---|
| `destination.sftp.host` | `YOUR_NAS_HOST` | NAS host name or IP; must not start with `-` and must not contain whitespace, control characters, `/`, `\` or `@` |
| `destination.sftp.port` | `22` | SSH port; must be an integer from 1 to 65535 (booleans, floats, strings, out-of-range and empty values are rejected) |
| `destination.sftp.username` | `YOUR_NAS_USER` | SSH user; must not start with `-` and must not contain whitespace, control characters, `/`, `\`, `@` or `:` |
| `destination.sftp.key_path` | `~/.ssh/id_ed25519` | Private key path |
| `destination.sftp.known_hosts` | `~/.ssh/known_hosts` | Host key file |
| `destination.sftp.strict_host_key_checking` | `true` | Must stay `true`; explicit `false` is rejected (reported by `doctor` and `watch` preflight), non-boolean or empty values fall back to `true` with a warning |
| `destination.sftp.batch_mode` | `true` | Must stay `true` (no interactive password prompts); explicit `false` is rejected, non-boolean or empty values fall back to `true` with a warning |

On POSIX, the SSH connection-multiplexing control socket lives under
`$XDG_RUNTIME_DIR/nas-photosync` (mode `0700`, path includes `%C`); when that
directory is missing or unusable it falls back to a per-UID `0700` directory
under the temporary directory. Windows does not use SSH connection reuse.

### 4.3 `destination.webdav`

The native WebDAV backend uploads photos and synchronizes the ledger directly
over HTTP/HTTPS, for NAS devices that expose WebDAV but not SSH/SFTP. Install
the optional `nas-photosync[webdav]` extra:

```bash
uv tool install 'nas-photosync[webdav]'
pipx install 'nas-photosync[webdav]'
pip install 'nas-photosync[webdav]'
```

Keep including `[webdav]` when upgrading (or reinstall with `--force`), so the
optional dependency is not removed. To use this backend in a container, build
the image yourself with `--build-arg WITH_WEBDAV=1`; see
[`install-nas-docker.en.md`](install-nas-docker.en.md) section 4.3. Base
installs do not include `httpx` and still provide `sftp` / `local`, `--help`,
`config init`, and offline `doctor`;
WebDAV commands print an install hint and exit when the extra is missing.

Minimal configuration example (or generate it with
`config init --profile client-webdav`):

```yaml
destination:
  backend: webdav
  photos_root: "/Photos"
  ledger_root: "/.nas-photosync/ledger"
  webdav:
    url: "https://192.168.1.10:5006"
    username: "your-nas-user"
    password_file: "~/.config/nas-photosync/webdav.pass"
    verify_tls: true
    ca_file: ""
    tls_server_name: ""
    allow_insecure_http: false
    auth: "auto"
    case_sensitive: true
    use_env_proxy: false
```

| Key | Default | Description |
|---|---|---|
| `destination.webdav.url` | `""` | WebDAV root URL; must be `https://` (may include a path prefix), or `http://` only with explicit `allow_insecure_http` |
| `destination.webdav.username` | `""` | WebDAV user name |
| `destination.webdav.password_file` | `""` | Password file path containing one line; must be `chmod 600` on POSIX; symlinks, wrong owners and over-permissive files are rejected |
| `destination.webdav.verify_tls` | `true` | Verify server TLS certificate and host name; disabling warns and is not recommended |
| `destination.webdav.ca_file` | `""` | Optional PEM file for a self-signed certificate or private CA |
| `destination.webdav.tls_server_name` | `""` | Optional host name override for certificate verification and SNI when SAN does not match the URL host; requires `verify_tls: true` |
| `destination.webdav.allow_insecure_http` | `false` | Explicitly allow plaintext HTTP |
| `destination.webdav.auth` | `auto` | `auto` / `basic` / `digest`; `auto` negotiates from the 401 challenge and caches the choice |
| `destination.webdav.case_sensitive` | `true` | Whether target paths are case-sensitive |
| `destination.webdav.use_env_proxy` | `false` | Whether to use environment HTTP proxies |

Security notes:

- Keep the password only in `password_file`, never in YAML, the command line, or
  logs. The file contains one password line. On POSIX it must not grant
  group/other permissions (`chmod 600`); Windows skips the permission-bit check
  and only needs a single-line password file. On POSIX you can create it without
  echoing the password:

  ```bash
  mkdir -p ~/.config/nas-photosync
  read -rsp 'WebDAV password: ' WEBDAV_PASSWORD; echo
  (umask 077; printf '%s\n' "$WEBDAV_PASSWORD" \
    > ~/.config/nas-photosync/webdav.pass)
  unset WEBDAV_PASSWORD
  chmod 600 ~/.config/nas-photosync/webdav.pass
  ```
- Keep `verify_tls: true`. For a self-signed certificate, export it as PEM to
  `ca_file`. If the certificate SAN only contains the NAS host name (for example
  `nas-host`) while `url` uses an IP (for example
  `https://192.168.1.10:5006`), also set `tls_server_name: "nas-host"`: TCP
  still connects to the IP, while certificate verification and SNI use that
  host name, without editing system `hosts`. Update `ca_file` after renewal.
- `verify_tls: false` disables certificate verification and logs a warning; only
  use it as an explicit downgrade. Plaintext `http://` (for example
  `http://192.168.1.10:5005`) is rejected by default and requires
  `allow_insecure_http: true`; credentials travel in plaintext, so it is not
  recommended.
- `use_env_proxy` defaults to `false` so LAN NAS requests do not accidentally go
  through the system or Clash proxy; enable it only when a proxy is required.
- `url` may include a path prefix; `photos_root` / `ledger_root` are logical
  absolute paths relative to that URL root. Path segments are UTF-8 URL encoded,
  and paths containing `.` / `..` are rejected.
- It shares the same photo layout and ledger format with `sftp` / `local`, so the
  same photo and ledger directories can be shared between backends.

Capabilities and limitations:

- WebDAV has no server-side SHA-256: same-name conflict reuse,
  `transfer.verify.mode: hash/sample`, and `audit --hash` stream download files
  and compute hashes on the client, adding download traffic. Default `size`
  verification only queries remote size.
- WebDAV has no remote fsync; durability depends on the server.
- WebDAV has no remote shell: `ledger import --from-nas` and
  `audit --hash --adopt` stream each candidate file to the client to compute
  hashes and parse metadata, requiring extra download traffic and local
  temporary disk space for the largest single file.
- Atomic no-overwrite depends on server `MOVE Overwrite: F` (plus a pre-check
  before placement); if MOVE is unsupported uploads fail safely and never fall
  back to overwriting. Uploads use one sequential connection and do not promise
  parallel throughput.
- Single-file uploads use `transfer.timeout.*`; metadata queries and streaming
  downloads use the client's built-in connect/read-idle timeouts and do not cap
  long transfers that keep making progress.

### 4.4 Unsupported SMB/FTP backends

NAS PhotoSync does not provide native SMB/FTP backends and no longer keeps
config placeholders; setting `destination.backend` to `smb` or `ftp` fails with
a clear error. To use SMB/NFS, mount the share in the operating system and use
`backend: local`. When the NAS does not offer or you do not want to enable SSH,
prefer the native `backend: webdav`, which covers the no-SSH scenario for almost
all NAS devices.

---

## 5. `source`

| Key | Default | Description |
|---|---|---|
| `source.mount_point` | `""` | Explicit mount point; empty means discover |
| `source.scan_roots` | `[]` | Extra roots such as `["/cards"]` |
| `source.discovery` | `auto` | `auto`, `lsblk`, or `fs` |
| `source.eject` | `auto` | `auto`, `always`, or `never` |
| `source.card_id` | `auto` | `auto` or `off` |

`source.discovery`:

- `auto`: prefer block-device enumeration, falling back to default directories;
- `lsblk`: Linux block-device enumeration only;
- `fs`: only scan `scan_roots` and platform default directories, for
  containers/NAS.

`source.scan_roots` and `source.discovery` are intended for container/NAS
deployments; with `source.watch.loop` enabled, `watch` waits for the card to be
removed after each sync and then waits for the next card.

Set `source.eject: never` on a NAS host, in containers, and for mounted network
shares. On headless servers using `system install-udev --automount`, also set it
to `never`: the systemd service lifecycle owns mounting and unmounting, even when
`source.eject` is `never`, the service still unmounts the helper-owned mount
when it exits. Benign non-camera cards and empty cards that never contact the NAS
are cleaned up the same way.

`source.card_id: off` skips block-device UUID reads, at the cost of disabling
fast-skip entirely: every insertion re-hashes everything. In containers, mount
`/run/udev` read-only to keep the card identity; only use `off` when the
container genuinely cannot read the UUID (see
[`install-nas-docker.md`](install-nas-docker.md) section 2).

> The detection strategy is chosen by the command entry point: udev uses
> `strict`, automatic `watch` enumeration uses `balanced`, explicit
> `--mount-point` uses `manual`, and `sync` uses `strict` without a device and
> `balanced` with an explicit device. The legacy `source.policy` key is
> deprecated and ignored with a warning; run
> `nasphotosync config migrate --write` to remove it. See
> [`supported-cards.md`](supported-cards.md).

> YAML 1.1 parses unquoted `off` / `no` as booleans. The parser treats `False`
> as `off` and `True` as `on`, so `card_id: off` and `card_id: "off"` are
> equivalent. The same applies to `feedback.sound.mode`,
> `feedback.notifications.mode`, `transfer.verify.mode`,
> `transfer.remote_fsync`, and any other field whose allowed values include
> `off`.

### 5.1 `source.watch`

| Key | Default | Description |
|---|---|---|
| `source.watch.poll_interval_sec` | `1.0` | Polling interval |
| `source.watch.settle_sec` | `2.0` | Settle wait after detecting a card |
| `source.watch.timeout_sec` | `0` | Wait timeout; `0` means no limit |
| `source.watch.loop` | `false` | Keep waiting in a loop (recommended `true` in containers) |
| `source.watch.loop_interval_sec` | `10.0` | Idle interval between loop rounds |
| `source.watch.removed_settle_sec` | `5.0` | Card-removal confirmation time |

All `source.watch.*` seconds fields must be finite and no greater than 10 years
(`315360000` seconds); `poll_interval_sec` must be greater than 0 and the other
fields must not be negative. `NaN`, `Infinity`, invalid strings, negative
numbers or oversized values make `watch` fail before starting with exit code 2
instead of silently accepting an abnormal interval.

---

## 6. `transfer`

| Key | Default | Description |
|---|---|---|
| `transfer.strategy` | `auto` | `auto`, `stage`, or `direct` |
| `transfer.verify.mode` | `size` | `off`, `size`, `hash`, or `sample` |
| `transfer.verify.sample_percent` | `10` | Hash sample percentage |
| `transfer.timeout.mode` | `auto` | `auto` or `fixed` |
| `transfer.timeout.base_sec` | `300` | Base budget or fixed timeout |
| `transfer.timeout.min_speed_mib_s` | `2.0` | Assumed minimum throughput |
| `transfer.timeout.max_sec` | `21600` | Per-file upper bound |
| `transfer.rename.timeout_sec` | `60` | Timeout for one remote final-placement/rename attempt (seconds); must be positive |
| `transfer.rename.retries` | `1` | Extra retries after a failed rename; non-negative integer, `0` disables retries |
| `transfer.rename.retry_backoff_sec` | `1.0` | Fixed wait before each rename retry (seconds); non-negative, `0` retries immediately |
| `transfer.temp.max_age_hours` | `72` | Stale `.temp` cleanup |
| `transfer.remote_fsync` | `auto` | `auto` or `off` |
| `transfer.require_atomic_rename` | `true` | Require atomic no-overwrite placement; refuse to run when unsupported |

> `transfer.verify.mode: auto` is deprecated and is no longer silently treated
> as `off`; configuring `auto` logs a warning and falls back to the default
> `size` verification. Write `off`, `size`, `hash`, or `sample` explicitly when
> a different strength is desired.

- `stage`: copy to the local SSD cache first, then upload;
- `direct`: hash on the card and upload directly;
- `auto`: currently equivalent to `stage`; if a single candidate exceeds the
  effective local cache limit, that run automatically switches to direct upload;
- All target backends support `verify.mode: hash` and `sample`: `local` and SFTP
  compute SHA-256 on the target side, while WebDAV streams the file to the
  client to compute it (adding download traffic and time);
- `verify.mode: size` only detects truncation or empty files;
- `require_atomic_rename: true` refuses to run with status
  `target_unsupported` when the backend cannot place files atomically without
  overwriting, avoiding silent degradation of the safety semantics; set it to
  `false` to allow the degraded upload with a logged warning (the current
  `local`, `sftp`, and `webdav` backends all support it);
- `transfer.rename.*` controls the timeout and retries for final photo
  placement (SFTP `ln`/`mv -n`, WebDAV `MOVE Overwrite: F`); the `local`
  backend uses a local filesystem hard link and is not affected by this
  policy. After an SFTP timeout/non-zero exit or a WebDAV
  timeout/disconnect/408/429/5xx, the backend probes the final and temp file
  states and retries only when the temp file still exists and the final file
  is absent; an existing final file is never overwritten and continues through
  conflict reuse or the hash suffix. Exhausted retries make a best effort to
  clean up the temp file and fail the photo (no ledger event); the next sync
  uploads it again, or recovers via conflict reuse/the hash suffix if the
  final file actually exists. Invalid values warn and fall back to the
  defaults. Ledger segment writes (overwrite replacement) are outside this
  retry policy.

Verification modes:

| Value | Behavior | Cost |
|---|---|---|
| `off` | Only check the transfer command exit code | Lowest |
| `size` | Compare the target file size (default) | Low |
| `hash` | Verify the remote file SHA-256: on-target for `local`/SFTP, streamed to the client for WebDAV | Highest |
| `sample` | Compare size for all files and hash a percentage | Medium |

---

## 7. `ledger`, `state`, and `cache`

### 7.1 `ledger`

| Key | Default | Description |
|---|---|---|
| `ledger.host_id` | `""` | Host identifier; generated when empty; when set it must match `[A-Za-z0-9._-]{1,64}` and not be `.`/`..` |
| `ledger.verify_segments` | `true` | Verify `.sha256` on normal pulls; strict pulls (e.g. `verify-card`) always verify and ignore `false` |
| `ledger.segment_max_events` | `500` | Maximum events per segment |

A non-empty `ledger.host_id` is used as a path component for the outbox,
journal, remote ledger host directory and temporary-file prefix. It only
accepts 1–64 letters, digits, `.`, `_` and `-`, and must not be `.` or `..`;
an invalid configured value is rejected with an error, YAML `null` means not
configured (auto-generated), and other non-string types are rejected. If the
existing local `host_id` file is invalid, empty or unreadable, a warning is
logged and a new valid identifier is generated. After regeneration, local
mirror, outbox and journal directories belonging to the old identifier are not
migrated or deleted automatically; review or clean them manually based on the
warning.

The NAS ledger root is `destination.ledger_root` for remote backends, or
`destination.local.ledger_dir` for `backend: local`. Setting
`ledger.verify_segments: false` only affects normal pulls and logs a warning;
strict pulls (such as `verify-card`) always verify segment checksums and treat
missing or mismatched sidecars as incomplete/failed. Ledger event fields and
paths are strictly validated, and outbox segments are written atomically and
parsed strictly before pushing; truncated or invalid outbox segments are kept
and reported as errors.

### 7.2 `state`

| Key | Default | Description |
|---|---|---|
| `state.dir` | `~/.local/share/nas-photosync` | Local state root |
| `state.database` | `""` | SQLite cache override |
| `state.manifest` | `""` | Card manifest override |
| `state.ledger_dir` | `""` | Local ledger mirror override |
| `state.outbox_dir` | `""` | Outbox override |
| `state.journal_dir` | `""` | Upload journal override |
| `state.lock_path` | `""` | Operation lock override |

Empty values derive from `state.dir`. The outbox holds events not yet pushed to
the NAS; **do not delete it casually**. On POSIX, the state directory and local
mirror/outbox/journal directories are restricted to `0700` and sensitive files
inside them to `0600`; `doctor` reports overly broad permissions, owner
mismatches or symlinks for config, state and cache paths as warnings (Windows
skips permission-bit checks).

### 7.3 `cache`

| Key | Default | Description |
|---|---|---|
| `cache.dir` | `~/.cache/nas-photosync` | Local cache directory |
| `cache.max_size_gb` | `20` | Cache size limit |
| `cache.min_free_gb` | `5` | Free space to keep |
| `cache.retention_days` | `7` | Keep stale sessions for this many days; `0` disables |
| `cache.cleanup_on_success` | `true` | Clean the current staging batch after success |

Effective cache limit:

```text
min(max_size_gb, free space - min_free_gb)
```

If the result is not positive, the sync fails before copying.

---

## 8. `photos`, `media`, `fast_skip`, and `audit`

### 8.1 `photos`

| Key | Default | Values | Description |
|---|---|---|---|
| `photos.layout` | `flat` | `flat` / `monthly` | Target directory layout |

`monthly` creates `YYYY-MM` subdirectories from the capture month.
`photos.layout` only affects future uploads: changing it does not move existing
files, and there is no migration or reorganization tool for existing files.
`flat` and `monthly` may coexist long-term without affecting sync, reconcile,
audit or restore. Choose the layout at the start and avoid frequent switching;
do not move NAS files manually to simulate a migration.

### 8.2 `media`

| Key | Default | Values | Description |
|---|---|---|---|
| `media.include_videos` | `true` | `true` / `false` | Scan and recognize videos inside `DCIM` |

When disabled, videos are neither scanned nor used as card-detection evidence;
a video-only DCF directory is treated as empty. HEIF/HEIC/HIF always count as
photos and are unaffected. Video-only directory layouts such as
`PRIVATE/M4ROOT`, AVCHD and `MP_ROOT` are not supported.

### 8.3 `fast_skip`

| Key | Default | Description |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` enables, `off` disables (all photos get a full SHA-256) |
| `fast_skip.verify_sample` | `50` | Trusted photos spot-checked per run; `0` disables |
| `fast_skip.full_hash_interval_days` | `0` | Full-hash reminder interval; `0` disables |
| `fast_skip.verified_ttl_days` | `0` | Trust manifest entries fully verified within the last N days; `0` disables the window |

Fast skip only trusts local manifest entries that were fully hashed before
(a valid `verified_ts`); `verified_ttl_days` further limits their validity.
Expired or clearly future-dated entries do not use L0, and `verify-card --quick`
marks them as `unverified`. The value must be a non-negative integer; values
above 36500 days (about 100 years) are clamped to 36500 with a warning; `0`
disables the time window. This setting does not change the immediate full-hash
behavior of `--full-hash` / `--no-fast-path`. On POSIX the manifest and ledger
cache databases, WAL/SHM sidecars and parent directory must stay
`0600`/`0700`, owned by the current user and free of symlinks; any permission
anomaly is logged and tightened, and during sync the untrusted ledger cache is
cleared and rebuilt from the strict remote ledger, fast skip is disabled for
that run, and staged hashes are not written to the manifest as verified. See
[`daily-use.md`](daily-use.md) section 3 for the full trust boundary.

### 8.4 `audit`

| Key | Default | Description |
|---|---|---|
| `audit.nice` | `19` | nice value for remote hashing |
| `audit.ionice_class` | `3` | ionice class for remote hashing |

`audit --hash` always follows target capabilities and has no extra mode switch.
The legacy `audit.hash_mode` key is deprecated and ignored with a warning; run
`nasphotosync config migrate --write` to remove it.

`nice` / `ionice` only apply to backends with a remote shell; `nice` must be an
integer in `-20`–`19` and `ionice_class` an integer in `0`–`3`. Invalid types
or out-of-range values are logged as a warning and ignored.

---

## 9. `logging`, `feedback`, and language

### 9.1 `logging`

| Key | Default | Description |
|---|---|---|
| `logging.level` | `INFO` | Log level |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | Log file; empty means stdout/stderr only |
| `logging.max_size_mb` | `10` | Maximum size per log file |
| `logging.backup_count` | `5` | Rotated log files to keep |

On POSIX, the log directory is `0700`, and log files plus newly rotated files
are `0600`; existing loose log files are tightened, and a symlinked log path is
refused.

### 9.2 `feedback`

```yaml
feedback:
  sound:
    mode: auto          # auto | desktop | buzzer | off
    volume: 0.8
    success_pattern: rising
    failure_pattern: falling
  notifications:
    mode: auto          # auto | always | off
    timeout_sec: 6
    notify_no_photos: true
    notify_started: true
    notify_ejected: true
    show_mount_point: true
```

On containers, NAS-local runs and headless systems, set sound and notifications
to `"off"`.

### 9.3 `hooks`

External command hooks are used for headless push notifications or post-sync
integration (for example, triggering an album scan). No third-party service
adapter is built in:

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

| Key | Default | Description |
|---|---|---|
| `hooks.commands` | `[]` | Hook command list; an empty list disables hooks |
| `hooks.commands[].command` | required | argv list or string; strings are split with `shlex.split`, no shell by default |
| `hooks.commands[].events` | required | Event list: `success`, `no_photos`, `partial`, `failure`, `dry_run` |
| `hooks.commands[].timeout_sec` | `10` | Per-command timeout in seconds; must be a finite positive number |

Events:

| Event | Trigger |
|---|---|
| `success` | Sync finished with `uploaded > 0` and no failures |
| `no_photos` | Empty card or no new photos |
| `partial` | Partial success: `uploaded > 0` with failures |
| `failure` | Non-benign failure; also covers `watch` config errors, preflight failures and wait timeouts |
| `dry_run` | `sync/watch --dry-run` finished; ordinary success/failure subscribers do not receive it. `preview` is a local read-only diagnostic and triggers no hooks |

- Benign skips such as ordinary USB drives and lock contention do not trigger
  hooks;
- Any invalid entry is disabled with a warning;
- Commands receive a UTF-8 JSON object on stdin and `NASPHOTOSYNC_*` environment
  variables;
- Timeouts, non-zero exits and missing commands only log a warning and never
  change the sync result or exit code;
- stdout/stderr are captured and never pollute `sync --json`;
- argv lists are recommended, especially on Windows; use a wrapper script when
  pipes or redirection are needed;
- Do not put tokens or topic names in command arguments; read them from
  environment variables or a protected file in the script;
- See [`notifications.md`](notifications.md) for the headless push example
  (ntfy);
- See
  [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)
  for the complete payload and contract.

### 9.4 Language and time zone

| Key | Default | Description |
|---|---|---|
| `timezone` | `Asia/Shanghai` | IANA time zone used when GPS is unavailable |
| `language` | `auto` | `auto`, `en`, or `zh-Hans` |

---

## 10. Full default configuration

```yaml
config_version: 2

source:
  mount_point: ""
  scan_roots: []
  discovery: auto
  eject: auto
  card_id: auto
  watch:
    poll_interval_sec: 1.0
    settle_sec: 2.0
    timeout_sec: 0
    loop: false
    loop_interval_sec: 10.0
    removed_settle_sec: 5.0

destination:
  backend: sftp
  photos_root: /volume1/Photos
  ledger_root: /volume1/.nas-photosync/ledger
  local:
    photos_dir: ""
    ledger_dir: ""
  sftp:
    host: YOUR_NAS_HOST
    port: 22
    username: YOUR_NAS_USER
    key_path: ~/.ssh/id_ed25519
    known_hosts: ~/.ssh/known_hosts
    strict_host_key_checking: true
    batch_mode: true
  webdav:
    url: ""
    username: ""
    password_file: ""
    verify_tls: true
    ca_file: ""
    tls_server_name: ""
    allow_insecure_http: false
    auth: auto
    case_sensitive: true
    use_env_proxy: false

photos:
  layout: flat

media:
  include_videos: true

ledger:
  host_id: ""
  verify_segments: true
  segment_max_events: 500

transfer:
  strategy: auto
  verify:
    mode: size
    sample_percent: 10
  timeout:
    mode: auto
    base_sec: 300
    min_speed_mib_s: 2.0
    max_sec: 21600
  rename:
    timeout_sec: 60
    retries: 1
    retry_backoff_sec: 1.0
  temp:
    max_age_hours: 72
  remote_fsync: auto
  require_atomic_rename: true

state:
  dir: ~/.local/share/nas-photosync
  database: ""
  manifest: ""
  ledger_dir: ""
  outbox_dir: ""
  journal_dir: ""
  lock_path: ""

cache:
  dir: ~/.cache/nas-photosync
  max_size_gb: 20
  min_free_gb: 5
  retention_days: 7
  cleanup_on_success: true

fast_skip:
  known: auto
  verify_sample: 50
  full_hash_interval_days: 0
  verified_ttl_days: 0

audit:
  nice: 19
  ionice_class: 3

logging:
  level: INFO
  file: ~/.local/share/nas-photosync/logs/nasphotosync.log
  max_size_mb: 10
  backup_count: 5

feedback:
  sound:
    mode: auto
    volume: 0.8
    success_pattern: rising
    failure_pattern: falling
  notifications:
    mode: auto
    timeout_sec: 6
    notify_no_photos: true
    notify_started: true
    notify_ejected: true
    show_mount_point: true

hooks:
  commands: []

timezone: Asia/Shanghai
language: auto
```

---

## 11. Common scenarios

### Use a local directory or mounted share

```yaml
destination:
  backend: local
  local:
    photos_dir: /mnt/nas/Photos
    ledger_dir: /mnt/nas/.nas-photosync/ledger
```

### Run in a container (template)

```bash
nasphotosync config init --profile nas-docker
```

The template uses `backend: local`, `/photos`, `/ledger`, `/state`, `/cache` and
`/cards`, enables `watch.loop`, and turns off eject and desktop feedback.

### Keep the SD card mounted

```yaml
source:
  eject: never
```

Note: with the headless `system install-udev --automount` mode, the service
lifecycle exclusively owns mounts and unmounts even when `source.eject` is
`never`. To keep the card mounted, do not enable `--automount`; use fstab/udisks
or a manual mount instead.

### Reduce insert notifications

```yaml
feedback:
  notifications:
    notify_started: false
    notify_ejected: false
```

### Headless notifications or post-sync integration

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
```

See [`notifications.md`](notifications.md) for the wrapper script and ntfy
example.

### Switch to monthly directories

```yaml
photos:
  layout: monthly
```

> Note: switching affects only future uploads. Existing files are not moved and
> there is no layout migration tool. Old and new layouts will coexist; if you
> want a uniform directory structure, choose the layout at the start.

### Slow link or large videos

```yaml
transfer:
  timeout:
    min_speed_mib_s: 1.0
    max_sec: 28800
```

---

## 12. Verify after changes

```bash
# Configuration and target preflight
nasphotosync doctor

# Machine-readable
nasphotosync doctor --json

# Ledger status
nasphotosync status

# Read-only card detection
nasphotosync inspect

# Local read-only preview (no NAS access, no writes)
nasphotosync preview
```

If a command reports a configuration error, check YAML indentation, quoting and
paths first. For legacy files, inspect the migration with
`nasphotosync config migrate --dry-run`.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
