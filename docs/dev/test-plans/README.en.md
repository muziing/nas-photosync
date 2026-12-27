# Real-Device Acceptance Test Plan

> Document type: Real-Device Acceptance Entry
> Status: Current
> Last updated: 2026-12-27
> Audience: Maintainers who need to perform or reproduce real-device acceptance

This directory is the sole authoritative source for real-device acceptance steps and results. Design documents retain only boundary summaries and link here; roadmaps track only outstanding gaps. Each plan record documents reproducible steps, environment, isolation constraints, current result summaries, and uncovered items, but does not record specific unit test counts or coverage figures. See [`../testing.md`](../testing.en.md) for testing layers, stubs, and automated test entry points.

| Plans | Scope | Status |
|---|---|---|
| [`windows-test-plan.md`](windows-test-plan.en.md) | Windows `watch` regression: drive letter recognition, lifecycle, ledger, sound, and notifications | Executed (R-06 fixed-drive card reader BLOCKED) |
| [`nas-docker-test-plan.md`](nas-docker-test-plan.en.md) | NAS Docker deployment: images, permissions, deduplication, resident loop, and hot-swapping | Executed (fnOS) |
| [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.en.md) | fnOS native WebDAV: upload, verification, no-overwrite, ledger, audit, and security failures | Executed (a few conditional uncovered items automatically covered by fake automation) |
| [`functional-smoke-test-plan.md`](functional-smoke-test-plan.en.md) | Cross-platform feature smoke script (Linux / Windows): three-backend sync/ledger/negative audit/recovery/conflict, mixed media, error paths, and platform-specific checks | Current (CI automatically runs Linux local functional smoke; rerun three backends as needed) |

---

## When to rerun which plan

| Change or scenario | Plan to rerun | Description |
|---|---|---|
| Sync pipeline, fast skip, ledger, upload/verification, configuration, CLI | [`functional-smoke-test-plan.md`](functional-smoke-test-plan.en.md) | Run the default offline `local` first; run the three backends with isolated NAS directories using `local,sftp,webdav` |
| Windows platform branches, encoding/standard streams, notifications, PowerShell scripts, Windows configuration templates | [`windows-test-plan.md`](windows-test-plan.en.md) | First complete Windows CI and local static checks, then perform relevant R items and functional smoke tests on actual devices |
| WebDAV protocol, authentication/TLS, upload/no overwrite, client import/adoption | [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.en.md) | When no actual device is available, use `tests/target/webdav_fake.py` for automated coverage; do not pass smoke tests on actual devices without this |
| `Dockerfile`, Compose examples, image mounting or permission models | [`nas-docker-test-plan.md`](nas-docker-test-plan.en.md) | Run image content checks, Compose configuration checks, and related asset tests concurrently |
| Linux card recognition, udev, automount/unmount, real card readers | [`../design/card-detection-design.md`](../design/card-detection-design.en.md) and [`functional-smoke-test-plan.md`](functional-smoke-test-plan.en.md) | Requires a real card reader/headless environment; for issues involving `sudo`, system mounting, or udev changes, explain risks and obtain authorization beforehand |
| Security hardening boundaries, permissions, or changes in denial behavior | Verification requirements corresponding to `design/*-design.md` and [`../security-hardening.md`](../security-hardening.en.md) | First confirm the boundaries applicable to SEC items, then supplement automation and necessary retesting on actual devices |
| Before release | [`../release.md`](../release.en.md) §3 and plans related to the table above | Run full automated access control first; document uncovered hardware/environment gaps in Section 4 of [`../roadmap.md`](../roadmap.en.md) |

Unfinished hardware/environment gaps and their priorities are listed in [`../roadmap.md`](../roadmap.en.md) Section 4. When new or changed acceptance results occur, write back the corresponding plan and update the status table of [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) (GitHub repository file); other documents are only linked to, without copying acceptance logs.
