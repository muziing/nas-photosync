# NAS PhotoSync User Documentation

> Document type: User documentation entry
> Status: Current
> Audience: Users syncing camera photos to a NAS with NAS PhotoSync
> Last updated: 2026-12-15

[简体中文](../README.md) | **English**

NAS PhotoSync automatically syncs photos and DCIM videos from camera SD cards
to a NAS. It recognizes inserted camera cards, skips media already uploaded,
uploads new media to the NAS, and maintains an append-only ledger on the NAS so
nothing is uploaded twice.

The CLI and install scripts are available in English and Simplified Chinese;
see `language` in [`configuration.md`](configuration.md) and `--lang` in
[`commands.md`](commands.md). Logs are always in English.

This page helps you find the right document for your scenario and task.

---

## Choose your scenario

| Your environment | Recommended approach | Install guide |
|---|---|---|
| Linux desktop, sync automatically on insert | udev auto-trigger | [`install-linux-desktop.md`](install-linux-desktop.md) |
| Linux desktop, occasional use, no systemd service | Local `watch` mode | [`install-linux-desktop.md`](install-linux-desktop.md) |
| Headless Linux server / NAS host | udev + system-level mount | [`install-linux-headless.md`](install-linux-headless.md) |
| Windows desktop | Local `watch` mode (single run) | [`install-windows.md`](install-windows.md) |
| Docker on a NAS with USB | In-container `watch --loop` | [`install-nas-docker.md`](install-nas-docker.md) |
| NAS host or mounted share | `backend: local` | [`configuration.md`](configuration.md) |

All these scenarios share one outcome: photos end up on the NAS. They differ in
**how the card is mounted**, **how the sync is triggered**, **whether sound and
notifications are available**, and **whether automatic ejecting is supported**.

---

## Find a document by task

| I want to... | Read |
|---|---|
| Prepare the NAS account, SSH key and `known_hosts` | [`install-nas.md`](install-nas.md) |
| Install on my platform and run the first sync | the platform guides above |
| Understand every configuration field | [`configuration.md`](configuration.md) |
| Look up commands, options and exit codes | [`commands.md`](commands.md) |
| Learn about daily syncing, fast skip, logs and ejecting | [`daily-use.md`](daily-use.md) |
| Configure sound and desktop notifications | [`notifications.md`](notifications.md) |
| Understand the ledger, cache, recovery, reconciliation and maintenance | [`ledger-and-recovery.md`](ledger-and-recovery.md) |
| Tell whether a card or USB drive will be recognized | [`supported-cards.md`](supported-cards.md) |
| Verify whether a card is safe to format | [`ledger-and-recovery.md`](ledger-and-recovery.md) (`verify-card`) |
| Install or remove udev, systemd or timers | [`commands.md`](commands.md) section 18, platform install guides |
| Upgrade or uninstall the program | "Install, upgrade and uninstall" on this page |
| Troubleshoot "nothing happens on insert" or "cannot reach the NAS" | [`troubleshooting.md`](troubleshooting.md) |

---

## Install, upgrade and uninstall

Install from PyPI (recommended):

```bash
uv tool install nas-photosync
# or
pipx install nas-photosync
```

> The PyPI install command works once 0.5.0 is published; source installs always
> work.

Upgrade and uninstall (configuration, local cache, NAS ledger and photos are
kept):

```bash
uv tool upgrade nas-photosync
uv tool uninstall nas-photosync
# or
pipx upgrade nas-photosync
pipx uninstall nas-photosync
```

If udev/systemd integration is installed, remove the system units before
uninstalling the program:

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Source checkouts upgrade with `git pull` + `uv sync`; container upgrades follow
[`install-nas-docker.md`](install-nas-docker.md) by changing the image tag.

---

## What happens during one sync

From the user's perspective a sync has only four steps:

1. insert a camera SD card (built-in slot or any USB card reader);
2. NAS PhotoSync identifies the card content and selects new photos;
3. new photos are uploaded to the NAS and recorded in the NAS ledger;
4. a chime plays, a desktop notification is sent, and the SD card is ejected
   according to the configuration.

The internals (mount point resolution, fast skip, local cache, ledger writes)
belong to the developer documentation; start from
[`../../dev/README.md`](../../dev/README.md) when you need them.

---

## Current limitations

The following describes only what the current version actually does and does not
imply future support:

- **Single card**: the current version has no multi-card queue or concurrency.
  While a job runs, new ones are skipped or rejected;
- **No PTP/MTP**: only readers mounted as disks are supported; cameras are not
  connected directly;
- **Windows supports `watch` only**: no auto-trigger, no auto-eject and no start
  on boot;
- **No graphical interface**: used through the command line, systemd services
  and desktop notifications.

---

## Glossary

| Term | Meaning |
|---|---|
| Camera card | A storage card with `DCIM` at the root, a DCF layout and JPG/RAW photos |
| Fast skip | Skipping already uploaded photos using the local manifest and ledger metadata, avoiding a full re-read of the card |
| Ledger | The append-only record on the NAS of "which content has been processed"; the only source of truth |
| Local cache | The local SQLite database and card manifest; rebuildable, never the source of truth |
| trusted / candidate | In the fast-skip flow: photos trusted enough to skip a full hash, and photos that need a full hash |
| Eject | Unmounting the SD card from the system mount point after a sync, according to policy |

---

## Next steps

- First time: read [`install-nas.md`](install-nas.md), then your platform guide;
- Already installed: go straight to [`daily-use.md`](daily-use.md) and
  [`configuration.md`](configuration.md);
- Something is wrong: start with [`troubleshooting.md`](troubleshooting.md).
