# NAS PhotoSync User Documentation

> Document type: User documentation entry
> Status: Current
> Audience: Users syncing camera photos to a NAS with NAS PhotoSync
> Last updated: 2027-01-01

> **Online documentation site**: <https://nas-photosync.muzing.top/> (Chinese; English entry at <https://nas-photosync.muzing.top/en/>).

---

## What is NAS PhotoSync?

**Insert a camera SD card and it finds photos and videos that have not been
backed up yet, then transfers them safely to your NAS.** Inserting the same card
again will not upload duplicates; photos you deleted in your NAS photo library
will not suddenly come back on the next insert.

It is for you if:

- you have a NAS (Synology, QNAP, fnOS, a Linux NAS, etc.) and take photos or
  videos with a camera;
- you want to stop repeating "insert card → open folders → copy manually → worry
  about duplicates";
- you can copy commands from a guide and edit a simple configuration file, but
  **do not want to write code**;
- you want files stored in a NAS directory and indexed by Immich, PhotoPrism, or
  the NAS built-in photo app.

It does not:

- edit photos, manage an album library, provide AI search, or do face
  recognition;
- connect directly to a camera or phone (no PTP/MTP; it uses a card reader or
  mounted card);
- format, delete, or modify your camera card.

> **New user? You do not need to understand everything first.** Follow
> [`quickstart.en.md`](quickstart.en.md) to install, configure interactively, and
> run your first sync step by step; start with read-only diagnostics, then run
> your first sync when you are ready.

---

## What makes it useful

| Concern | How NAS PhotoSync handles it |
|---|---|
| Will the same photos be uploaded again? | Content is identified by SHA-256; already-processed content is skipped |
| I deleted a bad photo in my NAS album; will it return? | No. An append-only ledger on the NAS remembers processed content; restore explicitly if needed |
| I changed computers or reinstalled the OS; how do I know what was uploaded? | The authoritative state lives in the NAS ledger; local cache can be rebuilt |
| What if an upload is interrupted? | Temporary file + post-upload verification + no-overwrite placement; retry safely |
| Will my camera card be modified? | No. The source card is read-only: no writes, renames, deletes, or formatting |
| Could an ordinary USB drive be treated as a camera card? | Card content and directory structure are checked; ordinary USB drives are skipped silently without touching the NAS |
| Which photos and videos are supported? | JPG, common RAW, HEIF/HEIC/HIF, and MP4/MOV/M4V/MTS/M2TS video inside `DCIM` |
| Which systems are supported? | Linux desktop, headless Linux server, Windows desktop, and Docker on a NAS |

---

## Choose an installation method for your device

You do not need to learn every command first. Find the row closest to your
situation and open its install guide. After choosing a platform, follow
[`quickstart.en.md`](quickstart.en.md) to install, configure interactively, run
preflight, and complete your first sync (upgrade and uninstall commands are on
that page too).

| Your situation | Recommended approach | Why | Read first |
|---|---|---|---|
| Daily **Linux computer** (Ubuntu, Debian, etc.), sync on insert | udev auto-trigger | Starts automatically when a card is inserted | [`install-linux-desktop.en.md`](install-linux-desktop.en.md) |
| Linux computer, occasional use | Local `watch` mode | Run once, wait for a card, sync, then exit; no always-on service needed | [`install-linux-desktop.en.md`](install-linux-desktop.en.md) |
| Daily **Windows 10/11** | Local `watch` mode | One card per run; run manually or repeat single-shot `watch` via Task Scheduler | [`install-windows.en.md`](install-windows.en.md) |
| Card reader stays connected to a **NAS** with Docker (such as fnOS) | In-container `watch --loop` | The container watches the mounted card directory for new cards | [`install-nas-docker.en.md`](install-nas-docker.en.md) |
| Always-on **headless Linux server / small PC** | udev + `--automount` automount/unmount | Read-only mounts new cards and unmounts after sync without a desktop session | [`install-linux-headless.en.md`](install-linux-headless.en.md) |
| Program runs on the NAS itself, or the share is already mounted as a folder and you **do not want SSH** | `backend: local` | Reads and writes local/mounted directories without remote login | [`configuration.en.md`](configuration.en.md) |
| The NAS does not offer or you **do not want to enable SSH/SFTP** | `backend: webdav` (optional extra) | Uploads and syncs the ledger over native HTTP/HTTPS WebDAV, covering almost all NAS devices; no server-side hash or remote command capability; alternatively use an OS mount with `local` | Section 4.3 of [`configuration.en.md`](configuration.en.md) |

**Not sure which one to choose?**

- Only one daily computer: choose Linux desktop or Windows desktop;
- Want the NAS to read the card: use NAS Docker if the reader can stay on the NAS
  and the NAS supports Docker; otherwise run on your daily computer;
- Do not want to configure SSH: prefer `backend: webdav` as described in section
  4.3 of [`configuration.en.md`](configuration.en.md); if the NAS share is already
  mounted as a local folder, you can also use `backend: local`. Native SMB/FTP
  backends are not provided.

> For SSH/SFTP setups, prepare the NAS account, directories, and SSH key first:
> see [`install-nas.en.md`](install-nas.en.md). `backend: local` skips SSH but still
> needs writable photo and ledger directories.

---

## What happens during one sync

From your point of view there are only four steps:

1. Insert the camera SD card (built-in slot or any USB card reader);
2. NAS PhotoSync recognizes the camera card and finds new photos/videos not yet
   processed;
3. It verifies and uploads them to the NAS, recording them in the NAS ledger;
4. It plays a chime, sends a desktop notification, and decides whether to eject
   the SD card according to configuration.

See [`quickstart.en.md`](quickstart.en.md) for the full first-install and
first-sync procedure, and [`daily-use.en.md`](daily-use.en.md) for daily behavior
such as the sync pipeline, fast skip and cache.

> **Want to understand the internals?** Implementation and design documents are
> written for developers; see [`../dev/README.md`](../dev/README.en.md).

---

## Find documentation for a task

| I want to... | Read |
|---|---|
| Get started quickly: install, configure, and complete the first sync | [`quickstart.en.md`](quickstart.en.md) |
| Upgrade or uninstall the program, or remove udev/systemd units | [`quickstart.en.md`](quickstart.en.md) "Upgrade and uninstall" |
| Prepare the NAS, directories, and SSH key for first use | [`install-nas.en.md`](install-nas.en.md) |
| Install on Linux / Windows / NAS Docker | the platform guides in "Choose an installation method for your device" above |
| See every configuration field, default, validation rule, and common edit entry point | [`configuration.en.md`](configuration.en.md) |
| Look up commands, options, and exit codes | [`commands.en.md`](commands.en.md) |
| Learn daily syncing, fast skip, cache, and logs | [`daily-use.en.md`](daily-use.en.md) |
| Configure sound, desktop notifications, or headless push (including Linux buzzer `beep` system setup) | [`notifications.en.md`](notifications.en.md) |
| Check whether a card or USB drive will be recognized | [`supported-cards.en.md`](supported-cards.en.md) |
| Verify whether a card is safely backed up / safe to format | [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) (`verify-card`) |
| Preview target paths and candidates without NAS access | [`commands.en.md`](commands.en.md) (`preview`) |
| Understand the ledger, cache, recovery, reconciliation, and maintenance | [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md) |
| Install/uninstall udev, systemd, or timers | [`commands.en.md`](commands.en.md) `system` section, platform guides |
| Troubleshoot "nothing happens on insert" or "cannot reach the NAS" | [`troubleshooting.en.md`](troubleshooting.en.md) |

---

## Current limitations (read first)

The following describes only what the current version actually does and does not
imply future support:

- **One card at a time**: no multi-card queue or concurrency; while a job runs,
  new ones are skipped;
- **No PTP/MTP**: only readers mounted as disks are supported; cameras and phones
  are not connected directly;
- **Windows supports `watch` only**: no auto-trigger, no auto-eject, no start on
  boot;
- **Native WebDAV is an optional extra**: no server-side hash or remote command
  capability; hash verification, `ledger import --from-nas`, and
  `audit --hash --adopt` stream files to the client and need local temporary disk
  space for the largest file;
- **No graphical interface**: used through terminal commands, systemd services,
  and desktop notifications;
- **macOS is untested / not promised**: only Linux and Windows are supported;
  portability is retained, but macOS is outside the supported scope;
- **Special-card acceptance**: real RAW-only, pure HEIF-only, pure video-only
  cards, and simultaneous multi-card insertion are still being verified on real
  hardware; mixed-card RAW/HEIF/video support has been verified.

---

## Glossary in plain language

| Term | Meaning |
|---|---|
| NAS | A network storage device or private cloud available 24/7 (Synology, QNAP, fnOS, a Linux host, etc.) |
| Camera card / SD card | The storage card inside a camera; it normally has a `DCIM` folder at the root |
| Card reader | Device that connects an SD card to a computer or NAS; built-in card slots count |
| Terminal / command line | A text window where commands are typed; commands in the guides can be copied and pasted |
| SSH | A way to log in to another computer (your NAS) over the network; `backend: local` does not need it |
| WebDAV | An HTTP/HTTPS file access protocol; when the NAS only exposes WebDAV, use the native `backend: webdav` (requires the optional extra) |
| Optional extra | An optional dependency group of a Python package; this project's WebDAV backend needs `nas-photosync[webdav]`, and GPS-coordinate time zone lookup needs `nas-photosync[timezone]` |
| `known_hosts` | File on your computer recording the NAS host-key fingerprint; written after the first `ssh` login confirms it; do not disable host-key checking |
| Ledger | Append-only record on the NAS of "which photo content has been processed"; the source of truth for deduplication |
| Ledger segment | Append-only `.jsonl` files that split the ledger into batches; each segment has a `.sha256` checksum file |
| `outbox` | Local directory staging ledger events not yet pushed to the NAS; **do not delete it casually** |
| `journal` | Local directory recording upload/rename batch state for failure recovery and remote `.temp` cleanup; successful batches leave no journal |
| Local cache | Temporary database and card manifest on your computer; rebuildable, not the source of truth, and does not affect photos or the ledger on the NAS |
| Card manifest | Local `manifest.db` recording card entries that were fully hashed to speed up fast skip; rebuildable after deletion |
| Fast skip | Skips uploaded photos using the local manifest and ledger metadata to avoid re-reading the card |
| `watch` | Command that waits for a camera card: starts, syncs one card, then exits (or keeps looping with `--loop`) |
| udev / systemd | Linux system service mechanisms for auto-triggering on insert and scheduled maintenance; the guide configures them for you |
| Docker | Container runtime; useful for long-running operation on a NAS without installing Python on the NAS itself |
| `verify-card` | Read-only verification command: does not modify the card or NAS ledger and checks file by file whether the card is safely backed up (local caches/logs may be updated) |
| `preview` | Fully offline local preview: scans, classifies, and previews target paths without NAS access and without modifying manifest/ledger/outbox business state (a missing configuration may create a config skeleton, and local locks, logs, and cache-permission anomaly markers may be created or updated) |

---

## Language and documentation

- Chinese is the source of truth; English mirrors live next to the Chinese
  files in `docs/user/` with an `.en.md` suffix, matching Chinese files
  one-to-one (for example `README.en.md` for `README.md`); the documentation
  site provides a language switcher;
- CLI help, status output, desktop notifications, and install scripts support
  English and Simplified Chinese, selectable with `language` or `--lang`;
- program logs are mainly in English for cross-language troubleshooting; a few low-level component/backend error details may remain Chinese or original messages.

---

## Next steps

1. **First time**: start with [`quickstart.en.md`](quickstart.en.md); for
   SSH/SFTP read [`install-nas.en.md`](install-nas.en.md), then open your
   platform guide from the table above; Docker or `backend: local` users can go
   straight to their guide; for `backend: webdav`, install the extra and
   configure it as described in section 4.3 of
   [`configuration.en.md`](configuration.en.md);
2. **Already installed**: finish configuration with the interactive wizard in
   [`quickstart.en.md`](quickstart.en.md), then read
   [`daily-use.en.md`](daily-use.en.md) and
   [`configuration.en.md`](configuration.en.md);
3. **Verify a card before formatting**: see `verify-card` in
   [`ledger-and-recovery.en.md`](ledger-and-recovery.en.md);
4. **Something is wrong**: start with [`troubleshooting.en.md`](troubleshooting.en.md),
   or recheck your platform guide.
