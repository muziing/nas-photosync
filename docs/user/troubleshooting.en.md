# Troubleshooting

> Document type: Troubleshooting guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2026-12-19

This page is organized by symptom. Run the quick diagnostics below first, then
jump to the matching section.

---

## 1. The three-step quick diagnostic

```bash
# 1. Is the card recognized? No NAS access.
nasphotosync inspect

# 1.1 Offline preview of target paths and candidate counts? No NAS access.
nasphotosync preview

# 2. Is the ledger and cache state healthy?
nasphotosync status

# 3. What does the log say?
tail -n 100 ~/.local/share/nas-photosync/logs/nasphotosync.log
```

On Linux with udev, also check:

```bash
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

   With `install-udev --automount`, the service itself mounts candidate card
   partitions read-only before sync. Without automount, the udev service can
   only sync when the card is already mounted. Desktop environments need a
   logged-in user; the Ubuntu login screen does not automount removable media.

7. **Is the lock already held?**

   When the log shows a job is already running, this insert is skipped.

On headless systems, also confirm mounting works: with
`system install-udev --automount`, check that the automount drop-in is installed
and inspect `udev-mount` errors in the journal; with `/etc/fstab` or a systemd
mount unit, confirm the mount completes within about 10 seconds.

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
nasphotosync inspect
nasphotosync watch --mount-point /media/user/SD_CARD
```

If `inspect` also rejects the card, the problem is in the detection rules, not in
the waiting logic.

---

## 4. The camera card is not recognized

Common reasons:

- no `DCIM` at the root;
- no DCF directory under `DCIM` (three digits plus five characters);
- no supported media files (JPG/RAW/HEIF or DCIM video) in the DCF directory;
- an ordinary USB drive with an empty `DCIM`;
- the `DCIM/Camera` layout of a phone;
- strict mode cannot read camera EXIF;
- the reader is reported as a fixed disk and missed by automatic enumeration;
- a PTP/MTP camera, which is not a disk.

Handling:

```bash
nasphotosync inspect --verbose
```

Read the reported reason. If needed, specify the mount point or drive letter
explicitly to use the `manual` strategy.

See [`supported-cards.md`](supported-cards.md) for details.

---

## 5. Mount point not found

When the log says the mount point for a device cannot be found, the system has
not mounted it.

Linux desktop:

```bash
systemctl status udisks2
udisksctl mount -b /dev/sda1
```

Headless Linux (with `--automount` enabled):

```bash
ls -l /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
ls -l /usr/libexec/nas-photosync/nas-photosync-udev-helper
sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
```

Confirm the helper exists, is owned by root and is executable (0755). Inspect
the English `udev-mount` errors in the journal and confirm the file system is
exfat/vfat/ntfs and the device is a USB/mmc removable candidate. For a manual
mount (without automount), check:

```bash
sudo mount -a
findmnt /mnt/camera-card
```

Check that the UUID, file system type and mount point in `/etc/fstab` are
correct.

---

## 6. Cannot reach the NAS, or authentication fails

Check in order:

```bash
# 1. Host and port
ping YOUR_NAS_HOST
nc -vz YOUR_NAS_HOST 22

# 2. Key login
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 3. Verify known_hosts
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
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

Never work around host key problems by disabling `strict_host_key_checking`;
an explicit `false` is rejected by `doctor` and `watch` preflight.

### WebDAV connection, certificates, and permissions

Run `nasphotosync doctor` (offline) and `nasphotosync doctor` (online) first;
the online check reports reachability and a sanitized error reason.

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

If the log reports `upload timed out after N seconds`:

- by default the timeout is derived from the file size and
  `transfer.timeout.min_speed_mib_s`, so large videos should no longer be stuck
  at a fixed 300 seconds;
- on a genuinely slow link, lower `min_speed_mib_s` or raise `max_sec`; see
  [`configuration.md`](configuration.md) section 6 (`transfer`);
- temporary files are removed best-effort after a timeout; just run the sync
  again and do not stitch `.temp` files together manually.

If the log reports `Remote rename not completed`:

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

- normal failures and the next sync clean `.temp` automatically; by default only
  files older than `transfer.temp.max_age_hours` are removed by age;
- the local journal lives in `journal/` next to the ledger data directory;
  successful batches leave no journal and failed ones expire after about 14
  days;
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
# Force a full hash without changing ledger semantics
nasphotosync sync --full-hash

# Check whether the NAS and the ledger agree
nasphotosync reconcile
nasphotosync audit --hash
```

If photos were previously `ignore`d or `forgotten`, use `restore` instead of
deleting the ledger.

### `verify-card` reports `NOT SAFE` or `INCOMPLETE`

Read the state in the report first; do not format the card directly:

| State | Action |
|---|---|
| `not_uploaded` | Run `nasphotosync sync` to upload new files |
| `forgotten` | Run `nasphotosync sync`; use `restore` first if needed |
| `missing_on_nas` | The NAS file was deleted or renamed; `restore` and sync again, or repair the location with `audit --adopt` |
| `remote_size_mismatch` | The NAS file may be truncated/replaced; run `nasphotosync audit --hash` |
| `out_of_scope` | The file is outside `DCIM` (for example Sony `PRIVATE/M4ROOT`); this tool does not sync it automatically; copy it or move it into the sync scope |
| `ignored` | Allowed by default; for a strict check, add `--strict-ignored`, or `restore` the file |
| `unreadable` / `changed_during_scan` | Reinsert the card, stop writes, and retry; repeated failures suggest a failing card |
| `unverified` | `--quick` lacks a trusted manifest entry; rerun without `--quick` |
| `presence_unknown` | `--offline` lacks local presence information; run online `verify-card` or `reconcile` first |
| `empty` | Zero-byte media file; check whether the source file is damaged |
| `unknown` | Inspect the issue details or log and verify again |
| `incomplete` + `nas_unreachable` | Check the network; for SFTP check `known_hosts`; for WebDAV check URL, certificate/password, and the extra; or run `status` first |
| `incomplete` + `ledger_incomplete` | The ledger or local mirror is incomplete; run `ledger pull --force` / `status` first |

Format the card only on `SAFE TO FORMAT` with exit code 0. `verify-card` does
not upload or repair anything; rerun it after fixing the cause.

---

## 9. Wrong time, time zone or file name

- the photo has GPS: infer the capture time zone from the coordinates;
- other photos from the same day and card have GPS: they can supply the time
  zone;
- neither: use `timezone` from the configuration;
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

Terminal, log, and JSON output escape control characters in untrusted text:

- in human-readable output for `preview`, `verify-card`, `inspect`, `status`,
  `reconcile`, `audit`, `restore`, `ignore`, `system`, `doctor`, `config`,
  `ledger`, and in the logs, control characters in file names, paths, EXIF
  text, and error messages (ESC, newline, carriage return, tab, NUL, and so on)
  are shown as visible escapes such as `\x1b`, `\n`, `\r`, `\t`, and `\x00`;
  ordinary paths remain readable as-is;
- `--json` output is always valid JSON; control characters use standard JSON
  escapes (such as `\u001b` or `\n`) and decode back to the original text;
- logs also never include GPS coordinates or sensitive EXIF fields such as
  serial numbers, owner, artist, or copyright.

If the time zone is wrong:

```yaml
timezone: "Asia/Shanghai"
```

GPS is used in memory only and is never written to the ledger or the logs.

---

## 10. No sound

1. check whether `feedback.sound.mode` is `"off"`;
2. on a Linux desktop, confirm the commands exist:

   ```bash
   command -v pw-play paplay aplay beep
   ```

3. confirm a desktop session exists, or that `/dev/console` is writable;
4. on Windows use `auto` or `buzzer`; `desktop` never plays on Windows;
5. check the log for audio command failures or degradation messages.

---

## 11. No notifications

1. check whether `feedback.notifications.mode` is `"off"`;
2. on Linux, test the notification daemon:

   ```bash
   notify-send "test" "hello"
   ```

3. check the `notify_started`, `notify_no_photos` and `notify_ejected` switches;
4. ordinary USB drives and Ctrl+C never notify; this is expected; headless
   `--automount` cleans up mounts after the program exits and also sends no eject
   notification;
5. on Windows 11 without a registered AUMID, toasts fall back to balloons; this
   is known behavior;
6. when using `hooks.commands` for headless push, check that the configured
   event matches and look for `Hook #...` warnings in the log.

---

## 12. The card is not ejected after a sync

| Platform / policy | Behavior |
|---|---|
| Linux `auto` | Only tries `udisksctl unmount`; fails without udisks2 |
| Linux `always` | May fall back to `sudo umount`, which needs permission |
| Windows | Never ejects |
| `never` | Never ejects |

Check:

```bash
udisksctl unmount -b /dev/sda1
findmnt /media/user/SD_CARD
```

With `system install-udev --automount`, the helper-owned mount is unmounted by
the systemd service when it exits. Prefer `source.eject: "never"` and inspect
`udev-unmount` in `journalctl -u 'nas-photosync-trigger@*'`. Without automount,
a headless server can set `source.eject: "never"` and manage mounting manually.

---

## 13. The lock is held

When the log or terminal reports that another NAS PhotoSync job is running:

- the current version has no concurrency;
- wait for the running sync or maintenance job to finish;
- do not delete the lock file by hand; the operation lock is a system file lock
  released automatically when the process exits;
- make sure no upload process is stuck.

---

## 14. Resetting local state

Stop any running sync first, then:

```bash
# Show the cache and manifest paths
nasphotosync status

# Back up, then delete (example paths)
mv ~/.local/share/nas-photosync/cache.db ~/.local/share/nas-photosync/cache.db.bak
mv ~/.local/share/nas-photosync/manifest.db ~/.local/share/nas-photosync/manifest.db.bak

# Pull again and rebuild
nasphotosync ledger pull
nasphotosync rebuild
```

Never delete:

- the ledger directory on the NAS;
- the local `outbox`;
- the private key and `known_hosts`.

See [`ledger-and-recovery.md`](ledger-and-recovery.md) for the ledger and
recovery.

---

## 15. Logs and exit codes

Log location:

```text
~/.local/share/nas-photosync/logs/nasphotosync.log
```

Windows:

```text
C:\Users\<username>\.local\share\nas-photosync\logs\nasphotosync.log
```

Exit codes:

| Exit code | Meaning |
|---|---|
| 0 | Success or benign skip |
| 1 | Sync failed, no card recognized, or the lock is held |
| 2 | Argument / configuration / environment error |
| 3 | `watch` wait timed out |
| 130 | Ctrl+C |

See [`commands.md`](commands.md) for the complete command reference.

---

## 16. Quick FAQ

### Q: Does an ordinary USB drive trigger anything?

udev may start the service once, but the program rejects ordinary USB drives:
no chime, no NAS access. If a sync is already running, the new job is skipped.

### Q: Do I need to change the udev rule for a different card reader?

No. The rule does not depend on the reader model; just insert the card after
switching between built-in and USB readers.

### Q: What if the mount point name changes every time?

The program enumerates real volumes automatically, so no fixed name is needed.
For unusual devices, use `nasphotosync watch --mount-point PATH`.

### Q: Does deleting photos on the NAS cause a re-upload?

No. The ledger still records that content as processed. To re-upload, use
`nasphotosync restore <hash>`.

### Q: Why does a file name have a `__hash` suffix on the NAS?

The canonical name was already taken by a different photo. NAS PhotoSync never
overwrites an existing file; it creates
`original-name__<first 8 chars of content hash>.ext` instead. Re-uploading
identical content reuses the existing file and does not create a duplicate.

### Q: Why did a photo go into a directory such as `2026-12`?

`photos.layout: monthly` is enabled. Folders are grouped by the photo's local
capture month and always named `YYYY-MM`. Switching back to `flat` affects only
future uploads; existing files are not moved.

### Q: Why did my old photos not move after changing `photos.layout`?

Changing the layout only affects future uploads. This tool does not provide a
migration or reorganization capability for existing files; old files stay where
they are, and a mixture of flat files and monthly directories is a normal,
supported state that does not affect sync, deduplication, reconcile, audit or
restore. Choose the layout at the start, avoid frequent switching, and do not
manually move NAS files to simulate a migration: the ledger's old locations are
not updated automatically, and `audit` / `reconcile` may report them as missing
or unknown.

### Q: Do I need to re-hash after switching computers?

A new computer has no local manifest, so the first run hashes everything and
builds one; the ledger is still pulled from the NAS.

### Q: Can I insert two cards at once?

The current version has no multi-card queue or concurrency. `watch` processes
only the first card, and udev skips when a job is already running.

---

## 17. Docker / containers

Start with four checks:

```bash
docker ps                        # is it Up and healthy?
docker logs --tail 50 nas-photosync
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
docker inspect -f '{{json .Mounts}}' nas-photosync
```

The full symptom table for container issues (card not visible, full hashing,
permission denied, log growth, broken hot-plug) is in
[`install-nas-docker.md`](install-nas-docker.md) section 8. The image layout,
permission model, and distribution are described in
[`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.md).

---

## 18. Installation, upgrade and PATH

### 18.1 `nasphotosync: command not found`

`uv tool` and `pipx` install commands into a user directory that may not be on
`PATH`:

```bash
# Show the actual install location
uv tool dir --bin
# Regenerate the shell configuration, then reopen the terminal
uv tool update-shell
```

You can also add `~/.local/bin` (Windows: `%USERPROFILE%\.local\bin`) to `PATH`
manually. Verify with:

```bash
nasphotosync --version
```

### 18.2 `uv tool install nas-photosync` fails

Check, in order:

1. `python --version` is at least 3.12;
2. `uv --version` works;
3. the network can reach PyPI; configure a mirror or proxy if needed;
4. uv's default index does not point at a private index that lacks the package.

Try a specific interpreter:

```bash
uv python install 3.12
uv tool install --python 3.12 nas-photosync
```

### 18.3 Upgrade and uninstall

```bash
uv tool upgrade nas-photosync
uv tool uninstall nas-photosync
# or
pipx upgrade nas-photosync
pipx uninstall nas-photosync
```

Upgrading keeps configuration, cache, NAS ledger and photos. Before uninstalling
the program, remove udev/systemd integration if it was installed:

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

### 18.4 `system` asks for root or cannot find the command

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
- If a source script reports `untrusted path`, a script, message or template is a
  symlink, has an untrusted owner or is group/world-writable (non-private group);
  fix ownership and permissions and retry;
- `--automount` installs and `system status` tracks the managed helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`; uninstalling removes
  the file and empty directory.

---

**Related**: [user documentation](README.md) · [commands](commands.md) · [configuration](configuration.md) · [troubleshooting](troubleshooting.md)
