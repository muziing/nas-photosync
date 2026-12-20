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

## 1. Software prerequisites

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

## 2. Install and configure

See section 1 of [`quickstart.en.md`](quickstart.en.md) for install, upgrade, and
uninstall commands (including the WebDAV extra); see sections 2 and 3 of the same
page for running the interactive configuration wizard, preflight, and first sync
in PowerShell, and section 1.2 of
[`configuration.en.md`](configuration.en.md) for fields.

If `nasphotosync: command not found` appears or installation fails, see
section 16 of [`troubleshooting.en.md`](troubleshooting.en.md).

---

## 3. SSH keys and known_hosts (`backend: sftp` only)

Follow sections 2 “Prepare SSH keys” and 3 “Populate known_hosts” of
[`install-nas.en.md`](install-nas.en.md) to prepare the Windows key and
`known_hosts` (the document includes PowerShell commands). Then verify:

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

Skip this section for `backend: local` or `backend: webdav`; WebDAV only needs a
URL, username, password file, and TLS settings (see section 4.3 of
[`configuration.en.md`](configuration.en.md)).

---

## 4. First sync

Follow section 3 of [`quickstart.en.md`](quickstart.en.md) for preflight, the
first sync, and verification. Windows enumerates drive letters automatically;
you can also pass `--mount-point E:\` explicitly to `nasphotosync watch`. See
sections 3 and 12 of [`commands.en.md`](commands.en.md) for all `watch` options
and exit codes.

---

## 5. Windows behavior

- Config, state, and cache default under `%USERPROFILE%`: the config is
  `%USERPROFILE%\.config\nas-photosync\config.yaml`, and logs are
  `%USERPROFILE%\.local\share\nas-photosync\logs\nasphotosync.log`, mainly in
  English;
- Characters invalid on Windows filenames are replaced with `_`, and reserved
  device names get a prefix;
- `backend: sftp` needs system `ssh`/`sftp`; `backend: webdav` needs the
  `nas-photosync[webdav]` extra (install command in
  [`quickstart.en.md`](quickstart.en.md)).

See the introduction for the limits (no automatic trigger, eject, startup
integration or PTP/MTP) and Task Scheduler usage; see section 4 for drive-letter
auto-detection and explicit `--mount-point E:\`.

---

## 6. Going further and troubleshooting

See [`daily-use.en.md`](daily-use.en.md) for log viewing, `status` fields, daily
use, and general verification; [`notifications.en.md`](notifications.en.md) for
sound and notifications; [`commands.en.md`](commands.en.md) for all commands and
exit codes; and [`troubleshooting.en.md`](troubleshooting.en.md) for common
problems (including PATH and installation).

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
