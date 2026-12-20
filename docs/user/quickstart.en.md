# Quick Start

> Document type: Quick start guide
> Status: Current
> Platforms: Linux / Windows / NAS Docker
> Last updated: 2026-12-20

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

For the native WebDAV backend, install the optional extra (keep `[webdav]` when
upgrading):

```bash
uv tool install 'nas-photosync[webdav]'
# or
pipx install 'nas-photosync[webdav]'
```

Linux udev/systemd integration needs systemd; the SFTP backend needs the system
OpenSSH Client. Before using `backend: webdav`, prepare a single-line password file
as described in section 4.3 of [`configuration.en.md`](configuration.en.md)
(`chmod 600` on POSIX).

---

## 2. Interactive configuration (recommended)

Run this in an interactive terminal:

```bash
nasphotosync config init --interactive
```

The wizard asks only for the **required** fields of the chosen backend plus the
time zone, and re-prompts when validation fails. After you finish entering values,
it performs a **read-only** connectivity check (an SSH echo test for SFTP, or a
`PROPFIND Depth: 0` request for WebDAV; no directory creation, upload, or writes),
then saves the config. If the connectivity check fails, it prints a warning but
still saves the config and tells you to run `nasphotosync doctor` to troubleshoot.

What the wizard asks:

- **Target backend**: choose from the menu: `sftp` (SSH/SFTP, recommended),
  `local` (local directory or mounted NAS share), or `webdav` (native WebDAV);
- **SSH/SFTP**: NAS host name or IP, SSH username, private key path (defaults to
  `~/.ssh/id_ed25519`; must exist and be readable, with permissions no wider than
  `0600` on POSIX), NAS photo directory, and NAS ledger directory (absolute
  paths);
- **Local**: local photo directory and local ledger directory (absolute paths; the
  nearest existing ancestor must be writable, while the directories themselves may
  not exist yet);
- **WebDAV**: WebDAV URL, username, the path to a **password file you created
  yourself**, photo root, and ledger root (prompts default to `/Photos` and
  `/.nas-photosync/ledger`; press Enter to accept). The password file must contain
  one password line and be `chmod 600` on POSIX; the wizard rejects symlinks,
  wrong owners, and over-permissive files. **For privacy and security, the wizard
  never asks for, echoes, or writes the password itself**; it only validates the
  path to the file you prepared;
- **Time zone**: defaults to the detected system IANA time zone; press Enter to
  accept or enter another IANA time zone name (for example `Asia/Shanghai`).

If a configuration file already exists, the wizard loads and edits it in place:
current values are prefilled (press Enter to keep), only wizard fields are changed,
and all other settings are preserved; legacy placeholders are treated as
unconfigured. Before saving, it shows a change summary and asks `Y/n`; if nothing
changed the file is not rewritten; `Ctrl+C` or end of input (EOF) cancels without
writing. See section 15 of [`commands.en.md`](commands.en.md) for exit codes and
the full behavior.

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
  then run `nasphotosync doctor` to verify;
- **All commands, options, and exit codes**: [`commands.en.md`](commands.en.md);
- **Sound, desktop notifications, and headless push**:
  [`notifications.en.md`](notifications.en.md);
- **Daily use, logs, and ejecting**: [`daily-use.en.md`](daily-use.en.md);
- **Troubleshooting**: [`troubleshooting.en.md`](troubleshooting.en.md).

---

**Related**: [User guide](README.en.md) · [Configuration](configuration.en.md) · [Command reference](commands.en.md) · [Troubleshooting](troubleshooting.en.md)
