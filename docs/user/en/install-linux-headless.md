# Headless Linux: Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Headless Linux server / NAS host (no desktop session)
> Last updated: 2026-12-16

[简体中文](../install-linux-headless.md) | **English**

This page is for Linux machines without a desktop environment, such as a NAS, a
home server or a small remote box. These systems have no udisks2 automounting and
no desktop session, which creates key differences from the desktop setup:

- camera cards must be mounted through a **system-level mechanism**, such as
  `/etc/fstab` or a systemd `.mount` unit;
- use **udev auto-trigger**; running `watch` as a long-term service is not
  recommended;
- sound usually falls back to the mainboard buzzer and desktop notifications are
  generally unavailable;
- installing the scheduled reconciliation and audit timers is recommended.

> For SSH/SFTP, complete the NAS and SSH preparation first:
> [`install-nas.md`](install-nas.md). For `backend: webdav`, see section 4.3 of
> [`configuration.md`](configuration.md); SSH is not needed.

---

## 1. Differences from the desktop setup

| Aspect | Linux desktop | Headless Linux |
|---|---|---|
| Card mounting | udisks2 automount after login | `/etc/fstab` or a systemd `.mount` unit |
| Trigger | udev or manual `watch` | udev |
| Login required | Yes in udev mode | No |
| Sound | Desktop audio preferred | Buzzer fallback |
| Desktop notifications | Available with a session | Usually unavailable |
| Ejecting | `udisksctl unmount` | udisks2 may be missing; set the policy explicitly |
| Scheduled maintenance | Optional | Recommended |

---

## 2. Prerequisites

- a Linux server using systemd and udev;
- Python 3.12 or newer;
- [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/);
- OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`; only needed for `backend: sftp`);
- a normal runtime user (do not run NAS PhotoSync as root);
- the key and `known_hosts` preparation from
  [`install-nas.md`](install-nas.md) completed (only needed for `backend: sftp`);
- a stable, predictable mount point for the camera card.

---

## 3. Install the program

Install from PyPI (recommended):

```bash
uv tool install nas-photosync
# or
pipx install nas-photosync
nasphotosync --version
```

For `backend: webdav`, install `'nas-photosync[webdav]'` instead and configure it
as described in section 4.3 of [`configuration.md`](configuration.md).

Run from source (developers):

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
uv run nasphotosync --version
```

Create the configuration:

```bash
nasphotosync config init
```

Edit the `destination`, `photos`, `source`, `state` and `feedback` sections in
`~/.config/nas-photosync/config.yaml`; see
[`configuration.md`](configuration.md). All configuration and data directories
are based on the runtime user's `HOME`:

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/ledger        # local ledger mirror
~/.local/share/nas-photosync/outbox
~/.local/share/nas-photosync/cache.db
~/.local/share/nas-photosync/manifest.db
~/.local/share/nas-photosync/logs/nasphotosync.log
~/.cache/nas-photosync                     # local staging cache
```

If you use the systemd services and timers, they run as the normal user that
corresponded to `SUDO_USER` at install time, so that user must own the
directories above and the SSH key.

---

## 4. Configure a system-level mount

This is the most important step for a headless setup. Do not rely on desktop
automounting.

### 4.1 Find the card UUID

With the camera card inserted:

```bash
lsblk -f
```

Note the `UUID` and the file system type of the camera card partition (usually
exfat, vfat or ntfs).

### 4.2 Add an /etc/fstab entry

```bash
sudo mkdir -p /mnt/camera-card
```

Edit `/etc/fstab` and add a line (replace the UUID and file system with real
values):

```fstab
UUID=1234-ABCD /mnt/camera-card exfat defaults,nofail,x-systemd.device-timeout=10s 0 0
```

Notes:

- `nofail`: a missing card does not block system boot;
- `x-systemd.device-timeout=10s`: do not wait forever when the device never
  appears;
- the mount point must be a direct child of `/mnt`, or otherwise enumerable by
  `lsblk`;
- every camera card has a different UUID, so add an entry per card you use
  regularly;
- the current version still processes one card at a time; there is no
  multi-card concurrency.

Test the mount:

```bash
sudo mount -a
findmnt /mnt/camera-card
```

### 4.3 Optional: use a systemd mount unit

If you prefer not to touch `/etc/fstab`, create a
`mnt-camera\x2dcard.mount` unit with the same effect. The point is: **when the
udev service triggers, the card must already be mounted, or complete its mount
within about 10 seconds.**

The udev flow in NAS PhotoSync waits up to 10 seconds for the mount point and
treats a timeout as a benign skip.

---

## 5. Install the udev auto-trigger

```bash
# Must be run as a normal user through sudo; the service runs as SUDO_USER
sudo "$(command -v nasphotosync)" system install-udev
```

The command installs and renders:

```text
/etc/udev/rules.d/99-nas-photosync.rules
/etc/systemd/system/nas-photosync-trigger@.service
```

Preview the files first if you prefer:

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

From a source checkout you can still use `sudo scripts/install-udev.sh`. After
installation, unplug the card reader, wait 3 seconds, then insert the camera card
again.

### Verify

```bash
# Show whether the rule and units are installed
sudo "$(command -v nasphotosync)" system status

# Inspect trigger logs
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager
```

Source checkouts can additionally run `sudo scripts/diagnose-udev.sh`.

You can also run detection by hand first:

```bash
nasphotosync inspect
nasphotosync inspect /mnt/camera-card
```

---

## 6. Manual sync (optional)

On a headless machine `watch` can still be run manually from an SSH terminal, but
it syncs only once, does not stay resident, and is not the recommended service
setup:

```bash
nasphotosync watch --mount-point /mnt/camera-card
nasphotosync watch --timeout 600
nasphotosync sync --mount-point /mnt/camera-card
```

If you only want to validate the full flow once, use
`nasphotosync sync --mount-point`; there is no need to wait for polling.

---

## 7. Sound and notifications

Headless environments usually have no desktop session:

- `feedback.sound.mode: auto` tries desktop audio, then falls back to `beep` or
  `/dev/console`;
- to use the buzzer only, set `feedback.sound.mode: "buzzer"`;
- `feedback.notifications.mode: auto` sends nothing without a desktop session;
- the buzzer needs `beep` installed or write access to `/dev/console`; otherwise
  the attempt is only logged.

See [`notifications.md`](notifications.md) for details.

---

## 8. Eject policy

Headless environments usually lack udisks2, so
`source.eject: "auto"` may fail to eject. Choose as needed:

```yaml
source:
  eject: "never"    # Recommended: manage the mount manually
```

Or:

```yaml
source:
  eject: "always"   # Try udisksctl, then fall back to sudo umount
```

`always` depends on the service user having passwordless `sudo umount`
permission; without it the eject fails and is logged, but the sync result is
unaffected.

---

## 9. Scheduled maintenance

On a headless server, install the two systemd timers:

- `nas-photosync-reconcile.timer`: scans the NAS photo directory daily at 03:00
  and refreshes `present`;
- `nas-photosync-audit.timer`: verifies SHA-256 for every photo (streamed to the
  client with WebDAV) every Monday at 04:00.

```bash
sudo "$(command -v nasphotosync)" system install-timers
```

Check status:

```bash
systemctl list-timers --all 'nas-photosync-*'
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

Trigger manually:

```bash
sudo systemctl start nas-photosync-reconcile.service
sudo systemctl start nas-photosync-audit.service
```

Remove the timers:

```bash
sudo "$(command -v nasphotosync)" system uninstall-timers
```

Scheduled jobs and insert-triggered syncs share the local lock: a sync fails fast
while a maintenance job is running, and a maintenance job waits for a running
sync to finish.

---

## 10. Logs and status

```bash
sudo journalctl -u nas-photosync-trigger@* -f
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
nasphotosync status
```

---

## 11. Acceptance checklist

- [ ] `findmnt /mnt/camera-card` shows the camera card;
- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] a manual `nasphotosync sync --mount-point` completes the upload;
- [ ] inserting a card triggers udev automatically and the log shows the device;
- [ ] an ordinary USB drive is not uploaded, not chimed, and never reaches the
      NAS;
- [ ] buzzer or sound behavior matches expectations;
- [ ] the timers are enabled and visible in `systemctl list-timers`;
- [ ] re-inserting a card does not upload again.

---

## 12. Common issues

- **The service does not trigger after inserting a card**: check the udev rule,
  `diagnose-udev.sh` and `journalctl`;
- **The service triggers but cannot find the mount point**: check `/etc/fstab`,
  `findmnt`, and whether the mount completes within 10 seconds;
- **Cannot reach the NAS**: run `ssh` manually as the service user to verify the
  key and `known_hosts`;
- **No sound**: check whether `beep` exists or `/dev/console` is writable;
- **The card is not ejected**: headless environments usually lack udisks2; set
  `never` or configure passwordless `sudo umount`.

See [`troubleshooting.md`](troubleshooting.md) for full troubleshooting.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
