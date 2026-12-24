# Photo Directory Layout Design

> Document type: Functional design
> Status: Implemented
> Last updated: 2026-12-24
> Audience: Maintainers, contributors, and developers who need to evaluate target directory behavior
>
> Related documentation:
> [`ledger-design.md`](ledger-design.en.md) (ledger and recovery semantics),
> [`upload-safety-design.md`](upload-safety-design.en.md) (target path, temporary files, and conflicts),
> [`media-support.md`](media-support.en.md) (media scope and time source),
> [`preview-design.md`](preview-design.en.md) (local preview and online dry-run),
> [`../../user/configuration.md`](../../user/configuration.en.md) (configuration fields)

---

## 1. Problems to Be Solved

Early versions placed all photos flat in the root photo directory. As photo counts grew, a single directory could contain tens of thousands or more files, leading to slower file manager/album indexing and directory scanning, difficulties in manual searching and migration, and issues where certain file systems or NAS applications are sensitive to the number of files per directory. This design introduces an optional monthly directory layout while retaining the original flat behavior as the default.

---

## 2. Configuring the Model Boundary

The layout field is `photos.layout`, with values `flat` / `monthly`, defaulting to `flat`; root photo fields are documented in the user configuration guide. Invalid layouts revert to flat and log a warning; empty root paths revert to defaults and log a warning. Complete field specifications, default values, and migration mappings are governed by [`../../user/configuration.md`](../../user/configuration.en.md).

---

## 3. Path Rules

flat:

```text
<photo root>/YYYYMMDD_HHMMSS_mmm_original name.ext
```

monthly:

```text
<photo root>/YYYY-MM/YYYYMMDD_HHMMSS_mmm_original name.ext
```

Directory names are fixed as `YYYY-MM`; custom templates are currently unavailable; filename formats remain unchanged; target directories are created as needed, and if creation fails, the corresponding file upload fails with an error logged.

---

## 4. Time Source

Months must use the media's **local capture/creation time**: EXIF `DateTimeOriginal` for JPG/RAW, embedded EXIF for HEIF, and container time for MP4/MOV/M4V; if missing or unreadable, fall back to file mtime. The capture-time resolver determines the UTC offset from explicit EXIF offset, GPS clock difference, optional Timezone Finder, adjacent same-camera session, and the configured default time zone to produce `captured_local`; video container time is absolute UTC and is not reinterpreted by time zone inference from other photos. Monthly directories only use local year/month. Time sources and format ranges are detailed in [`media-support.md`](media-support.en.md).

Do not use UTC `captured_at_utc` from the ledger. For example, `2026-01-01 00:30 +08:00` must be placed in `2026-01`, not its UTC counterpart `2025-12`. The directory month and filename prefix come from the same local media time to avoid inconsistency.

---

## 5. Ledger Semantics

A ledger event `name` is a POSIX relative path relative to the photo root; the monthly example is `2026-12/20261201_171230_000_DSC_1607.JPG`. `name` in old tiled events remains valid; no ledger migration or schema upgrade is needed; the location table allows the same hash to record both old tiled locations and new monthly locations simultaneously; upload decisions still depend only on content hash and Status, not on path. `reconcile`, `audit`, `ledger import --from-nas` and `audit --hash --adopt` must process relative paths recursively.

---

## 6. Uploads and Conflicts

Create the monthly directory containing the final file before uploading; temporary files remain in the first layer under the photo root `.temp` and do not follow the monthly subdirectory; filenames are based on the canonical final basename and, when host_id is configured, have a host/run identifier prefix for isolation; the journal records both the final relative path and the temporary filename, allowing precise cleanup after interruption. Final name conflict rules remain unchanged: use hashed suffix candidate names within the same monthly directory; conflict reuse checks must use full remote paths, not just relative names. See [`upload-safety-design.md`](upload-safety-design.en.md) for full non-overwrite and recovery semantics.

---

## 7. Reconciliation and Audit

Recursively scan `list_files()` and `hash_files()` but skip `.temp`; update present using relative paths with `reconcile`; compare known locations with NAS current status by relative path with `audit --hash`; generate adopted events with relative paths with `audit --hash --adopt`; when re-uploading after `restore`, use the current configuration layout without forcing a return to old paths.

---

## 8. Old Files, Layout Switching, and Migration Boundaries

Design decision: Directory layout is an upload-time path policy, not the overall organization state of the photo library. This project does not provide tools for migrating or rearranging existing layouts (including automated migration or one-off scripts).

- `photos.layout` only affects future upload target paths.
- flat and monthly can coexist long-term and are supported normal states.
- Switching layouts only affects future uploads and will not move, delete, or rewrite existing files.
- If users wish to keep their photo library in a unified layout, they should select a layout upon first use based on expected photo volume and album software habits, and avoid frequent switching.
- Do not simulate migration by manually moving NAS files: name in the ledger and the location table are historical location records; manual moves will not update them, and reconciliation/audit will report missing or unknown.

Reasons for not providing migration: The ledger is append-only and currently lacks move/location invalidation semantics; it cannot rewrite the name of pushed segments, and the location table will not delete old locations; adding move events requires schema-compatible design; the destination backend lacks a secure "non-overwrite move" primitive; large-library bulk moves require recoverable journals, backups, and conflict handling; bulk renames affect album apps, shared links, hooks, and external indexes at costs beyond this tool's scope; coexistence does not affect the correctness of sync, deduplication, reconciliation, audit, recovery, or verification. If this decision is reassessed in the future, semantic changes to ledger locations, backend secure move primitives, recoverable migration processes, and backup/conflict strategies must be completed first, before updating this document and user documentation.

---

## 9. `--dry-run` and `preview`

`preview` is a completely offline local preview: it shares capture-time offset resolution, media time fallback, renaming, and destination path calculation with `sync --dry-run`, but reads only the local cache/listing, without accessing the NAS, building the destination backend, playing sounds/notifications, or triggering hooks. `sync/watch --dry-run` is an online read-only dry run: it reads the latest NAS ledger and checks target writability, but does not hash, upload, or write listings, nor does it write to the NAS. Both output previews only for candidate new photos. `preview` relies solely on existing local state; when cache/listing is missing or corrupted, it previews all candidates and issues warnings. See [`preview-design.md`](preview-design.en.md) for full semantics.

---

## 10. Key Invariants and Validation Entry Points

Key invariants that must be maintained when modifying layout logic: flat's default behavior remains consistent with previous versions; monthly generates `YYYY-MM/...`; at the start of each month, files are grouped by month according to local time, avoiding incorrect UTC-based month assignments; if media time is missing, grouping is done by mtime; same-month, same-name conflicts do not overwrite existing files; repeated card insertion triggers no retransmission, nor does deletion; reconciliation/audit/import correctly handle relative paths; `.temp` does not enter reconciliation, audit, or import results; temporary files from interrupted monthly layouts can be cleaned up; normal reconciliation occurs when old flat files coexist with monthly directories; preview and online dry-run share path rules.

Automated tests and real-device workflows cover these invariants; test entry points are listed in [`../testing.md`](../testing.en.md), and real-device acceptance is covered in [`../test-plans/`](../test-plans/README.en.md). This document does not maintain regression checklists or test counts.
