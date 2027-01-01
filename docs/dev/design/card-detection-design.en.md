# NAS PhotoSync Camera Card Recognition and Auto-Trigger Design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-23
> Platforms: Linux (udev auto-trigger + `watch`), Windows (`watch`)
> Audience: Maintainers, contributors, developers who need to understand the boundaries of camera card recognition and auto-triggering
>
> Related documentation:
> [`media-support.md`](media-support.en.md) (media scope and time source),
> [`watch-mode-design.md`](watch-mode-design.en.md) (`watch` lifecycle),
> [`platform-support.md`](platform-support.en.md) (platform matrix and mount strategy),
> [`../security-hardening.md`](../security-hardening.en.md) (security baseline),
> [`../../user/supported-cards.md`](../../user/supported-cards.en.md) (user-visible identification rules),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields)

---

## 0. Quick Overview

- **Problem**: Reader models, brand catalogs, and capacity thresholds cannot reliably determine "this is a camera card," leading to missed recognition of built-in/RAW-only cards and false triggering/access to the NAS by ordinary USB drives.
- **Core Decision**: The recognition target has been changed to the card's contents; DCF structure serves as a hard threshold, while media files and EXIF/valid container headers provide source evidence; udev wide matching and strict in-program filtering are employed; local recognition must precede any NAS access.
- **Strategies and Graceful Handling**: Auto-trigger uses `strict`, `watch` uses `balanced`; ordinary USB drives and empty cards are handled silently (no NAS access, no chime, no notification); Windows only provides `watch`.
- **Current Boundaries**: Handles only single cards; multi-card queuing is not implemented; video scans only `DCIM`; does not guarantee differentiation of full clone cards; does not support PTP/MTP.
- **Implementation and Acceptance**: Recognition at `source/cardcheck.py`, volume enumeration/unmount at `source/mounts.py`, `source/detector.py`, `source/lifecycle.py`, automount helper at `platforms/mounting.py`, system templates within the package at `udev/` and `systemd/`; testing and uncovered scenarios are documented in [`../testing.md`](../testing.en.md), [`../test-plans/`](../test-plans/README.en.md) and [`../roadmap.md`](../roadmap.en.md).

---

## 1. Background and Issues

Early implementation relied on specific USB reader VID/PIDs, `DSC_*.JPG` filenames, `DCIM` directories, and a 30–256GB capacity threshold. This caused built-in MMC readers to fail auto-triggering, resulted in missed detections for different brands or RAW-only cards, allowed false positives with ordinary USB drives carrying `DCIM`, rejected small/large cards, and triggered NAS access with USB drive insertion followed by a failed playback sound. Brand directory/filename whitelists were perpetually incomplete and could not verify "this is a camera card."

This design shifts recognition from "reader" to "camera card content": using DCF structure as a strict criterion, media files and EXIF/valid container headers as evidentiary sources, automatically triggering broad matching and rigorous in-program filtering, with local recognition required to complete before any NAS access.

---

## 2. Objectives, Non-Objectives, and Key Constraints

### 2.1 Objectives

- The recognition target is card content, independent of USB VID/PID, reader model, or internal/external interfaces.
- Linux default background auto-trigger: udev + systemd, no desktop environment required; while retaining `watch`.
- Windows provides only `watch`; no service or auto-trigger mechanism is designed.
- No false recognition of ordinary USB drives: auto-trigger results in silent exit, no failed playback sound, and no NAS access.
- Supports JPG + RAW + HEIF and common videos within `DCIM`; scanning and uploading cover these media types.
- Does not maintain brand whitelists; does not determine based on brand directories, filename prefixes, or root markers.
- This phase supports single-card processing only; when a task is already running, processes triggered by newly inserted cards will exit directly with a warning.
- Retains existing scanning, SHA-256, fast skip, cache, upload, ledger, and unmount strategies.

### 2.2 Non-Objectives

- Does not support PTP/MTP; only supports readers mounted as disks.
- Does not commit to distinguishing cloning scenarios where "an entire camera card is copied onto a USB drive."
- Videos only scan files within `DCIM`; `PRIVATE/M4ROOT`, AVCHD, and `MP_ROOT` are not yet supported.
- Non-JPG/RAW/HEIF photo formats such as TIFF, PNG, and AVIF are not supported.
- It does not run as a Windows background service, trigger automatically, or start on boot.
- It does not support multi-card queuing/concurrent processing; see [`../roadmap.md`](../roadmap.en.md) for candidate constraints.
- It does not alter the NAS ledger format, hash identity, or recovery semantics.
- It does not introduce new runtime dependencies such as `pyudev`, `paramiko`, or `psutil`.

### 2.3 Key Constraints

- Both ordinary USB flash drives and USB card readers may use the USB Mass Storage protocol at the protocol layer, making reliable differentiation impossible at the hardware level.
- Built-in mmc card readers on `removable` may be `0`; therefore, filtering solely by "removable disk" is insufficient.
- Some built-in Windows card readers report SD cards as fixed disks.
- udev itself cannot read file contents on the card; automatic triggering can only rely on "broad matching + in-program filtering."
- Strict identification must be performed locally and prior to any NAS access.

---

## 3. Core Design Decisions

| No. | Decision | Description |
|---|---|---|
| D-01 | The target of identification is "card content," not the "card reader." | Card reader model and USB/built-in interfaces are not part of the final determination. |
| D-02 | DCF structure serves as a strict threshold. | `DCIM/<3 digit><5 character>/<media file>` |
| D-03 | Removed brand file path rules. | No maintenance of brand directories, filename prefixes, or root tag whitelists. |
| D-04 | Removed capacity and filename pattern configurations. | Capacity is used only for card identification/cloning detection and is not a recognition criterion. |
| D-05 | Automatic triggering uses `strict`; `watch` uses `balanced`. | Automatic triggers should be avoided unless absolutely necessary to prevent false positives; `watch` prioritizes avoiding missed notifications. |
| D-06 | Linux automatic triggering + `watch` | udev wide matching with strict in-program filtering. |
| D-07 | Windows only `watch`. | No Windows automatic triggering designed. |
| D-08 | Scans JPG/RAW/HEIF + DCIM videos. | Extension names are fixed and built-in; `photo_pattern` is no longer exposed. |
| D-09 | Silent processing for non-camera cards. | Automatic mode suppresses failure sounds, does not access the NAS, and returns an exit code of 0. |
| D-10 | Local recognition occurs before NAS operations. | Plugging in a USB drive does not trigger any network requests. |
| D-11 | The uninstallation policy is controlled by `source.eject`. | See the user configuration documentation for complete field definitions. |
| D-12 | This stage supports only a single card. | When a task is already running, new processes output a warning and exit. |
| D-13 | Strict mode requires EXIF data or a valid container header. | Limited degradation is allowed when RAW EXIF data cannot be read. |
| D-14 | Multi-card queuing is deferred. | Not implemented at this time; see the roadmap for candidate constraints. |

---

## 4. Recognition Model

### 4.1 Hierarchical Model

```text
L0 Candidate Volumes
  ↓
L1 Presence of DCIM in the root directory
  ↓
L2 Presence of a DCF subdirectory under DCIM containing supported media files
  ↓
L3 Source Evidence: Complete camera EXIF or HEIF/video valid container header
  ↓
L4 Negative Signal: System disk, network disk, loop, non-camera directories, etc.
```

| Layer | Check Content | Function |
|---|---|---|
| L0 | Removable volume, mmc/SD, USB storage, explicit `--mount-point` | Generate candidate set |
| L1 | Root directory exists `DCIM` (case-insensitive) | Basic Threshold |
| L2 | DCF directory exists under `DCIM`, containing JPG/RAW/HEIF/video | Strict Threshold |
| L3 | Sample has complete EXIF, or a valid HEIF/video container header; can be downgraded if pure RAW is unreadable | Strict Mode Source Evidence |
| L4 | System disk, network file system, loop, system directories | Excluded during candidate volume enumeration; explicit `--mount-point` does not pass through this layer |

### 4.2 DCF Strict Threshold

DCF (Design rule for Camera File system) is a directory specification widely followed by digital cameras:

```text
<mount point>/DCIM/<3-digit number><5 chars>/<media file>
```

Recognition rules:

1. A directory named `DCIM` exists in the root of the mount point, case-insensitive.
2. Among the direct subdirectories of `DCIM`, at least one name matches `^[0-9]{3}[A-Za-z0-9_]{5}$`, such as `100NZ502`, `100CANON`, `100MSDCF`, `100_FUJI`, `100GOPRO`.
3. This subdirectory contains at least one regular file with an extension of JPG/RAW/HEIF/video, and it is not a symbolic link.
4. During the scanning phase, 0-byte media is skipped; during the recognition phase, `strict` will reject invalid zero-byte samples via file header/EXIF verification, but `balanced` statistics will still count them.

Note: The brand meaning in DCF directories is not parsed; the directory number does not have to be 100, nor does the filename prefix; no brand root tag is required; multiple DCF directories are allowed; camera auxiliary files (`.DAT`, `.BIN` etc.) are allowed to exist but do not participate in scanning. Empty card determination for `balanced` only accepts cases where "the DCF directory is empty or contains only camera auxiliary files"; a DCF directory containing only arbitrary files such as `notes.txt` does not qualify as an empty camera card.

### 4.3 Media Range

Scanning and recognition share the same built-in set of extensions, case-insensitive. See [`media-support.md`](media-support.en.md) for the complete format range, time source, and "explicitly excluded"; the recognition layer only cares about the following categories:

- JPG family: `.jpg`, `.jpeg`, `.jpe`.
- RAW family: common camera RAW extensions, constants concentrated in `core/media.py`.
- HEIF family: `.hif`, `.heic`, `.heif`, requiring valid `ftyp` branding.
- Video (only `DCIM`): `.mp4`, `.mov`, `.m4v`, `.mts`, `.m2ts`, requiring valid BMFF/MPEG-TS file headers; participation in recognition is controlled by `media.include_videos`.

Convention: Determination is based solely on extensions and DCF directories, not on filename prefixes; `.tif`, `.tiff`, `.png`, `.avif` are not scanned; professional video directories are not scanned; the extension set is fixed in code without user configuration; future format additions require modifying only one constant and supplementing tests.

### 4.4 Source Evidence: EXIF or Valid Container Header

Strict mode accepts any of the following sources of evidence:

- At least one JPG/RAW/HEIF must have readable camera EXIF: `Image Make` non-empty, `Image Model` non-empty, `EXIF DateTimeOriginal` non-empty and parsable.
- At least one HEIF sample must have a valid `ftyp` brand.
- At least one video sample must have a valid BMFF/MPEG-TS file header (only when `media.include_videos: true`).

Make/Model is not checked against any brand whitelist. Reading strategy:

1. Samples are collected from the DCF directory separately for JPG/RAW/HEIF/video, with a maximum of 3 per category.
2. For each file, only data near the file header is read; EXIF reading has resource limits, see [`../security-hardening.md`](../security-hardening.en.md) SEC-10.
3. First verify the file header: JPEG is `FF D8 FF`, RAW is TIFF/vendor container header, HEIF/video uses container brand or sync bytes.
4. JPG/RAW use `exifread` to read `Make` / `Model` / `DateTimeOriginal`; HEIF participates in EXIF evidence only when embedded Exif items are readable.
5. Any single photo sample that simultaneously has valid `Make`, `Model`, `DateTimeOriginal` is sufficient; otherwise, fall back to HEIF/video file header evidence.
6. `DateTimeOriginal` parsing format is consistent with the scanner: `%Y:%m:%d %H:%M:%S`, `%Y-%m-%d %H:%M:%S`, `%Y:%m:%d %H:%M`; non-empty but unparsable values are treated as missing.
7. If all samples fail, strict mode rejects; balanced mode for `watch` can still proceed.

RAW downgrade rules must be met simultaneously: DCF structure must be valid; media file must be JPG/RAW; at least one RAW must exist in the sample set; that RAW's file header must be valid; all sampled files must lack complete `Make`/`Model`/`DateTimeOriginal`. When satisfied, automatically trigger allowing this downgrade to `balanced` and log WARNING. Pure JPG without RAW lacks EXIF and does not downgrade; if any sample has complete EXIF, pass as strict; downgrade is only effective for this run and is not cached as a strict success; post-downgrade still requires DCF + JPG/RAW structure. Brand information is used only for log display and is not grounds for rejection.

### 4.5 Why delete brand file path rules

Explicitly remove brand root directory whitelist, brand root marker file whitelist, brand filename prefix whitelist, and brand DCIM subdirectory name whitelist. Reason: Camera brands and models are constantly emerging, making rules perpetually incomplete; naming conventions vary even within the same brand across different models; users can customize filenames; cards may be formatted by other devices; brand paths cannot prove "this is a camera card," as USB drives can copy directory structures; the DCF structure is already a cross-brand standard sufficient to replace brand path enumeration. The trade-off is losing the ability to determine brand from directory names, requiring reliance on EXIF or valid container headers as evidence sources in strict mode; unknown brands can still be identified as long as they meet DCF + supported media + evidence requirements.

### 4.6 Three recognition strategies

| Strategy | Usage Scenarios | Passing Conditions |
|---|---|---|
| `strict` | Linux udev auto-trigger, no parameters `sync`/`preview` automatic enumeration | L1 + L2 pass, and the volume has complete EXIF or valid HEIF/video file headers; L4 negative signals have been excluded during candidate volume enumeration |
| `balanced` | `watch` automatic polling, explicit device name | L1 + L2 pass; allows "empty cards" only if a DCF subdirectory exists under `DCIM`; missing L3 is logged but not rejected |
| `manual` | `--mount-point`; `watch` / `watch --loop` with `source.mount_point` configured | User-specified path; requires only L1; used for troubleshooting and special cards |

`strict` prioritizes ensuring "no false positives"; `balanced` prioritizes ensuring "no missed detections", but does not accept volumes with "only one empty `DCIM` and no DCF subdirectories"; `manual` only skips volume enumeration while still requiring `DCIM` and not bypassing basic structural checks. None of the three strategies use brand whitelists.

Entry Strategy Mapping:

| Entry Point | Strategy |
|---|---|
| No parameters `nasphotosync sync` / `preview` | `strict` |
| `sync sda1` / `preview sda1` / Explicit device | `balanced` |
| `sync --mount-point PATH` / `preview --mount-point PATH` | `manual` |
| `sync` / `preview` with `source.mount_point` configured | `strict` (skips automatic enumeration) |
| `watch` automatic enumeration | `balanced` |
| `watch --mount-point PATH` or configured `source.mount_point` | `manual` |
| `verify-card` (specified path or automatic enumeration) | `balanced` (videos always participate in recognition; non-camera cards are rejected) |
| udev `sync --udev %i` | `strict` |

### 4.7 Decision Table

| Scenario | L1 DCIM | L2 DCF+Media | L3 Evidence | strict | balanced |
|---|---:|---:|---:|---|---|
| Normal camera card (JPG/RAW/HEIF/video) | Yes | Yes | Yes | Pass | Pass |
| RAW-only camera card | Yes | Yes | Generally readable | Pass; downgrade if unreadable | Pass |
| HEIF-only camera card | Yes | Yes | Valid HEIF header | Pass | Pass |
| DCIM-only video card | Yes | Yes | Valid video header | Pass | Pass |
| Pure video card, only `PRIVATE` | No | No | No | Reject | Reject |
| Empty camera card, only `DCIM` | Yes | No | No | Reject | Reject |
| Empty camera card, with `DCIM/100XXXX` | Yes | No | No | Reject | Accepted, report no photos |
| Standard USB flash drive, no `DCIM` | No | No | No | Reject | Reject |
| USB flash drive, only empty `DCIM` | Yes | No | No | Reject | Reject |
| USB flash drive, `DCIM/Photos/IMG_0001.JPG` | Yes | No | May have | Reject | Reject |
| USB flash drive, `DCIM/100PHOTOS/IMG_0001.JPG` | Yes | Yes | May not have | Reject | Accepted (low confidence) |
| USB flash drive, full copy of camera card | Yes | Yes | Yes | Passed (cannot distinguish) | Passed (cannot distinguish) |
| Phone card, `DCIM/Camera/IMG_0001.JPG` | Yes | No | May have | Reject | Reject |
| Phone card, `DCIM/100ANDRO/IMG_0001.JPG` | Yes | Yes | May have | Pass | Pass |
| System disk/Network disk | May be | May be | May be | Excluded during automatic enumeration phase | Excluded during automatic enumeration phase |

If the phone card uses DCF structure and contains EXIF, this design will not maintain a phone blacklist and may be recognized. This is a known trade-off for "brand removal rules."

### 4.8 Cache and Performance

`watch` Polls once per second to avoid scanning the entire card every second. The current implementation is located at `source/cardcheck.py`:

- Each call first checks the mount point directory and the root directory `DCIM`; if neither exists `DCIM`, it immediately rejects.
- Caches `CardVerdict` using the `(mount point string, policy, include_videos, DCIM mtime_ns, DCIM inode)` as the key, with a TTL of 2 seconds and a maximum of 64 entries; clears the entire cache when the limit is exceeded.
- When the cache is hit, it directly returns the last result; only when the cache expires or DCIM changes does it re-enumerate DCF/media and read file headers/EXIF for up to 3 samples per type.
- The cache is a short-term optimization and is not persisted across processes.

Performance goal: For empty cards/regular USB drives, each poll performs only a directory check without reading file contents; for normal camera cards, identification reads no more than 3 file headers per type, taking approximately tens to hundreds of milliseconds; actual scanning is still performed by the scanner, and the identification phase does not traverse all media.

---

## 5. Configuration and Command Entry Point

Identification-related fields are `source.mount_point`, `source.scan_roots`, `source.discovery`, `source.card_id`, `source.eject`, `source.watch.*` and `media.include_videos`; see [`../../user/configuration.md`](../../user/configuration.en.md) for complete fields, default values, and examples. No configuration is needed for camera card capacity, filename patterns, or fixed mount points; explicit mount points can be specified using `source.mount_point` or `--mount-point`. When `source.mount_point` is configured, automatic enumeration is skipped: `sync` / `preview` still validate with their default `strict` policy, while `watch` / `watch --loop` use the `manual` policy. Automatic enumeration in `inspect` and `verify-card` always uses system candidate volumes/mount points and does not read `source.scan_roots` / `source.discovery` / `source.mount_point`.

Command parameters, exit codes, and JSON output are described in [`../../user/commands.md`](../../user/commands.en.md). When `sync` is called without parameters, it enumerates candidate volumes and uses `strict` for identification: 0 volumes logs and returns a non-zero code; 1 volume synchronizes that card; multiple volumes process the first valid camera card in path order, logging WARNINGS for other camera cards before ignoring them, while regular USB drives are skipped during the identification phase. `watch` behaves similarly when multiple valid camera cards are enumerated. `watch --mount-point` and `sync --mount-point` use the `manual` strategy and only process specified paths.

---

## 6. Linux Auto-Trigger and udev

### 6.1 udev Broad Matching

Auto-triggering no longer matches USB VID/PID but instead matches "candidate storage volumes." The single rule template is located in the package at `src/nas_photosync/udev/99-nas-photosync.rules`, shared by the source installation script and `nasphotosync system install-udev`. Rule overrides include:

- Built-in mmc/SD card reader partitions;
- Any USB storage partition (card reader or USB drive, strictly identified and filtered within the program);
- Other card readers marked as SD by udisks (`ID_DRIVE_FLASH_SD=1`, such as PCIe);
- A partitionless superfloppy card within the built-in MMC and USB card reader.

Only matches exFAT/vfat/NTFS to avoid triggering by irrelevant file systems; does not match ext4, as camera cards typically do not use ext4. When matching the same device repeatedly, systemd deduplicates the same unit. udev cannot read files on the card, so the rule would inevitably trigger upon insertion of a regular USB flash drive as well; actual filtering is performed within the program.

### 6.2 systemd-triggered Service

The only service template is included in the package `src/nas_photosync/systemd/nas-photosync-trigger@.service`. The service is a one-time task that runs after installation `nasphotosync sync --udev %i`, with the sync process running as a regular user. The template does not inject `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`: the system-level unit's `%U` is the service manager UID (root 0), which does not represent the running user of `User=`; the application automatically detects `/run/user/<uid>/bus` based on the actual runtime UID, and can discover desktop sessions and play desktop sounds/send notifications when the user is logged in or linger is enabled, while automatically falling back when not logged in. `TimeoutStartSec=infinity` prevents long synchronizations from being killed by systemd; the runtime `PATH` is fixed to a system directory and excludes user-writable directories.

Behavioral boundaries of `--udev` internal mode:

- Uses `strict` for identification; allows limited degradation and logs WARNING when RAW EXIF data is unreadable.
- Employs non-blocking operation locks: exits immediately if a task is already running, without queuing; outputs English WARNING messages for lock conflicts with exit code 0, preventing systemd from misinterpreting "multi-card support pending" as a service failure; no success sound is played.
- Allows waiting for the mount point for up to 10 seconds; for non-camera cards, logs INFO/DEBUG, sets exit code 0, and plays no failure sound; if the mount point remains unreachable, ultimately logs a WARNING with exit code 0.
- For camera cards but with synchronization failure: exits with code 1 and plays a failure sound; for successful uploads of new photos: exits with code 0 and plays a success sound; for successful uploads without new photos: exits with code 0 and plays no success sound.
- Sends a "Start Synchronization" notification upon detecting a camera card; sends an "SD Card Automatically Unmounted" notification upon actual unmounting, both of which can be disabled separately.

### 6.3 Automatic Triggering Process

```text
udev detects a candidate partition
  ↓
systemd starts nasphotosync sync --udev <device>
  ↓
Attempts non-blocking operation lock
  ├─ Lock occupied → WARNING, exits with code 0, no bell, no NAS access
  ↓
Waits for the mount point (up to 10 seconds)
  ↓
Local strict recognition
  ├─ Not a camera card → INFO/DEBUG log, exit 0, no ringtone, no NAS access
  ↓
Scan supported media under DCIM
  ├─ No photos → Exit 0, no ringtone (empty card still follows the unified exit to attempt unmounting)
  ↓
Check target host key / fetch ledger / preflight target writability
  ↓
Fast skip classification / rolling checksum / hash / cache / upload
  ↓
Write to ledger
  ↓
Unmount according to source.eject
  ↓
Play prompt tone based on result (silent if udev detects no new photos)
```

Key point: **Local recognition and scanning must precede NAS operations**. This ensures that inserting a USB drive does not trigger any network requests.

### 6.4 Non-camera device handling

| Scenario | Behavior |
|---|---|
| Standard USB flash drive, no `DCIM` | Ignore, INFO log, exit 0, no ringtone |
| USB drive has `DCIM` but no DCF directory | Ignore, INFO log, exit 0, no ringtone |
| USB drive is only empty `DCIM` | Ignore, INFO log, exit 0, no ringtone |
| USB drive has DCF directory but no supported media | Ignore, INFO log, exit 0, no ringtone |
| The USB drive has DCF directories and media, but no valid EXIF/container headers | Strict mode rejects, exits 0, no ringing |
| The USB drive has DCF directories and RAW files, but RAW EXIF is unreadable | Downgraded to balanced mode, may continue syncing; logs WARNING |
| The USB drive fully copies the camera card | Strict mode may pass; known limitation |
| Camera card | Normal sync |
| Empty camera card | Strict mode rejects; no photos, no need for autosync |

### 6.5 Optional automount and unmount (`--automount`)

Headless systems lack desktop udisks2 automount; writing `/etc/fstab` UUID entries one card at a time cannot overwrite new cards either. `system install-udev --automount` provides optional automount: default installation still only installs rules and trigger services; adding `--automount` additionally installs root-owned independent helpers and drop-ins, which mount candidate partitions as read-only to `/run/nas-photosync/mnt/<device>` before syncing and clean up helper-created mounts after the service exits, enabling plug-and-play without configuration.

Design boundaries:

- The sync process still runs under a regular user account; root privileges are used only by helpers installed to `/usr/libexec/nas-photosync/` by root, utilizing clean `PATH` environments and avoiding Python installations in user-writable venvs or project directories.
- Helpers are self-contained, depend only on the standard library and absolute-path system tools; they operate solely by device name and read-only mount options, without reading file contents on the card.
- When the device is already mounted by fstab/udisks2, the helper skips mounting; during cleanup, it only unmounts its own created mount points, avoiding accidental unmounting of other managers' mounts.
- Under broad matching, ordinary USB flash drives are temporarily mounted as read-only; strict recognition rejects and exits with code 0, after which the service automatically unmounts without accessing the NAS.
- In automount mode, the mount lifecycle is exclusively managed by the service. It is recommended to configure `source.eject: never` to prevent the program from repeatedly attempting to unmount; even if `source.eject: never`, the service will still unmount the helper-created mount upon exit. This unmount occurs after the program exits and does not trigger `notify_ejected` notifications.
- Without `--automount`, reinstallation checks the managed drop-in; old insecure drop-ins are automatically migrated with backups retained, while secure custom content remains unchanged. Unmounting removes the drop-in, helper, and empty directories.

For specific permission models, device validation, template rendering, and installation script trust boundaries, see [`../security-hardening.md`](../security-hardening.en.md) SEC-03/SEC-08; for architectural details, see [`../architecture.md`](../architecture.en.md) Section 4.7. This feature does not introduce a USB VID/PID whitelist and complies with D-01.

---

## 7. Windows and Platform Differences

Windows retains only `watch` and does not design services or automatic triggers. Candidate drive letters are determined via `GetLogicalDrives()`, `GetDriveTypeW()`, and BusType: removable disks are accepted; fixed disks are accepted only if BusType is SD/MMC/USB, with SATA/NVMe rejected by default; system disks are always excluded; disks with no media or unreadable volume information are skipped. Some built-in card readers report SD cards as fixed disks, but BusType SD/MMC can still be recognized; when BusType reading fails, fixed disks do not enter automatic candidacy, and users can explicitly specify via `--mount-point`.

Ordinary USB flash drives enter candidacy, but content-layer `balanced` recognition rejects them; `watch` ignores this and continues waiting, without playing failure sounds or accessing the NAS. Windows does not automatically unmount/eject SD cards. `watch` lifecycles, locks, exit codes, and platform differences are detailed in [`watch-mode-design.md`](watch-mode-design.en.md); the platform matrix is in [`platform-support.md`](platform-support.en.md).

---

## 8. Volume Enumeration

Volume enumeration is the source of the recognized candidate set, with the authoritative implementation located at `source/mounts.py`. `watch` and `sync` share the same enumeration rules; `watch-mode-design.md` does not repeat this section.

`source/mounts.py` represents read-only volumes and device information using frozen dataclass `VolumeInfo`; fields include `mount_point`, `discovery` (`lsblk` / `fs` / `windows` / `manual`), `device`, `transport`, `filesystem`, `label`, `volume_id`, `volume_id_kind` (`uuid` / `serial` / `None`), `read_only` and `system_disk`. `list_candidate_volumes()` returns complete candidate volume information, `list_candidate_mounts()` maintains the original signature and extracts `mount_point` from the same result to avoid drift between two enumeration implementations; `describe_volume()` performs best-effort read-only queries on explicit paths. If all metadata queries fail, only debug logs are recorded and the `None` field is returned; no mount, unmount, write commands, or NAS access are performed, nor does the caller fail.

### 8.1 Linux

Operation according to `source.discovery`:

- `auto`: Prioritizes `lsblk --json` enumeration of actual mounted volumes; falls back to directory scanning if unsuccessful or unmatched.
- `lsblk`: Uses only block device enumeration.
- `fs`: Scans only direct subdirectories of `source.scan_roots` or the default root directory.

`lsblk` reads `NAME`, `PATH`, `FSTYPE`, `MOUNTPOINT`, `TRAN`, `HOTPLUG`, `RM`, `TYPE`, `LABEL`, `UUID`, `RO`; only volumes that are mounted and have an exFAT/vfat/fat/NTFS/ntfs3 file system are retained; `TRAN=mmc`, `TRAN=usb`, `RM=1`, `HOTPLUG=1` are accepted. `VolumeInfo` uses `PATH` (falling back to `NAME` if missing) as the device identifier, normalizes `TRAN` and `FSTYPE` to lowercase, uses `UUID` as the volume identifier and marks it with `volume_id_kind=uuid`, marks `RO` as read-only, and sets `system_disk` when the mount point matches a system mount exclusion set; directory scanning for `fs` falls back to metadata retrieval failure, with fields `None` and `discovery=fs`. The default directory scan roots are `/media/<user>`, `/run/media/<user>`, `/mnt`; when an explicit `source.scan_roots` exists, its direct subdirectories and the root directory itself are also scanned. Directory scanning only scans direct subdirectories, without recursion; it skips the root directory if it does not exist, is not a directory, or access is insufficient; failure to read a single directory entry does not affect other candidates; results are deduplicated by mount point (prioritizing earlier-appearing block device metadata) and sorted lexicographically; `mount`, `sudo`, or `findmnt` are not executed. `describe_volume()` reuses the same `lsblk --json` node structure from the current iteration, matches explicit paths by mount point and retains the caller-specified `discovery=manual`; if no match is found or the query fails, only the mount point and discovery source are returned.

Exclude system mounts such as the root file system, `/boot`, `/home`, network file systems like `nfs`/`cifs`/`sshfs`, `loop`/`squashfs`/`tmpfs`/`overlay`, and non-removable SATA/NVMe data disks (unless explicitly `--mount-point` by the user). mmc devices with built-in SD card slots `removable` may be 0 and cannot be filtered out using `removable` alone; they must be handled via `TRAN=mmc` or udev's SD tag. `ID_DRIVE_FLASH_SD` is used by udev rules and does not participate in `lsblk` volume enumeration.

### 8.2 Windows

On Windows, `source.discovery: fs` only scans explicitly `source.scan_roots`; when `scan_roots` is not configured, a warning is logged and empty candidates are returned, without falling back to the Linux default directory.

Use `ctypes` to call `GetLogicalDrives()` to obtain the drive letter bitmask, and `GetDriveTypeW()` to obtain the drive letter type: `DRIVE_REMOVABLE` is accepted; `DRIVE_FIXED` continues to check BusType; `DRIVE_REMOTE`/`DRIVE_CDROM`/`DRIVE_RAMDISK`/invalid drives are rejected. BusType is read via `IOCTL_STORAGE_QUERY_PROPERTY`: SD/MMC is accepted, USB is accepted and filtered by the content layer, while SATA/NVMe are rejected by default. System drives are always excluded; drives with no media, no file system, or unable to read volume information are skipped. Candidate volumes are only responsible for drive letters; stable card identification is separately obtained by `source/cardid.py` reading the volume serial number, volume label, and capacity. `VolumeInfo` reuses `GetDriveTypeW()`, BusType, and `GetVolumeInformationW()` during candidate enumeration: the device is identified as a drive letter (e.g., `E:`), the transfer type is mapped from BusType to lowercase names (e.g., `usb` / `mmc` / `sd` / `sata` / `nvme`), the file system and volume label come from volume information and are normalized to lowercase file systems, the volume serial number is formatted as an 8-digit uppercase hexadecimal and marked with `volume_id_kind=serial`, `read_only` takes the `FILE_READ_ONLY_VOLUME` flag, and system drives are determined via `SystemDrive`. When the volume information API is unavailable or fails, the relevant fields are set to `None`, which does not affect drive letter enumeration; `describe_volume()` performs the same best-effort query on explicit drive letters, and when the path is not a drive letter or the API fails, the fields are set to `None`.

### 8.3 Fallback Strategy

When enumeration fails on any platform: if the user provides `--mount-point` or configures `source.mount_point`, that path is used directly; in Linux `auto` mode, debug logs are recorded and fallback occurs to `source.scan_roots` / default directory scanning, with `source.discovery: fs` explicitly enabling directory scanning only; on Windows, enumeration failure returns empty candidates, which the user specifies via `--mount-point`; udev auto-triggering bypasses directory scanning, searching for mount points by device name and retrying.

---

## 9. Scan Boundaries

By default, only the `<mount point>/DCIM` is scanned; the entire card is not recursively traversed from the mount point's root directory. Reason: Camera photos are stored according to the DCF specification in `DCIM`; this avoids scanning irrelevant directories such as brand-specific folders and system volume information; reduces unnecessary I/O on USB flash drives and high-capacity cards; and aligns with the hard threshold of the identification layer for DCF compliance.

Boundary Conventions:

- `DCIM` must be a direct subdirectory of the mount point's root directory; during discovery, only the direct subdirectories of `DCIM` are checked for compliance with DCF naming conventions.
- During the scanning phase, up to 3 levels of recursion are performed starting from `DCIM`; symbolic links are not followed.
- If multiple `DCIM` variants differing only in case exist in the root directory, sort them by name, select the first one, and log a WARNING.
- Only regular files are accepted, and the file size must be greater than 0. Scan records snapshots of size/mtime_ns/inode/device; during subsequent copying or hashing, open with `O_NOFOLLOW` and verify with `fstat` to prevent the source path from being replaced after scanning.
- The sort is stable, facilitating testing and log reproduction; when `media.include_videos: false`, videos are skipped and alerts are summarized.
- Known sidecar files (LRV/THM/XML/SRT/CPI/MPL/XMP, etc.) are not copied but are counted and flagged with alerts; camera auxiliary files such as `.dat`/`.bin` are neither scanned nor alerted.
- Skip directories `System Volume Information`, `$RECYCLE.BIN`, `.Trashes`, `LOST.DIR`, `found.000`, and so on.

Media format, time source, and ledger `kind`/`time_source` are described in [`media-support.md`](media-support.en.md) and [`ledger-design.md`](ledger-design.en.md). Fast skip still operates based on path, size, mtime, and media time; RAW/HEIF/video do not require special branches.

---

## 10. Main Process Sequence

The current main synchronization process moves local detection ahead of NAS operations:

```text
Find mount point (retry if necessary)
  ↓
Local detection of camera card (strict / balanced / manual)
  ├─ Not a camera card → Return directly
  ↓
Scan photos under DCIM
  ├─ No photos → Return directly
  ↓
Check target host key / fetch ledger / preflight target writability
  ↓
Fast skip / Hashing / Cache / Upload
  ↓
Write ledger
  ↓
Unmount and provide feedback according to policy
```

Benefits: No NAS access when inserting a USB drive; no NAS access with an empty card; automatic triggering avoids false alarms due to NAS inaccessibility during failures.`sync/watch --dry-run` is an online read-only dry run: reads/retrieves the latest NAS ledger and checks target writability, but does not hash, upload, write manifests, or write to NAS; use the standalone `preview` command when completely offline, which shares the same card recognition, scanning, and classification rules but accesses NAS zero times, reading only the local cache/manifest and outputting target path previews without playing sounds, sending notifications, or triggering hooks. See [`preview-design.md`](preview-design.en.md) for semantics.

---

## 11. `inspect` and Logs

`inspect` is a read-only diagnostic command that reuses production recognition logic but does not scan all photos, compute hashes, access NAS, write ledgers, or modify card contents. It outputs volume and device metadata, structure and media statistics, EXIF summaries, acceptance/rejection details and reasons for three policies, as well as card identifiers and capacity; command format, parameters, exit codes, and JSON fields follow [`../../user/commands.md`](../../user/commands.en.md).

Volume and device metadata are retrieved via the `app/services.py` facade by calling `source/mounts.py`'s `describe_volume()` (explicit path) or `list_candidate_volumes()` (auto-enumeration). JSON appends a `volume` object to the top level of each volume object, preserving the original structure of `mount_point` and `strict` / `balanced` / `manual`; this object includes `discovery`, `device`, `transport`, `filesystem`, `label`, `volume_id`, `volume_id_kind`, `read_only`, `system_disk`. Missing fields are uniformly set to `null` without omitting keys; field names and values are not translated—only appended without altering existing field semantics. Human-readable output adds brief metadata lines (device, transport, filesystem) after `Volume:`; `--verbose` additionally displays volume label, volume ID, read-only status, system disk determination, and discovery source. Missing values are shown as `-`, and all paths, volume labels, and metadata strings are escaped via `escape_control_characters()`. Each volume computes card ID and capacity only once, reusing these values for three policy determinations to reduce redundant external commands; query failures result in debug logs only, with no change to exit codes or recognition results.

Non-targets of `inspect`: Does not scan all photos; does not compute SHA-256; does not read ledgers; does not upload; does not modify cards, manifests, or databases; does not display GPS; does not replace `status` / `audit`. Device paths, transfer types, file systems, UUIDs/volume labels, read-only status, and system disk determinations are provided as read-only diagnostic information but do not alter volume enumeration or recognition policies.

Logging conventions: Successful recognition logs INFO (mount point, policy, reason, media count); non-camera cards log DEBUG reasons, with `watch` polling hits logged only once to avoid second-by-second flooding; GPS coordinates, photo contents, or complete EXIF dictionaries are not logged. Detailed DCF/EXIF information is output by `inspect`.

---

## 12. Misidentification Boundaries and Security

### 12.1 Standard USB Drives and Blank Cards

Standard USB drives (without `DCIM`, without DCF directories, and without supported media) are consistently rejected. The `watch` of `balanced` only accepts blank cards with at least one DCF subdirectory under "`DCIM`", reports "no photos" after synchronization, and exits with code 0; volumes with empty `DCIM` but no DCF subdirectories are also rejected under `balanced`. Automatically triggered `strict` does not accept cards lacking media files; blank cards have no photos and do not require automatic synchronization.

### 12.2 Fully Cloned Cards

If a USB drive contains an exact copy of a camera card that preserves EXIF data, no content-based recognition can distinguish it from a genuine card. This is a known limitation, not an implementation defect. Optional mitigations (currently unimplemented): maintain a whitelist of known cards; enable automatic triggering only on mmc/SD hardware paths; allow users to manually ignore specific volumes. "First-time card detection confirmation" has been explicitly ruled out for now.

### 12.3 Phone Cards, Dashcams, and Action Cameras

Phone `DCIM/Camera/...` are not DCF subdirectories and will be rejected; phone `DCIM/100ANDRO/...` may be recognized if it contains EXIF data. Dashcams/action cameras using DCF and writing JPGs/videos will be recognized. Only cards containing videos within `DCIM` will be recognized; cards with video directories under `PRIVATE` remain rejected.

### 12.4 Broad Trigger Safety

Broad udev matching means any USB drive can trigger `nasphotosync sync --udev` once. To address this: the program must complete local recognition before accessing the NAS; non-camera cards must exit silently; no failure sounds should play; no ledger entries should be written; card contents must not be modified; the service synchronization process should run as a regular user; the root prefix in `--automount` should only execute root-owned helpers, not Python scripts in user-writable directories.

Note still: if an attacker crafts a malicious card conforming to DCF + supported media + EXIF/container headers, automatic mode will treat it as a camera card for upload. This risk is accepted at this stage; for higher-security scenarios, manual confirmation via `watch` is recommended, or automatic triggering should be enabled only on trusted hardware paths. Security controls for filenames, media content, and remote inputs are detailed in [`../security-hardening.md`](../security-hardening.en.md).

---

## 13. Testing and Acceptance Entry Point

Automated tests cover recognition strategies, DCF/EXIF/container header evidence, RAW degradation, HEIF/video, blank cards, standard USB drives, case sensitivity, zero-byte files, symbolic links, system drive/network drive exclusion, volume enumeration, benign udev bypasses, lock conflicts, and read-only output from `inspect`; test stratification and access controls are described in [`../testing.md`](../testing.en.md)—this document does not maintain a test file list or track test counts.

Real-device acceptance conclusion: Linux's built-in mmc/USB card reader recognition, udev automatic triggering, rejection of standard USB drives, automatic unmounting, and fast skip have all been accepted; Windows `watch` and built-in/USB card readers have been regression-tested; mixed-card HEIF/video cases have passed real-device testing; retesting after reinforcement of the `--automount` main link and SEC-03/SEC-08 has been completed. Detailed steps, environments, and results are available in [`../test-plans/`](../test-plans/README.en.md) and [`../roadmap.md`](../roadmap.en.md); unfinished physical scenarios (pure RAW-only, pure HEIF-only, pure video-only, multiple physical cards inserted simultaneously, Windows fixed disk BusType failures) are uniformly tracked in the roadmap.

---

## 14. Known Limitations and Future Work

- A USB drive that exactly copies a camera card cannot be distinguished from a genuine card based on content alone.
- Phone cards using the DCF structure and containing EXIF data may be recognized.
- Ordinary USB flash drives also trigger the udev service, but are silently rejected.
- After `source.eject: auto` succeeds, the card will be unmounted; to continue using it, you need to reinsert or manually mount it.
- Windows fixed-disk card readers do not enter automatic candidacy when BusType read fails; explicit `--mount-point` is required.
- Currently, only single-card handling is supported; multi-card sequential queuing is an unimplemented candidate. See [`../roadmap.md`](../roadmap.en.md) for key constraints.
- Professional video directories, sidecar copying, and additional media formats fall under independent scope extensions; see [`media-support.md`](media-support.en.md) and the roadmap.

Core principle: **Automatic triggering can be broad, but final recognition must be strict; recognition must be completed before NAS operations. This phase only guarantees correctness for single cards; concurrent multi-card operations are explicitly rejected without silent queuing.**
