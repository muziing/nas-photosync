"""
``preview`` 命令输出

负责把本地预览结果转换为稳定 JSON 负载与人类可读文本；稳定字段名、状态
值不翻译，warning code 映射为当前语言说明。
"""

from __future__ import annotations

import posixpath
from typing import Any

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
