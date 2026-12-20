"""
同步结果模块测试
"""

from __future__ import annotations

from pathlib import Path

import pytest

from nas_photosync.core.results import SyncResult, SyncStatus


class TestSyncStatus:
    """状态枚举测试"""

    def test_status_values(self):
        """枚举值与字符串一一对应"""
        assert SyncStatus.SUCCESS.value == "success"
        assert SyncStatus.NO_PHOTOS.value == "no_photos"
        assert SyncStatus.NOT_CAMERA_CARD.value == "not_camera_card"
        assert SyncStatus.MOUNT_NOT_FOUND.value == "mount_not_found"
        assert SyncStatus.NAS_UNREACHABLE.value == "nas_unreachable"
        assert SyncStatus.HOST_KEY_MISSING.value == "host_key_missing"
        assert SyncStatus.TARGET_UNSUPPORTED.value == "target_unsupported"
        assert SyncStatus.UPLOAD_FAILED.value == "upload_failed"
        assert SyncStatus.ERROR.value == "error"


class TestSyncResult:
    """结果对象测试"""

    def test_defaults(self):
        """未指定的字段使用安全默认值"""
        result = SyncResult(status=SyncStatus.SUCCESS)
        assert result.uploaded == 0
        assert result.failed == 0
        assert result.message == ""
        assert result.mount_point is None
        assert result.ejected is False

    @pytest.mark.parametrize(
        "status",
        [SyncStatus.SUCCESS, SyncStatus.NO_PHOTOS],
    )
    def test_success_statuses_exit_zero(self, status):
        """成功与空卡状态返回退出码 0"""
        assert SyncResult(status=status).exit_code == 0
        assert SyncResult(status=status).ok is True

    @pytest.mark.parametrize(
        "status",
        [
            SyncStatus.NOT_CAMERA_CARD,
            SyncStatus.MOUNT_NOT_FOUND,
            SyncStatus.NAS_UNREACHABLE,
            SyncStatus.HOST_KEY_MISSING,
            SyncStatus.TARGET_UNSUPPORTED,
            SyncStatus.UPLOAD_FAILED,
            SyncStatus.ERROR,
        ],
    )
    def test_failure_statuses_exit_one(self, status):
        """失败状态返回退出码 1"""
        assert SyncResult(status=status).exit_code == 1
        assert SyncResult(status=status).ok is False

    def test_mount_point_and_counts(self):
        """挂载点与计数被正确保存"""
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=3,
            failed=2,
            message="上传失败 2 张照片",
            mount_point=Path("/media/user/SD_CARD"),
        )
        assert result.uploaded == 3
        assert result.failed == 2
        assert result.mount_point == Path("/media/user/SD_CARD")

    def test_ejected_is_internal_and_keeps_exit_code(self):
        """ejected 字段不影响成功/失败退出码"""
        assert SyncResult(status=SyncStatus.SUCCESS, ejected=True).exit_code == 0
        assert SyncResult(status=SyncStatus.ERROR, ejected=True).exit_code == 1
