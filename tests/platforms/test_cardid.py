"""SD 卡标识测试"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.platforms.cardid import CardIdentity, identify_card


class TestIdentifyCard:
    """identify_card 行为测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 Linux 分支；Windows 用例在测试内覆盖"""
        monkeypatch.setattr("nas_photosync.platforms.cardid.IS_WINDOWS", False)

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
            patch("nas_photosync.platforms.cardid._run_command", side_effect=fake_run),
            patch(
                "nas_photosync.platforms.cardid.shutil.disk_usage", return_value=usage
            ),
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
            patch("nas_photosync.platforms.cardid._run_command", side_effect=fake_run),
            patch(
                "nas_photosync.platforms.cardid.shutil.disk_usage", return_value=usage
            ),
        ):
            card = identify_card(mount)

        assert card.card_id == "linux-uuid:ABCD-1234"
        assert card.reliable is True
        assert card.label is None

    def test_linux_failure_is_unreliable(self, tmp_path):
        """无法读取 UUID 时返回不可靠标识"""
        mount = tmp_path / "sd"
        mount.mkdir()

        with patch("nas_photosync.platforms.cardid._run_command", return_value=None):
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
            patch("nas_photosync.platforms.cardid.IS_WINDOWS", True),
            patch(
                "nas_photosync.platforms.cardid._identify_windows",
                return_value=expected,
            ) as identify_windows,
        ):
            card = identify_card(mount)

        assert card == expected
        identify_windows.assert_called_once_with(mount)
