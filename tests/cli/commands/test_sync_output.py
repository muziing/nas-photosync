"""sync 命令机器可读输出测试"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.cli.commands.sync_output import _lock_busy_payload, _sync_payload
from nas_photosync.core.results import SyncResult, SyncStatus


def test_sync_payload_fields() -> None:
    """正常同步结果输出固定字段集合"""
    result = SyncResult(
        status=SyncStatus.SUCCESS,
        uploaded=2,
        mount_point=Path("/media/card"),
    )
    payload = _sync_payload(result)
    assert payload["status"] == "success"
    assert payload["uploaded"] == 2
    assert payload["mount_point"] == str(Path("/media/card"))


def test_lock_busy_payload_matches_sync_schema() -> None:
    """锁冲突占位结果与正常结果字段一致"""
    payload = _lock_busy_payload(
        mount_point=None,
        detail="busy",
        exit_code=1,
    )
    normal = _sync_payload(SyncResult(status=SyncStatus.LOCK_BUSY))
    assert set(payload) == set(normal)
    assert payload["status"] == "lock_busy"
    assert payload["mount_point"] is None
    assert payload["exit_code"] == 1
