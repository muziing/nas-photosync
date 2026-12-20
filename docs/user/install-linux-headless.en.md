# Headless Linux: Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Headless Linux server / NAS host (no desktop session)
> Last updated: 2026-12-19

This page is for Linux machines without a desktop environment, such as a NAS, a
home server or a small remote box. These systems have no udisks2 automounting and
no desktop session, which creates key differences from the desktop setup:

- prefer `system install-udev --automount`, which lets the udev service mount
  any exFAT/vfat/NTFS camera card read-only and unmount it after sync, with no
  per-card `/etc/fstab` entry;
- without automount, camera cards must still be mounted through a **system-level
  mechanism**, such as `/etc/fstab` or a systemd `.mount` unit;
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
| Card mounting | udisks2 automount after login | Recommended `--automount`, or `/etc/fstab` / systemd `.mount` |
| Trigger | udev or manual `watch` | udev |
| Login required | Yes in udev mode | No |
| Sound | Desktop audio preferred | Buzzer fallback |
| Desktop notifications | Available with a session | Usually unavailable |
| Ejecting | `udisksctl unmount` | automount mode unmounts via the service, or manage manually |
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
- either the built-in automount or a stable, predictable manual mount point for
  the camera card.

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

## 4. Configure automatic mounting (recommended)

Headless systems have no desktop automounting. Prefer the built-in automount:
add `--automount` when installing the udev integration in section 5. The service
mounts candidate card partitions **read-only** at
`/run/nas-photosync/mnt/<device>` as root before sync, and unmounts them when the
trigger service exits (regardless of the sync result):

- a different SD card with a new UUID needs no configuration changes;
- mount options are `ro,nosuid,nodev,noexec,uid=<run user>,gid=<run group>,umask=077`,
  so the source card is never written; the mount root
  `/run/nas-photosync/mnt` is owned by root/helper with mode `0711` (traverse
  only; the run user cannot create or replace mount points), mount point
  directories are owned by the helper with mode `0700`, and mounted card files
  use `uid/gid/umask=077` so only the run user can traverse or read them;
- an ordinary USB drive is briefly mounted read-only, rejected by strict card
  detection, then unmounted; it never reaches the NAS;
- if a device is already mounted by old `/etc/fstab`, a systemd `.mount` unit or
  udisks2, the helper skips its own mount and never unmounts a mount it does not
  own; remove old per-card fstab entries when enabling automount;
- in automount mode the systemd service lifecycle owns mounting and unmounting.
  Set `source.eject: never` to avoid a redundant eject attempt by the program.
  If you want to keep the card mounted after sync, do not use `--automount` and
  use a manual mount instead;
- `--automount` installs a root-owned standalone helper at
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper` (directory and file
  owned by root, mode 0755); the drop-in root prefix uses a clean
  `PATH=/usr/sbin:/usr/bin:/sbin:/bin` to invoke it with the run user/group and
  never executes Python from a user-writable virtualenv or project directory;
  the helper uses only the system Python standard library, absolute system tool
  paths and `--` before `mount`/`umount` operands;
- installation and uninstallation must run as root through `sudo`. Source
  install/uninstall/diagnostic scripts reject symlinks, untrusted owners, and
  group/world-writable (non-private-group) scripts, messages and templates, and
  call privileged commands by absolute path; template rendering rejects control
  characters and escapes `%`;
- `uninstall-udev` also removes the helper file and empty directory, and never
  deletes configuration, ledger or photos.

### 4.1 Manual fixed mounts (without automount)

Without the built-in automount you must prepare a system-level mount yourself.
First find the card UUID with the card inserted:

```bash
lsblk -f
```

Note the `UUID` and the file system type of the camera card partition (usually
exfat, vfat or ntfs).

#### Add an /etc/fstab entry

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

#### Optional: use a systemd mount unit

If you prefer not to touch `/etc/fstab`, create a
`mnt-camera\x2dcard.mount` unit with the same effect. The point is: **when the
udev service triggers, the card must already be mounted, or complete its mount
within about 10 seconds.**

The udev flow in NAS PhotoSync waits up to 10 seconds for the mount point and
treats a timeout as a benign skip.

---

## 5. Install the udev auto-trigger

Headless servers should enable automatic mounting and unmounting:

```bash
# Must be run as a normal user through sudo; the service runs as SUDO_USER
sudo "$(command -v nasphotosync)" system install-udev --automount
```

Without `--automount`, only the udev rule and trigger service are installed and
the card must already be mounted by the system.

The command installs and renders:

```text
/etc/udev/rules.d/99-nas-photosync.rules
/etc/systemd/system/nas-photosync-trigger@.service
/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf  # --automount only
/usr/libexec/nas-photosync/nas-photosync-udev-helper  # --automount only, root-owned 0755
```

Preview the files first if you prefer:

```bash
nasphotosync system install-udev --automount --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

From a source checkout you can still use
`sudo scripts/install-udev.sh --automount`. After installation, unplug the card
reader, wait 3 seconds, then insert the camera card again.

### Upgrading from older versions (SEC-03 automount migration)

Automount drop-ins installed by older versions ran
`nasphotosync system udev-mount` as root from the user-writable virtualenv,
which is an unsafe path. The new `system install-udev` and
`scripts/install-udev.sh` inspect the managed drop-in
`nas-photosync-trigger@.service.d/50-automount.conf` even when reinstalling
**without** `--automount`:

- if it still contains `system udev-mount`/`udev-unmount`, a user-writable CLI
  path, or an older protected-helper invocation without the run user/group
  (ending in `mount %i`), the installer logs an English warning (Python path)
  and automatically installs the protected helper and rewrites the drop-in;
  both the Python and Shell installers back up the old content as
  `.bak.<timestamp>`;
- safe custom drop-ins (for example non-root custom directives that do not
  reference user-writable paths) are left unchanged, as are other files in the
  drop-in directory;
- you can also explicitly run
  `sudo "$(command -v nasphotosync)" system install-udev --automount` to install
  or migrate the helper and drop-in;
- after migration, verify that
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper` is owned by root with
  mode 0755.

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
`nasphotosync sync --mount-point`; there is no need to wait for polling. With
`--automount` enabled, inserting a card mounts it read-only and triggers sync
automatically without a manual `/mnt/camera-card`; the manual commands are for
setups without automount or temporary diagnostics.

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

With `install-udev --automount`, the helper-owned read-only mount is unmounted
by the systemd service when it exits, whether the sync succeeds, finds no new
photos, sees a non-camera card or fails. Set:

```yaml
source:
  eject: "never"    # Recommended: avoid a duplicate attempt; the service unmounts
```

Without automount, cards are managed by fstab/udisks and headless systems often
lack usable udisks2 permissions. Use:

```yaml
source:
  eject: "always"   # Try udisksctl, then fall back to sudo umount
```

`always` depends on the service user having passwordless `sudo umount`
permission; without it the eject fails and is logged, but the sync result is
unaffected. Manual mounts can keep `never` and manage unmounting yourself.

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

The journal also contains the English mount, unmount and failure messages from
the `udev-mount` / `udev-unmount` helpers; the application log file only records
the sync process itself.

---

## 11. Acceptance checklist

- [ ] with automount enabled:
      `ls -l /usr/libexec/nas-photosync/nas-photosync-udev-helper` is owned by root
      and executable, and the drop-in root prefix contains no user-writable path;
- [ ] with automount enabled: after inserting a card, `findmnt /dev/<device>`
      shows it mounted at `/run/nas-photosync/mnt/<device>` with
      `ro,nosuid,nodev,noexec` plus `uid/gid/umask=077`, and the mount root is
      owned by root/helper with mode `0711` and mount points by the helper with
      mode `0700`;
- [ ] the mount is unmounted automatically after sync;
- [ ] a new SD card with a different UUID mounts and syncs without config changes;
- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] a manual `nasphotosync sync --mount-point` completes the upload;
- [ ] inserting a card triggers udev automatically and the log shows the device;
- [ ] an ordinary USB drive is not uploaded, not chimed, never reaches the NAS,
      and is automatically unmounted;
- [ ] buzzer or sound behavior matches expectations;
- [ ] the timers are enabled and visible in `systemctl list-timers`;
- [ ] re-inserting a card does not upload again.

---

## 12. Common issues

- **The service does not trigger after inserting a card**: check the udev rule,
  `diagnose-udev.sh` and `journalctl`;
- **The service triggers but cannot find the mount point**: check whether the
  automount drop-in
  `/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf` is
  installed and inspect `udev-mount` errors in
  `journalctl -u 'nas-photosync-trigger@*'`; for manual mounts check
  `/etc/fstab`, `findmnt`, and whether the mount completes within 10 seconds;
- **Automount fails**: verify the file system is exfat/vfat/ntfs and the device
  is a USB/mmc or Flash-SD candidate, inspect the helper's English error in the
  journal, and confirm `/usr/libexec/nas-photosync/nas-photosync-udev-helper`
  exists and is owned by root;
- **Other local users cannot read the mounted card**: this is intended; the
  mount root is owned by root/helper with mode `0711` (traverse only), mount
  points are owned by the helper with mode `0700`, and card files are mounted
  with `uid/gid/umask=077`, so only the run user can access them;
- **Install script reports untrusted path**: a source script detected a symlink,
  untrusted owner, or group/world-writable (non-private-group) script, message or
  template; fix ownership and permissions and retry;
- **Cannot reach the NAS**: run `ssh` manually as the service user to verify the
  key and `known_hosts`;
- **No sound**: check whether `beep` exists or `/dev/console` is writable;
- **The card is not ejected**: in automount mode check `udev-unmount` in
  `journalctl -u 'nas-photosync-trigger@*'`; for manual mounts set `never` or
  configure passwordless `sudo umount`.

See [`troubleshooting.md`](troubleshooting.md) for full troubleshooting.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
