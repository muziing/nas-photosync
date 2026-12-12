"""
存储介质检测测试
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

import nas_photosync.platforms.disk as disk


class TestIsSSD:
    """SSD 检测分支测试"""

    def test_windows_returns_true(self, tmp_path, monkeypatch):
        """Windows 无法检测时保守返回 True"""
        monkeypatch.setattr(disk, "IS_WINDOWS", True)
        assert disk.is_ssd(tmp_path) is True

    def test_findmnt_failure_returns_true(self, tmp_path, monkeypatch):
        """findmnt 失败时假设为 SSD"""
        result = MagicMock()
        result.returncode = 1
        monkeypatch.setattr(disk, "IS_WINDOWS", False)
        monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: result)
        assert disk.is_ssd(tmp_path) is True

    def test_findmnt_missing_returns_true(self, tmp_path, monkeypatch):
        """findmnt 不存在时假设为 SSD"""
        monkeypatch.setattr(disk, "IS_WINDOWS", False)

        def raise_missing(*args, **kwargs):
            raise FileNotFoundError("findmnt")

        monkeypatch.setattr(subprocess, "run", raise_missing)
        assert disk.is_ssd(tmp_path) is True
