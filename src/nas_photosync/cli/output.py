"""
命令行输出辅助

负责 status 状态输出、sync 的机器可读输出和 inspect 诊断结果构造。
"""

from __future__ import annotations

import json
import posixpath
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Any

from nas_photosync.app.runtime import Runtime
from nas_photosync.app.services import (
    CardIdentity,
    VolumeInfo,
    identify_card,
    inspect_card,
)
from nas_photosync.core.capture import format_utc_offset
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr
from nas_photosync.core.preview import (
    PREVIEW_DEFAULT_LIMIT,
    PREVIEW_WARNING_CACHE_MISSING,
    PREVIEW_WARNING_CACHE_UNREADABLE,
    PREVIEW_WARNING_ITEM_FAILED,
    PREVIEW_WARNING_MANIFEST_MISSING,
    PREVIEW_WARNING_MANIFEST_UNINITIALIZED,
    PREVIEW_WARNING_MANIFEST_UNREADABLE,
    PreviewResult,
    PreviewStatus,
)
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.core.verify import (
    CardVerifyResult,
    FileVerdict,
    VerifyMode,
    VerifyVerdict,
)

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


def _sync_payload(result: SyncResult) -> dict[str, Any]:
    """
    构造 ``sync --json`` 的固定 schema

    Args:
        result: 同步结果

    Returns:
        包含状态、计数、挂载点、详情和退出码的 JSON 对象
    """
    return {
        "status": result.status.value,
        "uploaded": result.uploaded,
        "failed": result.failed,
        "verified": result.verified,
        "size_only": result.size_only,
        "mount_point": str(result.mount_point) if result.mount_point else None,
        "detail": result.detail,
        "exit_code": result.exit_code,
    }


def _lock_busy_payload(
    *,
    mount_point: Path | None,
    detail: str,
    exit_code: int,
) -> dict[str, Any]:
    """
    构造锁冲突时的 ``sync --json`` 输出

    锁冲突发生在流水线启动之前，没有 ``SyncResult``，但要保持与正常结果
    相同的字段集合，方便脚本统一处理。

    Args:
        mount_point: 本次请求的挂载点；未知时为 ``None``
        detail: 英文诊断信息
        exit_code: 进程退出码（udev 模式为 0，手动模式为 1）

    Returns:
        与 :func:`_sync_payload` 字段一致的 JSON 对象
    """
    return {
        "status": SyncStatus.LOCK_BUSY.value,
        "uploaded": 0,
        "failed": 0,
        "verified": 0,
        "size_only": 0,
        "mount_point": str(mount_point) if mount_point else None,
        "detail": detail,
        "exit_code": exit_code,
    }


def _verify_issue_payload(item: FileVerdict) -> dict[str, Any]:
    """
    把单个核验问题转换为 JSON 对象

    Args:
        item: 文件判定结果

    Returns:
        稳定的 JSON 字段集合
    """
    return {
        "path": item.relpath,
        "size": item.size,
        "kind": item.kind,
        "state": item.state.value,
        "hash": item.content_hash,
        "ledger_state": item.ledger_state,
        "ledger_event": item.ledger_event,
        "nas_names": list(item.nas_names),
        "detail": item.detail,
    }


def _verify_card_payload(result: CardVerifyResult) -> dict[str, Any]:
    """
    构造 ``verify-card --json`` 的固定 schema

    Args:
        result: 核验结果

    Returns:
        机器可读 JSON 对象
    """
    return {
        "schema_version": 1,
        "status": result.verdict.value,
        "exit_code": result.exit_code,
        "mode": result.mode.value,
        "mount_point": str(result.mount_point) if result.mount_point else None,
        "card_id": result.card_id,
        "identity_source": result.identity_source,
        "card_reliable": result.card_reliable,
        "remote_checked": result.remote_checked,
        "offline": result.offline,
        "strict_ignored": result.strict_ignored,
        "counts": asdict(result.counts),
        "media": asdict(result.media),
        "remote": asdict(result.remote),
        "manifest": asdict(result.manifest),
        "sidecars": {
            "total": result.sidecars.total,
            "extensions": dict(sorted(result.sidecars.extensions.items())),
        },
        "outbox_pending": result.outbox_pending,
        "warnings": list(result.warnings),
        "issues": [_verify_issue_payload(item) for item in result.issues],
        "detail": result.detail,
    }


def _verify_card_error_payload(
    *,
    exit_code: int,
    detail: str,
    mount_point: Path | None = None,
    mode: VerifyMode = VerifyMode.FULL,
    offline: bool = False,
    strict_ignored: bool = False,
) -> dict[str, Any]:
    """
    构造 ``verify-card --json`` 在无法开始核验时的输出

    Args:
        exit_code: 进程退出码
        detail: 英文错误说明
        mount_point: 已解析的挂载点；未知时为 ``None``
        mode: 请求的核验模式
        offline: 是否请求离线模式
        strict_ignored: 是否请求严格 ignored 模式

    Returns:
        与正常结果相同字段集合的 JSON 对象
    """
    result = CardVerifyResult(
        verdict=VerifyVerdict.ERROR,
        mode=mode,
        mount_point=mount_point,
        card_id=None,
        identity_source="unknown",
        card_reliable=False,
        remote_checked=False,
        offline=offline,
        strict_ignored=strict_ignored,
        detail=detail,
    )
    payload = _verify_card_payload(result)
    payload["exit_code"] = exit_code
    return payload


def _preview_warning_label(code: str) -> str:
    """
    把稳定 warning code 映射为本地化文案

    Args:
        code: 稳定英文 warning code

    Returns:
        已本地化的 warning 说明；未知 code 原样返回
    """
    if code == PREVIEW_WARNING_CACHE_MISSING:
        return tr("Local ledger cache not found; treating all photos as candidates")
    if code == PREVIEW_WARNING_CACHE_UNREADABLE:
        return tr("Local ledger cache is unreadable; treating all photos as candidates")
    if code == PREVIEW_WARNING_MANIFEST_MISSING:
        return tr("Local card manifest not found; fast skip is degraded")
    if code == PREVIEW_WARNING_MANIFEST_UNREADABLE:
        return tr("Local card manifest is unreadable; fast skip is degraded")
    if code == PREVIEW_WARNING_MANIFEST_UNINITIALIZED:
        return tr("Card manifest is not initialized; all photos are candidates")
    if code == PREVIEW_WARNING_ITEM_FAILED:
        return tr("Some candidates could not be previewed due to path errors")
    return code


def _preview_payload(
    result: PreviewResult,
    *,
    exit_code: int | None = None,
) -> dict[str, Any]:
    """
    构造 ``preview --json`` 的稳定 schema

    Args:
        result: 预览结果
        exit_code: 覆盖退出码；为 ``None`` 时使用结果自身退出码

    Returns:
        机器可读 JSON 对象
    """
    return {
        "schema_version": 1,
        "status": result.status.value,
        "exit_code": result.exit_code if exit_code is None else exit_code,
        "mount_point": str(result.mount_point) if result.mount_point else None,
        "card_id": result.card_id,
        "card_identity_source": result.card_identity_source,
        "card_reliable": result.card_reliable,
        "offline": True,
        "layout": result.layout,
        "local_state": {
            "cache_available": result.cache_available,
            "processed_hashes": result.processed_hashes,
            "manifest_available": result.manifest_available,
            "manifest_initialized": result.manifest_initialized,
        },
        "counts": {
            "total": result.total,
            "trusted": result.trusted,
            "candidate": result.candidate_count,
            "l0": result.l0,
            "l1": result.l1,
        },
        "classification": {"reasons": dict(sorted(result.classification_reasons))},
        "candidates": [
            {
                "source": str(item.source),
                "target": item.target,
                "size": item.size,
            }
            for item in result.candidates
        ],
        "warnings": list(result.warnings),
        "detail": result.detail,
    }


def _print_preview_human(
    result: PreviewResult,
    *,
    limit: int = PREVIEW_DEFAULT_LIMIT,
    verbose: bool = False,
) -> None:
    """
    打印本地预览的人类可读输出

    Args:
        result: 预览结果
        limit: 最多逐条展示的候选数量；``0`` 表示只显示汇总
        verbose: 是否输出按键排序的分类原因诊断统计
    """
    if result.mount_point is not None:
        print(
            tr(
                "Mount point: %(path)s",
                path=escape_control_characters(str(result.mount_point)),
            )
        )
    if result.status in {
        PreviewStatus.NOT_CAMERA_CARD,
        PreviewStatus.MOUNT_NOT_FOUND,
        PreviewStatus.ERROR,
    }:
        detail = result.detail or result.status.value
        print(tr("Error: %(error)s", error=escape_control_characters(detail)))
        return
    if result.card_id:
        print(
            tr(
                "Card ID: %(card_id)s",
                card_id=escape_control_characters(result.card_id),
            )
        )
    if result.status is PreviewStatus.NO_PHOTOS:
        print(tr("No photos on the SD card"))
        return

    manifest_state = tr("available") if result.manifest_available else tr("unavailable")
    print(
        tr(
            "Offline preview: using local cache only "
            "(processed=%(processed)d, manifest=%(manifest)s)",
            processed=result.processed_hashes,
            manifest=manifest_state,
        )
    )
    print(
        tr(
            "Fast-skip classification: total=%(total)d, trusted=%(trusted)d "
            "(L0=%(l0)d, L1=%(l1)d), candidate=%(candidate)d",
            total=result.total,
            trusted=result.trusted,
            l0=result.l0,
            l1=result.l1,
            candidate=result.candidate_count,
        )
    )
    if verbose:
        reasons = ", ".join(
            f"{code}={count}" for code, count in sorted(result.classification_reasons)
        )
        print(
            tr(
                "Classification reasons: %(reasons)s",
                reasons=escape_control_characters(reasons or "-"),
            )
        )
    for warning in result.warnings:
        print(
            tr(
                "Warning: %(warning)s",
                warning=escape_control_characters(_preview_warning_label(warning)),
            )
        )

    directories: dict[str, int] = {}
    shown = 0
    for item in result.candidates:
        relative = item.relative_path or item.target
        directory = posixpath.dirname(relative) or "."
        directories[directory] = directories.get(directory, 0) + 1
        if shown < limit:
            print(
                f"{escape_control_characters(str(item.source))} -> "
                f"{escape_control_characters(item.target)}"
            )
            shown += 1
    if result.candidate_count > shown:
        print(
            tr(
                "... and %(n)d more candidate(s) not shown",
                n=result.candidate_count - shown,
            )
        )
    if result.candidate_count == 0:
        print(tr("No new photos to preview"))
        return
    summary = ", ".join(
        f"{escape_control_characters(name)}: {count}"
        for name, count in sorted(directories.items())
    )
    print(tr("Target directories: %(summary)s", summary=summary or "-"))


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
