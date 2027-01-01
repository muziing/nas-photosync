# NAS PhotoSync

[![CI](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/nas-photosync?logo=pypi&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![Python](https://img.shields.io/pypi/pyversions/nas-photosync?logo=python&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg?logo=gnu&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-2F6FEB?logo=linux&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.en.md)
[![Docs](https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%20%7C%20English-0A7EA4?logo=readthedocs&logoColor=white)](https://nas-photosync.muzing.top/)

[简体中文](https://github.com/muziing/nas-photosync/blob/master/README.md) | **English**

**Online documentation**: <https://nas-photosync.muzing.top/> (Chinese default; English at <https://nas-photosync.muzing.top/en/>)

**Insert your camera SD card and new photos and videos flow into your NAS
automatically — never uploaded twice, and deleted shots never come back.**

NAS PhotoSync is a command-line sync tool for photographers who own a NAS:
when a card is inserted it identifies the camera card, finds photos/videos that
have not been backed up yet, verifies and uploads them to the NAS, and records
them in a "ledger" kept on the NAS. Re-inserting the same card, switching
computers, or deleting photos on the NAS never causes duplicate uploads.
Nothing needs to be installed on the NAS itself — SSH/SFTP, WebDAV, or a
writable mounted directory is enough.

> **Current status**: 0.11.x release, published on PyPI and verified on
> real Linux desktop/headless, Windows, and NAS (fnOS) Docker/WebDAV hardware;
> configuration and commands may still change before the stable release. See
> the [roadmap](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md)
> for progress and future directions.

---

## Why use it

- **Sync on insert**: on Linux it can run as a udev auto-trigger or a manual
  `watch`; headless hosts can add `--automount` for read-only automatic mounting
  and post-sync unmounting; with the reader plugged into the NAS, a Docker
  container can listen continuously. Built-in SD slots and any USB card reader
  work;
- **No duplicate uploads**: identity is the file content (SHA-256), so
  already-processed content is skipped directly — re-inserting the same card
  does not re-read the whole card;
- **Deleted shots stay deleted**: the NAS ledger remembers what has been
  processed. Deleting rejects in your album will not bring them back on the
  next insert; run `restore` explicitly when you want them back;
- **State survives a new PC**: the ledger lives on the NAS and the local cache
  can be rebuilt at any time; multiple computers syncing to the same NAS share
  the "already processed" state;
- **Safe by design**: the source card is always read-only — never written,
  renamed, or formatted; uploads use a temporary file plus post-upload
  verification and never overwrite, so retrying after an interruption is safe;
  `verify-card` checks file by file whether the card is backed up, answering
  "is it safe to format this card?";
- **Friendly feedback**: a chime and a desktop notification when done; headless
  setups can hook into phone push notifications via command hooks; the
  interface is bilingual (English/Chinese), chosen from the system language.

Supports JPG, common RAW, HEIF/HEIC/HIF, and MP4/MOV/M4V/MTS/M2TS video inside
`DCIM`. Ordinary USB flash drives are silently skipped and never trigger a sync.

---

## Who it is for

- You own a NAS (Synology, QNAP, fnOS, a self-built Linux NAS, ...) and shoot
  photos/videos with a camera regularly, and want to end the "insert card →
  copy manually → worry about misses/duplicates" routine;
- You are happy to copy commands from a guide and edit a simple configuration
  — **no coding required**;
- After upload, your photos are scanned by Immich, PhotoPrism, or the NAS's
  built-in album app — this tool only delivers the original files reliably
  into a NAS folder.

**It does not do**: album browsing/AI search, a graphical interface, direct
camera or phone connections (PTP/MTP), formatting or deleting card content, or
general file backup. See
[project positioning](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/project-positioning.md)
for the full scope.

---

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/):

```bash
uv tool install nas-photosync        # or pipx install nas-photosync
nasphotosync config init --interactive  # interactively fill required fields and time zone
nasphotosync doctor                     # preflight config and NAS connectivity
nasphotosync watch                      # wait for one card, sync once, then exit
```

`config init --interactive` asks only for the required fields of the chosen
backend (SSH/SFTP, local directory, or WebDAV) and runs a read-only connectivity
check; an existing configuration can be edited in place. NAS Docker mounts
`/config` read-only, so generate a template on the host with
`--profile nas-docker`; non-interactive setups can also generate a template with
`--profile client-local` or `--profile client-webdav` (WebDAV needs
`nas-photosync[webdav]`) and fill it in manually. Before the first sync you can
preview with `nasphotosync inspect` and `nasphotosync preview`, which stay fully
local and never contact the NAS; `preview` does not modify manifest/ledger/outbox
business state (a missing configuration may still create a default config
skeleton, and local operation locks, logs, and cache-permission anomaly markers
may be created or updated).

For the complete step-by-step install, configuration, and first-sync flow, see
the [Quick Start](https://github.com/muziing/nas-photosync/blob/master/docs/user/quickstart.en.md);
for step-by-step install commands, follow the install guide for your scenario
in the table below; all configuration fields are in the
[configuration reference](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.en.md).

---

## Choose your scenario

Find the row closest to your situation and open its install guide:

| Your environment | How it runs | Install guide |
|---|---|---|
| Linux desktop, sync automatically on insert | udev auto-trigger (or manual `watch`) | [Linux desktop](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-desktop.en.md) |
| Headless Linux server / mini PC | udev + `--automount` automount/unmount (or system-level mount) | [Headless Linux](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-headless.en.md) |
| Windows 10/11 desktop | Manual `watch` | [Windows](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-windows.en.md) |
| Reader plugged into the NAS permanently (NAS supports Docker) | In-container `watch --loop` | [NAS Docker](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas-docker.en.md) |
| Running directly on the NAS, or the NAS folder is already mounted locally | `backend: local`, no SSH needed | [Configuration](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.en.md) |
| NAS only exposes WebDAV, no SSH | `backend: webdav` (optional extra) | [Configuration §4.3](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.en.md) |

For SSH/SFTP, first prepare the NAS account, directories, and SSH keys:
[NAS preparation](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.en.md).

---

## Current limitations

- One card at a time; no multi-card queue yet;
- No graphical interface; Windows supports manual `watch` only — no
  auto-trigger, no auto-eject, no start on boot;
- No PTP/MTP: only readers mounted as disks are supported;
- macOS is unverified and not promised;
- WebDAV is an optional extra with no server-side hashing or fsync; hash
  verification, ledger import, and adoption stream downloads to the client
  (see the configuration reference);
- capture-time offsets default to EXIF `OffsetTime*`, GPS UTC clock difference,
  same-camera sessions, and the configured default time zone; install the
  optional `nas-photosync[timezone]` extra to enable GPS-coordinate time zone
  lookup (sync still works without it). The default Docker image stays on the
  base install; use the GHCR `-timezone` variant (for example
  `:latest-timezone`) or build with `--build-arg WITH_TIMEZONE=1` when you need
  that extension in the container.

Real-hardware acceptance records and future directions are in the
[roadmap](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md).

---

## Documentation

The full documentation is published at <https://nas-photosync.muzing.top/>
(Chinese; English at <https://nas-photosync.muzing.top/en/>). The documents in
the repository remain the source of truth and the GitHub browsing entry point.

Chinese is the source of truth; English mirrors of the user and developer docs
live next to the Chinese files with an `.en.md` suffix, and the Chinese source of
this page is [README.md](https://github.com/muziing/nas-photosync/blob/master/README.md).

### 📖 User documentation

| I want to... | Read |
|---|---|
| Get started quickly: install, configure, and complete the first sync | [Quick Start](https://github.com/muziing/nas-photosync/blob/master/docs/user/quickstart.en.md) |
| Get started and pick an install path for my setup | [User entry point](https://github.com/muziing/nas-photosync/blob/master/docs/user/README.en.md) |
| Prepare the NAS, SSH keys, and directories | [NAS preparation](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.en.md) |
| Look up configuration fields and defaults | [Configuration reference](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.en.md) |
| Look up commands, options, and exit codes | [Command reference](https://github.com/muziing/nas-photosync/blob/master/docs/user/commands.en.md) |
| Understand daily sync, logs, and ejecting | [Daily use](https://github.com/muziing/nas-photosync/blob/master/docs/user/daily-use.en.md) |
| Understand the ledger, recovery, `verify-card`, and scheduled maintenance | [Ledger and recovery](https://github.com/muziing/nas-photosync/blob/master/docs/user/ledger-and-recovery.en.md) |
| Configure sound, notifications, or headless push | [Sound and notifications](https://github.com/muziing/nas-photosync/blob/master/docs/user/notifications.en.md) |
| Check whether a card or USB drive will be recognized | [Card detection](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.en.md) |
| Troubleshoot a problem | [Troubleshooting](https://github.com/muziing/nas-photosync/blob/master/docs/user/troubleshooting.en.md) |

### 🛠️ Developer documentation (bilingual)

Start from the [developer entry point](https://github.com/muziing/nas-photosync/blob/master/docs/dev/README.en.md):
the [development guide](https://github.com/muziing/nas-photosync/blob/master/docs/dev/development.en.md)
covers environment setup, code structure, and quality gates (run from source:
`git clone`, then `uv sync`, then `uv run nasphotosync …`);
[architecture](https://github.com/muziing/nas-photosync/blob/master/docs/dev/architecture.en.md)
explains the package layout and dependency rules; the
[design documents](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/)
explain the "why" behind the ledger, fast skip, backends, and more; progress is
in the [roadmap](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.en.md).

---

## Contributing

- Development setup, quality gates, code style, and commit conventions:
  [`CONTRIBUTING.en.md`](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.en.md)
  (also available in [简体中文](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.md));
- Security issues and vulnerability disclosure:
  [`SECURITY.en.md`](https://github.com/muziing/nas-photosync/blob/master/SECURITY.en.md)
  (also available in [简体中文](https://github.com/muziing/nas-photosync/blob/master/SECURITY.md));
- Before committing, make sure no real NAS addresses, private keys,
  `known_hosts` entries, photos, or ledger data end up in the repository.

---

## License

[![GPLv3 Logo](https://www.gnu.org/graphics/gplv3-127x51.png)](https://www.gnu.org/licenses/gpl-3.0.html)

Released under the **GNU General Public License v3.0 or later**
(GPL-3.0-or-later). See [`LICENSE`](https://github.com/muziing/nas-photosync/blob/master/LICENSE)
for the full terms and <https://www.gnu.org/licenses/gpl-3.0.html> for the
license overview.
