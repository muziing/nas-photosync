"""
命令行通用输出辅助

提供跨命令共享的 JSON 输出、主机密钥与状态展示，以及 ``inspect`` 诊断负载
构造；``sync`` / ``preview`` / ``verify-card`` 的输出实现位于对应命令域的
``*_output.py``，本模块保留历史导出路径以便调用方平滑迁移。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from nas_photosync.app.runtime import Runtime
from nas_photosync.app.services import (
    CardIdentity,
    VolumeInfo,
    identify_card,
    inspect_card,
)
from nas_photosync.cli.commands.preview_output import (
    _preview_payload as _preview_payload,
)
from nas_photosync.cli.commands.preview_output import (
    _preview_warning_label as _preview_warning_label,
)
from nas_photosync.cli.commands.preview_output import (
    _print_preview_human as _print_preview_human,
)
from nas_photosync.cli.commands.sync_output import (
    _lock_busy_payload as _lock_busy_payload,
)
from nas_photosync.cli.commands.sync_output import (
    _sync_payload as _sync_payload,
)
from nas_photosync.cli.commands.verify_output import (
    _verify_card_error_payload as _verify_card_error_payload,
)
from nas_photosync.cli.commands.verify_output import (
    _verify_card_payload as _verify_card_payload,
)
from nas_photosync.cli.commands.verify_output import (
    _verify_issue_payload as _verify_issue_payload,
)
from nas_photosync.core.capture import format_utc_offset
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr

# status 输出的固定计数字段；机器可读 schema 依赖该顺序与集合
STATUS_COUNT_KEYS = (
    "total",
    "processed",
    "forgotten",
    "present",
    "missing",
    "unknown_presence",
)


def _print_json(payload: dict[str, Any]) -> None:
    """
    输出稳定的 JSON

    使用 ``ensure_ascii=True``，保证在 Windows 旧控制台或非 UTF-8 管道
    下字节仍然安全；解析后仍能得到原始文本。字段名、配置键和退出码永不
    翻译。

    Args:
        payload: 已构造好的 JSON 对象
    """
    print(json.dumps(payload, ensure_ascii=True, indent=2))


def _host_key_error(runtime: Runtime) -> str:
    """
    构造主机密钥缺失的英文诊断信息

    Args:
        runtime: 已装配的运行时

    Returns:
        英文错误描述，用于 ``status --json`` 的 ``detail``
    """
    ssh_config = runtime.ssh_config
    if ssh_config is None:
        return "target authentication failed"
    return (
        f"no host key for {ssh_config.host}:{ssh_config.port} "
        f"in {ssh_config.known_hosts_path}"
    )


def _status_payload(runtime: Runtime, *, error: str = "") -> dict[str, Any]:
    """
    构造 ``status --json`` 的固定 schema

    Args:
        runtime: 已装配的运行时
        error: 非空时把顶层状态标记为 ``error``

    Returns:
        包含状态、计数、段数量和最近记录的 JSON 对象
    """
    counts = runtime.store.status_counts()
    recent = [
        {
            "event": row["last_event"],
            "time": row["captured_at_utc"] or row["event_ts"],
            "utc_offset": format_utc_offset(int(row["utc_offset_minutes"]))
            if row["utc_offset_minutes"] is not None
            else None,
            "name": row["name"] or None,
        }
        for row in runtime.store.get_recent_photos(10)
    ]
    return {
        "status": "error" if error else "ok",
        "counts": {key: counts.get(key, 0) for key in STATUS_COUNT_KEYS},
        "segments": len(runtime.store.list_segments()),
        "recent": recent,
        "detail": error,
    }


def _ensure_known_host(runtime: Runtime) -> bool:
    """检查 known_hosts"""
    if runtime.backend.check_known_host():
        return True
    ssh_config = runtime.ssh_config
    if ssh_config is not None:
        print(
            tr(
                "Error: no host key for [%(host)s]:%(port)s in known_hosts.",
                host=escape_control_characters(ssh_config.host),
                port=ssh_config.port,
            )
        )
        print(
            tr(
                "Check the NAS host key and add it to %(path)s",
                path=escape_control_characters(str(ssh_config.known_hosts_path)),
            )
        )
    else:
        print(tr("Error: target authentication failed."))
    return False


def _print_status(
    runtime: Runtime,
    *,
    as_json: bool = False,
    error: str = "",
) -> None:
    """
    打印状态

    Args:
        runtime: 已装配的运行时
        as_json: 是否输出机器可读 JSON
        error: 非空时在 JSON 中标记失败原因
    """
    if as_json:
        _print_json(_status_payload(runtime, error=error))
        return

    counts = runtime.store.status_counts()
    print(tr("Ledger cache status:"))
    for key in STATUS_COUNT_KEYS:
        print(f"  {key}: {counts.get(key, 0)}")
    print(tr("  Segments: %(n)d", n=len(runtime.store.list_segments())))

    recent = runtime.store.get_recent_photos(10)
    if recent:
        print(tr("Recent records:"))
        for row in recent:
            print(
                "  {event:<10} {time} {offset:<7} {name}".format(
                    event=escape_control_characters(str(row["last_event"])),
                    time=escape_control_characters(
                        str(row["captured_at_utc"] or row["event_ts"])
                    ),
                    offset=format_utc_offset(int(row["utc_offset_minutes"]))
                    if row["utc_offset_minutes"] is not None
                    else "-",
                    name=escape_control_characters(str(row["name"] or "-")),
                )
            )


def _read_disk_usage(path: Path) -> tuple[int | None, int | None]:
    """
    读取挂载点容量

    Args:
        path: 挂载点路径

    Returns:
        ``(total_bytes, free_bytes)``；读取失败时均为 ``None``
    """
    try:
        usage = shutil.disk_usage(path)
        return usage.total, usage.free
    except OSError:
        return None, None


def _verdict_payload(
    path: Path,
    policy: str,
    *,
    include_videos: bool = True,
    measurement: tuple[CardIdentity, int | None, int | None] | None = None,
) -> dict[str, Any]:
    """
    构造 inspect 的单个策略 JSON 片段

    Args:
        path: 挂载点路径
        policy: 识别策略
        include_videos: 视频是否参与识别
        measurement: 已读取的 ``(card, total_bytes, free_bytes)``；为 ``None`` 时
            现查，供批量构造三种策略时复用

    Returns:
        策略判定与卡片信息 JSON 对象
    """
    verdict = inspect_card(
        path,
        policy=policy,
        use_cache=False,
        include_videos=include_videos,
    )
    if measurement is None:
        card = identify_card(path)
        total_bytes, free_bytes = _read_disk_usage(path)
    else:
        card, total_bytes, free_bytes = measurement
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
        "heif_count": verdict.heif_count,
        "video_count": verdict.video_count,
        "sidecar_count": verdict.sidecar_count,
        "videos_enabled": include_videos,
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


def _inspect_verdicts(
    path: Path,
    *,
    include_videos: bool = True,
) -> dict[str, dict[str, Any]]:
    """
    构造 inspect 的 strict / balanced / manual 三个判定片段

    每个卷只读取一次卡片标识与容量，再复用到三个策略，减少重复外部命令。

    Args:
        path: 挂载点路径
        include_videos: 视频是否参与识别

    Returns:
        以策略名为键的 JSON 对象字典
    """
    card = identify_card(path)
    total_bytes, free_bytes = _read_disk_usage(path)
    measurement = (card, total_bytes, free_bytes)
    return {
        policy: _verdict_payload(
            path,
            policy,
            include_videos=include_videos,
            measurement=measurement,
        )
        for policy in ("strict", "balanced", "manual")
    }


def _volume_payload(info: VolumeInfo) -> dict[str, Any]:
    """
    构造 inspect 的顶层 ``volume`` 对象

    字段缺失统一输出 ``None``，不省略 key；字段名稳定且不翻译。

    Args:
        info: 卷与设备元数据

    Returns:
        固定字段集合的 JSON 对象
    """
    return {
        "discovery": info.discovery,
        "device": info.device,
        "transport": info.transport,
        "filesystem": info.filesystem,
        "label": info.label,
        "volume_id": info.volume_id,
        "volume_id_kind": info.volume_id_kind,
        "read_only": info.read_only,
        "system_disk": info.system_disk,
    }
