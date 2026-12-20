# Linux Desktop Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Linux desktop (systemd, udisks2)
> Last updated: 2026-12-20

This page covers the two Linux desktop modes:

- **Local `watch` mode**: no root or udev required; waits for one card, syncs once,
  then exits;
- **udev auto-trigger**: install the udev rule and systemd service to sync after a
  card is inserted.

Both modes can coexist: with udev installed you can still run `nasphotosync watch`
manually.

> Finish [`install-nas.md`](install-nas.md) before using SSH/SFTP. For
> `backend: webdav` see [`configuration.md`](configuration.md) section 4.3 (no SSH
> needed); for an already-mounted directory use `backend: local`. All fields are
> documented in [`configuration.md`](configuration.md).

---

## 1. Choose a mode

| Need | `watch` | udev auto-trigger |
|---|---|---|
| Start automatically after card insertion | No, run the command first | Yes |
| Root required for installation | No | Yes |
| Desktop login required | No, but the card must be mounted | Yes (desktop auto-mount) |
| Best for | Occasional use, manual sync, debugging | Daily use |

---

## 2. Install and initialize

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/). `backend: sftp` also needs OpenSSH Client (`ssh`,
`sftp`, `ssh-keygen`) and the setup in [`install-nas.md`](install-nas.md). udev mode
needs systemd and udisks2.

```bash
uv tool install nas-photosync
# or: pipx install nas-photosync
nasphotosync --version

# Install the optional extra for WebDAV
# uv tool install 'nas-photosync[webdav]'
# pipx install 'nas-photosync[webdav]'

nasphotosync config init
```

Edit `~/.config/nas-photosync/config.yaml` using the install guide and
[`configuration.md`](configuration.md). If `nasphotosync: command not found`
appears, add `~/.local/bin` to `PATH`, or run `uv tool update-shell` and reopen the
terminal. Source installs are covered in
[`../dev/development.md`](../dev/development.md).

---

## 3. Read-only detection check

After inserting a card, check it without touching the NAS or database:

```bash
nasphotosync inspect
nasphotosync preview          # fully offline target-name and candidate preview
```

If the card is not recognized, see [`troubleshooting.md`](troubleshooting.md).

---

## 4. Option 1: local `watch`

```bash
nasphotosync watch
```

- Scans once at startup, so a card inserted earlier is processed; then polls for new
  cards;
- Waits `source.watch.settle_sec` (default 2 seconds) for the mount to settle;
- Syncs once and exits; idle waiting does not hold the operation lock;
- If another task is running, logs a warning and exits with code 1;
- Ignores ordinary USB drives; with several camera cards, processes the first by
  path order.

Common options:

```bash
nasphotosync watch --timeout 600          # wait up to 600 s; timeout exits 3
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --no-eject             # keep the card mounted this run
nasphotosync watch --full-hash            # force full SHA-256
nasphotosync watch --verify-sample 200    # spot-check 200 trusted photos
nasphotosync --config ~/nas-photosync.yaml watch
```

See [`commands.md`](commands.md) section 12 for exit codes.

---

## 5. Option 2: udev auto-trigger

Install the rule and trigger service (run as a normal user through `sudo`):

```bash
sudo "$(command -v nasphotosync)" system install-udev
```

`command -v` resolves the installed binary so `sudo`'s `secure_path` does not hide
`~/.local/bin`. Preview first if desired:

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

Common options:

| Option | Meaning |
|---|---|
| `--user USER` | Service user; defaults to `SUDO_USER` |
| `--executable PATH` | Path to `nasphotosync`; found automatically by default |
| `--dry-run` | Only show files and commands that would change |

Repeated installation is idempotent; changed files are backed up as
`.bak.<timestamp>`. Source checkouts can still use
`sudo scripts/install-udev.sh`, which installs the same content. Uninstall:

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

Unplug the reader, wait 3 seconds, and replug it. Verify:

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

By default (without `--automount`) the card must already be mounted:

- A desktop user must be logged in so udisks2 can auto-mount removable media;
  otherwise the service waits about 10 seconds and exits benignly;
- Supported filesystems are exFAT, vfat/FAT and NTFS.

For headless or logged-out sync, use `--automount` from
[`install-linux-headless.md`](install-linux-headless.md), or enable it on desktop
too (the service mounts read-only and unmounts on exit).

The udev rule is intentionally broad: ordinary USB drives also trigger the
service, but the program rejects them as non-camera cards, exits silently, and
does not upload, beep or contact the NAS.

---

## 6. Unmounting after sync

`source.eject` controls unmounting (`watch --no-eject` overrides it for one run):

| Value | Linux behavior |
|---|---|
| `auto` (default) | Try `udisksctl unmount`, usually without root |
| `always` | Try platform tools, falling back to `sudo umount` |
| `never` | Do not unmount |

To keep the card mounted, set `source.eject: "never"` or pass `--no-eject`.
With `--automount`, the service unmounts its own read-only mount; set
`source.eject: "never"` to avoid a second attempt.

---

## 7. Logs, feedback and checklist

Logs, `status`, sound and notifications are documented in
[`daily-use.md`](daily-use.md) and [`notifications.md`](notifications.md).

After installation, confirm:

- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] `nasphotosync watch` uploads photos and exits 0;
- [ ] Re-inserting the same card does not upload duplicates;
- [ ] udev triggers automatically and `journalctl` shows the run;
- [ ] An ordinary USB drive is skipped silently;
- [ ] The card is unmounted according to configuration;
- [ ] Sound or desktop notifications behave as expected;
- [ ] `nasphotosync status` shows processed / present counts.

---

## Next steps

- Daily use and fast skip: [`daily-use.md`](daily-use.md)
- Configuration fields: [`configuration.md`](configuration.md)
- Ledger, recovery and `verify-card`: [`ledger-and-recovery.md`](ledger-and-recovery.md)
- Troubleshooting: [`troubleshooting.md`](troubleshooting.md)

---

**Related**: [User guide](README.md) · [Command reference](commands.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)
