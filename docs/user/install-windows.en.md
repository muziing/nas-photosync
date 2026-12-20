# Windows Desktop Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Windows 10/11
> Last updated: 2026-12-20

Windows uses local `watch` mode: run it once, wait for one card, sync, then exit.
Windows has no udev auto-trigger, automatic eject or startup integration; for
long-running use, start `nasphotosync watch` manually or via a Windows Task
Scheduler login task.

---

## 1. Prerequisites

- Python 3.12 or newer (enable “Add python.exe to PATH” during installation);
- [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/);
- For `backend: sftp`, the “OpenSSH Client” optional feature (`ssh`, `sftp`,
  `ssh-keygen`) from Settings → System → Optional features. `backend: local` and
  `backend: webdav` do not need OpenSSH.

Check in PowerShell:

```powershell
python --version
uv --version
ssh -V
```

---

## 2. Install

```powershell
uv tool install nas-photosync
# or: pipx install nas-photosync
nasphotosync --version

# Install the optional extra for WebDAV
# uv tool install 'nas-photosync[webdav]'
# pipx install 'nas-photosync[webdav]'
```

If `nasphotosync: command not found` appears, add `%USERPROFILE%\.local\bin` to
`PATH`, or run `uv tool update-shell` and reopen PowerShell.

---

## 3. SSH keys and known_hosts (`backend: sftp` only)

Follow the “SSH keys” and “known_hosts” sections of
[`install-nas.md`](install-nas.md), which include PowerShell commands, then
verify:

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

Skip this section for `backend: local` or `backend: webdav`; WebDAV only needs a
URL, username, password file and TLS settings (see
[`configuration.md`](configuration.md) section 4.3).

---

## 4. Configuration

```powershell
nasphotosync config init
# Local directory / mounted drive: nasphotosync config init --profile client-local
# WebDAV: nasphotosync config init --profile client-webdav
nasphotosync doctor --offline
```

The default config path is
`C:\Users\<username>\.config\nas-photosync\config.yaml`. Fill in the destination,
photo root and ledger root; see [`configuration.md`](configuration.md) for the
minimum examples and all fields.

---

## 5. First sync

Check detection and target paths first without uploading or writing state:

```powershell
nasphotosync inspect
nasphotosync preview
```

Wait for a card and sync once:

```powershell
nasphotosync watch
nasphotosync watch --mount-point E:\
nasphotosync watch --timeout 600
```

Common options:

```powershell
nasphotosync watch --no-eject            # keep mounted (Windows never ejects anyway)
nasphotosync watch --full-hash           # force full SHA-256
nasphotosync watch --verify-sample 200   # spot-check 200 trusted photos
```

See [`commands.md`](commands.md) for all options and exit codes, and
[`daily-use.md`](daily-use.md) for daily use and re-inserting the same card.

---

## 6. Windows behavior

- NO automatic trigger, automatic eject, startup integration or PTP/MTP;
- Auto-detection enumerates drive letters; pass `--mount-point E:\` to select one;
- Config and state default under `%USERPROFILE%`; logs default to
  `%USERPROFILE%\.local\share\nas-photosync\logs\nasphotosync.log`;
- Characters invalid on Windows filenames are replaced with `_`, and reserved
  device names get a prefix;
- `backend: sftp` needs system `ssh`/`sftp`; `backend: webdav` needs the
  `nas-photosync[webdav]` extra.

---

## 7. Logs and status

```powershell
nasphotosync status
Get-Content "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log" -Tail 50
```

Logs are always English; see [`daily-use.md`](daily-use.md) for `status` fields
and log details.

---

## 8. Post-install checklist

- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] `nasphotosync watch` uploads photos and exits 0;
- [ ] Re-inserting the same card does not upload duplicates;
- [ ] An ordinary USB drive is ignored silently;
- [ ] Sound and notifications behave as expected;
- [ ] `nasphotosync status` shows processed / present counts.

Troubleshooting: [`troubleshooting.md`](troubleshooting.md).

---

**Related**: [User guide](README.md) · [Command reference](commands.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)
