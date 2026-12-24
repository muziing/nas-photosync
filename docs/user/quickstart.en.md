# Quick Start

> Document type: Quick start guide
> Status: Current
> Platforms: Linux / Windows / NAS Docker
> Last updated: 2026-12-24

This page is for first-time NAS PhotoSync users: install, configure, run preflight,
and complete your first sync in order. Before starting, prepare the NAS account,
directories, SSH key, and `known_hosts` as described in
[`install-nas.en.md`](install-nas.en.md) for SSH/SFTP; see
[`install-linux-desktop.en.md`](install-linux-desktop.en.md),
[`install-linux-headless.en.md`](install-linux-headless.en.md),
[`install-windows.en.md`](install-windows.en.md), and
[`install-nas-docker.en.md`](install-nas-docker.en.md) for other platforms.

---

## 1. Install

Requires Python 3.12 or newer and [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/). Copy one of these commands:

```bash
# Install into an isolated tool environment; choose one, do not manage the same install with both tools
uv tool install nas-photosync
# or use pipx
pipx install nas-photosync
```

For the native WebDAV backend, install the optional extra:

```bash
# Install the optional webdav extra for the native WebDAV backend; choose one
uv tool install 'nas-photosync[webdav]'
# or use pipx
pipx install 'nas-photosync[webdav]'
```

For GPS-coordinate time zone lookup, install the optional `nas-photosync[timezone]` extra (use the same install command with `[webdav]` replaced by `[timezone]`). Without it, synchronization still uses the built-in fallback offset sources: EXIF offset, GPS clock difference, same-camera session, and the default time zone; see section 9.4 of [`configuration.en.md`](configuration.en.md).

Linux udev/systemd integration needs systemd; the SFTP backend needs the system
OpenSSH Client. Running `ledger import --from-nas` or
`audit --hash --adopt` with `backend: local` on the working machine also needs
local `exiftool`. Before using `backend: webdav`, prepare a single-line password
file as described in section 4.3 of [`configuration.en.md`](configuration.en.md)
(`chmod 600` on POSIX).

### 1.1 Upgrade and uninstall

Upgrading and uninstalling never deletes your photos, NAS ledger, local cache, or
configuration file:

```bash
# Upgrade: keeps configuration, state, cache, and the NAS ledger
uv tool upgrade nas-photosync
# or upgrade with pipx
pipx upgrade nas-photosync

# Uninstall: removes only the program, not photos, ledger, local cache, or config
uv tool uninstall nas-photosync
# or uninstall with pipx
pipx uninstall nas-photosync
```

When using the WebDAV backend, make sure the `[webdav]` extra is still installed
after upgrading; reinstall with the extra command if needed
(`uv tool install --force 'nas-photosync[webdav]'` or
`pipx install --force 'nas-photosync[webdav]'`). See section 4.3 of
[`configuration.en.md`](configuration.en.md) for details.

If udev/systemd integration is installed, remove the system units before
uninstalling the program (see section 18 of
[`commands.en.md`](commands.en.md) for `system` subcommands and options, and the
Linux desktop/headless guides for platform differences):

```bash
# Remove the udev rule and trigger service first; command -v resolves the current user's install so sudo finds ~/.local/bin
sudo "$(command -v nasphotosync)" system uninstall-udev
# If scheduled maintenance was installed, remove its timers and services too (ledger, photos, and logs are kept)
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Before upgrading from an older version that uses a V1 ledger to a V2-ledger
version, migrate the NAS ledger and rebuild the local cache first (for remote
backends, copy the ledger locally to migrate it); see section 3.2 of
[`ledger-and-recovery.en.md`](ledger-and-recovery.en.md).

Source checkouts upgrade with `git pull` + `uv sync` (use `uv sync --extra webdav`
for WebDAV and `uv sync --extra timezone` for optional time zone lookup);
container image upgrades follow
[`install-nas-docker.en.md`](install-nas-docker.en.md) by changing the image tag
and restarting the container.

---

## 2. Interactive configuration (recommended)

Run this in an interactive terminal:

```bash
# Interactively fill the required fields for the selected backend and time zone; an existing config is edited in place
nasphotosync config init --interactive
```

The wizard asks for the required fields of the chosen backend (`sftp` / `local` /
`webdav`) and the time zone, performs a read-only connectivity check, then saves
the config; an existing config is loaded and edited in place. See section 1.2
"Interactive configuration wizard" of
[`configuration.en.md`](configuration.en.md) for full field, validation, and
editing details, and [`commands.en.md`](commands.en.md) for exit codes.

> **NAS Docker users**: `/config` is mounted read-only inside the container, so the
> interactive wizard is not available there. On the NAS host, generate a template
> with `nasphotosync config init --profile nas-docker`, edit it, and place it at
> `config/config.yaml`; see section 3 of
> [`install-nas-docker.en.md`](install-nas-docker.en.md).

---

## 3. Preflight, first sync, and verification

```bash
# Configuration and target preflight; online mode tests NAS connectivity, so verify required fields and permissions first
nasphotosync doctor
# Read-only camera-card detection check; no NAS access; exit code 1 means no card was detected
nasphotosync inspect
# Fully offline preview of target names, candidate counts, and current layout; no NAS access and no manifest writes
nasphotosync preview
# Wait for one card, sync once, then exit; a card inserted before startup is also processed
nasphotosync watch
# Read-only verification that the card is safely backed up; consider formatting only after a safe verdict and exit code 0
nasphotosync verify-card
```

When `doctor` is healthy, configuration and target checks should report `ok`. If it
reports empty required fields or a connection failure, fix the configuration,
network, or SSH key as suggested and rerun it. After one `watch` sync, insert the
same card again to verify it does not upload duplicates; only format the card
yourself after `verify-card` gives a safe verdict. See
[`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) for details.

---

## 4. Going further

Completing this page is enough for your first sync. To learn about advanced
settings and daily use:

- **Configuration fields, defaults, and examples**:
  [`configuration.en.md`](configuration.en.md). The config file lives at
  `~/.config/nas-photosync/config.yaml` by default (on Windows,
  `C:\Users\<user>\.config\nas-photosync\config.yaml`). You can edit fields
  directly or run `nasphotosync config init --interactive` again to edit in place,
  then run `nasphotosync doctor` to verify. Save the config file as UTF-8 (a BOM
  is accepted, no BOM is recommended); see section 1 of
  [`configuration.en.md`](configuration.en.md);
- **All commands, options, and exit codes**: [`commands.en.md`](commands.en.md);
- **Sound, desktop notifications, and headless push**:
  [`notifications.en.md`](notifications.en.md);
- **Daily use, logs, and ejecting**: [`daily-use.en.md`](daily-use.en.md);
- **Troubleshooting**: [`troubleshooting.en.md`](troubleshooting.en.md).

---

**Related**: [User guide](README.en.md) · [Configuration](configuration.en.md) · [Command reference](commands.en.md) · [Troubleshooting](troubleshooting.en.md)
