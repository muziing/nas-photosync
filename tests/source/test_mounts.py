"""
候选挂载点发现模块测试

Linux 分支使用临时目录模拟挂载根；Windows 分支在非 Windows 环境通过
monkeypatch ``ctypes`` 验证盘符枚举逻辑。
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import nas_photosync.source.mounts as mounts
from nas_photosync.app.config import Config
from nas_photosync.source.mounts import VolumeInfo, list_candidate_mounts


@pytest.fixture
def config(tmp_path):
    """创建使用临时目录的配置"""
    return Config(config_path=str(tmp_path / "config.yaml"))


def _make_dirs(root: Path, *names: str) -> None:
    """在指定根目录下创建若干子目录"""
    for name in names:
        (root / name).mkdir(parents=True)


class TestLinuxMounts:
    """Linux 候选挂载点发现测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 Linux 候选卷扫描分支"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)
        monkeypatch.setattr(mounts, "_linux_volume_infos", lambda: [])

    def test_discovers_direct_subdirectories(self, config, tmp_path, monkeypatch):
        """只扫描根目录的直接子目录，忽略普通文件"""
        root = tmp_path / "media"
        _make_dirs(root, "card_b", "card_a")
        (root / "note.txt").write_text("not a dir", encoding="utf-8")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])

        assert list_candidate_mounts() == [
            root / "card_a",
            root / "card_b",
        ]

    def test_nonexistent_root_is_ignored(self, config, tmp_path, monkeypatch):
        """不存在的根目录被跳过"""
        monkeypatch.setattr(
            mounts,
            "_default_linux_roots",
            lambda: [tmp_path / "missing"],
        )

        assert list_candidate_mounts() == []

    def test_permission_error_root_is_ignored(self, config, tmp_path, monkeypatch):
        """权限不足的根目录被跳过，不抛异常"""
        root = tmp_path / "media"
        root.mkdir()

        def deny(_path):
            raise PermissionError("denied")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])
        monkeypatch.setattr(mounts.os, "scandir", deny)

        assert list_candidate_mounts() == []

    def test_nested_directories_are_not_scanned(self, config, tmp_path, monkeypatch):
        """只扫描一层，不递归进入子目录"""
        root = tmp_path / "media"
        _make_dirs(root, "card/DCIM/100NZ502")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])

        assert list_candidate_mounts() == [root / "card"]


class TestLinuxVolumeEnumeration:
    """lsblk JSON 卷枚举测试"""

    @pytest.fixture(autouse=True)
    def linux_platform(self, monkeypatch):
        """在任意平台上显式测试 Linux 卷枚举分支"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)

    def test_mmc_usb_and_removable_are_accepted(self, config, tmp_path, monkeypatch):
        payload = {
            "blockdevices": [
                {
                    "name": "mmcblk0",
                    "tran": "mmc",
                    "rm": False,
                    "hotplug": True,
                    "children": [
                        {
                            "name": "mmcblk0p1",
                            "fstype": "exfat",
                            "mountpoint": str(tmp_path / "card"),
                            "tran": "mmc",
                            "rm": False,
                            "hotplug": True,
                        }
                    ],
                },
                {
                    "name": "sda1",
                    "fstype": "vfat",
                    "mountpoint": str(tmp_path / "usb"),
                    "tran": "usb",
                    "rm": True,
                    "hotplug": True,
                },
                {
                    "name": "nvme0n1p2",
                    "fstype": "ext4",
                    "mountpoint": "/",
                    "tran": "nvme",
                    "rm": False,
                    "hotplug": False,
                },
                {
                    "name": "loop0",
                    "fstype": "squashfs",
                    "mountpoint": "/snap/core",
                    "tran": None,
                    "rm": False,
                    "hotplug": False,
                },
            ]
        }
        result = MagicMock(stdout=json.dumps(payload), returncode=0)
        monkeypatch.setattr(mounts.subprocess, "run", lambda *a, **k: result)
        monkeypatch.setattr(mounts, "_default_linux_roots", list)

        assert list_candidate_mounts() == [
            tmp_path / "card",
            tmp_path / "usb",
        ]

    def test_lsblk_failure_falls_back_to_empty(self, config, monkeypatch):
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            lambda *a, **k: MagicMock(stdout="not-json", returncode=0),
        )
        monkeypatch.setattr(mounts, "_default_linux_roots", list)

        assert list_candidate_mounts() == []


class FakeKernel32:
    """模拟 Windows kernel32 的盘符枚举接口"""

    def __init__(self, bitmask: int, drive_types: dict[str, int]) -> None:
        self.bitmask = bitmask
        self.drive_types = drive_types
        self.requested: list[str] = []

    def GetLogicalDrives(self) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        return self.bitmask

    def GetDriveTypeW(self, root: str) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        self.requested.append(root)
        return self.drive_types.get(root, 0)


class FakeWindll:
    """模拟 ctypes.windll"""

    def __init__(self, kernel32: FakeKernel32) -> None:
        self.kernel32 = kernel32


def _drive_bitmask(*letters: str) -> int:
    """把盘符转换为 GetLogicalDrives 的位掩码"""
    mask = 0
    for letter in letters:
        mask |= 1 << (ord(letter.upper()) - ord("A"))
    return mask


class TestMountHelpers:
    """Linux 辅助函数与配置边界测试"""

    def test_default_linux_roots_uses_username(self, monkeypatch):
        """默认根目录包含当前用户的 /media 与 /run/media"""
        monkeypatch.setattr(mounts.getpass, "getuser", lambda: "alice")
        assert mounts._default_linux_roots() == [
            Path("/media/alice"),
            Path("/run/media/alice"),
            Path("/mnt"),
        ]

    def test_default_linux_roots_without_username(self, monkeypatch):
        """用户名无法确定时只返回 /mnt"""
        monkeypatch.setattr(mounts, "_current_username", lambda: "")
        assert mounts._default_linux_roots() == [Path("/mnt")]

    def test_current_username_falls_back_to_env(self, monkeypatch):
        """getpass 失败时回退到环境变量"""

        def broken() -> str:
            raise KeyError("no user")

        monkeypatch.setattr(mounts.getpass, "getuser", broken)
        monkeypatch.setenv("USER", "bob")
        monkeypatch.delenv("USERNAME", raising=False)
        assert mounts._current_username() == "bob"

    def test_current_username_returns_empty(self, monkeypatch):
        """既无法读取用户也不存在环境变量时返回空字符串"""

        def broken() -> str:
            raise KeyError("no user")

        monkeypatch.setattr(mounts.getpass, "getuser", broken)
        monkeypatch.delenv("USER", raising=False)
        monkeypatch.delenv("USERNAME", raising=False)
        assert mounts._current_username() == ""


class TestWindowsMounts:
    """Windows 盘符枚举测试（非 Windows 环境通过 mock 验证）"""

    def _install_fake_windll(
        self,
        monkeypatch,
        bitmask: int,
        drive_types: dict[str, int],
    ) -> FakeKernel32:
        kernel32 = FakeKernel32(bitmask, drive_types)
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(kernel32),
            raising=False,
        )
        return kernel32

    def test_removable_drives_only_by_default(self, config, monkeypatch):
        """默认只接受可移动磁盘"""
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("C", "E", "F"),
            {"C:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts() == [Path("E:\\")]

    def test_fixed_drives_are_excluded(self, config, monkeypatch):
        """未读取到 SD/MMC/USB BusType 的固定盘不应被扫描"""
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("C", "E"),
            {"C:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts() == [Path("E:\\")]

    def test_fixed_sd_bus_type_is_accepted(self, config, monkeypatch):
        """固定盘 BusType 为 SD/MMC 时进入候选"""
        monkeypatch.setattr(
            mounts,
            "_windows_bus_type",
            lambda root: mounts.BUS_TYPE_SD if root == "D:\\" else None,
        )
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("D", "E"),
            {"D:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts() == [Path("D:\\"), Path("E:\\")]

    def test_fixed_unknown_bus_type_is_excluded(self, config, monkeypatch):
        """BusType 不可读的固定盘不进入候选"""
        monkeypatch.setattr(mounts, "_windows_bus_type", lambda root: None)
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("D", "E"),
            {"D:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts() == [Path("E:\\")]

    def test_unknown_drive_types_are_skipped(self, config, monkeypatch):
        """光驱等其他类型不被接受"""
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("E", "F"),
            {"E:\\": mounts.DRIVE_REMOVABLE, "F:\\": 5},
        )

        assert list_candidate_mounts() == [Path("E:\\")]

    def test_enumerate_error_returns_empty(self, config, monkeypatch):
        """GetLogicalDrives 异常时返回空列表"""

        class BrokenKernel32:
            def GetLogicalDrives(self):  # noqa: N802 - 模拟 Win32 API 名称
                raise AttributeError("not available")

        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(BrokenKernel32()),  # type: ignore[arg-type]
            raising=False,
        )

        assert list_candidate_mounts() == []

    def test_missing_windll_returns_empty(self, config, monkeypatch):
        """ctypes 不提供 windll 时安全返回空列表"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.delattr(mounts.ctypes, "windll", raising=False)

        assert list_candidate_mounts() == []

    def test_drive_type_error_is_skipped(self, config, monkeypatch):
        """单个盘符类型读取失败时跳过该盘符"""

        class ErrorKernel32:
            def GetLogicalDrives(self) -> int:  # noqa: N802
                return _drive_bitmask("E")

            def GetDriveTypeW(self, root: str) -> int:  # noqa: N802
                raise OSError("cannot read type")

        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(ErrorKernel32()),  # type: ignore[arg-type]
            raising=False,
        )

        assert list_candidate_mounts() == []


class TestDiscoveryModes:
    """scan_roots 与 discovery 模式"""

    def test_fs_mode_includes_root_and_children(self, tmp_path, monkeypatch):
        """fs 模式扫描显式根目录及其子目录"""
        root = tmp_path / "cards"
        child = root / "card1"
        child.mkdir(parents=True)
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)

        result = list_candidate_mounts([root], discovery="fs")

        assert root in result
        assert child in result

    def test_lsblk_mode_uses_volumes(self, tmp_path, monkeypatch):
        """lsblk 模式只返回块设备枚举结果"""
        volume = tmp_path / "volume"
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)
        monkeypatch.setattr(
            mounts,
            "_linux_volume_infos",
            lambda: [VolumeInfo(volume, discovery="lsblk")],
        )

        assert list_candidate_mounts(discovery="lsblk") == [volume]

    def test_auto_mode_merges_volumes_and_roots(self, tmp_path, monkeypatch):
        """auto 模式合并块设备与显式扫描根"""
        volume = tmp_path / "volume"
        root = tmp_path / "cards"
        child = root / "card1"
        child.mkdir(parents=True)
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)
        monkeypatch.setattr(
            mounts,
            "_linux_volume_infos",
            lambda: [VolumeInfo(volume, discovery="lsblk")],
        )

        result = list_candidate_mounts([root], discovery="auto")

        assert volume in result
        assert root in result
        assert child in result

    def test_windows_fs_mode(self, tmp_path, monkeypatch):
        """Windows 的 fs 模式也扫描显式根目录"""
        root = tmp_path / "cards"
        child = root / "card1"
        child.mkdir(parents=True)
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)

        result = list_candidate_mounts([root], discovery="fs")

        assert root in result
        assert child in result

    def test_windows_fs_mode_without_roots_does_not_use_linux_defaults(
        self, monkeypatch
    ):
        """Windows 的 fs 模式缺少 scan_roots 时返回空候选，不回退 Linux 默认目录"""

        def fail_default_roots():
            raise AssertionError("Linux default roots must not be used on Windows")

        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(mounts, "_default_linux_roots", fail_default_roots)

        assert list_candidate_mounts(discovery="fs") == []
