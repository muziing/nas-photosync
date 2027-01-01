# Which Devices Are Recognized

> Document type: Usage guide
> Status: Current
> Platforms: Linux / Windows
> Last updated: 2027-01-01

NAS PhotoSync does not depend on a card reader model; it decides whether a card
is a camera card from its content. This page describes the detection rules, the
devices that are accepted or rejected, and how to investigate with `inspect`.

The complete rules and implementation details are in
[`../dev/design/card-detection-design.md`](../dev/design/card-detection-design.en.md)
(Chinese).

---

## 1. Detection pipeline

Detection has four layers:

1. `DCIM` exists at the mount point root;
2. a DCF directory exists under `DCIM` (three digits followed by five
   letters/digits/underscores, for example `100NIKON`);
3. JPG/RAW/HEIF or DCIM video files exist in that DCF directory;
4. strict mode requires readable camera EXIF, or a valid HEIF/video container
   header.

Detection only reads the card; it never modifies files and never contacts the
NAS.

---

## 2. Three detection strategies

| Strategy | Used by | Requirement |
|---|---|---|
| `strict` | udev auto-trigger; automatic enumeration in `sync`/`preview` without a device | DCF media plus complete camera EXIF, or a valid HEIF/video header; RAW may downgrade |
| `balanced` | `watch` automatic enumeration; explicit `DEVICE` in `sync`/`preview` | DCF media is enough; empty camera cards with only DCF directories are allowed |
| `manual` | Explicit `--mount-point`; `watch` / `watch --loop` when `source.mount_point` is configured | `DCIM` alone is enough (including an empty `DCIM` with no DCF directories) |

When `source.mount_point` is configured, automatic discovery is skipped:
`sync` / `preview` validate with their default `strict` policy, while `watch` /
`watch --loop` use `manual`.

`inspect` reports the result of all three strategies, which makes it easy to see
why a card was not recognized; its exit code is based on `balanced` (0 when at
least one volume is recognized by `balanced`, 1 when not), so `manual` may be
true while the command still exits 1.

---

## 3. Recognized devices

- camera cards in built-in mmc/SD card readers;
- camera cards in any USB card reader;
- camera cards that follow the DCF layout and contain JPG/RAW/HEIF;
- cards with MP4/MOV/M4V/MTS/M2TS inside `DCIM`, including video-only cards;
- empty camera cards with only DCF subdirectories (`balanced` / `manual`);
- readers mounted as disks, including some that Windows reports as fixed disks
  (supported by design; specify the drive letter explicitly when necessary;
  such hardware remains on the real-hardware acceptance list).

Supported media extensions:

| Type | Extensions |
|---|---|
| JPG | `.jpg`, `.jpeg`, `.jpe` |
| RAW | `.nef`, `.nrw`, `.cr2`, `.cr3`, `.crw`, `.arw`, `.srf`, `.sr2`, `.orf`, `.rw2`, `.raw`, `.raf`, `.pef`, `.dng`, `.srw`, `.x3f`, `.3fr`, `.fff`, `.iiq`, `.mrw`, `.rwl`, `.erf`, `.mef`, `.mos`, `.kdc`, `.dcr`, `.bay` |
| HEIF | `.hif`, `.heic`, `.heif` |
| Video (DCIM only) | `.mp4`, `.mov`, `.m4v`, `.mts`, `.m2ts` |

Auxiliary/sidecar files that cameras write into DCF directories (`.dat`, `.bin`,
`.log`, `.mrk`, `.idx`, `.db`, plus `.lrv`, `.xml`, `.thm`, `.srt`, `.cpi`,
`.mpl`, `.xmp`, `.smi`, `.prv`, `.trv`, `.mpf`) do not cause an empty card to be
rejected. Sidecars are not copied by default, but `inspect`/`sync` count and
warn about them.

---

## 4. Devices that are not recognized

- ordinary USB drives (no `DCIM`, or no DCF directory under `DCIM`);
- ordinary USB drives with an empty `DCIM` only (no DCF directories): `strict` / `balanced` reject them, while an explicit `--mount-point` under `manual` accepts them;
- drives whose DCF directory holds only non-media files such as `notes.txt`;
- external hard disks, network drives and system disks;
- non-DCF directories such as the `DCIM/Camera` folder of a phone;
- the PTP/MTP camera protocols;
- cards that only contain `PRIVATE/M4ROOT/CLIP`, AVCHD or `MP_ROOT` video
  directories (only video inside `DCIM` is supported today);
- TIFF, PNG, AVIF and other non-JPG/RAW/HEIF photo formats.

In udev mode an ordinary USB drive may still start the service once, but strict
detection rejects it: it exits silently, plays no chime and never contacts the
NAS. With `install-udev --automount`, an ordinary USB drive is first mounted
read-only by the service, then automatically unmounted when the service exits
after rejecting it.

---

## 5. Empty cards and cards with only auxiliary files

- a card with DCF subdirectories but no photos at all: `balanced` / `manual`
  treat it as a camera card, enter the sync flow and report "no photos";
- an empty `DCIM` with no DCF subdirectories: only `manual` treats it as a camera
  card; `strict` / `balanced` reject it;
- a DCF directory holding only camera auxiliary files (`.dat`, ...): also
  accepted;
- a DCF directory containing unknown files (for example `notes.txt`): `balanced`
  no longer treats the empty directory as a camera card, to avoid mistaking an
  ordinary USB drive for one.

---

## 6. RAW support status

- mixed JPG + NEF/CR3 and similar RAW cards have been verified and upload
  correctly;
- real RAW-only cards are still pending real-hardware acceptance;
- when strict detection cannot read RAW EXIF, it validates the file header and
  downgrades to `balanced`;
- HEIF/HEIC/HIF transfer-level sync is supported, without decoding or format
  conversion;
- MP4/MOV/M4V/MTS/M2TS inside `DCIM` are supported; MTS/M2TS time falls back to
  file mtime;
- a mixed JPG/video/HEIF card has been verified on a Nikon Z50 II; pure
  HEIF-only and video-only cards are still pending real-hardware acceptance;
- RAW and video share L0/L1 fast skip with other supported media; new or
  first-seen files still go through the full SHA-256.

---

## 7. Investigating with `inspect`

Use the read-only `nasphotosync inspect` command to diagnose detection without
contacting the NAS; see sections 4 and 12 of
[`commands.en.md`](commands.en.md) for options, output fields and exit codes.
Human-readable output shows the `strict` / `balanced` / `manual` verdicts and
the `balanced` rejection reason; `--verbose` additionally shows the card
identity, label, volume ID, read-only state, system-disk status, and discovery
source (device, transport, and filesystem are shown by default) but does not
expand the `strict` / `manual` reasons; use `--json` for the complete rejection
reasons of all three strategies. When automatic enumeration misses a card
(including readers reported as fixed disks), passing the mount point or drive
letter explicitly checks it with the `manual` strategy; the exit code still
follows `balanced`, so it returns 1 when `manual` is true but `balanced` is
false. If volume metadata lookup fails, it only shows `-` and does not affect
detection results or exit codes.

---

## 8. Multi-card limits

The current version supports a single card only:

- with several cards inserted at once under udev, a running job makes new ones
  skip;
- `watch` processes only the first by path order and logs and ignores the rest;
- there is no multi-card queue or concurrency; do not rely on one being added.

---

**Related**: [User guide](README.en.md) · [Command reference](commands.en.md) · [Configuration](configuration.en.md) · [Troubleshooting](troubleshooting.en.md)
