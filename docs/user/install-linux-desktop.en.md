# Linux Desktop Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Linux desktop (systemd, udisks2)
> Last updated: 2027-01-01

This page covers the two Linux desktop modes:

- **Local `watch` mode**: no root or udev required; waits for one card, syncs once,
  then exits;
- **udev auto-trigger**: install the udev rule and systemd service to sync after a
  card is inserted.

Both modes can coexist: with udev installed you can still run `nasphotosync watch`
manually.

> Finish [`install-nas.en.md`](install-nas.en.md) before using SSH/SFTP. For
> `backend: webdav` see section 4.3 of [`configuration.en.md`](configuration.en.md)
> (no SSH needed); for an already-mounted directory use `backend: local` (section
> 2.2 of the same document). See [`quickstart.en.md`](quickstart.en.md) for
> installation, interactive configuration, and first sync; all fields are
> documented in [`configuration.en.md`](configuration.en.md).

---

## 1. Choose a mode

| Need | `watch` | udev auto-trigger |
|---|---|---|
| Start automatically after card insertion | No, run the command first | Yes |
| Root required for installation | No | Yes |
| Desktop login required | No, but the card must be mounted | Yes (desktop auto-mount) |
| Best for | Occasional use, manual sync, debugging | Daily use |

---

## 2. Desktop prerequisites

- udev auto-trigger needs systemd and udisks2 (a logged-in desktop user lets
  udisks2 auto-mount removable media);
- `backend: sftp` needs the system OpenSSH Client (`ssh`, `sftp`, `ssh-keygen`)
  and the setup in [`install-nas.en.md`](install-nas.en.md);
- If `backend: local` will run `ledger import --from-nas` or
  `audit --hash --adopt`, install `exiftool` locally (SFTP-side tools live on the
  NAS; see [`install-nas.en.md`](install-nas.en.md));
- Install the program (Python 3.12+, [uv](https://docs.astral.sh/uv/) or
  [pipx](https://pipx.pypa.io/)), configure interactively, run preflight, and
  complete the first sync as described in [`quickstart.en.md`](quickstart.en.md);
  see [`configuration.en.md`](configuration.en.md) for fields.

---

## 3. Option 1: local `watch`

For occasional syncs, run `nasphotosync watch`: it scans once at startup (so a
card inserted earlier is processed), waits for one card and uses
`source.watch.settle_sec` to let the mount settle, then syncs once and exits;
idle waiting does not hold the operation lock, and ordinary USB drives are
ignored. See sections 3 and 12 of [`commands.en.md`](commands.en.md) for all
options, behavior details, and exit codes.

---

## 4. Option 2: udev auto-trigger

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
`sudo scripts/install-udev.sh`: it uses the same templates and placeholder contract
as `system install-udev`, but `ExecStart` points to the project `.venv` and the
backup/idempotency implementation may differ; prefer `system install-udev`.
Uninstall:

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

By default (without `--automount`) the card must already be mounted:

- A desktop user must be logged in so udisks2 can auto-mount removable media;
  otherwise the service waits about 10 seconds and exits benignly;
- Supported filesystems are exFAT, vfat/FAT and NTFS.

For headless or logged-out sync, use `--automount` from
[`install-linux-headless.en.md`](install-linux-headless.en.md), or enable it on
desktop too (the service mounts read-only and unmounts on exit).

The udev rule is intentionally broad: ordinary USB drives also trigger the
service, but the program rejects them as non-camera cards, exits silently, and
does not upload, beep or contact the NAS.

---

## 5. Unmounting after sync

See section 5 of [`daily-use.en.md`](daily-use.en.md) for the cross-platform
behavior of each eject policy (`auto` / `always` / `never`), and section 5 of
[`configuration.en.md`](configuration.en.md) for the field values;
`watch --no-eject` overrides it for one run, and `source.eject: "never"` keeps
the card mounted. With `--automount` on a desktop, the service mounts read-only
and unmounts on exit; prefer `source.eject: "never"`. See
[`install-linux-headless.en.md`](install-linux-headless.en.md).

---

## 6. udev verification

After installation, unplug the reader, wait 3 seconds, and replug it, then check:

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

- [ ] `system status` shows that the udev rule and trigger service are installed;
- [ ] Inserting a card produces this run's trigger and sync logs in `journalctl`;
- [ ] An ordinary USB drive is skipped silently without contacting the NAS or
      beeping;
- [ ] The card is unmounted according to `source.eject`.

Logs, status, sound, and notifications are documented in
[`daily-use.en.md`](daily-use.en.md) and
[`notifications.en.md`](notifications.en.md); first sync and verification are in
[`quickstart.en.md`](quickstart.en.md); see
[`troubleshooting.en.md`](troubleshooting.en.md) for problems.

---

## Next steps

- First install, interactive configuration, and first sync: [`quickstart.en.md`](quickstart.en.md)
- Daily use and fast skip: [`daily-use.en.md`](daily-use.en.md)
- Configuration fields: [`configuration.en.md`](configuration.en.md)
- Ledger, recovery and `verify-card`: [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md)
- Troubleshooting: [`troubleshooting.en.md`](troubleshooting.en.md)

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
