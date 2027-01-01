"""
``inspect`` 命令人类可读输出

负责格式化卷元数据、识别策略判定、媒体统计与 EXIF 摘要；不访问 NAS，
也不改变识别结果或 JSON 负载。
"""

from __future__ import annotations

from typing import Any

from nas_photosync.app.services import VolumeInfo
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr


def _verdict_label(is_camera: bool) -> str:
    """
    把识别结果转换为可翻译的标签

    Args:
        is_camera: 该策略是否把卷识别为相机卡

    Returns:
        已本地化的“接受/拒绝”文案
    """
    return tr("accepted") if is_camera else tr("rejected")


def _metadata_text(value: str | None) -> str:
    """
    格式化可能缺失的卷元数据字段

    Args:
        value: 原始字段值

    Returns:
        控制字符已转义的值；缺失时返回 ``-``
    """
    if not value:
        return "-"
    return escape_control_characters(value)


def _tri_state_text(value: bool | None) -> str:
    """
    格式化三态布尔字段

    Args:
        value: ``True`` / ``False`` / ``None``

    Returns:
        已本地化的“是/否”或缺失占位符 ``-``
    """
    if value is None:
        return "-"
    return tr("yes") if value else tr("no")


def _volume_id_text(info: VolumeInfo) -> str:
    """
    格式化卷标识与类型

    Args:
        info: 卷与设备元数据

    Returns:
        控制字符已转义的标识文本；缺失时返回 ``-``
    """
    if not info.volume_id:
        return "-"
    if info.volume_id_kind:
        return escape_control_characters(f"{info.volume_id} ({info.volume_id_kind})")
    return escape_control_characters(info.volume_id)


def print_inspect_volume(
    info: VolumeInfo,
    verdicts: dict[str, dict[str, Any]],
    *,
    include_videos: bool,
    verbose: bool,
) -> None:
    """
    打印单个候选卷的只读诊断信息

    Args:
        info: 卷与设备元数据
        verdicts: strict / balanced / manual 三种识别策略结果
        include_videos: 视频是否参与识别
        verbose: 是否输出卡片标识、卷标等附加信息
    """
    path = info.mount_point
    strict = verdicts["strict"]
    balanced = verdicts["balanced"]
    manual = verdicts["manual"]
    exif = balanced.get("exif") or {}
    print(
        tr(
            "Volume: %(path)s",
            path=escape_control_characters(str(path)),
        )
    )
    print(
        tr(
            "  Device: %(device)s  Transport: %(transport)s  "
            "Filesystem: %(filesystem)s",
            device=_metadata_text(info.device),
            transport=_metadata_text(info.transport),
            filesystem=_metadata_text(info.filesystem),
        )
    )
    if verbose:
        print(
            tr(
                "  Label: %(label)s  Volume ID: %(volume_id)s",
                label=_metadata_text(info.label),
                volume_id=_volume_id_text(info),
            )
        )
        print(
            tr(
                "  Read-only: %(read_only)s  System disk: %(system_disk)s  "
                "Discovery: %(discovery)s",
                read_only=_tri_state_text(info.read_only),
                system_disk=_tri_state_text(info.system_disk),
                discovery=_metadata_text(info.discovery),
            )
        )
    has_dcim = tr("yes") if balanced["has_dcim"] else tr("no")
    print(tr("  DCIM: %(value)s", value=has_dcim))
    dcf_dirs = ", ".join(
        escape_control_characters(str(name)) for name in balanced["dcf_dirs"]
    )
    print(
        tr(
            "  DCF directories: %(dirs)s",
            dirs=dcf_dirs or "-",
        )
    )
    print(
        tr(
            "  Media files: %(total)d (jpg=%(jpg)d, raw=%(raw)d, "
            "heif=%(heif)d, video=%(video)d)",
            total=balanced["media_total"],
            jpg=balanced["jpg_count"],
            raw=balanced["raw_count"],
            heif=balanced["heif_count"],
            video=balanced["video_count"],
        )
    )
    if balanced["sidecar_count"]:
        print(
            tr(
                "  Sidecar files: %(count)d (not copied)",
                count=balanced["sidecar_count"],
            )
        )
    if not include_videos and balanced["video_count"]:
        print(tr("  Videos: disabled by media.include_videos"))
    print(
        "  EXIF: {make} / {model} / {dt}".format(
            make=escape_control_characters(str(exif.get("make") or "-")),
            model=escape_control_characters(str(exif.get("model") or "-")),
            dt=escape_control_characters(str(exif.get("datetime_original") or "-")),
        )
    )
    print(
        tr(
            "  Verdict: strict=%(strict)s balanced=%(balanced)s manual=%(manual)s",
            strict=_verdict_label(bool(strict["is_camera"])),
            balanced=_verdict_label(bool(balanced["is_camera"])),
            manual=_verdict_label(bool(manual["is_camera"])),
        )
    )
    print(
        tr(
            "  Reason: %(reason)s",
            reason=escape_control_characters(str(balanced["reason"])),
        )
    )
    if verbose:
        print(
            tr(
                "  Card ID: %(card_id)s",
                card_id=escape_control_characters(str(balanced["card_id"] or "-")),
            )
        )
    print()
