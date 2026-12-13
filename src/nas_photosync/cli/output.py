"""
命令行输出辅助

负责 status 状态输出和 inspect 诊断结果构造。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from nas_photosync.app.runtime import Runtime
from nas_photosync.app.services import identify_card, inspect_card
from nas_photosync.core.i18n import tr


def _ensure_known_host(runtime: Runtime) -> bool:
    """检查 known_hosts"""
    if runtime.ssh_config.check_known_host():
        return True
    print(
        tr(
            "Error: no host key for [%(host)s]:%(port)s in known_hosts.",
            host=runtime.ssh_config.host,
            port=runtime.ssh_config.port,
        )
    )
    print(
        tr(
            "Check the NAS host key and add it to %(path)s",
            path=runtime.ssh_config.known_hosts_path,
        )
    )
    return False


def _print_status(runtime: Runtime) -> None:
    """打印状态"""
    counts = runtime.store.status_counts()
    print(tr("Ledger cache status:"))
    for key in (
        "total",
        "processed",
        "forgotten",
        "present",
        "missing",
        "unknown_presence",
    ):
        print(f"  {key}: {counts.get(key, 0)}")
    print(tr("  Segments: %(n)d", n=len(runtime.store.list_segments())))

    recent = runtime.store.get_recent_photos(10)
    if recent:
        print(tr("Recent records:"))
        for row in recent:
            print(
                "  {event:<10} {time} {tz:<20} {name}".format(
                    event=row["last_event"],
                    time=row["taken_at"] or row["event_ts"],
                    tz=row["tz"] or "-",
                    name=row["name"] or "-",
                )
            )


def _verdict_payload(path: Path, policy: str) -> dict[str, Any]:
    """构造 inspect 的 JSON 片段"""
    verdict = inspect_card(path, policy=policy, use_cache=False)
    card = identify_card(path)
    try:
        usage = shutil.disk_usage(path)
        total_bytes: int | None = usage.total
        free_bytes: int | None = usage.free
    except OSError:
        total_bytes = None
        free_bytes = None
    return {
        "mount_point": str(path),
        "policy": policy,
        "is_camera": verdict.is_camera,
        "reason": verdict.reason,
        "has_dcim": verdict.has_dcim,
        "dcf_dirs": list(verdict.dcf_dirs),
        "media_total": verdict.media_total,
        "jpg_count": verdict.jpg_count,
        "raw_count": verdict.raw_count,
        "raw_fallback": verdict.raw_fallback,
        "exif": (
            {
                "make": verdict.exif.make,
                "model": verdict.exif.model,
                "datetime_original": (
                    verdict.exif.datetime_original.isoformat()
                    if verdict.exif and verdict.exif.datetime_original
                    else None
                ),
            }
            if verdict.exif is not None
            else None
        ),
        "card_id": card.card_id,
        "card_id_source": card.source,
        "card_id_reliable": card.reliable,
        "total_bytes": total_bytes,
        "free_bytes": free_bytes,
    }
