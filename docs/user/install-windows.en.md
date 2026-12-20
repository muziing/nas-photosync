# Windows Desktop Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Windows 10/11
> Last updated: 2026-12-20

Windows uses local `watch` mode: one run waits for one card, syncs once, then
exits (single-shot). Windows has no built-in auto-trigger, automatic eject, or
startup integration; for long-running unattended use, configure Windows Task
Scheduler to repeat single-shot `nasphotosync watch` at logon or on a schedule
(each run handles one card); `--loop` is not recommended on Windows.

---

## 1. Prerequisites

- Python 3.12 or newer (enable “Add python.exe to PATH” during installation);
- [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/);
- For `backend: sftp`, the “OpenSSH Client” optional feature (`ssh`, `sftp`,
  `ssh-keygen`) from Settings → System → Optional features. `backend: local` and
  `backend: webdav` do not need OpenSSH; if `backend: local` will run
  `ledger import --from-nas` or `audit --hash --adopt`, `exiftool` is also
  needed locally.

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
[`install-nas.en.md`](install-nas.en.md), which include PowerShell commands, then
verify:

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

Skip this section for `backend: local` or `backend: webdav`; WebDAV only needs a
URL, username, password file and TLS settings (see
[`configuration.en.md`](configuration.en.md) section 4.3).

---

## 4. Configuration

```powershell
nasphotosync config init --interactive
nasphotosync doctor --offline
```

Run `nasphotosync config init --interactive` in PowerShell; it asks you to choose
the target backend (SSH/SFTP, local directory, or WebDAV), fill in required
fields and the time zone, runs a read-only connectivity check, and saves the
config to `C:\Users\<username>\.config\nas-photosync\config.yaml`. See
[`quickstart.en.md`](quickstart.en.md) for the complete flow.

In non-interactive environments you can also generate a template and fill it in
manually (required fields default to blank), for example
`nasphotosync config init --profile client-local` or
`nasphotosync config init --profile client-webdav`; see
[`configuration.en.md`](configuration.en.md) for minimum examples and all fields.

---

## 5. First sync

Check detection and target paths first without uploading or writing database/business state:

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

See [`commands.en.md`](commands.en.md) for all options and exit codes, and
[`daily-use.en.md`](daily-use.en.md) for daily use and re-inserting the same card.

---

## 6. Windows behavior

- No automatic trigger, automatic eject, startup integration, or PTP/MTP;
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

Logs are mainly English; see [`daily-use.en.md`](daily-use.en.md) for `status` fields
and log details.

---

## 8. Post-install checklist

- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] `nasphotosync watch` uploads photos and exits 0;
- [ ] Re-inserting the same card does not upload duplicates;
- [ ] An ordinary USB drive is ignored silently (no upload, no chime);
- [ ] Sound and notifications behave as expected;
- [ ] `nasphotosync status` shows processed / present counts.

Troubleshooting: [`troubleshooting.en.md`](troubleshooting.en.md).

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
