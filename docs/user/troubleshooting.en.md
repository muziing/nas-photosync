# Troubleshooting

> Document type: Troubleshooting guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01

This page is organized by symptom. Run the quick diagnostics below first, then
jump to the matching section; for NAS Docker container deployments see section
17.

---

## 1. The three-step quick diagnostic

```bash
# 1. Is the card recognized? Read-only, no NAS access; exit code 1 means no camera card
nasphotosync inspect

# 1.1 Offline preview of target paths and candidate counts; no NAS access and no manifest writes
nasphotosync preview

# 2. Is the ledger and cache state healthy? Needs a reachable NAS (SFTP also needs known_hosts)
nasphotosync status

# 3. Show the last 100 log lines; the path follows logging.file
tail -n 100 ~/.local/share/nas-photosync/logs/nasphotosync.log
```

On Linux with udev, also check:

```bash
# Show the last 100 lines of the udev trigger service; no output means check the service template
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager
```

---

## 2. Nothing happens after inserting a card (udev)

Check in order:

1. **Is the rule installed?**

   ```bash
   ls -l /etc/udev/rules.d/99-nas-photosync.rules
   ```

2. **Is the service template installed?**

   ```bash
   ls -l /etc/systemd/system/nas-photosync-trigger@.service
   ```

3. **Does the rule match?**

   ```bash
   sudo "$(command -v nasphotosync)" system status
   # in a source checkout you can use sudo scripts/diagnose-udev.sh instead
   udevadm info --query=property --name=/dev/sda1
   udevadm info --query=property --name=/dev/mmcblk0p1
   ```

   Check the trigger service log:

   ```bash
   sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
   ```

4. **Reload the rules**

   ```bash
   sudo udevadm control --reload-rules
   sudo systemctl daemon-reload
   ```

5. **Test the rule by hand**

   ```bash
   sudo udevadm test /sys/block/sda/sda1 2>&1 | grep -A5 "99-nas-photosync"
   ```

6. **Has the system mounted the card?**

   Without `--automount`, the udev service can only sync when the card is
   already mounted by the system; desktop environments need a logged-in user,
   and the Ubuntu login screen does not automount removable media. See
   [`install-linux-desktop.en.md`](install-linux-desktop.en.md) and
   [`install-linux-headless.en.md`](install-linux-headless.en.md) for setup and
   `--automount`; see section 5 for mount failures.

7. **Is the lock already held?**

   When the log shows `Another NAS PhotoSync job is processing a card` or
   `Another NAS PhotoSync job is running`, this insert is skipped; see section
   13 of [`commands.en.md`](commands.en.md) for lock rules.

---

## 3. `watch` keeps waiting or times out

| Symptom | Check |
|---|---|
| Keeps showing "waiting" | Is the card mounted? Is the path within the candidate range? |
| An explicit mount point does not help | Does the path really exist? Is it rejected as an ordinary USB drive? |
| `--timeout` expires with code 3 | Increase the timeout or mount the card manually first; verify the card content |
| Windows cannot find the drive letter | Specify it explicitly with `--mount-point E:\` |
| Reader reported as a fixed disk | Specify the drive letter; do not rely on automatic enumeration |

Run first:

```bash
# First confirm whether the card is detected and why it was rejected
nasphotosync inspect
# Then wait once with an explicit mount point; replace with the real path
nasphotosync watch --mount-point /media/user/SD_CARD
```

If `inspect` also rejects the card, the problem is in the detection rules, not in
the waiting logic.

---

## 4. The camera card is not recognized

First run `nasphotosync inspect --verbose` to see the three verdicts, the
`balanced` rejection reason, and the card identity; use `--json` for the complete
rejection reasons of all three strategies. See sections 3–4 of
[`supported-cards.en.md`](supported-cards.en.md) for which devices are accepted
or rejected and the requirements of the three detection strategies. When
automatic enumeration misses a card (including readers reported as fixed disks),
passing the mount point or drive letter explicitly checks it with the `manual`
strategy, but the exit code still follows `balanced`.

---

## 5. Mount point not found

When the log says `Could not find the mount point for device <name>`, the system
has not mounted it.

Linux desktop:

```bash
# Check whether the desktop mount service is running; start udisks2 if needed
systemctl status udisks2
# Mount the device manually; replace /dev/sda1 with the real device (see lsblk)
udisksctl mount -b /dev/sda1
```

Headless Linux (with `--automount` enabled):

```bash
# Check whether the udev rule, trigger service, and automount config are fully installed
sudo "$(command -v nasphotosync)" system status
# Show the latest trigger and automount logs
sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
```

Inspect the English mount errors in the journal and confirm the file system is
exfat/vfat/ntfs and the device is a USB/mmc removable candidate; use
`system status` if the automount service may be incomplete. For a manual mount
(without automount), check:

```bash
# Mount all /etc/fstab entries; confirms there are no syntax errors
sudo mount -a
# Confirm the mount point is mounted and show its source device
findmnt /mnt/camera-card
```

Check that the UUID, file system type and mount point in `/etc/fstab` are
correct.

---

## 6. Cannot reach the NAS, or authentication fails

Check in order:

```bash
# 1. Host and port: replace YOUR_NAS_HOST; nc prints succeeded/open on success
ping YOUR_NAS_HOST
nc -vz YOUR_NAS_HOST 22

# 2. Key login: prints only ok on success; replace user, host, and port
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 3. Verify known_hosts: prints the key line when found, returns non-zero when absent
ssh-keygen -F "YOUR_NAS_HOST"
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

Common reasons:

| Symptom | Cause |
|---|---|
| `Permission denied (publickey)` | The public key is not in `authorized_keys` on the NAS, or the permissions are wrong |
| `Host key verification failed` | `known_hosts` is missing the key or the host key changed |
| Connection timeout | Wrong host or port, firewall or network problem |
| Prompts for a password | The key was not accepted (`batch_mode: false` is rejected by configuration validation, so interactive prompts are not allowed) |
| The configured private key is missing | Wrong `key_path`, or incorrect Windows path syntax |
| `destination.backend 'smb'/'ftp' is not supported` | Native SMB/FTP backends are explicitly not provided; use `backend: webdav` when the NAS has no SSH, or mount the SMB/NFS share via the OS and use `backend: local` |

NAS-side permissions:

```bash
# Run on the NAS: tighten .ssh and authorized_keys permissions so SSH accepts the key
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

Never work around host key problems by disabling `strict_host_key_checking`;
an explicit `false` is rejected by `doctor` and `watch` preflight.

### Empty required fields, legacy template placeholders, or interactive configuration errors

See section 1.1 of [`configuration.en.md`](configuration.en.md) for required
fields and legacy placeholders, and section 1.2 of
[`configuration.en.md`](configuration.en.md) for wizard interaction, validation
and exit codes.

| Symptom | Check / fix |
|---|---|
| `doctor`, `watch`, or `sync` reports a field `is not configured` and suggests `nasphotosync config init --interactive` | The current backend's required field is empty; run the interactive wizard, or edit `~/.config/nas-photosync/config.yaml`, then rerun `nasphotosync doctor` |
| The config still contains old-template `YOUR_NAS_HOST` / `YOUR_NAS_USER` / `https://YOUR_NAS_HOST:5006` | The program treats legacy placeholders as unconfigured; refill those fields with the interactive wizard (it does not treat placeholders as valid old values) |
| `config init --interactive` says an interactive terminal is required | Run it in a real terminal (or SSH session); non-interactive scripts/cron should generate a template with `nasphotosync config init --profile <name>` and fill it in manually |
| `--interactive --profile nas-docker` is rejected | Docker mounts `/config` read-only, so the wizard is not available; run `nasphotosync config init --profile nas-docker` on the NAS host to generate the template and edit `config/config.yaml` |
| The wizard warns that connectivity check failed but saved the config | This is the expected read-only probe warning; run `nasphotosync doctor` as suggested to check network, SSH key, or WebDAV settings |
| The config file is unchanged after cancelling the wizard | `Ctrl+C`, EOF, or declining to save writes nothing; answer `Y` (or press Enter) to confirm saving |

### WebDAV connection, certificates, and permissions

Run `nasphotosync doctor --offline` and `nasphotosync doctor` (online) first;
the online check reports reachability and a sanitized error reason. See section
4.3 of [`configuration.en.md`](configuration.en.md) for field values and security
constraints.

| Symptom | Check |
|---|---|
| Missing `httpx` / hint to install `nas-photosync[webdav]` | Reinstall or upgrade with the `[webdav]` extra |
| `password file permissions are too open` | Run `chmod 600 ~/.config/nas-photosync/webdav.pass` |
| `url uses plaintext http://` | Switch to `https://`; if plaintext is truly required, set `allow_insecure_http: true` explicitly and accept the risk |
| TLS certificate/host name verification fails | Trust the exported PEM via `ca_file`; when the SAN only contains a host name but the URL uses an IP, also set `tls_server_name` (for example `nas-host`) |
| HTTP 401 | Check the user name, password file, and `auth` (default `auto` negotiates Basic/Digest from the 401 challenge) |
| HTTP 403 | Check that the NAS account can read/write the WebDAV-exposed directory |
| HTTP 405 / 501, or `MOVE` unsupported during upload | The server may lack required WebDAV methods; uploads fail safely, so confirm it supports `MKCOL`, `PUT`, `MOVE`, and `Overwrite: F` |
| HTTP 413 / 507 | File exceeds the server upload limit or the NAS is out of space; check the server limit/free space or use `local` / `sftp` instead |
| Redirected request or URL 404 | Check protocol, port, and path prefix in `destination.webdav.url` |
| LAN requests go through a proxy | Keep `use_env_proxy: false` (default) unless a proxy is required |
| `audit --hash --adopt` / `ledger import --from-nas` is slow or runs out of temporary disk | WebDAV has no server-side hash or remote shell and streams each candidate file to a local temporary file; check bandwidth and temporary space, or use `local` / `sftp` |
| Uploads/conflict reuse are slower or use more traffic | WebDAV has no server-side SHA-256; conflict reuse, `verify.mode: hash/sample`, `audit --hash`, and ledger import/adoption download files to hash them |

Never put the password in YAML or the command line, and do not disable TLS
verification to work around certificate problems unless you explicitly accept
the man-in-the-middle risk.

---

## 7. Upload fails or is interrupted

1. read the error in the log and the notification;
2. confirm the NAS has enough space;
3. confirm the network is stable;
4. confirm `destination.photos_root` is writable;
5. run the sync again; photos that succeeded are not uploaded twice.

The local cache is kept after a failed upload by default, to help the retry. Do
not rush to delete the cache or the ledger.

If the log reports a size mismatch, hash mismatch, or an inability to compute a
remote SHA-256:

- a file that failed verification is not renamed and not written to the ledger;
  simply run the sync again;
- check NAS free space, disk health, network stability and
  `transfer.verify.mode`;
- if using SFTP and only `hash` fails while `size` works, the NAS may lack
  `sha256sum` or the hash timed out; temporarily switch to `size` and inspect
  the log. With WebDAV, check network stability and download timeouts, then
  temporarily switch to `size` if needed.

If the log reports an upload or verification timeout (for example `上传超时（N 秒）` or `WebDAV ... timed out`):

- by default the timeout is derived from the file size and
  `transfer.timeout.min_speed_mib_s`, so large videos should no longer be stuck
  at a fixed 300 seconds;
- on a genuinely slow link, lower `min_speed_mib_s` or raise `max_sec`; see
  [`configuration.en.md`](configuration.en.md) section 6 (`transfer`);
- temporary files are removed best-effort after a timeout; just run the sync
  again and do not stitch `.temp` files together manually.

If the log reports `Remote rename not completed` or `远端改名未完成`:

- final placement/rename uses `transfer.rename.timeout_sec`, `retries`, and
  `retry_backoff_sec`; after a timeout or disconnect it probes the final and
  temp file states and retries only when the temp file still exists and the
  final file is absent, never overwriting an existing final file;
- on a slow NAS, consider raising `timeout_sec` or `retries`; exhausted retries
  make a best effort to clean up the temp file and fail that photo (no ledger
  event), and the next sync uploads it again; if the remote final file actually
  exists, conflict reuse or the hash suffix recovers it without data loss;
- if the log says the remote rename state cannot be confirmed, check network
  and NAS reachability first, then run the sync again.

If you suspect temporary files from an earlier interruption remain in the NAS
photo directory:

- on the next run that enters the upload stage, journal-recorded leftover
  `.temp` files are cleaned immediately; stale `.temp` files without a journal
  record are removed according to `transfer.temp.max_age_hours`;
- the local journal lives in `journal/` under the state directory; successful
  batches leave no journal and failed ones expire after about 14 days;
- do not delete `.temp` while a sync is running; confirm no task is active
  first.

If the log reports that the NAS target directory is not writable:

- check that `destination.photos_root` exists and the NAS account used by SFTP/WebDAV can write to it;
- when the target directory does not exist, the program checks its parent
  directory and creates the target during upload;
- this is a sync failure; udev mode also returns a non-zero exit code and does
  not treat it as a benign USB-stick skip.

If the log reports that the source card changed during sync:

- when a single file changes, only that file is skipped and the remaining photos
  continue;
- if the whole card is removed or replaced before upload, the sync stops;
- check that the card is seated and not being written by the camera or another
  program, then reinsert it and run the sync again.

If the log lists unsupported extensions or sidecar files (for example `.TXT`,
`.AVI`, or `.xml`):

- the current version syncs JPG/JPEG/JPE, common RAW, HEIF/HEIC/HIF, and
  MP4/MOV/M4V/MTS/M2TS inside `DCIM`; videos outside `DCIM`, sidecar files and
  other formats are not uploaded;
- the warning only tells you that the card contains unhandled content and does
  not interrupt the sync.

NAS PhotoSync treats the source card as read-only: it never writes, deletes,
renames or formats it. The automatic eject after a sync is an operating-system
unmount, not an erase. If you suspect the program changed the card, check other
software or the camera first and keep the log.

If the log reports a ledger push failure, the events stay in the local `outbox`
and are retried next time.

---

## 8. Duplicate uploads, or suspected skipped uploads

### Duplicate uploads

Normally the content hash and deterministic file names prevent duplicates. If
you see duplicates:

- make sure every machine uses the same NAS ledger and `destination.ledger_root`;
- make sure no machine uses a different ledger directory;
- run `nasphotosync status` and inspect the `processed` count;
- check whether the log shows `forgotten` or `ignored` events.

### Suspected skipped uploads

```bash
# Force a full hash without changing ledger semantics; useful when fast-skip may have missed content
nasphotosync sync --full-hash

# Refresh present/missing; lists directories only, never reads file contents
nasphotosync reconcile
# Recompute NAS photo hashes and compare with the ledger; WebDAV streams downloads and can take long
nasphotosync audit --hash
```

If photos were previously ignored (`ignored`) or forgotten (`forgotten`), use
`restore` instead of deleting the ledger.

### `verify-card` verdict is not `safe` (human output `NOT SAFE` / 不安全 or `INCOMPLETE` / 不完整)

Read the state in the report first; do not format the card directly:

| State | Action |
|---|---|
| `not_uploaded` | Run `nasphotosync sync` to upload new files |
| `forgotten` | Run `nasphotosync sync`; use `restore` first if needed |
| `missing_on_nas` | The NAS file was deleted or renamed; `restore` and sync again, or repair the location with `audit --hash --adopt` |
| `remote_size_mismatch` | The NAS file may be truncated/replaced; run `nasphotosync audit --hash` |
| `out_of_scope` | The file is outside `DCIM` (for example Sony `PRIVATE/M4ROOT`); this tool does not sync it automatically; copy it or move it into the sync scope |
| `ignored` | Allowed by default; for a strict check, add `--strict-ignored`, or `restore` the file |
| `unreadable` / `changed_during_scan` | Reinsert the card, stop writes, and retry; repeated failures suggest a failing card |
| `unverified` | `--quick` lacks a trusted manifest entry; rerun without `--quick` |
| `presence_unknown` | `--offline` lacks local presence information; run online `verify-card` or `reconcile` first |
| `empty` | Zero-byte media file; check whether the source file is damaged |
| `unknown` | Inspect the issue details or log and verify again |
| `incomplete` + `nas_unreachable` | Check the network; for SFTP check `known_hosts`; for WebDAV check URL, certificate/password, and the extra; or run `status` first |
| `incomplete` + `ledger_incomplete` | Ledger segments are incomplete or the local mirror is abnormal; run `ledger pull --force` / `status` first |

Format the card only when JSON `status` is `safe` (human verdict
`SAFE TO FORMAT` / Chinese UI "可以格式化") with exit code 0. `verify-card` does
not upload or repair anything; rerun it after fixing the cause.

---

## 9. Wrong time, time zone or file name

- first use explicit `OffsetTime*` tags paired with the EXIF time tag;
- otherwise derive the offset from the difference between GPS UTC time and
  local capture time;
- after installing the optional `nas-photosync[timezone]`, GPS coordinates can
  look up a time zone and convert it to an offset;
- then try adjacent same-camera session inheritance and finally the configured
  default `timezone`;
- the ledger stores local time, UTC offset and the absolute UTC instant, not an
  IANA time zone name;
- file name format: `YYYYMMDD_HHMMSS_mmm_<original-name>`.

Before writing to the NAS, original file names are normalized with the same
cross-platform safety rules:

- files whose names contain control characters (newline, carriage return, NUL,
  ESC, etc.), invalid UTF-8 bytes (decoded by the file system as
  surrogateescape surrogates), or path separators (`/`, `\`) are skipped during
  scanning with a warning and are not uploaded;
- printable characters that are illegal on Windows (`: < > " | ? *`) and square
  brackets (`[`, `]`) are replaced with `_`, trailing spaces and dots are
  removed, and Windows reserved device names (such as `CON`, `NUL`, or `COM1`)
  get a leading `_`;
- names longer than 255 bytes are truncated by UTF-8 bytes while keeping the
  extension and a short digest suffix so they stay distinguishable;
- files on the source card are never renamed or modified; these rules only
  affect target names on the NAS, while the ledger `src` records the safe name
  seen during scanning.

Terminal output, logs and JSON safely escape untrusted text:

- control characters in human-readable output and logs appear as visible
  escapes, while ordinary paths remain readable;
- `--json` output is always valid JSON; field names, status values and warning
  codes are never translated;
- logs never include GPS coordinates or sensitive EXIF fields such as serial
  numbers, owner, artist or copyright.

If the time zone is wrong:

```yaml
timezone: "Asia/Shanghai"   # Replace with your default IANA time zone; used when other offset sources are absent
```

GPS is used in memory only and is never written to the ledger or the logs. New versions do not read V1 ledgers directly; before upgrading, convert them with the one-off migration tool and rebuild the local cache as described in section 3.2 of [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md).

---

## 10. No sound

First run `nasphotosync feedback-test --sound` to see the sound channel's mode,
status, selected backend, and failure reason; add `--check-only` to check only
configuration/session/commands without playing. The command never contacts the
NAS, reads or writes the ledger, or takes the operation lock; see section 20 of
[`commands.en.md`](commands.en.md) for options and exit codes. Remember that a
successful diagnostic only means the test was handed to the selected backend; it
does not guarantee you actually heard a sound.

Also check that `feedback.sound.mode` is not `"off"` or `"desktop"` (`desktop`
never plays on Windows), and inspect the log for audio command failures or
degradation messages; see section 5 of
[`notifications.en.md`](notifications.en.md) for backend selection, command
fallback chains and full troubleshooting.

---

## 11. No notifications

First run `nasphotosync feedback-test --notification` to see the notification
channel's mode, status, selected backend, and failure reason; add `--check-only`
to check only configuration/session/commands without sending. See section 20 of
[`commands.en.md`](commands.en.md) for options and exit codes. A successful
diagnostic only means the test was handed to the selected backend or the backend
looks available; it does not guarantee anything is visible on screen, especially
with Windows Toast / the notification center.

Also check `feedback.notifications.mode` and the event switches; ordinary USB
drives, Ctrl+C and headless `--automount` cleanup never send notifications, and
this is expected. See section 5 of
[`notifications.en.md`](notifications.en.md) for modes, event switches, Windows
Toast fallback and hook troubleshooting.

---

## 12. The card is not ejected after a sync

See section 5 of [`daily-use.en.md`](daily-use.en.md) for the cross-platform
eject behavior of each policy, and section 5 of
[`configuration.en.md`](configuration.en.md) for the field values. Common
causes: Linux `auto` relies on udisks2 and fails without it; `always` falls back
to `sudo umount`, which needs permission; Windows never ejects automatically.

With `system install-udev --automount`, the service-owned mount is unmounted by
systemd when the service exits; prefer `source.eject: "never"` and inspect the
unmount log in `journalctl -u 'nas-photosync-trigger@*'`; see
[`install-linux-headless.en.md`](install-linux-headless.en.md) for setup. You
can also check manually:

```bash
# Unmount manually; replace /dev/sda1 and the mount point
udisksctl unmount -b /dev/sda1
# Confirm the mount point is gone (no output and exit 1 means unmounted)
findmnt /media/user/SD_CARD
```

---

## 13. The lock is held

These messages in the log or terminal mean a job is already running:

- `Another NAS PhotoSync operation is running`: a maintenance command's blocking
  lock is held;
- `Another NAS PhotoSync job is processing a card`: a udev insert was skipped
  benignly;
- `Another NAS PhotoSync job is running`: a manual `sync` or concurrency was
  refused.

See section 13 of [`commands.en.md`](commands.en.md) for lock rules, blocking
and non-blocking behavior, and concurrency limits. The operation lock is a
system file lock released automatically when the process exits; do not delete
the lock file by hand.

---

## 14. Resetting local state

Stop any running sync first. See section 7 of
[`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) for backing up, deleting,
and rebuilding the cache and manifest; never delete the ledger directory on the
NAS, the local `outbox`, the private key, or `known_hosts`.

---

## 15. Logs and exit codes

See section 14 of [`commands.en.md`](commands.en.md) for log locations, logging
rules and journal commands, and section 12 of
[`commands.en.md`](commands.en.md) and the per-command sections for exit codes
and semantics. For Windows garbled text and encoding issues see section
15.1.

### 15.1 Windows garbled text and encoding

1. **Config saved as GBK/ANSI or UTF-16, reporting "not valid UTF-8"**: the
   program returns exit code 2 and suggests saving as UTF-8. Open the config in
   Notepad and use “Save as” with UTF-8 (a BOM is accepted, no BOM is
   recommended), or convert it in PowerShell:

   ```powershell
   $path = "$env:USERPROFILE\.config\nas-photosync\config.yaml"
   Get-Content -LiteralPath $path -Encoding Default | Set-Content -LiteralPath $path -Encoding UTF8
   ```

   Back up the original file first; `config init --force` and `config migrate`
   also leave the original untouched on invalid encoding. See section 1 of
   [`configuration.en.md`](configuration.en.md).

2. **Chinese output garbled after PowerShell 5.1 pipes/redirection**: prefer
   PowerShell 7, or set UTF-8 encoding before running:

   ```powershell
   $env:PYTHONUTF8 = '1'
   [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
   [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
   $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
   ```

   Prefer `nasphotosync ... --json` when a script or program consumes the
   result. See section 5.1 of [`install-windows.en.md`](install-windows.en.md).

3. **A hook script fails to parse Chinese JSON**: stdin is UTF-8 JSON; when
   values contain Chinese they may appear as `\uXXXX` escapes, which is normal.
   PowerShell scripts should use `ConvertFrom-Json` and Python should use
   `json.load`; do not slice strings by hand. Hook diagnostics should be written
   in UTF-8. See section 9.3 of
   [`configuration.en.md`](configuration.en.md) for usage.

4. **Garbled logs in Windows viewers**: use
   `Get-Content -Encoding UTF8 -Tail 100 -Wait "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log"`
   to read them; do not rely on the ANSI default of legacy tools.

5. **Notifications look right but terminal Chinese is garbled**: these are
   independent; terminal garbling does not mean notification delivery failed.

---

## 16. Installation, upgrade and PATH

See [`quickstart.en.md`](quickstart.en.md) for installation, upgrade and
uninstall steps; see [`install-nas.en.md`](install-nas.en.md) for NAS-side SSH/SFTP
prerequisites, and [`install-linux-desktop.en.md`](install-linux-desktop.en.md),
[`install-linux-headless.en.md`](install-linux-headless.en.md),
[`install-windows.en.md`](install-windows.en.md) and
[`install-nas-docker.en.md`](install-nas-docker.en.md) for platform setup and
configuration.

### 16.1 `nasphotosync: command not found`

`uv tool` and `pipx` install commands into a user directory that may not be on
`PATH`:

```bash
# Show the actual install location; confirm whether ~/.local/bin is on PATH
uv tool dir --bin
# Regenerate the shell configuration, then reopen the terminal; you can also add the directory manually
uv tool update-shell
```

You can also add `~/.local/bin` (Windows: `%USERPROFILE%\.local\bin`) to `PATH`
manually. Verify with:

```bash
# Printing a version means PATH works; if not found, reopen the terminal or check PATH
nasphotosync --version
```

### 16.2 `uv tool install nas-photosync` fails

Check, in order:

1. `python --version` is at least 3.12;
2. `uv --version` works;
3. the network can reach PyPI; configure a mirror or proxy if needed;
4. uv's default index does not point at a private index that lacks the package.

Try a specific interpreter:

```bash
# Let uv install/confirm Python 3.12, then install the program with it (>=3.12 also works)
uv python install 3.12
uv tool install --python 3.12 nas-photosync
```

### 16.3 `system` asks for root or cannot find the command

- `system install-*` / `system uninstall-*` require root; `--dry-run` and
  `system status` do not;
- `sudo` may reset `PATH`; use:

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev
  ```

  Headless servers that need automount/unmount should add `--automount`:

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev --automount
  ```

- When running directly as root without `SUDO_USER`, pass `--user YOUR_USER`;
  installing the service as root is refused;
- If a source install script reports an untrusted path, check the ownership and
  write permissions of scripts, messages and templates, fix them and retry;
- `system uninstall-udev` removes all files managed by `--automount` without
  touching configuration, ledger or photos.

---

## 17. Docker / containers

For container deployments (`watch --loop` on a NAS), start with four checks:

```bash
# Up and healthy? Adjust the container name if different
docker ps
# Show the last 50 log lines; startup or configuration failures usually appear here
docker logs --tail 50 nas-photosync
# Offline preflight inside the container; all checks should be ok with exit code 0
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
# Verify host mounts entered the container as expected
docker inspect -f '{{json .Mounts}}' nas-photosync
```

See section 8 of [`install-nas-docker.en.md`](install-nas-docker.en.md) for the
full symptom table (container cannot see the card, full hash every time,
permission denied, hotplug not propagating, read-only `/config` blocking the
wizard, and so on); see
[`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.en.md)
for image structure, the permission model and distribution.

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md)
