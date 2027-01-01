"""
``sync`` 命令机器可读输出

负责构造 ``sync --json`` 的固定 schema，包括正常结果与锁冲突占位结果。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from nas_photosync.core.results import SyncResult, SyncStatus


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
