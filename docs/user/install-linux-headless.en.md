# Headless Linux Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Headless Linux server / NAS host (no desktop session)
> Last updated: 2026-12-23

This page is for Linux hosts without a desktop session. The recommended setup is
`system install-udev --automount`: udev mounts the card read-only, the service
syncs, and the mount is removed on exit. Without automount, cards must be mounted
by the system, for example via `/etc/fstab` or a systemd `.mount` unit.

> Finish [`install-nas.en.md`](install-nas.en.md) before using SSH/SFTP. For
> `backend: webdav` see section 4.3 of [`configuration.en.md`](configuration.en.md)
> (no SSH needed); for an already-mounted directory use `backend: local` (section
> 2.2 of the same document). Install, configure interactively, and complete the
> first sync as described in [`quickstart.en.md`](quickstart.en.md); see
> [`configuration.en.md`](configuration.en.md) for fields.

---

## 1. Prerequisites and service user

- Linux host with systemd and udev;
- For `backend: sftp`, OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`) and the setup
  in [`install-nas.en.md`](install-nas.en.md); if `backend: local` will run
  `ledger import --from-nas` or `audit --hash --adopt`, `exiftool` is also
  needed locally;
- A normal service user (do not run NAS PhotoSync as root);
- Automount enabled, or a stable mount point for each card.

systemd services and timers run as the `SUDO_USER` present at installation time,
so that user must own the config, state, cache and SSH keys:

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/{ledger,outbox,cache.db,manifest.db,logs}
~/.cache/nas-photosync
```

Install the program (Python 3.12+, [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/)), configure interactively, run preflight, and
complete the first sync as described in [`quickstart.en.md`](quickstart.en.md);
see [`configuration.en.md`](configuration.en.md) for fields and templates.
Source installs are covered in [`../dev/development.md`](../dev/development.en.md).

---

## 2. Automatic mounting (recommended)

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

### 2.1 Fixed manual mount (without automount)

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

## 3. Install udev auto-trigger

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

See section 18 of [`commands.en.md`](commands.en.md) for `system` subcommands,
options, and behavior. Source checkouts can use
`sudo scripts/install-udev.sh --automount`. Unplug the reader, wait 3 seconds,
and replug it. Verify:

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

## 4. Manual sync (optional)

With automount enabled, card insertion triggers sync automatically. For a manual
fallback in an SSH session, run `nasphotosync watch --mount-point /mnt/camera-card`
(wait once) or `nasphotosync sync --mount-point /mnt/camera-card` (sync once
immediately); see sections 2, 3, and 12 of [`commands.en.md`](commands.en.md) for
options and exit codes.

---

## 5. Sound, notifications and unmounting

Headless hosts usually have no desktop session: follow
[`notifications.en.md`](notifications.en.md) and set `feedback.sound.mode` to
`buzzer` or `off`, and `feedback.notifications.mode` to `off` (fields in section
9.2 of [`configuration.en.md`](configuration.en.md)). To use the motherboard
buzzer, first follow section 1.4 of [`notifications.en.md`](notifications.en.md)
to confirm that `beep` is installed and the service user has permission to
access the PC Speaker device; if the host has no buzzer or you do not want
sound, set the mode to `off`. With automount, keep `source.eject` at `never` and
let the service unmount; without automount, set it to `always` (requires
passwordless `sudo umount`) or `never` and manage unmounting yourself (fields in
section 5 of [`configuration.en.md`](configuration.en.md)). Unmount failures only
log and never affect sync results.

---

## 6. Scheduled maintenance

Headless servers should enable the system timers for daily reconcile and weekly
audit; see section 6 of [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md)
for install commands, timer listing, lock behavior, and `Persistent=true`
catch-up.

---

## Next steps

- First install, interactive configuration, and first sync: [`quickstart.en.md`](quickstart.en.md)
- Logs, status, and daily use: [`daily-use.en.md`](daily-use.en.md)
- Sound and notifications: [`notifications.en.md`](notifications.en.md)
- Scheduled maintenance, ledger, and recovery: section 6 of [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md)
- Troubleshooting (no udev trigger, missing mount point, automount failure, etc.): [`troubleshooting.en.md`](troubleshooting.en.md)
- Configuration fields: [`configuration.en.md`](configuration.en.md)

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
