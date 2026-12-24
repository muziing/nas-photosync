"""候选挂载点发现模块测试

Linux 分支使用临时目录模拟挂载根；Windows 分支在非 Windows 环境通过
monkeypatch ``ctypes`` 验证盘符枚举逻辑。"""

from __future__ import annotations

import ctypes
import json
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import nas_photosync.source.mounts as mounts
from nas_photosync.app.config import Config
from nas_photosync.source.mounts import (
    VolumeInfo,
    describe_volume,
    list_candidate_mounts,
    list_candidate_volumes,
)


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


class FakeScandir:
    """模拟 os.scandir 的上下文管理器"""

    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc_info):
        return False


class FakeEntry:
    """模拟 os.DirEntry"""

    def __init__(self, path: Path, *, is_dir_error: Exception | None = None):
        self.path = str(path)
        self.name = path.name
        self._is_dir_error = is_dir_error

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        if self._is_dir_error is not None:
            raise self._is_dir_error
        return True


class TestListChildDirs:
    """目录扫描边缘情况测试"""

    def test_entry_error_is_skipped(self, tmp_path, monkeypatch):
        """单个目录项读取失败时跳过，不影响其他目录"""
        bad = FakeEntry(tmp_path / "bad", is_dir_error=OSError("denied"))
        good = FakeEntry(tmp_path / "good")
        monkeypatch.setattr(
            mounts.os,
            "scandir",
            lambda _root: FakeScandir([bad, good]),
        )

        assert mounts._list_child_dirs(tmp_path) == [tmp_path / "good"]


class TestListLinuxVolumesEdge:
    """lsblk 枚举边界测试"""

    def test_ignores_non_dict_nodes(self, monkeypatch):
        """blockdevices/children 中的非字典节点会被忽略"""
        payload = {
            "blockdevices": [
                "junk",
                {
                    "children": [
                        "junk-child",
                        {
                            "fstype": "exfat",
                            "mountpoint": "/media/card",
                            "tran": "usb",
                        },
                    ]
                },
            ]
        }
        result = MagicMock(stdout=json.dumps(payload), returncode=0)
        monkeypatch.setattr(mounts.subprocess, "run", lambda *a, **k: result)

        assert mounts._list_linux_volumes() == [Path("/media/card")]

    def test_empty_blockdevices(self, monkeypatch):
        """缺少 blockdevices 时返回空列表"""
        result = MagicMock(stdout=json.dumps({}), returncode=0)
        monkeypatch.setattr(mounts.subprocess, "run", lambda *a, **k: result)

        assert mounts._list_linux_volumes() == []


class FakeHandleKernel32:
    """可控制句柄与 DeviceIoControl 结果的 kernel32"""

    def __init__(
        self,
        *,
        handle: int | None = 1234,
        io_ok: bool = True,
        io_error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self.handle = handle
        self.io_ok = io_ok
        self.io_error = io_error
        self.close_error = close_error
        self.closed: list[int] = []

        def create_file(*_args, **_kwargs):
            return handle

        def device_io(
            handle_arg,
            _code,
            _query,
            _query_size,
            output,
            _output_size,
            _returned,
            _overlapped,
        ):
            if io_error is not None:
                raise io_error
            if io_ok:
                descriptor = ctypes.cast(
                    output,
                    ctypes.POINTER(mounts._StorageDeviceDescriptor),
                ).contents
                descriptor.bus_type = mounts.BUS_TYPE_SD
            return 1 if io_ok else 0

        def close_handle(value):
            if close_error is not None:
                raise close_error
            self.closed.append(int(value.value))

        self.CreateFileW = create_file  # noqa: N815 - 模拟 Win32 API 名称
        self.DeviceIoControl = device_io  # noqa: N815
        self.CloseHandle = close_handle  # noqa: N815


class TestWindowsBusType:
    """Windows BusType 查询测试"""

    def test_returns_bus_type_on_success(self, monkeypatch):
        """成功读取 BusType"""
        kernel32 = FakeHandleKernel32()
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD
        assert kernel32.closed == [1234]

    def test_missing_kernel32(self, monkeypatch):
        """kernel32 不可用时返回 None"""
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: None)
        assert mounts._windows_bus_type("D:\\") is None

    def test_missing_required_functions(self, monkeypatch):
        """缺少 CreateFileW/DeviceIoControl 时返回 None"""
        monkeypatch.setattr(
            mounts,
            "_windows_kernel32",
            lambda: SimpleNamespace(),
        )
        assert mounts._windows_bus_type("D:\\") is None

    def test_invalid_handle(self, monkeypatch):
        """无效句柄直接返回 None 且不关闭"""
        kernel32 = FakeHandleKernel32(handle=ctypes.c_void_p(-1).value)
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None
        assert kernel32.closed == []

    def test_device_io_failure(self, monkeypatch):
        """DeviceIoControl 返回失败时返回 None 并关闭句柄"""
        kernel32 = FakeHandleKernel32(io_ok=False)
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None
        assert kernel32.closed == [1234]

    def test_attribute_or_type_error_is_safe(self, monkeypatch):
        """查询过程异常时安全返回 None"""
        kernel32 = FakeHandleKernel32(io_error=TypeError("bad buffer"))
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None

    def test_close_error_is_ignored(self, monkeypatch):
        """关闭句柄失败不影响返回值"""
        kernel32 = FakeHandleKernel32(close_error=OSError("already closed"))
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD

    def test_missing_close_handle_still_reads(self, monkeypatch):
        """没有 CloseHandle 时仍可读取 BusType"""
        kernel32 = FakeHandleKernel32()
        del kernel32.CloseHandle
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD


def _lsblk_result(payload: object) -> MagicMock:
    """构造 lsblk 子进程返回对象"""
    return MagicMock(stdout=json.dumps(payload), returncode=0)


class TestLinuxVolumeInfo:
    """Linux lsblk 卷信息解析测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """显式测试 Linux 分支"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)

    def test_lsblk_full_fields_and_filters(self, tmp_path, monkeypatch):
        """完整字段被解析，并按既有规则过滤候选卷"""
        card = tmp_path / "card"
        usb = tmp_path / "usb"
        hot = tmp_path / "hot"
        payload = {
            "blockdevices": [
                {
                    "name": "mmcblk0",
                    "path": "/dev/mmcblk0",
                    "type": "disk",
                    "children": [
                        {
                            "name": "mmcblk0p1",
                            "path": "/dev/mmcblk0p1",
                            "fstype": "exFAT",
                            "mountpoint": str(card),
                            "tran": "MMC",
                            "rm": False,
                            "hotplug": False,
                            "label": "  EOS_DIGITAL  ",
                            "uuid": "ABCD-1234",
                            "ro": False,
                        }
                    ],
                },
                {
                    "name": "sdb1",
                    "path": "/dev/sdb1",
                    "fstype": "vfat",
                    "mountpoint": str(usb),
                    "tran": None,
                    "rm": True,
                    "hotplug": False,
                    "label": None,
                    "uuid": "-",
                    "ro": True,
                },
                {
                    "name": "sdc1",
                    "fstype": "ntfs",
                    "mountpoint": str(hot),
                    "tran": None,
                    "rm": False,
                    "hotplug": True,
                    "label": 123,
                    "uuid": None,
                },
                {
                    "name": "sdd1",
                    "path": "/dev/sdd1",
                    "fstype": "exfat",
                    "mountpoint": "/",
                    "tran": "usb",
                    "rm": True,
                    "hotplug": False,
                    "label": "ROOT",
                    "uuid": "ROOT-UUID",
                    "ro": True,
                },
                {
                    "name": "sde1",
                    "path": "/dev/sde1",
                    "fstype": "exfat",
                    "mountpoint": str(tmp_path / "sata"),
                    "tran": "sata",
                    "rm": False,
                    "hotplug": False,
                    "label": "SATA",
                    "uuid": "SATA-UUID",
                    "ro": False,
                },
                {"mountpoint": 123},
            ]
        }
        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return _lsblk_result(payload)

        monkeypatch.setattr(mounts.subprocess, "run", fake_run)

        volumes = list_candidate_volumes(discovery="lsblk")

        assert [item.mount_point for item in volumes] == [card, hot, usb]
        first = volumes[0]
        assert first == VolumeInfo(
            mount_point=card,
            discovery="lsblk",
            device="/dev/mmcblk0p1",
            transport="mmc",
            filesystem="exfat",
            label="EOS_DIGITAL",
            volume_id="ABCD-1234",
            volume_id_kind="uuid",
            read_only=False,
            system_disk=False,
        )
        assert volumes[1].device == "sdc1"
        assert volumes[1].label is None
        assert volumes[1].volume_id is None
        assert volumes[1].volume_id_kind is None
        assert volumes[1].read_only is None
        assert volumes[2] == VolumeInfo(
            mount_point=usb,
            discovery="lsblk",
            device="/dev/sdb1",
            transport=None,
            filesystem="vfat",
            label=None,
            volume_id=None,
            volume_id_kind=None,
            read_only=True,
            system_disk=False,
        )
        assert len(calls) == 1
        assert calls[0][0] == "lsblk"
        assert "RO" in calls[0][-1]
        assert list_candidate_mounts(discovery="lsblk") == [card, hot, usb]

    def test_describe_mounted_non_candidate(self, tmp_path, monkeypatch):
        """显式路径匹配 lsblk 节点时返回完整元数据，但保留 manual 来源"""
        data = tmp_path / "data"
        payload = {
            "blockdevices": [
                {
                    "name": "sda2",
                    "path": "/dev/sda2",
                    "fstype": "ext4",
                    "mountpoint": str(data),
                    "tran": "sata",
                    "rm": False,
                    "hotplug": False,
                    "label": "DATA",
                    "uuid": "DATA-UUID",
                    "ro": True,
                }
            ]
        }
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            lambda *a, **k: _lsblk_result(payload),
        )

        info = describe_volume(data)

        assert info == VolumeInfo(
            mount_point=data,
            discovery="manual",
            device="/dev/sda2",
            transport="sata",
            filesystem="ext4",
            label="DATA",
            volume_id="DATA-UUID",
            volume_id_kind="uuid",
            read_only=True,
            system_disk=False,
        )
        assert describe_volume(data, discovery="fs").discovery == "fs"

    def test_describe_unmatched_path_returns_nulls(self, tmp_path, monkeypatch):
        """找不到对应挂载记录时所有元数据字段为 None"""
        payload = {"blockdevices": []}
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            lambda *a, **k: _lsblk_result(payload),
        )
        missing = tmp_path / "not-mounted"

        info = describe_volume(missing)

        assert info == VolumeInfo(mount_point=missing, discovery="manual")

    def test_lsblk_command_failure_degrades(self, tmp_path, monkeypatch, caplog):
        """命令超时或缺失时只记 debug，不影响调用方"""
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            MagicMock(side_effect=subprocess.TimeoutExpired("lsblk", 5)),
        )
        path = tmp_path / "card"

        with caplog.at_level(logging.DEBUG):
            info = describe_volume(path)
            volumes = list_candidate_volumes(discovery="lsblk")

        assert info == VolumeInfo(mount_point=path, discovery="manual")
        assert volumes == []
        assert "lsblk volume enumeration failed" in caplog.text

    @pytest.mark.parametrize(
        "payload",
        [
            ["not-a-dict"],
            {"blockdevices": "bad"},
            {"blockdevices": ["junk", {"children": "bad"}]},
        ],
    )
    def test_lsblk_malformed_payload_is_ignored(self, tmp_path, monkeypatch, payload):
        """异常 JSON 结构被安全忽略"""
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            lambda *a, **k: _lsblk_result(payload),
        )

        assert list_candidate_volumes(discovery="lsblk") == []
        path = tmp_path / "card"
        assert describe_volume(path) == VolumeInfo(mount_point=path, discovery="manual")

    def test_fs_discovery_returns_null_metadata(self, tmp_path, monkeypatch):
        """fs 目录回退发现无法获得元数据，字段全部为 None"""
        root = tmp_path / "media"
        card = root / "card"
        card.mkdir(parents=True)
        monkeypatch.setattr(mounts, "_linux_volume_infos", lambda: [])
        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])

        volumes = list_candidate_volumes()

        assert volumes == [
            VolumeInfo(mount_point=card, discovery="fs"),
        ]

    def test_auto_mode_preserves_lsblk_metadata_on_duplicate(
        self, tmp_path, monkeypatch
    ):
        """同一挂载点同时来自 lsblk 与目录扫描时保留块设备元数据"""
        root = tmp_path / "media"
        card = root / "card"
        card.mkdir(parents=True)
        payload = {
            "blockdevices": [
                {
                    "name": "sda1",
                    "path": "/dev/sda1",
                    "fstype": "exfat",
                    "mountpoint": str(card),
                    "tran": "usb",
                    "rm": False,
                    "hotplug": False,
                    "label": "CARD",
                    "uuid": "UUID-1",
                    "ro": False,
                }
            ]
        }
        monkeypatch.setattr(
            mounts.subprocess,
            "run",
            lambda *a, **k: _lsblk_result(payload),
        )

        volumes = list_candidate_volumes([root], discovery="auto")

        by_path = {item.mount_point: item for item in volumes}
        assert by_path[card].discovery == "lsblk"
        assert by_path[card].device == "/dev/sda1"
        assert by_path[root] == VolumeInfo(mount_point=root, discovery="fs")

    def test_describe_unexpected_error_is_safe(self, tmp_path, monkeypatch, caplog):
        """内部意外异常也不会让 inspect 失败"""
        monkeypatch.setattr(
            mounts,
            "_describe_linux_volume",
            MagicMock(side_effect=RuntimeError("boom")),
        )
        path = tmp_path / "card"

        with caplog.at_level(logging.DEBUG):
            info = describe_volume(path)

        assert info == VolumeInfo(mount_point=path, discovery="manual")
        assert "Volume metadata query failed" in caplog.text


class FakeWindowsKernel32:
    """模拟 Windows 盘符、BusType 与卷信息 API"""

    def __init__(
        self,
        drive_types: dict[str, int] | None = None,
        *,
        bitmask: int = 0,
        label: str = "EOS_DIGITAL",
        filesystem: str = "exFAT",
        serial: int = 0x1A2B3C4D,
        flags: int = 0,
        info_ok: bool = True,
        info_error: Exception | None = None,
        type_error: Exception | None = None,
    ) -> None:
        self.drive_types = drive_types or {}
        self.bitmask = bitmask
        self.label = label
        self.filesystem = filesystem
        self.serial = serial
        self.flags = flags
        self.info_ok = info_ok
        self.info_error = info_error
        self.type_error = type_error
        self.requested: list[str] = []
        self.volume_root: str | None = None

    def GetLogicalDrives(self) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        return self.bitmask

    def GetDriveTypeW(self, root: str) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        if self.type_error is not None:
            raise self.type_error
        self.requested.append(root)
        return self.drive_types.get(root, 0)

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
        """填充模拟卷信息"""
        if self.info_error is not None:
            raise self.info_error
        if not self.info_ok:
            return 0
        value = getattr(volume_root, "value", volume_root)
        self.volume_root = str(value)
        volume_name.value = self.label  # type: ignore[attr-defined]
        filesystem_name.value = self.filesystem  # type: ignore[attr-defined]
        ctypes.cast(serial, ctypes.POINTER(ctypes.c_uint)).contents.value = self.serial
        ctypes.cast(
            filesystem_flags,
            ctypes.POINTER(ctypes.c_uint),
        ).contents.value = self.flags
        return 1


class FakeWindowsNoVolumeInfo:
    """只提供盘符类型、没有 GetVolumeInformationW 的 kernel32"""

    def __init__(self, drive_type: int) -> None:
        self.drive_type = drive_type

    def GetDriveTypeW(self, root: str) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        """返回预置盘符类型"""
        return self.drive_type


class TestWindowsVolumeInfo:
    """Windows 卷信息测试（非 Windows 环境通过 mock 验证）"""

    def _install(
        self,
        monkeypatch,
        kernel32: object,
        *,
        system_drive: str = "C:",
    ) -> None:
        """安装模拟 kernel32 与系统盘环境变量"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setenv("SystemDrive", system_drive)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            SimpleNamespace(kernel32=kernel32),
            raising=False,
        )

    def test_describe_metadata_and_system_drive(self, monkeypatch):
        """显式盘符读取卷标、文件系统、序列号与只读状态"""
        kernel32 = FakeWindowsKernel32(
            {"E:\\": mounts.DRIVE_REMOVABLE},
            flags=0x00080000,
        )
        self._install(monkeypatch, kernel32)
        monkeypatch.setattr(
            mounts,
            "_windows_bus_type",
            lambda root: mounts.BUS_TYPE_USB,
        )

        info = describe_volume(Path("E:\\"))

        assert info == VolumeInfo(
            mount_point=Path("E:\\"),
            discovery="manual",
            device="E:",
            transport="usb",
            filesystem="exfat",
            label="EOS_DIGITAL",
            volume_id="1A2B3C4D",
            volume_id_kind="serial",
            read_only=True,
            system_disk=False,
        )

        system_kernel = FakeWindowsKernel32(
            {"C:\\": mounts.DRIVE_FIXED},
            label="System",
            filesystem="NTFS",
            serial=0x00000001,
        )
        self._install(monkeypatch, system_kernel)
        monkeypatch.setattr(mounts, "_windows_bus_type", lambda root: 999)

        system = describe_volume(Path("C:\\"))

        assert system.system_disk is True
        assert system.device == "C:"
        assert system.transport is None
        assert system.filesystem == "ntfs"
        assert system.label == "System"
        assert system.volume_id == "00000001"
        assert system.read_only is False

    def test_describe_invalid_path_and_missing_kernel32(self, monkeypatch, caplog):
        """非盘符路径或 kernel32 不可用时返回空字段"""
        kernel32 = FakeWindowsKernel32({"E:\\": mounts.DRIVE_REMOVABLE})
        self._install(monkeypatch, kernel32)
        path = Path("not-a-drive")

        assert describe_volume(path) == VolumeInfo(
            mount_point=path,
            discovery="manual",
        )

        monkeypatch.delattr(mounts.ctypes, "windll", raising=False)
        drive = Path("E:\\")
        with caplog.at_level(logging.WARNING):
            info = describe_volume(drive)

        assert info == VolumeInfo(mount_point=drive, discovery="manual")
        assert "ctypes does not provide windll" in caplog.text

    def test_describe_drive_type_failure_returns_nulls(self, monkeypatch):
        """GetDriveTypeW 失败时降级为空字段"""
        kernel32 = FakeWindowsKernel32(
            {"E:\\": mounts.DRIVE_REMOVABLE},
            type_error=OSError("gone"),
        )
        self._install(monkeypatch, kernel32)
        path = Path("E:\\")

        assert describe_volume(path) == VolumeInfo(
            mount_point=path,
            discovery="manual",
        )

    def test_describe_without_volume_info_api(self, monkeypatch):
        """缺少 GetVolumeInformationW 时仍保留设备与系统盘判断"""
        kernel32 = FakeWindowsNoVolumeInfo(mounts.DRIVE_REMOVABLE)
        self._install(monkeypatch, kernel32)
        monkeypatch.setattr(mounts, "_windows_bus_type", lambda root: None)

        info = describe_volume(Path("E:\\"))

        assert info.device == "E:"
        assert info.transport is None
        assert info.label is None
        assert info.filesystem is None
        assert info.volume_id is None
        assert info.volume_id_kind is None
        assert info.read_only is None
        assert info.system_disk is False

    @pytest.mark.parametrize(
        ("info_ok", "info_error"),
        [
            (False, None),
            (True, OSError("api failed")),
        ],
    )
    def test_describe_volume_info_failure_degrades(
        self, monkeypatch, info_ok, info_error
    ):
        """卷信息 API 返回失败或抛异常时元数据字段为 None"""
        kernel32 = FakeWindowsKernel32(
            {"E:\\": mounts.DRIVE_REMOVABLE},
            info_ok=info_ok,
            info_error=info_error,
        )
        self._install(monkeypatch, kernel32)
        monkeypatch.setattr(
            mounts,
            "_windows_bus_type",
            lambda root: mounts.BUS_TYPE_MMC,
        )

        info = describe_volume(Path("E:\\"))

        assert info.device == "E:"
        assert info.transport == "mmc"
        assert info.label is None
        assert info.filesystem is None
        assert info.volume_id is None
        assert info.volume_id_kind is None
        assert info.read_only is None
        assert info.system_disk is False

    def test_list_windows_volumes_includes_metadata(self, monkeypatch):
        """盘符枚举为候选卷附带元数据"""
        bitmask = 1 << (ord("E") - ord("A"))
        kernel32 = FakeWindowsKernel32(
            {"E:\\": mounts.DRIVE_REMOVABLE},
            bitmask=bitmask,
            label="SD_CARD",
            filesystem="FAT32",
            serial=0x0000ABCD,
        )
        self._install(monkeypatch, kernel32)
        monkeypatch.setattr(
            mounts,
            "_windows_bus_type",
            lambda root: mounts.BUS_TYPE_USB,
        )

        volumes = list_candidate_volumes()

        assert volumes == [
            VolumeInfo(
                mount_point=Path("E:\\"),
                discovery="windows",
                device="E:",
                transport="usb",
                filesystem="fat32",
                label="SD_CARD",
                volume_id="0000ABCD",
                volume_id_kind="serial",
                read_only=False,
                system_disk=False,
            )
        ]
        assert list_candidate_mounts() == [Path("E:\\")]

    def test_bus_type_name_mapping(self):
        """BusType 数值映射为稳定小写名称"""
        assert mounts._windows_bus_name(mounts.BUS_TYPE_USB) == "usb"
        assert mounts._windows_bus_name(mounts.BUS_TYPE_MMC) == "mmc"
        assert mounts._windows_bus_name(None) is None
        assert mounts._windows_bus_name(999) is None
