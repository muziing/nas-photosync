# Headless Linux Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Headless Linux server / NAS host (no desktop session)
> Last updated: 2026-12-20

This page is for Linux hosts without a desktop session. The recommended setup is
`system install-udev --automount`: udev mounts the card read-only, the service
syncs, and the mount is removed on exit. Without automount, cards must be mounted
by the system, for example via `/etc/fstab` or a systemd `.mount` unit.

> Finish [`install-nas.en.md`](install-nas.en.md) before using SSH/SFTP. For
> `backend: webdav` see [`configuration.en.md`](configuration.en.md) section 4.3 (no SSH
> needed); for an already-mounted directory use `backend: local`.

---

## 1. Prerequisites

- Linux host with systemd and udev;
- Python 3.12+ and [uv](https://docs.astral.sh/uv/) or
  [pipx](https://pipx.pypa.io/);
- For `backend: sftp`, OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`) and the setup
  in [`install-nas.en.md`](install-nas.en.md); if `backend: local` will run
  `ledger import --from-nas` or `audit --hash --adopt`, `exiftool` is also
  needed locally;
- A normal service user (do not run NAS PhotoSync as root);
- Automount enabled, or a stable mount point for each card.

| Item | Desktop | Headless |
|---|---|---|
| Card mount | udisks2 auto-mount | `--automount` (recommended), or `/etc/fstab` / systemd `.mount` |
| Trigger | udev or manual `watch` | udev |
| Sound / notifications | Desktop audio and notifications | Usually buzzer only; desktop notifications unavailable |
| Unmount | `udisksctl unmount` | Automount cleanup, or manual |
| Scheduled maintenance | Optional | Recommended |

---

## 2. Install and initialize

```bash
uv tool install nas-photosync
# or: pipx install nas-photosync
# With WebDAV: uv tool install 'nas-photosync[webdav]'
# or: pipx install 'nas-photosync[webdav]'

nasphotosync --version
nasphotosync config init --interactive
```

Run `nasphotosync config init --interactive` in an interactive terminal (for
example an SSH session); it asks you to choose the backend, fill in required
fields and the time zone, and runs a read-only connectivity check; the config is
saved to `~/.config/nas-photosync/config.yaml`. See
[`quickstart.en.md`](quickstart.en.md) for the complete flow. Without an
interactive TTY, generate a template with
`nasphotosync config init --profile ...` (required fields are blank), edit it
using [`configuration.en.md`](configuration.en.md), and run
`nasphotosync doctor`. systemd services and timers run as the
`SUDO_USER` present at installation time, so that user must own the config, state,
cache and SSH keys:

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/{ledger,outbox,cache.db,manifest.db,logs}
~/.cache/nas-photosync
```

Source installs are covered in [`../dev/development.md`](../dev/development.md).

---

## 3. Automatic mounting (recommended)

Add `--automount` when installing the udev integration. The service mounts
candidate partitions read-only under `/run/nas-photosync/mnt/<device>` before
sync and unmounts them on exit, regardless of result:

- New cards with different UUIDs need no config changes; cards are never written;
- Ordinary USB drives are mounted read-only temporarily, rejected as non-camera
  cards, then unmounted without contacting the NAS;
- Devices already mounted by `/etc/fstab`, a systemd `.mount` unit or udisks2 are
  skipped and not unmounted; remove old per-card fstab entries when enabling
  automount;
- Set `source.eject: "never"`; the service owns unmounting. To keep the card
  mounted, do not use `--automount` and mount it manually as described below;
- Only the service user can read mounted card contents; uninstall removes only
  files managed by this tool and never touches config, ledger or photos.

### 3.1 Fixed manual mount (without automount)

Insert a card and find its partition UUID:

```bash
lsblk -f
```

Add an entry to `/etc/fstab` (replace UUID and filesystem type):

```fstab
UUID=1234-ABCD /mnt/camera-card exfat defaults,nofail,x-systemd.device-timeout=10s 0 0
```

- `nofail` avoids blocking boot when the card is absent;
  `x-systemd.device-timeout=10s` bounds the wait;
- Use a direct child of `/mnt` or a path visible to `lsblk`;
- Each card UUID needs its own entry; only one card is processed at a time;
- `/run/nas-photosync/mnt/...` used by `--automount` is managed automatically.

Test the mount:

```bash
sudo mount -a
findmnt /mnt/camera-card
```

A systemd `.mount` unit works too. The key requirement is that the card is
mounted, or finishes mounting within about 10 seconds, when the udev service
starts; otherwise the run is skipped benignly.

---

## 4. Install udev auto-trigger

```bash
# Run as a normal user through sudo; the service runs as SUDO_USER
sudo "$(command -v nasphotosync)" system install-udev --automount
```

Without `--automount` only the rule and trigger service are installed and the card
must already be mounted. Preview first if desired:

```bash
nasphotosync system install-udev --automount --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

Source checkouts can use `sudo scripts/install-udev.sh --automount`. Unplug the
reader, wait 3 seconds, and replug it. Verify:

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

Source checkouts can also run `sudo scripts/diagnose-udev.sh`.

### Upgrading from older versions

Simply rerun the install command (prefer `--automount`). If a managed automount
configuration from an older version is detected, the installer migrates it
automatically and keeps a `.bak.<timestamp>` backup; safe custom configuration is
left unchanged. Use `system status` to verify.

---

## 5. Manual sync (optional)

`watch` can also run once from an SSH session, but it is not intended as a
long-running service:

```bash
nasphotosync watch --mount-point /mnt/camera-card
nasphotosync watch --timeout 600
nasphotosync sync --mount-point /mnt/camera-card
```

With automount enabled, card insertion triggers sync automatically.

---

## 6. Sound, notifications and unmounting

Headless hosts usually have no desktop session; see
[`notifications.en.md`](notifications.en.md) for full behavior. Common settings:

```yaml
feedback:
  sound:
    mode: "buzzer"   # or "off"
  notifications:
    mode: "off"
source:
  eject: "never"     # the automount service unmounts cards
```

Without automount, use `source.eject: "always"` (requires passwordless
`sudo umount`) or `never` and manage unmounting yourself. Unmount failures only
log and never affect sync results.

---

## 7. Scheduled maintenance

Headless servers should install the system timers for daily reconcile and weekly
audit (details in [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) section 6):

```bash
sudo "$(command -v nasphotosync)" system install-timers
systemctl list-timers --all 'nas-photosync-*'
```

Timers share the local operation lock with card sync. `Persistent=true` catches
up on runs missed while powered off.

---

## 8. Logs, status and checklist

Log paths, `status` fields and log commands are documented in
[`daily-use.en.md`](daily-use.en.md). After installation, confirm:

- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] With automount, insertion syncs and the mount is removed afterwards;
- [ ] A different UUID card works without config changes;
- [ ] Manual `nasphotosync sync --mount-point` uploads successfully;
- [ ] udev triggers on insertion and logs show the device;
- [ ] An ordinary USB drive is skipped, silent, never contacts the NAS, and is
      unmounted;
- [ ] Sound or notifications behave as expected;
- [ ] Timers are enabled and visible in `systemctl list-timers`;
- [ ] Re-inserting the card does not upload duplicates.

---

## 9. Common questions

- **Service does not trigger**: check `system status`, `diagnose-udev.sh`, and
  `journalctl -u 'nas-photosync-trigger@*'`;
- **Service runs but cannot find the mount point**: confirm the automount
  integration is installed, or check `/etc/fstab` / `findmnt` and whether the
  manual mount completes within 10 seconds;
- **Automount fails**: confirm the filesystem is exfat/vfat/ntfs and inspect the
  English journal errors;
- **Cannot reach the NAS**: run `ssh` manually as the service user to verify keys
  and `known_hosts`;
- **No sound**: check whether `beep` is installed or `/dev/console` is writable;
- **Card is not unmounted**: in automount mode check `udev-unmount` logs; for
  manual mounts use `source.eject: never` or passwordless `sudo umount`.

Full troubleshooting: [`troubleshooting.en.md`](troubleshooting.en.md).

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
