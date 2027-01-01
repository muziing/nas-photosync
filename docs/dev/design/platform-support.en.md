# Platform Support and Mounting Strategies

> Document type: Platform support / Deployment strategy
> Status: Current
> Last updated: 2027-01-01
> Audience: Maintainers, contributors, developers needing multi-platform deployment
>
> Related documentation:
> [`project-positioning.md`](project-positioning.en.md) (positioning and non-target),
> [`card-detection-design.md`](card-detection-design.en.md) (card recognition, volume enumeration, and udev),
> [`watch-mode-design.md`](watch-mode-design.en.md) (`watch` lifecycle),
> [`docker-deployment-design.md`](docker-deployment-design.en.md) (container deployment),
> [`../roadmap.md`](../roadmap.en.md) (reconciliation gaps and candidates),
> [`../../user/README.md`](../../user/README.en.md) (user installation entry)

---

## 1. Support matrix

| Platform | Trigger method | Destination | Status | Description |
|---|---|---|---|---|
| Linux headless server | udev (optional `--automount` automatic read-only mount/unmount); or single `watch` | SSH; local directory; WebDAV (optional extra) | Real-device verification completed | Mainstream scenarios; systemd timer for reconciliation/audit; WebDAV without remote shell |
| Linux Desktop | udev; or single `watch` | SSH; local directory; WebDAV (optional extra) | Real-device verification completed | Desktop notifications/sounds available; note GVFS mount visibility |
| Windows Desktop | Single `watch` (scheduled at login) | SSH; local directory; WebDAV (optional extra) | Real-device verification completed (`watch`) | No automatic triggering, no automatic unmounting, no auto-start on boot |
| Feiniu OS (fnOS) | SSH; manual `sync` on NAS; Docker `watch --loop` | SSH; local directory; WebDAV (optional extra) | SSH, WebDAV, and Docker scenarios have all been verified on real devices | Containers do not run udev; cards require host mounting |
| macOS | Manual `sync --mount-point` may be usable | SSH; local mounting | Not tested/No commitment | No macOS adaptation code written; portability preserved |

See [`../test-plans/`](../test-plans/README.en.md) for real-device acceptance steps and results; see [`../roadmap.md`](../roadmap.en.md) for uncovered hardware/environment gaps. This document does not duplicate acceptance logs.

---

## 2. Source card mount point and NAS mount point must be separate

This is the most easily confused aspect of deployment design.

### 2.1 Source card mount point: Unpredictable, dynamically discovered

On Ubuntu desktop, camera cards may mount to `/media/<user>/<label>` or `/run/media/<user>/<label>`; on Windows, any drive letter is possible; on fnOS, it may be `/vol00/...`, `/mnt/...`, or other vendor-specific paths. Card labels may also be duplicated or empty. Therefore, do not standardize the source card mount point: generate a candidate set via volume enumeration, confirm the camera card using content recognition, and allow manual override with `--mount-point` / `source.mount_point`. During udev triggering, the program locates the mount point and retries, waiting for the desktop/system to complete mounting; headless servers can use `system install-udev --automount`, where a helper mounts candidate partitions read-only to a fixed working directory, automatically unmounting upon service exit. See [`card-detection-design.md`](card-detection-design.en.md) for identification and volume enumeration rules.

### 2.2 NAS destination: Standardization recommended, but not a correctness prerequisite

The NAS destination is controllable and should be agreed upon: Linux `/mnt/nas`, Windows mapped drives (e.g., `N:`), fnOS `/vol1/...`—these are native paths. Configuration fields take precedence over [`../../user/configuration.md`](../../user/configuration.en.md). Design needs to distinguish two types of paths:

- `destination.photos_root` / `destination.ledger_root` represent logical locations within the NAS, consistent across all machines; the ledger's `name` relative to `photos_root` enables cross-machine interpretation.
- `destination.local.photos_dir` / `ledger_dir` specify "where this machine mounts the NAS," taking effect when using `backend: local` and allowing per-machine variation.
- When `backend: sftp` applies, `destination.sftp` specifies the SSH target, independent of the local mount point.
- When `backend: webdav` applies, `destination.webdav` specifies the URL/authentication/TLS; `photos_root` / `ledger_root` are logical paths relative to that URL root, independent of the local mount point.

Operation is possible without unifying local mount points, though configuration becomes more complex; unified mount points merely reduce cognitive load.

### 2.3 Visibility issues in actual deployment

| Scenario | Risks | Recommendations |
|---|---|---|
| For Ubuntu Desktop, use GVFS/SMB mounting. | GVFS is located at `/run/user/<uid>/gvfs/...`; systemd system services cannot see it. | Use `/etc/fstab`/systemd mount to mount to `/mnt/nas`; or run `watch` in the user session. |
| udev triggers systemd services. | Services may start before the NAS is mounted. | Add `RequiresMountsFor=/mnt/nas`, `After=remote-fs.target network-online.target`. |
| Windows mapped drive + Task Scheduler. | Mapped drives are per-user; they may not exist when "Run whether user is logged on or not" is selected. | Select "Run only when user is logged on," or use UNC paths/SSH. |
| fnOS USB mounting. | The path is determined by the manufacturer and may be unpredictable. | Manually specify it using `sync --mount-point`; automatic triggering is not guaranteed at this time. |
| Docker containers. | Containers cannot see mounts inserted after the host has started. | Propagated using `rslave`/`rshared`; or triggered by the host machine |

---

## 3. Deployment Methods for Four Environments

### 3.1 Ubuntu Headless Server

udev triggers are recommended; `--automount` can be added for automount/unmount, or a single `watch` can be used. For source cards, automount is recommended, or `/etc/fstab`/systemd mount for fixed per-card mounting; in automount mode, `source.eject: never` is suggested. The NAS can use `/etc/fstab`/systemd mount to `/mnt/nas` then `backend: local`, or SSH/WebDAV. For headless notifications, use `hooks.commands` to invoke push scripts (see [`command-hooks-design.md`](command-hooks-design.en.md)), without relying on sound; automount service cleanup will not trigger program uninstall notifications. Scheduled maintenance uses `nas-photosync-reconcile.timer` and `nas-photosync-audit.timer`. User installation steps are detailed in [`../../user/install-linux-headless.md`](../../user/install-linux-headless.en.md).

### 3.2 Ubuntu Desktop/Laptop

Triggers can use udev or a single `watch`. For the NAS, fstab/systemd mount takes priority; GVFS mounts are incompatible with udev system services. Notifications use desktop alerts + sound; unmounting uses udisksctl. Infrequent power-on is fine: the ledger is segmented by host, and merged on next run. User installation steps are detailed in [`../../user/install-linux-desktop.md`](../../user/install-linux-desktop.en.md).

### 3.3 Windows Desktop

For triggering, it is recommended to use Task Scheduler to start a single `watch` at login; automatic triggering is not guaranteed. The NAS can use SSH, or mapped drives + `backend: local`. Unmounting is not automated; users must manually eject. Toast/bubble fallback notifications are used. Note that the Task Scheduler running identity for mapped drives must match the user session where the drive resides. User installation steps are detailed in [`../../user/install-windows.md`](../../user/install-windows.en.md).

### 3.4 Feiniu OS (fnOS)

SSH backend, native WebDAV, NAS local `backend: local` and Docker bind mount have all been real-device verified. Card mounting is handled by the host; containers perform read-only bind of parent directories and propagate via `rslave`; card identifiers require read-only mounting of `/run/udev`, otherwise fast-skip degrades to full hashing. In terms of permissions, `trimacl` overrides data volumes; external storage and parent directories require additional groups and traversal bits; udev does not run inside containers, and containers are not responsible for mounting/unmounting cards. Design details are in [`docker-deployment-design.md`](docker-deployment-design.en.md), user steps are in [`../../user/install-nas-docker.md`](../../user/install-nas-docker.en.md), and WebDAV acceptance is in [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md).

---

## 4. macOS Strategy

### 4.1 Decision

No support commitment: no real-device testing, no installation documentation, no behavior guarantees. No macOS adaptation code written: currently no macOS platform modules or macOS CI integration tests are added. Portability preserved: the core is not locked to Linux, so future porting will not require refactoring the ledger/synchronization logic.

### 4.2 Possible Current macOS Behaviors

The core scanning, hashing, ledger, SSH/local backend components of `sync --mount-point /Volumes/<CARD>` are highly likely to be available; `watch` does not recognize `/Volumes` and requires future mount discovery; unmounting requires `diskutil`; notifications/sounds require `osascript`/`afplay` backends; `audit`'s `ionice` may be missing and requires degradation; lacking udev, only polling is possible.

### 4.3 Portability Agreement

1. Platform differences belong primarily in `platforms/` and `source/`; platform branches in other layers are limited to the whitelist in Section 3 of [`architecture.md`](../architecture.en.md), and no new platform checks or Linux-specific command invocations are added at the business layer.
2. Lock differences exist only in `platforms/locking.py`; `fcntl`/`msvcrt` are not imported at the business layer.
3. Paths use `pathlib`; the ledger `name` uses POSIX relative paths.
4. Optional external commands are detected using `shutil.which`; degradation occurs on absence, but no crash.
5. `LocalBackend` remains pure Python; `SSHBackend` depends only on OpenSSH.
6. No Linux-only Python dependencies are introduced; wheels remain pure Python.
7. Filename comparison accounts for case insensitivity and Unicode NFD (macOS APFS); content hashing is unaffected.
8. External documentation explicitly states "macOS untested/not supported" to prevent users from assuming it is usable.

### 4.4 Future Porting Order

If purchasing a Mac, the priority order is: `/Volumes` mount discovery → `watch` polling → notification/sound backend → unmount → launchd/login items → NFD/case boundary testing → real-device acceptance documentation and support matrix updates. Core hashing, the ledger, fast skip, and SSH/local/WebDAV backends do not require rewriting. CI can initially add pure logic/path tests without claiming support; macOS installation instructions should not be published without real-device verification.

---

## 5. Known Limitations

- Single card; multi-card queuing is deferred, with candidate constraints detailed in [`../roadmap.md`](../roadmap.en.md).
- Windows lacks automatic triggering and automatic unmounting.
- Headless Linux automount/umount has been achieved via `--automount`; automated tests cover switching cards with different UUIDs, as well as cleanup and sync failures on ordinary USB drives; real devices can supplement this when available.
- NAS USB automatic triggering is not yet promised.
- macOS is untested.
- `backend: local` has been implemented; for SMB/NFS, it is recommended to use the mount provided by the operating system; native WebDAV as an optional backend has been implemented; native SMB/FTP backends are not supported, and WebDAV should be used when SSH is disabled on the NAS.
- Local locks are effective only on the local machine; if multiple machines each synchronize different cards, or if a machine switches to another card before the previous hop's ledger has been synchronized, duplicate transfers of the same content may occur with repeated events appended, but existing files will not be overwritten or corrupted.
- The visibility of desktop mounts such as GVFS/mapped drives to system servicesSchedulers varies depending on the environment.

---

## 6. Platform Regression Entry Points

Executed acceptance records are not repeated in this document: Linux recognition and udev can be found in [`card-detection-design.md`](card-detection-design.en.md) and [`../test-plans/`](../test-plans/README.en.md); Windows `watch` can be found in [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.en.md); NAS Docker can be found in [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.en.md); fnOS WebDAV can be found in [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.en.md). When the platform matrix or mounting strategy changes, update Sections 1 and 5 of this document and write the new acceptance results back into the corresponding test plans.
