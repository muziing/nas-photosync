"""SD 卡标识测试"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.source.cardid as cardid
from nas_photosync.source.cardid import (
    CardIdentity,
    _read_total_bytes,
    _run_command,
    identify_card,
)


class TestIdentifyCard:
    """identify_card 行为测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 Linux 分支；Windows 用例在测试内覆盖"""
        monkeypatch.setattr("nas_photosync.source.cardid.IS_WINDOWS", False)

    def test_missing_mount_point_is_unreliable(self, tmp_path):
        """挂载点不存在时返回不可靠标识"""
        card = identify_card(tmp_path / "missing")
        assert card == CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
        )

    def test_linux_uuid_success(self, tmp_path):
        """Linux 优先使用 findmnt UUID"""
        mount = tmp_path / "sd"
        mount.mkdir()

        def fake_run(command, timeout=5.0):
            if command[1:3] == ["-n", "-o"] and command[3] == "UUID":
                return "ABCD-1234"
            if command[1:3] == ["-n", "-o"] and command[3] == "LABEL":
                return "SD_CARD"
            return None

        usage = MagicMock(total=128 * 1024**3)
        with (
            patch("nas_photosync.source.cardid._run_command", side_effect=fake_run),
            patch("nas_photosync.source.cardid.shutil.disk_usage", return_value=usage),
        ):
            card = identify_card(mount)

        assert card.card_id == "linux-uuid:ABCD-1234"
        assert card.source == "linux_uuid"
        assert card.reliable is True
        assert card.label == "SD_CARD"
        assert card.total_bytes == 128 * 1024**3

    def test_linux_blkid_fallback(self, tmp_path):
        """findmnt 没有 UUID 时回退到 blkid"""
        mount = tmp_path / "sd"
        mount.mkdir()

        def fake_run(command, timeout=5.0):
            if command[3:4] == ["UUID"]:
                return "-"
            if command[3:4] == ["SOURCE"]:
                return "/dev/sda1"
            if command[:2] == ["blkid", "-s"]:
                return "ABCD-1234"
            if command[3:4] == ["LABEL"]:
                return "-"
            return None

        usage = MagicMock(total=64 * 1024**3)
        with (
            patch("nas_photosync.source.cardid._run_command", side_effect=fake_run),
            patch("nas_photosync.source.cardid.shutil.disk_usage", return_value=usage),
        ):
            card = identify_card(mount)

        assert card.card_id == "linux-uuid:ABCD-1234"
        assert card.reliable is True
        assert card.label is None

    def test_linux_failure_is_unreliable(self, tmp_path):
        """无法读取 UUID 时返回不可靠标识"""
        mount = tmp_path / "sd"
        mount.mkdir()

        with patch("nas_photosync.source.cardid._run_command", return_value=None):
            card = identify_card(mount)

        assert card.card_id is None
        assert card.source == "unknown"
        assert card.reliable is False

    def test_windows_branch_is_selected(self, tmp_path):
        """Windows 平台走卷序列号分支"""
        # 任意可存在目录即可；Windows 上不能使用 "E:" 形式的名字
        mount = tmp_path / "sd"
        mount.mkdir()
        expected = CardIdentity(
            card_id="win-volume:12345678:1024",
            source="windows_volume",
            reliable=True,
        )

        with (
            patch("nas_photosync.source.cardid.IS_WINDOWS", True),
            patch(
                "nas_photosync.source.cardid._identify_windows",
                return_value=expected,
            ) as identify_windows,
        ):
            card = identify_card(mount)

        assert card == expected
        identify_windows.assert_called_once_with(mount)


def volume_dir(tmp_path: Path) -> Path:
    """构造模拟卷根目录；Windows 上不能使用以盘符冒号结尾的名字"""
    mount = tmp_path / "sd"
    mount.mkdir()
    return mount


class TestRunCommand:
    """只读命令执行测试"""

    def test_returns_stripped_stdout(self):
        """成功时返回去除首尾空白的 stdout"""
        result = MagicMock(returncode=0, stdout="  value\n", stderr="")
        with patch("nas_photosync.source.cardid.subprocess.run", return_value=result):
            assert _run_command(["findmnt"]) == "value"

    def test_os_error_returns_none(self, caplog):
        """命令不存在等 OSError 返回 None"""
        import logging

        with patch(
            "nas_photosync.source.cardid.subprocess.run",
            side_effect=OSError("not found"),
        ):
            with caplog.at_level(logging.DEBUG):
                assert _run_command(["missing"]) is None

        assert "Command failed" in caplog.text

    def test_nonzero_exit_returns_none(self, caplog):
        """非零退出时记录 stderr 并返回 None"""
        import logging

        result = MagicMock(returncode=1, stdout="", stderr="  failed\n")
        with patch("nas_photosync.source.cardid.subprocess.run", return_value=result):
            with caplog.at_level(logging.DEBUG):
                assert _run_command(["blkid"]) is None

        assert "Command returned non-zero" in caplog.text

    def test_subprocess_error_returns_none(self):
        """subprocess 自身异常同样安全降级"""
        with patch(
            "nas_photosync.source.cardid.subprocess.run",
            side_effect=subprocess.SubprocessError("boom"),
        ):
            assert _run_command(["findmnt"]) is None


class TestReadTotalBytes:
    """挂载点容量读取测试"""

    def test_returns_total(self, tmp_path):
        usage = MagicMock(total=1024)
        with patch(
            "nas_photosync.source.cardid.shutil.disk_usage",
            return_value=usage,
        ):
            assert _read_total_bytes(tmp_path) == 1024

    def test_os_error_returns_none(self, tmp_path, caplog):
        import logging

        with patch(
            "nas_photosync.source.cardid.shutil.disk_usage",
            side_effect=OSError("denied"),
        ):
            with caplog.at_level(logging.DEBUG):
                assert _read_total_bytes(tmp_path) is None

        assert "Failed to read capacity" in caplog.text


class FakeKernel32:
    """模拟 Windows kernel32 的卷信息接口"""

    def __init__(self, success: bool = True) -> None:
        self.success = success
        self.volume_root: str | None = None

    def GetVolumeInformationW(  # noqa: N802 - 模拟 Win32 API 名称
        self,
        volume_root: str,
        volume_name: object,
        volume_name_size: int,
        serial: object,
        max_component_length: object,
        filesystem_flags: object,
        filesystem_name: object,
        filesystem_name_size: int,
    ) -> int:
        value = getattr(volume_root, "value", volume_root)
        self.volume_root = str(value)
        if not self.success:
            return 0

        volume_name.value = "SD_CARD"  # type: ignore[attr-defined]
        serial_value = ctypes.cast(serial, ctypes.POINTER(ctypes.c_uint))
        serial_value.contents.value = 0x12345678
        filesystem_name.value = "exFAT"  # type: ignore[attr-defined]
        return 1


class TestWindowsIdentify:
    """Windows 卷序列号识别测试"""

    @pytest.fixture(autouse=True)
    def windows_platform(self, monkeypatch):
        monkeypatch.setattr(cardid, "IS_WINDOWS", True)
        monkeypatch.setattr(
            cardid.shutil,
            "disk_usage",
            lambda _path: MagicMock(total=1024),
        )

    def test_reads_volume_serial_and_label(self, tmp_path, monkeypatch):
        """成功读取卷序列号与卷标"""
        mount = volume_dir(tmp_path)
        kernel32 = FakeKernel32()
        monkeypatch.setattr(
            ctypes,
            "windll",
            SimpleNamespace(kernel32=kernel32),
            raising=False,
        )

        card = identify_card(mount)

        assert card == CardIdentity(
            card_id="win-volume:12345678:1024",
            source="windows_volume",
            reliable=True,
            label="SD_CARD",
            total_bytes=1024,
        )
        # 卷根路径必须以反斜杠结尾
        assert kernel32.volume_root == f"{mount}\\"

    def test_api_failure_returns_unknown(self, tmp_path, monkeypatch, caplog):
        """GetVolumeInformationW 失败时返回不可靠标识"""
        import logging

        mount = volume_dir(tmp_path)
        monkeypatch.setattr(
            ctypes,
            "windll",
            SimpleNamespace(kernel32=FakeKernel32(success=False)),
            raising=False,
        )

        with caplog.at_level(logging.DEBUG):
            card = identify_card(mount)

        assert card.card_id is None
        assert card.reliable is False
        assert card.total_bytes == 1024
        assert "Cannot read Windows volume serial" in caplog.text

    def test_missing_windll_returns_unknown(self, tmp_path, monkeypatch):
        """ctypes 不提供 windll 时安全降级"""
        mount = volume_dir(tmp_path)
        monkeypatch.setattr(ctypes, "windll", None, raising=False)

        card = identify_card(mount)

        assert card.card_id is None
        assert card.source == "unknown"
        assert card.reliable is False

    def test_volume_root_with_trailing_backslash(self, tmp_path, monkeypatch):
        """卷根路径已带反斜杠时不会重复追加"""
        if sys.platform == "win32":
            # 盘符根目录本身以反斜杠结尾，可覆盖“不重复追加”分支
            mount = Path(f"{tmp_path.drive}\\")
        else:
            mount = tmp_path / "E:\\"
            mount.mkdir()
        kernel32 = FakeKernel32()
        monkeypatch.setattr(
            ctypes,
            "windll",
            SimpleNamespace(kernel32=kernel32),
            raising=False,
        )

        assert identify_card(mount).reliable is True
        assert kernel32.volume_root == str(mount)


class TestLinuxEdgeBranches:
    """Linux 标识读取边界测试"""

    def test_blkid_empty_returns_unknown(self, tmp_path):
        """findmnt 与 blkid 都没有 UUID 时返回不可靠标识"""
        mount = tmp_path / "sd"
        mount.mkdir()

        def fake_run(command, timeout=5.0):
            if command[:2] == ["findmnt", "-n"] and command[3] == "UUID":
                return "-"
            if command[:2] == ["findmnt", "-n"] and command[3] == "SOURCE":
                return "/dev/sda1"
            if command[:2] == ["blkid", "-s"]:
                return "-"
            return None

        with (
            patch("nas_photosync.source.cardid._run_command", side_effect=fake_run),
            patch(
                "nas_photosync.source.cardid.shutil.disk_usage",
                return_value=MagicMock(total=1024),
            ),
        ):
            card = identify_card(mount)

        assert card.card_id is None
        assert card.source == "unknown"
        assert card.total_bytes == 1024
