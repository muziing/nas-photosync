# NAS PhotoSync

[![CI](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/nas-photosync?logo=pypi&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![Python](https://img.shields.io/pypi/pyversions/nas-photosync?logo=python&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg?logo=gnu&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-2F6FEB?logo=linux&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/supported-cards.md)
[![Docs](https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%20%7C%20English-0A7EA4?logo=readthedocs&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/README.md)

[简体中文](https://github.com/muziing/nas-photosync/blob/master/README.md) | **English**

> **Status: early 0.5.2, published on PyPI (2026-12-16).** Install with
> `uv tool install nas-photosync` or `pipx install nas-photosync`; verified on
> real Linux and Windows machines. Configuration fields and the command line may
> still change before the stable release. See
> [`docs/dev/release.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/release.md)
> for release and upgrade steps.

**Sync photos and videos from camera SD cards to your NAS safely, automatically,
and without duplicates.**

When a camera card is inserted, NAS PhotoSync identifies the card by its content,
selects new photos and DCIM videos, uploads them to the NAS, and maintains an
append-only ledger on the NAS so nothing is uploaded twice. It does not depend on
any specific card reader model: built-in SD slots and any USB card reader work.

> **New here?** Start with
> [`docs/user/en/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/README.md)
> and choose the install guide for your device and workflow.

---

## Features

- **Automatic triggering**: on Linux, udev detects candidate volumes and the
  program decides whether it is a camera card based on its content
- **Local `watch` mode**: works without udev; waits for a camera card, syncs
  once, then exits — suitable for Linux desktops and Windows
- **Content-based identity**: SHA-256 identifies photo/video content precisely,
  so duplicates are never uploaded twice
- **Media formats**: JPG, common RAW, HEIF/HEIC/HIF, and MP4/MOV/M4V/MTS/M2TS
  video inside `DCIM`
- **Fast skip**: skips photos already uploaded based on the local card manifest
  and ledger metadata, avoiding a full re-read of the SD card
- **Read-only verification**: `verify-card` proves file by file whether the card
  is safely backed up and answers "is it safe to format?"
- **Append-only NAS ledger**: deleting photos on the NAS does not cause them to
  be re-uploaded on the next insert; restore explicitly when needed
- **Rebuildable cache**: the local SQLite database is only a cache and can be
  rebuilt from the NAS ledger at any time
- **Any card reader**: no dependency on a USB card reader model; built-in SD
  slots and USB readers both work
- **Local cache acceleration**: new photos are copied to a local SSD first, then
  uploaded to the NAS in batches
- **Safe uploads**: temporary file plus post-upload verification and a
  no-overwrite rename, so an interrupted or corrupted transfer never leaves a
  bad final file and an existing file is never replaced; retrying after an
  interruption is safe and does not upload completed photos again
- **Optional monthly folders**: `photos.layout: monthly` puts new photos under
  `YYYY-MM` directories to keep a single folder from growing without bound;
  existing flat files are not moved automatically
- **Sound and notifications**: plays a chime and sends a desktop notification on
  desktops; falls back to the PC speaker when no desktop session is available;
  `hooks.commands` external command hooks support headless push notifications
  and post-sync integration
- **Scheduled maintenance**: daily reconciliation and weekly full-hash audits,
  serialized with insert-triggered syncs through a local lock
- **PyPI install and system integration**: install with `uv tool` / `pipx`;
  `nasphotosync system` installs udev/systemd units without a repo checkout
- **Native WebDAV backend (optional extra)**: when a NAS only exposes WebDAV,
  upload photos and sync the ledger directly over HTTP/HTTPS with self-signed
  certificate verification, streaming large files, and no-overwrite conflict
  handling; enable it by installing `nas-photosync[webdav]`
- **Bilingual interface**: CLI help, status output, desktop notifications and
  install scripts support English and Simplified Chinese, selected from the
  system language; logs stay in English for cross-language troubleshooting

---

## Choose your setup

| Your environment | Recommended approach | Prerequisites | Install guide |
|---|---|---|---|
| Linux desktop | udev auto-trigger, or manual `watch` | systemd; udev mode needs a logged-in session with automount | [`docs/user/en/install-linux-desktop.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-linux-desktop.md) |
| Headless Linux server | udev + system-level mount | `/etc/fstab` or a systemd mount unit; no desktop session | [`docs/user/en/install-linux-headless.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-linux-headless.md) |
| Windows desktop | Local `watch`, single run | Python, uv, OpenSSH Client | [`docs/user/en/install-windows.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-windows.md) |
| Docker on a NAS + USB | In-container `watch --loop` | Docker, NAS USB automount | [`docs/user/en/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-nas-docker.md) |
| NAS host or mounted share | `backend: local` | Writable photo and ledger directories | [`docs/user/en/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/configuration.md) |
| NAS only exposes WebDAV, without SSH | `backend: webdav` (optional extra) | Install `nas-photosync[webdav]` and configure the WebDAV URL and password file | Section 4.3 of [`docs/user/en/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/configuration.md) |

SSH/SFTP setups require a prepared NAS and SSH first; `backend: local` only needs
writable directories; `backend: webdav` only needs the optional extra and the
configuration from section 4.3:
[`docs/user/en/install-nas.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-nas.md).

---

## Quick start

Install from PyPI (recommended; use `'nas-photosync[webdav]'` for the WebDAV
backend):

```bash
uv tool install nas-photosync
# or
pipx install nas-photosync

nasphotosync --version
nasphotosync config init   # v2 config, default profile: client-sftp
nasphotosync doctor        # config/target preflight
nasphotosync watch
```

Requires Python 3.12 or newer, [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/), and OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`;
only needed for `backend: sftp`). The `backend: webdav` backend requires the
optional `httpx` dependency (`nas-photosync[webdav]`).

Run from source (developers):

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync                    # for WebDAV: uv sync --extra webdav
uv run nasphotosync config init
uv run nasphotosync doctor
uv run nasphotosync watch
```

At minimum, fill in the NAS address, username, private key, and photo/ledger
directories:

```yaml
config_version: 2

destination:
  backend: sftp                     # sftp | local | webdav
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "192.168.1.10"
    port: 22
    username: "photos"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat                      # flat | monthly
```

Then insert a camera card:

```bash
# Read-only diagnostics, no NAS access
nasphotosync inspect

# Wait for one card, sync once, then exit
nasphotosync watch
```

On a NAS, the image can come from GHCR or an offline import:

```bash
cp docker/compose.example.yaml docker/compose.yaml
# edit host paths and UID/GID
docker compose -f docker/compose.yaml up -d
```

See [`docs/user/en/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/configuration.md) for the
complete set of configuration fields, and
[`docs/user/en/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-nas-docker.md) for
the container deployment.

---

## How it works

```text
camera card inserted → identify card content → scan file list
                     → skip uploaded photos → hash new photos with SHA-256
                     → local cache (optional) → upload to NAS
                     → write ledger → chime/notification → unmount by policy
```

From the user's point of view there are only three steps: insert the card, wait
for the upload, then hear the chime or see the notification. Mount point
resolution, fast skip, caching and ledger internals are covered in the
developer documentation.

---

## Platform and capability status

| Capability | Status |
|---|---|
| Linux desktop: built-in / USB card reader | ✅ Verified on real hardware |
| Linux desktop: udev auto-trigger, sound and notifications | ✅ Verified on real hardware |
| Headless Linux: udev + system-level mount | ✅ Verified on real hardware |
| Windows: `watch`, built-in/USB card reader | ✅ Verified on real hardware (2026-12-11; Python 3.12/3.13/3.14 added 2026-12-15) |
| Windows: balloon fallback when Toast is unavailable | ✅ Verified on real hardware |
| NAS Docker (fnOS) | ✅ Verified on real hardware (2026-12-14) |
| Native WebDAV backend (fnOS) | ✅ Verified on real hardware (2026-12-16; a few conditional gaps are documented in the test plan) |
| PyPI release | ✅ 0.5.2 published (2026-12-16) |
| Real RAW-only cards | ⏳ Pending real-hardware verification (mixed JPG+NEF passed) |
| HEIF-only / video-only cards | ⏳ Pending real-hardware verification (synthetic samples passed) |
| Multiple camera cards inserted at once | ⏳ Pending real-hardware verification |
| Multi-card queue | ❌ Not implemented in the current version |

The statuses above describe what the current version actually does; they are not
a roadmap. Acceptance records for each capability live in the corresponding
design documents and the Windows test plan; future directions are in
[`docs/dev/roadmap.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md).

---

## Current limitations

The following describes the actual behavior of the current version only and does
not imply future support:

- **Single card**: no multi-card queue or concurrency; while a job is running,
  new ones are skipped;
- **No PTP/MTP**: only readers mounted as disks are supported;
- **Windows supports `watch` only**: no auto-trigger, no auto-unmount, no
  start on boot;
- **No graphical interface**: used through the command line, systemd and
  desktop notifications;
- **Install via PyPI**: `uv tool install nas-photosync` or
  `pipx install nas-photosync`; a source checkout is only needed for development;
- **WebDAV is an optional extra**: install `nas-photosync[webdav]`; it has no
  remote shell, so `audit --hash --adopt` and `ledger import --from-nas` are not
  supported.

---

## Documentation

### 📖 User documentation

| Document | Contents |
|---|---|
| [`docs/user/en/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/README.md) | User entry point, scenario selection, glossary |
| [`docs/user/en/install-nas.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-nas.md) | NAS, SSH keys and `known_hosts` |
| [`docs/user/en/install-linux-desktop.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-linux-desktop.md) | Linux desktop install and usage |
| [`docs/user/en/install-linux-headless.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-linux-headless.md) | Headless Linux install and usage |
| [`docs/user/en/install-windows.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-windows.md) | Windows install and usage |
| [`docs/user/en/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/install-nas-docker.md) | Docker + USB reader on a NAS |
| [`docs/user/en/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/configuration.md) | Configuration field reference |
| [`docs/user/en/commands.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/commands.md) | Commands, options and exit codes |
| [`docs/user/en/daily-use.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/daily-use.md) | Daily use, fast skip, logs, ejecting |
| [`docs/user/en/notifications.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/notifications.md) | Sound, desktop notifications and headless push |
| [`docs/user/en/ledger-and-recovery.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/ledger-and-recovery.md) | Ledger, cache, recovery, scheduled maintenance |
| [`docs/user/en/supported-cards.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/supported-cards.md) | Which cards are accepted or rejected |
| [`docs/user/en/troubleshooting.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/en/troubleshooting.md) | Troubleshooting and FAQ |

### 🛠️ Developer documentation

Developer documentation is currently available in Chinese only.

| Document | Contents |
|---|---|
| [`docs/dev/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/README.md) | Developer entry point, reading order, doc conventions |
| [`docs/dev/development.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/development.md) | Development environment, code structure, extending, testing, building |
| [`docs/dev/architecture.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/architecture.md) | Package structure and dependency direction |
| [`docs/dev/roadmap.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md) | Current progress, pending work and candidate directions |
| [`docs/dev/design/`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/) | Ledger, fast skip, card detection, `watch`, notification and hook designs |
| [`docs/dev/test-plans/windows-test-plan.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/test-plans/windows-test-plan.md) | Windows acceptance on real hardware |
| [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) | Global documentation index and single sources of truth |

---

## Contributing

- Development setup, quality gates, code style and commit conventions:
  [`CONTRIBUTING.md`](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.md) (Chinese only for now);
- Security issues and vulnerability disclosure: [`SECURITY.md`](https://github.com/muziing/nas-photosync/blob/master/SECURITY.md)
  (Chinese only for now);
- Before committing, make sure no real NAS addresses, private keys,
  `known_hosts` entries, photos or ledger data end up in the repository.

---

## License

[![GPLv3 Logo](https://www.gnu.org/graphics/gplv3-127x51.png)](https://www.gnu.org/licenses/gpl-3.0.html)

Released under the **GNU General Public License v3.0 or later**
(GPL-3.0-or-later). See [`LICENSE`](https://github.com/muziing/nas-photosync/blob/master/LICENSE)
for the full terms and <https://www.gnu.org/licenses/gpl-3.0.html> for the
license overview.
