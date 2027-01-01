# Configuration Reference

> Document type: configuration reference
> Status: current (v2)
> Platforms: Linux / Windows
> Last updated: 2027-01-01

This page is the authoritative reference for the **v2** configuration. v2 is
grouped by `source`, `destination`, `transfer`, `state`, `cache`, `feedback`,
and `hooks`. Legacy files are migrated in memory; persist the migration with
`nasphotosync config migrate` (writes by default; `--write` is explicit, and
`--dry-run` only previews). Use this page to look up fields, defaults, and common
changes; for first-time setup prefer the interactive wizard in
[`quickstart.en.md`](quickstart.en.md).

## Find a setting by task

| I want to... | See |
|---|---|
| Set up for the first time or edit an existing config | Section 1.2 here, [`commands.en.md`](commands.en.md) section 15.2 |
| Use a local directory or mounted share | Sections 2.2 and 4.1 here |
| Use native WebDAV without SSH | Section 4.3 here |
| Run in a container (template) | Section 2 here, [`install-nas-docker.en.md`](install-nas-docker.en.md) section 3 |
| Keep the SD card inserted, no automatic eject | Section 5 here, `source.eject` |
| Switch to monthly folders | Section 8.1 here |
| Reduce notifications or tune sound/notifications | Section 9.2 here, [`notifications.en.md`](notifications.en.md) |
| Headless notifications or post-sync integration | Section 9.3 here |
| Slow link or large video timeouts | Section 6 here, `transfer.timeout.*` |
| More common changes | Section 11 quick reference |

For installation steps see [`install-nas.en.md`](install-nas.en.md),
[`install-linux-desktop.en.md`](install-linux-desktop.en.md),
[`install-linux-headless.en.md`](install-linux-headless.en.md), and
[`install-windows.en.md`](install-windows.en.md).

---

## 1. Location

| Platform | Default path |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<user>\.config\nas-photosync\config.yaml` |

On first run the program creates a config skeleton at the default path, but
**required fields are empty by default**; fill them with
`nasphotosync config init --interactive` or edit the file by hand first. You can
also pass `--config` explicitly:

```bash
# Pass the config path explicitly; before or after the subcommand both work for watch
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

The configuration file must be saved as UTF-8 (a BOM is accepted, no BOM is
recommended); do not save it as ANSI/GBK or UTF-16. In Windows Notepad, choose
UTF-8 in “Save as”. When the encoding is invalid, the program suggests saving as
UTF-8 and returns exit code 2 without a traceback or overwriting the original
file.

### 1.1 Required fields and recommended defaults

> **Important**: the default configuration and non-container templates such as
> `client-sftp` / `client-local` / `client-webdav` leave every field that **you
> must provide** as an empty string `""`; they do not write fake host names, user
> names, or `/volume1/...` paths. `nas-docker` is a container-specific template
> with prefilled container paths (see Section 2). While a required field is still
> empty, or still holds an old-template placeholder (`YOUR_NAS_HOST`,
> `YOUR_NAS_USER`, `https://YOUR_NAS_HOST:5006`), the program treats it as
> unconfigured: `doctor`, `watch`, and `sync` report a clear error and suggest
> running `nasphotosync config init --interactive`.

Required fields you must configure per backend:

| Backend | Required fields | Notes |
|---|---|---|
| `sftp` (default) | `destination.sftp.host`, `destination.sftp.username`, `destination.photos_root`, `destination.ledger_root` | Host and user name must not be empty or legacy placeholders; photo and ledger roots must be absolute paths. `destination.sftp.key_path` has the real default `~/.ssh/id_ed25519`, but the key file must exist and be readable, with permissions no wider than `0600` on POSIX |
| `local` | `destination.local.photos_dir`, `destination.local.ledger_dir` | Considered unconfigured if both are empty; `local` falls back to `destination.photos_root` / `destination.ledger_root` only when those are configured (see section 4.1) |
| `webdav` | `destination.webdav.url`, `destination.webdav.username`, `destination.webdav.password_file`, `destination.photos_root`, `destination.ledger_root` | You must create the password file yourself; the wizard only validates its path and never asks for or writes the password |

For the following fields, empty means **automatic or derived**, not unconfigured:

- `source.mount_point`: empty means auto-detect camera cards;
- `state.database`, `state.manifest`, `state.ledger_dir`, `state.outbox_dir`,
  `state.journal_dir`, `state.lock_path`: empty means derive automatically.
  `state.database`, `state.ledger_dir` and `state.outbox_dir` derive from
  `state.dir`; `state.manifest` defaults to `manifest.db` next to
  `state.database`; `state.journal_dir` and `state.lock_path` default to
  `journal/` and `nas-photosync.lock` under the parent of `state.ledger_dir`;
- `ledger.host_id`: empty means auto-generate;
- `logging.file`: empty means stderr only (no log file is written);
- `destination.webdav.ca_file`, `destination.webdav.tls_server_name`: empty means
  no extra CA or host-name override.

Other settings have real recommended defaults (for example
`destination.sftp.port: 22`, `destination.sftp.key_path: ~/.ssh/id_ed25519`,
`destination.sftp.known_hosts: ~/.ssh/known_hosts`,
`destination.webdav.verify_tls: true`) and usually need no changes.

### 1.2 Interactive configuration wizard

Use the interactive wizard for first-time setup and later edits:

```bash
# Interactively fill the required fields for the selected backend and time zone; an existing config is edited in place
nasphotosync config init --interactive
```

- Requires both standard input and standard output to be an interactive terminal
  (TTY). In non-interactive environments it errors and suggests
  `nasphotosync config init --profile <name>` (exit code 2);
- Asks only for the chosen backend's required fields and the time zone; passing
  `--profile` preselects the backend. `--profile nas-docker` is rejected because
  the container's `/config` is mounted read-only; generate a template on the NAS
  host with `nasphotosync config init --profile nas-docker` and edit it there;
- New configuration: choose `sftp`, `local`, or `webdav` from a menu; required
  fields are not prefilled with fake values, invalid input is re-prompted, and a
  final offline validation runs after all inputs;
- Existing configuration: edited in place; current values are prefilled (press
  Enter to keep), only wizard fields are modified, and all other settings are
  preserved; old placeholders are treated as unconfigured; an invalid existing
  value must be re-entered;
- Field validation:
  - SFTP host/user name reject whitespace, control characters, and forbidden
    characters; the private key path defaults to `~/.ssh/id_ed25519` and must
    exist, be a regular readable file, and have POSIX permissions `0600` (no
    group/other bits); remote directories must be absolute paths starting with
    `/`;
  - Local directories, after expanding `~`, must be absolute; the nearest
    existing ancestor must be writable, while the directories themselves may not
    exist yet;
  - WebDAV URL requires `https://` by default (unless an existing config
    explicitly allows plaintext HTTP); username and password file are required.
    **You must create the password file yourself beforehand**: one password line,
    `chmod 600` on POSIX; the wizard rejects missing files, symlinks, wrong owners,
    and over-permissive files. **By privacy/security design, the wizard never asks
    for, echoes, or writes the password itself**; it only asks for and validates
    the file path. Photo root and ledger root prompts default to `/Photos` and
    `/.nas-photosync/ledger`;
  - Time zone defaults to the detected system IANA time zone (falling back to
    `Asia/Shanghai` if detection fails); press Enter to accept or enter another
    valid IANA name;
- After inputs, a **read-only** connectivity probe runs: an SSH echo test for
  SFTP, or `PROPFIND Depth: 0` for WebDAV; it creates no directories, uploads
  nothing, and writes nothing. If the probe fails, it only prints a warning and
  **still saves the config**, telling you to run `nasphotosync doctor` to
  troubleshoot;
- Before saving, a change summary is shown; when editing an existing file it asks
  `Y/n` to save. With no changes, it reports the configuration as unchanged and
  does not rewrite the file; `Ctrl+C` or end of input (EOF) cancels without
  writing. When editing a legacy v1 or deprecated configuration, a
  `config.yaml.bak` backup is created before saving;
- Saves the full default configuration with your values using atomic replacement,
  mode `0600` on POSIX; after saving it prints next steps: `doctor`, `inspect`,
  `watch`;
- Exit codes: `0` saved or unchanged; `1` cancelled or save declined; `2` error or
  unsupported profile. See [`commands.en.md`](commands.en.md) section 15 for the
  command flags and exit-code overview.

### 1.3 Generate templates and migrate legacy files

See [`commands.en.md`](commands.en.md) section 15 for the CLI usage of
`nasphotosync config init --profile ...` and `nasphotosync config migrate`,
profile template contents, `--force`, `--dry-run`/`--write`, and backup behavior;
see section 3 on this page for loading and migration rules.

On POSIX the config directory is `0700` and the config file and migration backup
are `0600`; config is saved atomically and a failed save preserves the original
file. Existing configs with broad permissions warn and are tightened when
possible; read-only mounts still load with a warning. Windows does not apply
POSIX permission-bit semantics.

---

## 2. Minimal configuration

> The values below (`/volume1/Photos`, `192.168.1.10`, `photos`, `/mnt/nas/...`)
> are **examples**, not values generated automatically by the defaults. Required
> fields in the default config and templates are empty strings; fill them for
> your NAS or generate a config step by step with
> `nasphotosync config init --interactive`.

### 2.1 SSH/SFTP

```yaml
config_version: 2

destination:
  backend: sftp                    # Default backend; use local for local/mounted dirs, webdav when SSH is unavailable
  photos_root: "/volume1/Photos"   # NAS photo root, must be an absolute path; replace with your real path
  ledger_root: "/volume1/.nas-photosync/ledger"  # NAS ledger directory; keep it separate from photos
  sftp:
    host: "192.168.1.10"           # Replace with your NAS address or host name
    port: 22                       # SSH port; if changed, known_hosts must use [host]:port
    username: "photos"             # Use a dedicated ordinary user, not root
    key_path: "~/.ssh/id_ed25519"  # Private key path; POSIX permissions must be 600
    known_hosts: ~/.ssh/known_hosts  # Written after the first ssh login confirms the fingerprint

photos:
  layout: flat                     # flat=one folder; monthly=YYYY-MM folders; affects only future uploads

timezone: "Asia/Shanghai"          # IANA default used when other offset sources are absent
```

### 2.2 Local directory or mounted share

```yaml
config_version: 2

destination:
  backend: local
  local:
    photos_dir: "/mnt/nas/Photos"                  # Writable photo directory on this host or in the container
    ledger_dir: "/mnt/nas/.nas-photosync/ledger"   # Writable ledger directory; do not share it with photos

photos:
  layout: flat                                       # Change to monthly for YYYY-MM subdirectories
```

`backend: local` suits:

- the program running directly on the NAS;
- Docker bind-mounting photo and ledger directories into the container;
- SMB/WebDAV/NFS shares already mounted by the operating system.

---

## 3. Loading and migration

- the configuration file is YAML;
- loading deep-merges it with built-in v2 defaults, filling missing fields
  automatically;
- legacy top-level keys (`nas`, `photos`, `ledger`, `storage`, `database`,
  `performance`, `upload`, etc.) are migrated in memory with a warning;
- migration only happens in memory; run `nasphotosync config migrate` (writes
  by default; `--write` is an explicit equivalent) to persist the v2 format;
- most fields are validated by shared parsers: invalid values fall back to
  defaults and log a warning. Not every field is strictly validated at load time:
  invalid `logging.level` silently falls back to `INFO`; `logging.max_size_mb` /
  `backup_count`, `ledger.segment_max_events`, and some `cache.*` fields are read
  directly at runtime, so invalid values may cause runtime errors or fallbacks.
  Invalid `watch` configuration/arguments make the command exit with an error,
  and any entry in `hooks.commands` with an invalid field is disabled as a whole
  with a warning;
- numeric fields handled by the shared parsers reject `NaN`/`Infinity`,
  conversion overflow and clearly oversized values: `watch` seconds settings
  fail with exit code 2, while other float/seconds/volume settings fall back to
  defaults with a warning. Integer settings handled by the shared parsers are
  capped at `2147483647` and float seconds at 10 years (`315360000` seconds);
- configuration changes take effect on the next run; no reinstallation is
  needed.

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
| `destination.photos_root` | `""` | NAS photo root for remote backends; required; when empty, `doctor`/`watch`/`sync` report an error and suggest interactive configuration (no silent fallback to `/volume1/Photos`) |
| `destination.ledger_root` | `""` | NAS ledger root; required; when empty, an unconfigured error is reported as well (no silent fallback to `/volume1/.nas-photosync/ledger`) |

`/volume1/Photos` and `/volume1/.nas-photosync/ledger` are example/recommended
paths for `destination.photos_root` and `destination.ledger_root`; the defaults
and templates are empty strings, so you must fill them.

### 4.1 `destination.local`

| Key | Default | Description |
|---|---|---|
| `destination.local.photos_dir` | `""` | Local/container photo directory |
| `destination.local.ledger_dir` | `""` | Local/container ledger directory |

With `backend: local`, these two directories take precedence; only when they are
empty **and** `destination.photos_root` / `destination.ledger_root` are
configured do they fall back to those fields. If the corresponding global field
is also empty, it is treated as unconfigured and reported as an error; there is
no longer a silent fallback to `/volume1/...`. Setting them explicitly avoids
confusion between container paths and NAS logical paths.

For `ledger import --from-nas` and `audit --hash --adopt`,
`destination.photos_root` (remote backends) and
`destination.local.photos_dir` (`local` backend) must be absolute paths that do
not start with `-` and contain no control characters.

### 4.2 `destination.sftp`

| Key | Default | Description |
|---|---|---|
| `destination.sftp.host` | `""` | NAS host name or IP; required; empty or the legacy placeholder `YOUR_NAS_HOST` is treated as unconfigured; must not start with `-` and must not contain whitespace, control characters, `/`, `\` or `@` |
| `destination.sftp.port` | `22` | SSH port; must be an integer from 1 to 65535 (booleans, floats, strings, out-of-range and empty values are rejected) |
| `destination.sftp.username` | `""` | SSH user; required; empty or the legacy placeholder `YOUR_NAS_USER` is treated as unconfigured; must not start with `-` and must not contain whitespace, control characters, `/`, `\`, `@` or `:` |
| `destination.sftp.key_path` | `~/.ssh/id_ed25519` | Private key path; the wizard validates that the file exists and is readable, with POSIX permissions no wider than `0600` |
| `destination.sftp.known_hosts` | `~/.ssh/known_hosts` | Host key file; written after the first `ssh` login confirms the NAS fingerprint, see [`install-nas.en.md`](install-nas.en.md) section 3 |
| `destination.sftp.strict_host_key_checking` | `true` | Must stay `true`; explicit `false` is rejected (reported by `doctor` and `watch` preflight), non-boolean or empty values fall back to `true` with a warning |
| `destination.sftp.batch_mode` | `true` | Must stay `true` (no interactive password prompts); explicit `false` is rejected, non-boolean or empty values fall back to `true` with a warning |

On POSIX, SSH connection reuse uses a private per-user directory; Windows does
not use SSH connection reuse.

### 4.3 `destination.webdav`

The native WebDAV backend uploads photos and synchronizes the ledger directly
over HTTP/HTTPS, for NAS devices that expose WebDAV but not SSH/SFTP. Install
the optional `nas-photosync[webdav]` extra:

```bash
# Install the WebDAV optional extra; choose one (uv / pipx / pip in an existing virtualenv)
uv tool install 'nas-photosync[webdav]'
pipx install 'nas-photosync[webdav]'
pip install 'nas-photosync[webdav]'
```

Keep including `[webdav]` when upgrading (or reinstall with `--force`), so the
optional dependency is not removed. To use this backend in a container, build
the image yourself with `--build-arg WITH_WEBDAV=1`; see
[`install-nas-docker.en.md`](install-nas-docker.en.md) section 4.3. Base
installs do not include `httpx` and still provide `sftp` / `local`, `--help`,
`config init`, and `doctor --offline`;
WebDAV commands print an install hint and exit when the extra is missing.

Minimal configuration example (we recommend generating it step by step with
`config init --interactive` and choosing WebDAV, or generating a template with
`config init --profile client-webdav` and filling it in; replace the URL, user
name and password-file path for your environment; `/Photos` and
`/.nas-photosync/ledger` are the interactive wizard's suggested defaults and
example values for non-interactive templates, so change them if your NAS exposes
different paths):

```yaml
destination:
  backend: webdav
  photos_root: "/Photos"                  # Logical absolute path relative to the WebDAV URL root
  ledger_root: "/.nas-photosync/ledger"   # Ledger path exposed by the NAS WebDAV service
  webdav:
    url: "https://192.168.1.10:5006"      # WebDAV root URL; must be https:// by default
    username: "your-nas-user"             # WebDAV user name on the NAS
    password_file: "~/.config/nas-photosync/webdav.pass"  # Single-line password file; create it beforehand
    verify_tls: true                      # Keep true; disabling logs a warning and weakens security
    ca_file: ""                           # PEM path for a self-signed/private CA; leave empty if unused
    tls_server_name: ""                   # Host name override when the certificate SAN does not match the URL IP
    allow_insecure_http: false            # Explicitly allow plaintext HTTP for testing only; not recommended
    auth: "auto"                          # auto negotiates from the 401 challenge; basic / digest also accepted
    case_sensitive: true                  # Whether target paths are case-sensitive
    use_env_proxy: false                  # Keep false so LAN NAS traffic does not use a system proxy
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
  logs. You must **prepare this file yourself beforehand**: the interactive wizard
  only asks for and validates the password-file path; **by privacy/security
  design it never asks for, echoes, or writes the password itself**, and it
  rejects symlinks, wrong owners, and over-permissive files. The file contains
  one password line. On POSIX it must not grant group/other permissions
  (`chmod 600`); Windows skips the permission-bit check and only needs a
  single-line password file. On POSIX you can create it without echoing the
  password:

  ```bash
  # Create the config directory (keeps an existing directory unchanged)
  mkdir -p ~/.config/nas-photosync
  # Read the password without echoing it, keeping it out of shell history
  read -rsp 'WebDAV password: ' WEBDAV_PASSWORD; echo
  # umask 077 makes the new file owner-readable only; write a single password line
  (umask 077; printf '%s\n' "$WEBDAV_PASSWORD" \
    > ~/.config/nas-photosync/webdav.pass)
  # Clear the password from the shell environment
  unset WEBDAV_PASSWORD
  # Confirm mode 600 (group/other-readable files are rejected on POSIX)
  chmod 600 ~/.config/nas-photosync/webdav.pass
  ```

  Windows skips POSIX permission-bit checks: create a UTF-8 file at
  `C:\Users\<user>\.config\nas-photosync\webdav.pass` with an editor (for example
  Notepad) containing exactly one password line; do not save it as UTF-16 or add
  extra blank lines.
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
  containers/NAS; on Windows, `fs` requires `scan_roots` and returns no
  candidates instead of falling back to Linux default directories when it is
  empty.

`source.scan_roots` and `source.discovery` drive automatic discovery for
`sync` / `watch` / `preview` in container/NAS deployments; `inspect` and
`verify-card` automatic enumeration always uses system candidate volumes/mount
points and does not read `source.scan_roots`, `source.discovery`, or
`source.mount_point` — pass an explicit path or drive letter when needed. With
`source.watch.loop` enabled, `watch` waits for the card to be removed after each
sync and then waits for the next card.

Set `source.eject: never` on a NAS host, in containers, and for mounted network
shares. On headless servers using `system install-udev --automount`, also set it
to `never`: the systemd service lifecycle owns mounting and unmounting, even when
`source.eject` is `never`, the service still unmounts its own mount
when it exits. Benign non-camera cards and empty cards that never contact the NAS
are cleaned up the same way.

`source.card_id: off` skips block-device UUID reads, at the cost of disabling
fast-skip entirely: every insertion re-hashes everything. In containers, mount
`/run/udev` read-only to keep the card identity; only use `off` when the
container genuinely cannot read the UUID (see
[`install-nas-docker.en.md`](install-nas-docker.en.md) section 2).

> The detection strategy is chosen by the command entry point: udev uses
> `strict`, automatic `watch` enumeration uses `balanced` (or `manual` when a
> mount point is configured or passed explicitly), explicit `--mount-point` uses
> `manual`, and `sync` uses `strict` without a device and `balanced` with an
> explicit device. When `source.mount_point` is configured, automatic discovery
> is skipped: `sync` / `preview` validate with their default `strict` policy,
> while `watch` / `watch --loop` use `manual`; CLI `DEVICE` / `--mount-point`
> take precedence over configuration. The legacy `source.policy` key is
> deprecated and ignored with a warning; run
> `nasphotosync config migrate` to remove it. See
> [`supported-cards.en.md`](supported-cards.en.md).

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
| `transfer.verify.sample_percent` | `10` | Hash sample percentage (integer 0–100) |
| `transfer.timeout.mode` | `auto` | `auto` or `fixed` |
| `transfer.timeout.base_sec` | `300` | Base budget or fixed timeout |
| `transfer.timeout.min_speed_mib_s` | `2.0` | Assumed minimum throughput |
| `transfer.timeout.max_sec` | `21600` | Per-file upper bound in automatic mode (effective bound is at least `max(base_sec, max_sec)`) |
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
| `ledger.verify_segments` | `true` | Verify `.sha256` on normal pulls; when `false`, newly pushed segments do not get `.sha256`, and strict pulls (e.g. `verify-card`) still require and verify sidecars |
| `ledger.segment_max_events` | `500` | Maximum events per segment (segments are append-only `.jsonl` files; each normally has a `.sha256` checksum, but new segments omit it when `verify_segments: false`) |

`ledger.host_id` only accepts 1–64 letters, digits, `.`, `_` and `-`, and must
not be `.` or `..`; invalid values are rejected, and YAML `null` or empty means
auto-generated. An invalid existing local `host_id` is regenerated with a
warning; old mirror, outbox and journal directories are not migrated
automatically and need manual cleanup based on the warning.

The NAS ledger root is `destination.ledger_root` for remote backends, or
`destination.local.ledger_dir` for `backend: local`. Setting
`ledger.verify_segments: false` affects both pushing and normal pulls: newly
pushed segments omit `.sha256`, and normal pulls skip sidecar verification with
a warning; strict pulls such as `verify-card` always require and verify segment
checksums, so missing sidecars fail and yield `incomplete`. Keep the default
`true` if you need the full verification chain. Ledger integrity, corruption
handling and outbox semantics are described in
[`ledger-and-recovery.md`](ledger-and-recovery.en.md).

### 7.2 `state`

| Key | Default | Description |
|---|---|---|
| `state.dir` | `~/.local/share/nas-photosync` | Local state root |
| `state.database` | `""` | SQLite cache override |
| `state.manifest` | `""` | Card manifest (`manifest.db`) override; rebuildable, next run hashes everything |
| `state.ledger_dir` | `""` | Local ledger mirror override; can be pulled again |
| `state.outbox_dir` | `""` | Outbox directory override for unsent ledger events; **do not delete it casually** |
| `state.journal_dir` | `""` | Upload/rename batch journal override for failure recovery and `.temp` cleanup |
| `state.lock_path` | `""` | Operation lock override |

Derivation order when empty: `state.database` defaults to `state.dir/cache.db`;
`state.manifest` defaults to `manifest.db` next to `state.database`;
`state.ledger_dir` defaults to `state.dir/ledger`; `state.outbox_dir` defaults to
`state.dir/outbox`; `state.journal_dir` and `state.lock_path` follow the parent
directory of `state.ledger_dir` (`journal/` and `nas-photosync.lock`).
Overriding `state.database` therefore moves the default `state.manifest`, and
overriding `state.ledger_dir` moves the default `state.journal_dir` and
`state.lock_path`. The outbox holds events not yet pushed to the NAS; **do not
delete it casually**. Changing `state.dir` only affects state paths and does not
change the defaults of `logging.file` or `cache.dir` (each has its own default
path). On POSIX the state directory and local
mirror/outbox/journal directories are `0700` and sensitive files are `0600`;
`doctor` reports permission, ownership and symlink anomalies (Windows skips
permission-bit checks).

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

If the result is not positive, the sync fails before copying. On POSIX the cache
directory is `0700`, and sensitive files such as cached photos are `0600`.

---

## 8. `photos`, `media`, `fast_skip`, and `audit`

### 8.1 `photos`

| Key | Default | Values | Description |
|---|---|---|---|
| `photos.layout` | `flat` | `flat` / `monthly` | Target directory layout |

`flat` places photos directly in the photo root; `monthly` creates `YYYY-MM`
subdirectories from the capture month (for example `2026-12/`). `monthly` uses
the capture time from EXIF when available and falls back to file mtime.
`photos.layout` only affects future uploads: changing it does not move existing
files, and there is no migration or reorganization tool for existing files.
`flat` and `monthly` may coexist long-term without affecting sync, reconcile,
audit or restore. Choose the layout at the start and avoid frequent switching;
do not move NAS files manually to simulate a migration.

### 8.2 `media`

| Key | Default | Values | Description |
|---|---|---|---|
| `media.include_videos` | `true` | `true` / `false` | Scan and recognize videos inside `DCIM` |

When disabled, `sync` / `watch` / `preview` neither scan videos nor use them as
card-detection evidence; a video-only DCF directory is treated as empty.
`verify-card` is the exception: it always scans videos to verify the whole card
and warns via `videos_disabled_by_config` that those videos will not be synced.
HEIF/HEIC/HIF always count as photos and are unaffected. Video-only directory
layouts such as `PRIVATE/M4ROOT`, AVCHD and `MP_ROOT` are not supported.

### 8.3 `fast_skip`

| Key | Default | Description |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` enables, `off` disables (all photos get a full SHA-256) |
| `fast_skip.verify_sample` | `50` | Trusted photos spot-checked per run; `0` disables |
| `fast_skip.full_hash_interval_days` | `0` | Full-hash reminder interval in days; only logs a reminder, never triggers a full hash automatically; `0` disables |
| `fast_skip.verified_ttl_days` | `0` | Trust manifest entries fully verified within the last N days; `0` disables the window |

Fast skip only trusts local manifest entries that were fully hashed before;
`verified_ttl_days` limits their validity. Expired or clearly future-dated
entries do not use L0, and `verify-card --quick` marks them as `unverified`. The
value must be a non-negative integer; values above 36500 days are clamped with a
warning; `0` disables the time window. This setting does not change
`--full-hash` / `--no-fast-path`. Permission or ownership anomalies in the
manifest or ledger cache are warned about, tightened and degrade to a full hash;
see [`daily-use.en.md`](daily-use.en.md) section 2 for the full trust boundary.

### 8.4 `audit`

| Key | Default | Description |
|---|---|---|
| `audit.nice` | `19` | nice value for remote hashing |
| `audit.ionice_class` | `3` | ionice class for remote hashing |

`audit --hash` always follows target capabilities and has no extra mode switch.
The legacy `audit.hash_mode` key is deprecated and ignored with a warning; run
`nasphotosync config migrate` to remove it.

`nice` / `ionice` only apply to backends with a remote shell; `nice` must be an
integer in `-20`–`19` and `ionice_class` an integer in `0`–`3`. Invalid types
or out-of-range values are logged as a warning and ignored.

---

## 9. `logging`, `feedback`, and language

### 9.1 `logging`

| Key | Default | Description |
|---|---|---|
| `logging.level` | `INFO` | Log level |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | Log file; empty means no log file, stderr only |
| `logging.max_size_mb` | `10` | Maximum size per log file |
| `logging.backup_count` | `5` | Rotated log files to keep |

On POSIX the log directory is `0700` and log files are `0600`; a symlinked log
path is refused.

### 9.2 `feedback`

| Key | Default | Description |
|---|---|---|
| `feedback.sound.mode` | `auto` | `auto`, `desktop`, `buzzer`, or `off` |
| `feedback.sound.volume` | `0.8` | Volume (0–1, applies to desktop audio only) |
| `feedback.sound.success_pattern` | `rising` | Success chime: `rising`, `falling`, `double`, or `none` |
| `feedback.sound.failure_pattern` | `falling` | Failure chime; same values as the success chime |
| `feedback.notifications.mode` | `auto` | `auto`, `always`, or `off` |
| `feedback.notifications.timeout_sec` | `6` | Desktop notification timeout in seconds; must be non-negative |
| `feedback.notifications.notify_no_photos` | `true` | Whether to notify when there are no new photos |
| `feedback.notifications.notify_started` | `true` | Whether to notify when a camera card is detected and sync starts |
| `feedback.notifications.notify_ejected` | `true` | Whether to notify after the program ejects the card automatically |
| `feedback.notifications.show_mount_point` | `true` | Whether to show the mount point in notifications |

See [`notifications.en.md`](notifications.en.md) for trigger timing, platform
backend selection, notification events, and recommended combinations; common
container, NAS-local and headless combinations (such as setting sound and
notifications to `"off"`) are also documented there. The Linux buzzer is not a
Python dependency: `buzzer` / `auto` mode relies on the system `beep` command or
a writable `/dev/console`; see section 1.4 of
[`notifications.en.md`](notifications.en.md) for per-distribution installation,
device-permission and verification steps.

### 9.3 `hooks`

External command hooks are used for headless push notifications or post-sync
integration (for example, triggering an album scan). No third-party service
adapter is built in:

```yaml
hooks:
  commands:
    # First hook: local notification script, only on failure or partial success
    - command: ["/usr/local/bin/nas-photosync-notify"]  # argv list, no shell
      events: ["failure", "partial"]                    # Subscribed events, see the table below
      timeout_sec: 10                                   # Per-command timeout in seconds; finite positive number
    # Second hook: trigger an album scan after sync (example HTTP request)
    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

| Key | Default | Description |
|---|---|---|
| `hooks.commands` | `[]` | Hook command list; an empty list disables hooks |
| `hooks.commands[].command` | required | argv list or string; strings are split with `shlex.split`, no shell by default |
| `hooks.commands[].events` | required | Event list: `success`, `no_photos`, `partial`, `failure`, `dry_run`, `started`, `ejected` |
| `hooks.commands[].timeout_sec` | `10` | Per-command timeout in seconds; must be a finite positive number |

Events:

| Event | Trigger |
|---|---|
| `success` | Sync finished with `uploaded > 0` and no failures |
| `no_photos` | Empty card or no new photos |
| `partial` | Partial success: `uploaded > 0` with failures |
| `failure` | Non-benign failure; also covers `watch` config errors, preflight failures and wait timeouts |
| `dry_run` | `sync/watch --dry-run` finished; ordinary success/failure subscribers do not receive it. `preview` is a local read-only diagnostic and triggers no hooks |
| `started` | After a camera card is detected and sync ownership is acquired, before scanning; also fires for empty cards and on `watch`, `watch --loop` and `sync --udev`; not triggered by dry-run, non-camera cards, lock contention or watch control-flow failures |
| `ejected` | Only after the program actually ejects the camera card successfully; not triggered by `source.eject: never` / `--no-eject`, dry-run, eject failure, Windows, or headless `--automount` cleanup after service exit |

- Each sync triggers at most one `started` and at most one `ejected`; the order is
  fixed as `started` → sync result event → `ejected` (only when the card was
  actually ejected);
- `started` and `ejected` reuse the full field set of sync result events:
  `event` and `status` are both `started` / `ejected`, `exit_code` is 0, counts
  are 0, `verification_mode` is `off`, `dry_run` / `benign` are false, and
  `device` carries the explicit device name when supplied, otherwise `null`;
- `started` hooks run synchronously while holding the sync operation lock; the
  worst-case delay is the sum of matching command timeouts and postpones the
  start of scanning, so use a short timeout or fast script for `started`
  subscriptions;
- Benign skips such as ordinary USB drives and lock contention do not trigger
  hooks;
- Any invalid entry is disabled with a warning;
- Commands receive a UTF-8 JSON object on stdin (compatible with hosts such as
  Windows PowerShell 5.1 even when values contain Chinese) and `NASPHOTOSYNC_*`
  environment variables; scripts must use a standard JSON parser such as
  `ConvertFrom-Json` or `json.load` instead of slicing strings;
- Timeouts, non-zero exits and missing commands only log a warning and never
  change the sync result or exit code, nor block subsequent result or `ejected`
  events;
- stdout/stderr are captured and never pollute `sync --json`; hook scripts
  should write diagnostics and logs in UTF-8;
- argv lists are recommended, especially on Windows; use a wrapper script when
  pipes or redirection are needed;
- Do not put tokens or topic names in command arguments; read them from
  environment variables or a protected file in the script;
- See [`notifications.en.md`](notifications.en.md) for the headless push example
  (ntfy);
- See
  [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.en.md)
  for the complete payload and contract.

Commands inherit the existing process environment; the `NASPHOTOSYNC_*`
environment variables map the common stdin JSON fields (booleans are lowercase
strings, numbers are decimal strings):

```text
NASPHOTOSYNC_EVENT        NASPHOTOSYNC_STATUS       NASPHOTOSYNC_EXIT_CODE
NASPHOTOSYNC_DRY_RUN      NASPHOTOSYNC_BENIGN       NASPHOTOSYNC_UPLOADED
NASPHOTOSYNC_FAILED       NASPHOTOSYNC_MOUNT_POINT  NASPHOTOSYNC_HOST_ID
NASPHOTOSYNC_VERSION
```

The stdin JSON also carries `verified`, `size_only`, `verification_mode`,
`device`, `detail`, `time` and similar fields, which have no corresponding
environment variables; `mount_point` / `device` may be `null`, and
`NASPHOTOSYNC_MOUNT_POINT` is an empty string when there is no mount point. The
payload contains no per-file paths, file names or GPS.

### 9.4 Language and time zone

| Key | Default | Description |
|---|---|---|
| `timezone` | `Asia/Shanghai` | IANA default used when no other UTC offset source is available; the interactive wizard defaults to the detected system IANA time zone, accepting it with Enter or taking another valid name |
| `language` | `auto` | `auto`, `en`, or `zh-Hans` |

By default, capture-time offset resolution uses explicit EXIF `OffsetTime*`, the difference between GPS UTC time and the local clock, same-camera adjacent session inheritance, and the configured default time zone, without any optional extension. Install `nas-photosync[timezone]` to additionally map GPS coordinates to a time zone; without it synchronization still works and `doctor` reports the fallback offset sources. The optional extension only affects the ledger UTC offset, absolute capture time and local display when the file time is missing; IANA time zone names are not written to the ledger. The default Docker image also uses the built-in fallback offset sources and does not include this optional extension; to enable it, use the GHCR `-timezone` variant (for example `:latest-timezone`) or build with `--build-arg WITH_TIMEZONE=1`, see [`install-nas-docker.en.md`](install-nas-docker.en.md) sections 4.1 and 4.2.

---

## 10. Full default configuration

The complete set of defaults is grouped below for reference and copying. Field
meanings, ranges, and common changes are documented in the sections above;
example paths such as `/volume1/...` and `~/.ssh/id_ed25519` should be replaced
for your environment.

```yaml
config_version: 2

source:                    # Card discovery, watch trigger, and eject policy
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

destination:               # Target backend: sftp / local / webdav
  backend: sftp
  photos_root: ""
  ledger_root: ""
  local:
    photos_dir: ""
    ledger_dir: ""
  sftp:
    host: ""
    port: 22
    username: ""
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

photos:                    # Target directory layout
  layout: flat

media:                     # Media type switches
  include_videos: true

ledger:                    # NAS ledger format and verification
  host_id: ""
  verify_segments: true
  segment_max_events: 500

transfer:                  # Upload strategy, verification, timeouts, retries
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

state:                     # Persistent local state (cache DB, manifest, mirror, outbox, logs)
  dir: ~/.local/share/nas-photosync
  database: ""
  manifest: ""
  ledger_dir: ""
  outbox_dir: ""
  journal_dir: ""
  lock_path: ""

cache:                     # Local staging cache limits and cleanup
  dir: ~/.cache/nas-photosync
  max_size_gb: 20
  min_free_gb: 5
  retention_days: 7
  cleanup_on_success: true

fast_skip:                 # Fast skip and rolling verification
  known: auto
  verify_sample: 50
  full_hash_interval_days: 0
  verified_ttl_days: 0

audit:                     # nice/ionice for remote hash audits
  nice: 19
  ionice_class: 3

logging:                   # Log level, location, rotation
  level: INFO
  file: ~/.local/share/nas-photosync/logs/nasphotosync.log
  max_size_mb: 10
  backup_count: 5

feedback:                  # Sound and desktop notifications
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

hooks:                     # External command hooks
  commands: []

timezone: Asia/Shanghai    # Default time zone used when other offset sources are absent
language: auto             # auto / en / zh-Hans
```

---

## 11. Common changes quick reference

| Goal | Field / command to change | See |
|---|---|---|
| Use a local directory or mounted share | `destination.backend: local`, `destination.local.*` | Sections 2.2 and 4.1 on this page |
| Use native WebDAV without SSH | `destination.backend: webdav`, `destination.webdav.*` | Section 4.3 on this page |
| First-time setup or editing an existing config | `nasphotosync config init --interactive` | Section 1.2 on this page, [`commands.en.md`](commands.en.md) section 15.2 |
| Run in a container (template) | `nasphotosync config init --profile nas-docker` | [`commands.en.md`](commands.en.md) section 15.1, [`install-nas-docker.en.md`](install-nas-docker.en.md) |
| Keep the SD card mounted | `source.eject: never` | Section 5 on this page, [`install-linux-headless.en.md`](install-linux-headless.en.md) |
| Reduce notifications or adjust sound/notification combinations | `feedback.sound.*`, `feedback.notifications.*` | Section 9.2 on this page, [`notifications.en.md`](notifications.en.md) |
| Headless notifications or post-sync integration | `hooks.commands` | Section 9.3 on this page, [`notifications.en.md`](notifications.en.md) |
| Switch to monthly directories | `photos.layout: monthly` | Section 8.1 on this page |
| Slow link or large videos | `transfer.timeout.*` | Section 6 on this page |

---

## 12. Verify after changes

After changing the configuration, run `nasphotosync doctor` to check the
configuration and target (`--json` prints machine-readable output, and `--offline`
skips contacting the target for container health checks; see
[`commands.en.md`](commands.en.md) section 16 for options and exit codes, and
[`quickstart.en.md`](quickstart.en.md) for the complete first-run verification
flow). If a command reports a configuration error, check YAML indentation,
quoting and paths first. For legacy files, inspect migration with
`nasphotosync config migrate --dry-run`. If it reports a required field
`is not configured`, or an old template still holds placeholders such as
`YOUR_NAS_HOST` / `YOUR_NAS_USER`, rerun
`nasphotosync config init --interactive` (or edit
`~/.config/nas-photosync/config.yaml`) and verify with `nasphotosync doctor`.

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Troubleshooting](troubleshooting.en.md)
