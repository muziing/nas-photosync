# Linux Desktop: Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Linux desktop (systemd, udisks2)
> Last updated: 2026-12-12

[简体中文](../install-linux-desktop.md) | **English**

This page covers the two ways to run NAS PhotoSync on a Linux desktop:

- **Local `watch` mode**: no root, no udev; it waits for one camera card, syncs
  once, then exits;
- **udev auto-trigger**: install the udev rule and systemd service to sync
  automatically once a card is inserted.

Both can coexist: users who already installed the udev setup can still run
`nasphotosync watch` manually.

> Complete the NAS and SSH preparation first:
> [`install-nas.md`](install-nas.md).

---

## 1. Choose how to run

| Requirement | `watch` | udev auto-trigger |
|---|---|---|
| Fully automatic after inserting a card | No, you start the command yourself | Yes |
| Requires root to install | No | Yes, for the rule and service |
| Depends on systemd / udev | No | Yes |
| Needs a logged-in desktop with automount | No, but the card must be mounted | Yes |
| Best for | Occasional use, one-off syncs, troubleshooting | Everyday fixed use |

If you want "insert a card and it just syncs", use udev. If you only sync now and
then, or do not want to touch system configuration, use `watch`.

---

## 2. Install the program

You need:

- a Linux desktop (distributions that use systemd + udisks2, such as Ubuntu, are
  recommended);
- Python 3.14 or newer;
- [uv](https://docs.astral.sh/uv/);
- OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`);
- the key and `known_hosts` preparation from
  [`install-nas.md`](install-nas.md) completed.

```bash
cd /path/to/nas-photosync
uv sync
```

The first run generates the configuration file:

```text
~/.config/nas-photosync/config.yaml
```

Edit the `nas` and `photos` sections and fill in at least `host`, `username`,
`key_path` and `photos.root`:

```yaml
nas:
  host: "192.168.1.10"
  port: 22
  username: "photos"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"

photos:
  root: "/volume1/Photos"
  layout: flat
```

See [`configuration.md`](configuration.md) for the complete field reference.

---

## 3. Run detection diagnostics first

Before syncing for real, insert a camera card and run:

```bash
uv run nasphotosync inspect
```

It lists the current candidate volumes and reports the strict / balanced / manual
verdicts with reasons. It never contacts the NAS, never uploads, and never writes
the database.

If the card is not recognized, read [`troubleshooting.md`](troubleshooting.md)
first instead of starting a sync.

---

## 4. Option one: local `watch` mode

### 4.1 Run it

```bash
# Option one: run directly
uv run nasphotosync watch

# Option two: use the launcher script (arguments are passed through to nasphotosync watch)
./scripts/nas-photosync-watch.sh
```

The script changes into the project directory and runs
`uv run nasphotosync watch`.

### 4.2 Behavior

- It scans once at startup, so a card inserted before launch is still processed;
- cards inserted after startup are found by polling;
- once a card is recognized, it waits `watch.settle_sec` (2 seconds by default)
  for the mount to settle;
- it syncs exactly once, then exits without waiting for another card;
- while idle it holds no operation lock, so it does not block
  `nasphotosync status`;
- the actual sync takes the local operation lock; if another job is running, it
  prints a warning and exits with code 1;
- ordinary USB drives are ignored and it keeps waiting;
- if several valid cards are inserted at once, the first by path order is
  processed and the rest are logged and ignored.

### 4.3 Common options

```bash
# Wait at most 600 seconds; exit code 3 on timeout
uv run nasphotosync watch --timeout 600

# Only check the given mount point, skip platform enumeration
uv run nasphotosync watch --mount-point /media/user/SD_CARD

# Do not eject the SD card this time
uv run nasphotosync watch --no-eject

# Force a full SHA-256, bypassing fast skip
uv run nasphotosync watch --full-hash

# Additionally spot-check 200 trusted photos this run
uv run nasphotosync watch --verify-sample 200

# Scan and classify only: no hashing, no upload, no manifest writes
uv run nasphotosync watch --dry-run

# --config may appear before or after the subcommand
uv run nasphotosync --config ~/nas-photosync.yaml watch
uv run nasphotosync watch --config ~/nas-photosync.yaml
```

### 4.4 Exit codes

| Exit code | Meaning |
|---|---|
| 0 | Sync finished, including "no new photos" and empty cards |
| 1 | Card detected but the sync failed (NAS unreachable, authentication failure, upload failure, ...), or the lock is held |
| 2 | Invalid arguments or configuration, or missing OpenSSH commands |
| 3 | `--timeout` expired before a valid card was detected |
| 130 | Interrupted by the user with Ctrl+C |

---

## 5. Option two: udev auto-trigger

### 5.1 Install the udev rule and service

```bash
# Must be run as a normal user through sudo; the script uses SUDO_USER as the service user
sudo scripts/install-udev.sh
```

Script output follows the system language; when `sudo` resets the environment it
falls back to the `language` setting in your NAS PhotoSync configuration. To pin
a language, use
`sudo env NASPHOTOSYNC_LANG=en ./scripts/install-udev.sh`.

The script:

- installs `/etc/udev/rules.d/99-nas-photosync.rules`;
- installs and renders `/etc/systemd/system/nas-photosync-trigger@.service`;
- writes the project path, the run user and the home directory into the service;
- reloads the udev rules.

After installation, unplug the card reader, wait 3 seconds, then insert the
camera card again.

### 5.2 Verify

```bash
# Static checks; under sudo it also runs rule matching tests
sudo scripts/diagnose-udev.sh

# Watch trigger logs live
sudo journalctl -u nas-photosync-trigger@* -f
```

More detailed device inspection:

```bash
udevadm info --query=property --name=/dev/sda1
udevadm info --query=property --name=/dev/mmcblk0p1
```

### 5.3 Prerequisites for udev triggering

The udev service can only sync when the SD card is **already mounted by the
system**. Desktop environments usually mount removable media automatically
through udisks2, with two important limitations:

- **The user must be logged in**: the Ubuntu login screen does not automount
  removable media. If a card is inserted while logged out, the service waits
  about 10 seconds and exits benignly: no upload, no chime, no notification;
- **The card must have a supported file system**: NAS PhotoSync supports exFAT,
  vfat/FAT and NTFS.

If you need syncing without a logged-in session, use the headless Linux setup
with a system-level mount through `/etc/fstab` or a systemd mount unit:
[`install-linux-headless.md`](install-linux-headless.md).

### 5.4 What the udev rule matches

The current rule is deliberately broad and matches:

- partitions of built-in mmc/SD card readers;
- partitions of any USB storage device, including ordinary USB drives;
- other readers that udisks flags as SD;
- partition-table-less "superfloppy" cards.

Ordinary USB drives also start the service, but the strict detection inside the
program rejects them: it exits silently, plays no chime and never contacts the
NAS.

---

## 6. Ejecting after a sync

The eject policy is controlled by `storage.eject_after_sync`, and
`watch --no-eject` overrides it for one run:

| Value | Linux behavior |
|---|---|
| `auto` | Only tries `udisksctl unmount`, which usually needs no root |
| `always` | Tries platform capabilities; on Linux it may fall back to `sudo umount` |
| `never` | Never ejects |

The default is `auto`: the card is ejected after a successful sync so you can
pull it out right away. If you prefer to keep it mounted for manual work:

```yaml
storage:
  eject_after_sync: "never"
```

Or add `--no-eject` for a single run.

---

## 7. Logs and status

```bash
# udev service logs
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager

# File log (written by both watch and udev)
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# Ledger cache status
uv run nasphotosync status
```

`logging.file` in the configuration file changes the log location.

---

## 8. Sound and notifications

With the default configuration:

- when a desktop session exists, it plays a chime with `pw-play` / `paplay` /
  `aplay` and sends a desktop notification;
- it degrades automatically when desktop audio or the notification daemon is
  unavailable, without affecting the sync;
- without a desktop session it falls back to `beep` or the `/dev/console`
  buzzer.

See [`notifications.md`](notifications.md) for the full behavior and switches.

---

## 9. Acceptance checklist

After installation, confirm each item:

- [ ] `uv run nasphotosync inspect` recognizes the camera card;
- [ ] `uv run nasphotosync watch` uploads photos and exits with 0;
- [ ] inserting the same card twice does not upload twice;
- [ ] in udev mode, inserting a card triggers the service and `journalctl` shows
      the sync;
- [ ] an ordinary USB drive is neither uploaded nor chimed;
- [ ] the card is ejected according to the configuration after a sync;
- [ ] sound or desktop notifications behave as expected;
- [ ] `uv run nasphotosync status` shows states such as processed / present.

---

## Next steps

- Daily commands and fast skip: [`daily-use.md`](daily-use.md)
- Configuration fields: [`configuration.md`](configuration.md)
- Ledger and recovery: [`ledger-and-recovery.md`](ledger-and-recovery.md)
- Troubleshooting: [`troubleshooting.md`](troubleshooting.md)
