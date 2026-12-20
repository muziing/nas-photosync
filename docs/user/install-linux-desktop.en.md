# Linux Desktop: Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Linux desktop (systemd, udisks2)
> Last updated: 2026-12-19

This page covers the two ways to run NAS PhotoSync on a Linux desktop:

- **Local `watch` mode**: no root, no udev; it waits for one camera card, syncs
  once, then exits;
- **udev auto-trigger**: install the udev rule and systemd service to sync
  automatically once a card is inserted.

Both can coexist: users who already installed the udev setup can still run
`nasphotosync watch` manually.

> For SSH/SFTP, complete the NAS and SSH preparation first:
> [`install-nas.md`](install-nas.md). For `backend: webdav`, see section 4.3 of
> [`configuration.md`](configuration.md); SSH is not needed.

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
- Python 3.12 or newer;
- [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/);
- OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`; only needed for `backend: sftp`);
- the key and `known_hosts` preparation from
  [`install-nas.md`](install-nas.md) completed (only needed for `backend: sftp`).

Install from PyPI (recommended):

```bash
uv tool install nas-photosync
# or
pipx install nas-photosync

nasphotosync --version
```

For `backend: webdav`, install `'nas-photosync[webdav]'` instead and configure it
as described in section 4.3 of [`configuration.md`](configuration.md).

If `nasphotosync: command not found` appears, add `~/.local/bin` to `PATH`;
uv users can run `uv tool update-shell` and reopen the terminal.

Run from source (developers):

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
uv run nasphotosync --version
```

Create the configuration on first use:

```bash
nasphotosync config init
```

The file lives at `~/.config/nas-photosync/config.yaml`. Fill in at least the
NAS address, user, key and photo/ledger directories:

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
```

See [`configuration.md`](configuration.md) for the complete field reference.

---

## 3. Run detection diagnostics first

Before syncing for real, insert a camera card and run:

```bash
nasphotosync inspect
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
nasphotosync watch
```

When running from a source checkout, you can also use the launcher script
(arguments are passed through to `nasphotosync watch`):

```bash
./scripts/nas-photosync-watch.sh
```

### 4.2 Behavior

- It scans once at startup, so a card inserted before launch is still processed;
- cards inserted after startup are found by polling;
- once a card is recognized, it waits `source.watch.settle_sec` (2 seconds by default)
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
nasphotosync watch --timeout 600

# Only check the given mount point, skip platform enumeration
nasphotosync watch --mount-point /media/user/SD_CARD

# Do not eject the SD card this time
nasphotosync watch --no-eject

# Force a full SHA-256, bypassing fast skip
nasphotosync watch --full-hash

# Additionally spot-check 200 trusted photos this run
nasphotosync watch --verify-sample 200

# Local read-only preview: no NAS access, no hashing, no upload, no writes
nasphotosync preview

# --config may appear before or after the subcommand
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

### 4.4 Exit codes

Exit codes for `watch` (success, failure, invalid arguments, timeout, Ctrl+C) and
the global contract are documented in [`commands.md`](commands.md) section 12.

---

## 5. Option two: udev auto-trigger

### 5.1 Install the udev rule and service

```bash
# Run as a normal user through sudo; the service runs as SUDO_USER
sudo "$(command -v nasphotosync)" system install-udev
```

`command -v` resolves the current user's absolute `nasphotosync` path so that
`sudo`'s `secure_path` does not hide the command in `~/.local/bin`. The command:

- installs `/etc/udev/rules.d/99-nas-photosync.rules`;
- renders and installs `/etc/systemd/system/nas-photosync-trigger@.service`;
- writes the installed command path, run user, group and home into the service;
- reloads udev rules and systemd.

Preview the files first if you prefer:

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

Common options:

| Option | Meaning |
|---|---|
| `--user USER` | Service run user; defaults to `SUDO_USER` |
| `--executable PATH` | Path to `nasphotosync`; detected automatically by default |
| `--dry-run` | Only show files and commands without writing |

Reinstalling is idempotent; a differing target file is backed up as
`.bak.<timestamp>` first. Uninstall with:

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

From a source checkout you can still use `sudo scripts/install-udev.sh`; both
paths install the same udev rule. Source scripts validate ownership and
permissions of scripts, messages and templates (rejecting symlinks, untrusted
owners and non-private group-writable files), call privileged commands by
absolute path, reject control characters when rendering templates and escape
`%`.

Enabling `--automount` also installs the root-owned standalone helper
`/usr/libexec/nas-photosync/nas-photosync-udev-helper` (mode 0755); the drop-in
root prefix invokes it with a clean `PATH=/usr/sbin:/usr/bin:/sbin:/bin` and the
run user/group, never executes Python from a user-writable virtualenv or project
directory, uses a root/helper-owned `0711` mount root (traverse only) and
helper-owned `0700` mount points, mounts with `uid/gid/umask=077`, and uses `--`
for commands. `uninstall-udev` removes the helper and empty directory as well.

When upgrading from an older version, even a reinstall without `--automount`
inspects the managed drop-in
`nas-photosync-trigger@.service.d/50-automount.conf`: if it still contains the
legacy `system udev-mount`/`udev-unmount` invocation, a user-writable CLI path,
or an older protected-helper invocation without the run user/group (ending in
`mount %i`), the installer automatically installs the protected helper and
rewrites the drop-in (both Python and shell installers keep a
`.bak.<timestamp>` backup). Safe custom drop-ins are preserved. You can also
explicitly run
`sudo "$(command -v nasphotosync)" system install-udev --automount` to migrate.

After installation, unplug the card reader, wait 3 seconds, then insert the
camera card again.

### 5.2 Verify

```bash
# Show whether the rule and units are installed
sudo "$(command -v nasphotosync)" system status

# Watch trigger logs live
sudo journalctl -u nas-photosync-trigger@* -f
```

Source checkouts can additionally run `sudo scripts/diagnose-udev.sh` for rule
matching checks.

More detailed device inspection:

```bash
udevadm info --query=property --name=/dev/sda1
udevadm info --query=property --name=/dev/mmcblk0p1
```

### 5.3 Prerequisites for udev triggering

Without `--automount`, the udev service can only sync when the SD card is
**already mounted by the system**. Desktop environments usually mount removable
media automatically through udisks2, with two important limitations:

- **The user must be logged in**: the Ubuntu login screen does not automount
  removable media. If a card is inserted while logged out, the service waits
  about 10 seconds and exits benignly: no upload, no chime, no notification;
- **The card must have a supported file system**: NAS PhotoSync supports exFAT,
  vfat/FAT and NTFS.

If you need syncing without a logged-in session, use the headless Linux setup,
for example `sudo "$(command -v nasphotosync)" system install-udev --automount` for read-only
automount/unmount, or a system-level mount through `/etc/fstab` or a systemd
mount unit; see [`install-linux-headless.md`](install-linux-headless.en.md).
On desktops udisks2 mounts cards automatically, so `--automount` is usually
unnecessary; if enabled, the service mounts read-only and unmounts when it
exits, so desktop eject/notification behavior differs from the default.

### 5.4 What the udev rule matches

The current rule is deliberately broad and matches:

- partitions of built-in mmc/SD card readers;
- partitions of any USB storage device, including ordinary USB drives;
- other readers that udisks flags as SD;
- partition-table-less "superfloppy" cards.

Ordinary USB drives also start the service, but the strict detection inside the
program rejects them: it exits silently, plays no chime and never contacts the
NAS. With `--automount`, the helper briefly mounts ordinary USB drives read-only
and unmounts them when the service exits after rejection.

---

## 6. Ejecting after a sync

The eject policy is controlled by `source.eject`, and
`watch --no-eject` overrides it for one run:

| Value | Linux behavior |
|---|---|
| `auto` | Only tries `udisksctl unmount`, which usually needs no root |
| `always` | Tries platform capabilities; on Linux it may fall back to `sudo umount` |
| `never` | Never ejects |

The default is `auto`: the card is ejected after a successful sync so you can
pull it out right away. If you prefer to keep it mounted for manual work:

```yaml
source:
  eject: "never"
```

Or add `--no-eject` for a single run.

If the desktop machine also installed the `--automount` drop-in, mounts owned by
the helper are read-only and unmounted by the systemd service when it exits;
`source.eject` no longer controls those mounts and the program's eject
notification is not sent. Headless `--automount` setups should set
`source.eject: never`.

---

## 7. Logs and status

```bash
# udev service logs
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager

# File log (written by both watch and udev)
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# Ledger cache status
nasphotosync status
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

- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] `nasphotosync watch` uploads photos and exits with 0;
- [ ] inserting the same card twice does not upload twice;
- [ ] in udev mode, inserting a card triggers the service and `journalctl` shows
      the sync;
- [ ] an ordinary USB drive is neither uploaded nor chimed;
- [ ] the card is ejected according to the configuration after a sync;
- [ ] sound or desktop notifications behave as expected;
- [ ] `nasphotosync status` shows states such as processed / present.

---

## Next steps

- Daily commands and fast skip: [`daily-use.md`](daily-use.md)
- Configuration fields: [`configuration.md`](configuration.md)
- Ledger and recovery: [`ledger-and-recovery.md`](ledger-and-recovery.md)
- Troubleshooting: [`troubleshooting.md`](troubleshooting.md)

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
