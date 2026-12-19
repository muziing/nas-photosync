# Windows Desktop: Installation and Usage

> Document type: Platform installation guide
> Status: Current
> Platforms: Windows 10 / 11 desktop
> Last updated: 2026-12-18

On Windows, NAS PhotoSync supports local `watch` mode only:

- you must start the command first, then insert the camera card;
- it syncs once and exits: no resident service, no start on boot;
- it never ejects or pops the SD card;
- PTP/MTP is not supported; only readers mounted as disks work.

> For SSH/SFTP, complete the NAS and SSH preparation first:
> [`install-nas.md`](install-nas.md). For `backend: webdav`, see section 4.3 of
> [`configuration.md`](configuration.md); SSH is not needed.

---

## 1. Install the prerequisites

### 1.1 Python 3.12+

Download and install from <https://www.python.org/downloads/windows/>, ticking
"Add python.exe to PATH" during setup. Then verify in PowerShell:

```powershell
python --version
```

### 1.2 uv

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Reopen the terminal and verify:

```powershell
uv --version
```

### 1.3 OpenSSH Client

(Only needed for `backend: sftp`; skip this section for `backend: webdav` or
`local`.)

Open "Settings → Apps → Optional features → Add an optional feature", search for
"OpenSSH Client" and install it. Verify that all three commands are available:

```powershell
ssh -V
where ssh sftp ssh-keygen
```

NAS PhotoSync uploads single files with `sftp put` rather than `scp`, so that
`C:\...` is never mistaken for a remote host.

---

## 2. Install the program

Install from PyPI (recommended):

```powershell
uv tool install nas-photosync
# or
pipx install nas-photosync

nasphotosync --version
```

For `backend: webdav`, install `'nas-photosync[webdav]'` instead and configure it
as described in section 4.3 of [`configuration.md`](configuration.md).

If `nasphotosync` is not found, run `uv tool update-shell` and reopen the
terminal, or add `%USERPROFILE%\.local\bin` to `PATH`.

Run from source (developers):

```powershell
git clone https://github.com/muziing/nas-photosync.git C:\path\to\nas-photosync
cd C:\path\to\nas-photosync
uv sync
uv run nasphotosync --version
```

---

## 3. Prepare the SSH key and known_hosts (only for `backend: sftp`)

### 3.1 Generate a key

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"
```

Append the contents of the generated `.pub` file to
`~/.ssh/authorized_keys` on the NAS.

### 3.2 First connection and known_hosts

```powershell
ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST
```

Verify the NAS host fingerprint, then type `yes`. Confirm the host key was
recorded:

```powershell
# Default port
ssh-keygen -F "YOUR_NAS_HOST"

# Non-default port
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

NAS PhotoSync always uses `StrictHostKeyChecking=yes` and `BatchMode=yes`: it
never disables host key verification and never prompts for a password
interactively. Setting `strict_host_key_checking: false` or `batch_mode: false`
is rejected by configuration validation; non-boolean or empty values fall back
to `true` with a warning.

### 3.3 Verify

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

---

## 4. Configuration file

The first run generates:

```text
C:\Users\<username>\.config\nas-photosync\config.yaml
```

You can also pass a different path with `--config`. In YAML, prefer forward
slashes or single-quoted paths:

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
    key_path: 'C:/Users/you/.ssh/id_ed25519'
    known_hosts: 'C:/Users/you/.ssh/known_hosts'
    strict_host_key_checking: true
    batch_mode: true

photos:
  layout: flat
```

If a Windows path contains backslashes, use single quotes or double the
backslashes in YAML:

```yaml
destination:
  sftp:
    key_path: 'C:\Users\you\.ssh\id_ed25519'
```

See [`configuration.md`](configuration.md) for the complete field reference.

---

## 5. First sync

Insert the camera card, then run this from the project directory:

```powershell
# Detection diagnostics, no NAS access
nasphotosync inspect

# Wait for one camera card, sync once, then exit
nasphotosync watch
```

From a source checkout you can also use the Windows launcher script (arguments
are passed through to `nasphotosync watch`):

```powershell
scripts\nas-photosync-watch.cmd
scripts\nas-photosync-watch.cmd --timeout 600
scripts\nas-photosync-watch.cmd --mount-point E:\ --no-eject
```

### Specifying a drive letter

Most card readers show up as removable disks and `watch` enumerates them
automatically. If a built-in Windows card reader is reported as a fixed disk, or
automatic enumeration misses it, specify the drive letter explicitly:

```powershell
nasphotosync watch --mount-point E:\
```

With the source-checkout script:

```powershell
scripts\nas-photosync-watch.cmd --mount-point E:\
```

### Common options

```powershell
# Wait at most 600 seconds; exit code 3 on timeout
nasphotosync watch --timeout 600

# Do not eject the card this run (Windows does not eject anyway)
nasphotosync watch --no-eject

# Force a full SHA-256
nasphotosync watch --full-hash

# Additionally spot-check 200 trusted photos this run
nasphotosync watch --verify-sample 200

# Local read-only preview: no NAS access, no hashing, no upload, no writes
nasphotosync preview
```

---

## 6. Windows platform behavior

- **No automatic triggering**: there is no udev or equivalent, so you must run
  `watch` manually;
- **No automatic eject**: the card stays mounted after a sync;
  `source.eject` never ejects on Windows;
- **No SSH connection reuse**: `ControlMaster` / `ControlPath` /
  `ControlPersist` are not used;
- **Single-file uploads use `sftp put`**: this keeps `scp` from mistaking the
  `C:\...` drive letter for a remote host;
- **Notifications**: sent through PowerShell Toast; if the NAS PhotoSync AUMID is
  not registered, Windows 11 silently drops the toast and the program falls back
  to a balloon notification;
- **Sound**: `winsound.Beep` plays the tone sequence;
- **Paths**: local and configuration paths with spaces are supported;
- **Single run**: `watch` syncs once and exits; it never stays resident.

Not supported in the current version:

- the PTP/MTP camera protocols;
- starting on boot;
- automatically ejecting the SD card;
- multi-card queues or concurrency.

---

## 7. Exit codes

Exit codes for `watch` and the global contract are documented in
[`commands.md`](commands.md) section 12.

---

## 8. Logs and status

```powershell
# Follow the log
Get-Content "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log" -Wait

# Or locate the log through logging.file in the configuration
nasphotosync status
```

Default log path:

```text
C:\Users\<username>\.local\share\nas-photosync\logs\nasphotosync.log
```

---

## 9. Verification checklist

- [ ] `python --version` reports 3.12 or newer;
- [ ] `uv --version` works;
- [ ] `where ssh sftp ssh-keygen` finds all three commands;
- [ ] `ssh` can log in to the NAS with the key;
- [ ] `ssh-keygen -F` finds the host key;
- [ ] `nasphotosync inspect` recognizes the camera card;
- [ ] `nasphotosync watch` uploads and exits with 0;
- [ ] inserting the same card twice does not upload twice;
- [ ] notifications and sound behave as expected.

---

## 10. Common issues

- **`watch` keeps waiting**: make sure the card is mounted and the drive letter
  is correct; try adding `--mount-point E:\`;
- **Reader reported as a fixed disk**: specify the drive letter explicitly; if it
  is still not recognized, check the detection reason in the log;
- **Authentication failure**: check `key_path`, `authorized_keys`,
  `known_hosts` and non-default ports;
- **No toast**: Windows 11 falls back to a balloon notification when the AUMID is
  not registered; this is expected;
- **No sound**: make sure `feedback.sound.mode` is not `"off"`; Windows does not use the
  desktop audio backends.

See [`troubleshooting.md`](troubleshooting.md) for full troubleshooting.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
