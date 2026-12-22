# Quick Start

> Document type: Quick start guide
> Status: Current
> Platforms: Linux / Windows / NAS Docker
> Last updated: 2026-12-22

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
uv tool install nas-photosync
# or
pipx install nas-photosync
```

For the native WebDAV backend, install the optional extra:

```bash
uv tool install 'nas-photosync[webdav]'
# or
pipx install 'nas-photosync[webdav]'
```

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
# Upgrade
uv tool upgrade nas-photosync
# or
pipx upgrade nas-photosync

# Uninstall
uv tool uninstall nas-photosync
# or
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
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Source checkouts upgrade with `git pull` + `uv sync` (use `uv sync --extra webdav`
for WebDAV); container image upgrades follow
[`install-nas-docker.en.md`](install-nas-docker.en.md) by changing the image tag
and restarting the container.

---

## 2. Interactive configuration (recommended)

Run this in an interactive terminal:

```bash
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
nasphotosync doctor          # configuration and target preflight (online tests NAS connectivity)
nasphotosync inspect         # read-only camera-card detection check, no NAS access
nasphotosync preview         # fully offline preview of target names and candidate counts
nasphotosync watch           # wait for one card, sync once, then exit
nasphotosync verify-card     # read-only verification that the card is safely backed up
```

If `doctor` reports empty required fields or a connection failure, fix the
configuration, network, or SSH key as suggested and rerun it. After one `watch`
sync, insert the same card again to verify it does not upload duplicates; only
format the card yourself after `verify-card` gives a safe verdict. See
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
