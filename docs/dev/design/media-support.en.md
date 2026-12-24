# Media Formats and Recognition Scope

> Document type: Media Support Design
> Status: Implemented
> Last updated: 2026-12-24
> Audience: Maintainers, contributors, developers who need to determine media scope and time sources
>
> Related documentation:
> [`card-detection-design.md`](card-detection-design.en.md) (card recognition and scan boundaries),
> [`ledger-design.md`](ledger-design.en.md) (ledger events and time fields),
> [`upload-safety-design.md`](upload-safety-design.en.md) (large file timeouts and upload security),
> [`../security-hardening.md`](../security-hardening.en.md) (untrusted media input resource limits),
> [`../../user/supported-cards.md`](../../user/supported-cards.en.md) (user-visible recognition rules)

---

## 1. Scope

This tool processes **media files on camera cards** and uploads the original files to a NAS:

- Photos: JPG/JPEG/JPE, common RAW, HEIF/HEIC/HIF (transport-level support).
- Videos: MP4/MOV/M4V/MTS/M2TS within `DCIM`.
- Does not process: mobile/PTP/MTP, professional film formats, HEIF decoding/conversion, RAW processing.

"Transport-level support" means: recognition, hashing, uploading, accounting, auditing; no decoding, thumbnails, HDR tone mapping, or format conversion. Whether videos participate in scanning and recognition is controlled by `media.include_videos` and is enabled by default; when disabled, videos within `DCIM` are neither scanned nor used as evidence for card recognition. User-visible configuration is in [`../../user/configuration.md`](../../user/configuration.en.md).

---

## 2. Photo Formats

### 2.1 JPG

Extensions `.jpg`, `.jpeg`, `.jpe`; time priority EXIF `DateTimeOriginal`, falling back to mtime when missing; file header verification `FF D8 FF`.

### 2.2 RAW

Currently supported extension constants are concentrated in `src/nas_photosync/core/media.py`, covering common RAW formats such as Nikon, Canon, Sony, OM/Olympus, Panasonic, Fujifilm, Pentax/DNG, Samsung, Sigma, Hasselblad, Phase One, Leica, Epson/Mamiya, etc. In timestamp-first RAW mode, EXIF is readable; if unreadable, mtime is fallback. File header verification checks TIFF/vendor container signatures. No RAW decoding, previewing, or conversion is performed. See [`card-detection-design.md`](card-detection-design.en.md) for the RAW EXIF degradation rules at the identification layer.

### 2.3 HEIF/HEIC/HIF

HEIF is the ISO BMFF container format; HEIC typically refers to images encoded with HEVC within a HEIF container; HIF is an extension used by camera manufacturers for HEIF still frames. Common extensions include `.hif`, `.heic`, `.heif`. It is not RAW and is prevalent in mainstream mirrorless cameras post-2020 and the Apple ecosystem; one source of demand for this project is the HEIF option on the Nikon Z50 II.

Decision: Transport-level support. HEIF uses an independent set of extensions and is not merged with JPG; scanning, hashing, uploading, and ledger operations are identical to JPG/RAW; ledger `kind` is `photo`; timestamp-first parsing resolves the Exif item in HEIF `meta/iinf/iloc`; if unreadable, fall back to mtime and log `time_source=mtime`. No decoding, thumbnails, HDR tone mapping, HEIF sequence/depth map processing, or HEIF → JPG conversion is performed.

Card recognition impact: HEIF-only cards cannot rely on traditional EXIF reading paths; under strict policy, they can be accepted based on "DCIM/DCF structure + valid HEIF `ftyp` brand," without enforcing EXIF. Brand verification accepts `ftyp` including `heic`, `heix`, `hevc`, `hevx`, `heim`, `heis`, `mif1`, `msf1`, excluding Canon CR3's `crx `. `inspect` will count `heif_count`.

### 2.4 Untrusted Media Input

Media content on SD cards or in local directories may be corrupted or maliciously constructed. EXIF/HEIF parsing performs only read-only, bounded, safely degradeable reading: EXIF reads only limited header bytes and does not extract thumbnails; HEIF limits the number of Exif items, individual item size, cumulative read budget, and extent boundaries; if damaged, out of bounds, or overlapping, processing stops early and degrades to no EXIF. Specific thresholds and safety controls are detailed in [`../security-hardening.md`](../security-hardening.en.md) SEC-10. Sensitive metadata and exception logs do not output GPS, serial numbers, owners, authors, copyrights, unique identifiers, or third-party exception text; all log output is further escaped by a security formatter to control characters.

---

## 3. Video

### 3.1 Supported Range

By default, `.mp4`, `.mov`, `.m4v`, `.mts`, `.m2ts` are supported, scanning videos only within `DCIM`. The following directories are currently unsupported and reserved for future independent assessment: `PRIVATE/M4ROOT/CLIP` (Sony XAVC), `PRIVATE/AVCHD/BDMV/STREAM`, `MP_ROOT`. Professional/non-camera common formats such as `.avi`, `.mkv`, `.mxf`, `.crm`, `.braw`, `.r3d` are not supported by default. The extension set is fixed in code and offers no user configuration.

### 3.2 File Headers and Time Sources

MP4/MOV/M4V verify the ISO BMFF `ftyp` brand; MTS/M2TS verify 188/192-byte MPEG-TS sync bytes. Invalid file headers do not serve as strict evidence and should not be uploaded by scanners.

Time source order: MP4/MOV/M4V parse the creation time (`moov/mvhd`) in UTC as the absolute capture instant, then the capture-time resolver converts it to local naive time; videos have no EXIF offset or GPS clock source, so they ultimately fall back to the configured default time zone, and their absolute UTC instant is not reinterpreted by time zone inference from other photos. If parsing fails, timestamp is 0, or for MTS/M2TS, fall back to file mtime. Ledger `time_source` uses `container` (MP4/MOV/M4V container creation time), `mtime` (file modification time), or `exif` (photo EXIF time; embedded EXIF in HEIF also records `exif`).

### 3.3 Large Files and Ledger

Upload timeouts are dynamically calculated based on file size; configurations and formulas are detailed in [`upload-safety-design.md`](upload-safety-design.en.md); when a single candidate file exceeds the local cache validity limit, this synchronization automatically switches to direct upload and logs the reason. No real-time progress, transcoding, proxies, or thumbnails are provided. `audit --hash` supports media/time/size filtering to avoid reading all large videos weekly.

Ledger `kind` is an optional field `photo | video`, defaulting to `photo`; `time_source` supports `container`; `name` uses paths relative to the photo root directory. Video and photos share SHA-256 identity, deduplication, and `restore`/`ignore`/`audit` semantics. Multi-machine deployments require simultaneous upgrades; older versions will reject V2 events (including `time_source=container`).

---

## 4. Unknown Files and Auxiliary Files

The card may contain known sidecar files such as XML, THM, LRV, XMP, SRT, CPI, as well as camera auxiliary files like IDX/DAT/BIN. By default, sidecar files are not copied, but `inspect` will count the number of known sidecars, and `sync` will aggregate warnings; they cannot be silently discarded. Auxiliary files such as `.dat`/`.bin` are neither scanned nor warned about. Only DCF directories containing sidecar/auxiliary files are still treated as empty camera cards. If users require sidecar files, the `include_sidecars` configuration can be evaluated in the future; it is disabled by default. Ordinary USB flash drives/non-camera directories remain prohibited, without triggering NAS access, ringing, or notifications.

---

## 5. Explicitly Not Performed

| Items | Reason |
|---|---|
| HEIF decoding/thumbnails/HDR tone mapping | Beyond the scope of card copying + ledger; delegated to photo albums/editors |
| HEIF sequences/depth maps/multi-image containers | Camera still frames are typically single images; complex container parsing is not performed |
| RAW decoding/previews/conversion | Only raw files are saved |
| Sony XAVC/AVCHD/MP_ROOT directories | Current scope extends only to DCIM; independent evaluation will follow |
| Professional video formats (MXF/CRM/ProRes RAW/BRAW/R3D) | Professional DIT scenarios; delegated to specialized tools |
| PTP/MTP directly connected cameras/mobile phones | Only block devices/card readers are supported |
| Video transcoding/proxies/thumbnails | Handed over to post-processing tools |

---

## 6. Acceptance Entry

HEIF and DCIM video on hybrid cards have completed real-device acceptance; pure HEIF-only, pure video-only, and RAW-only cards still await supplementary real-device acceptance, with the gaps summarized in [`../roadmap.md`](../roadmap.en.md). Automated testing covers format identification, file headers, time rollback, scanning, ledger events, and the upload pipeline; test entry points are listed in [`../testing.md`](../testing.en.md), and module locations are detailed in [`../architecture.md`](../architecture.en.md). This document does not maintain test checklists, implementation file inventories, or real-device logs.
