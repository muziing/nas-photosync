"""
卷与设备诊断信息测试

覆盖 Linux ``lsblk`` 元数据解析、降级路径，以及 Windows 盘符元数据 mock。
"""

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
from nas_photosync.source.mounts import (
    VolumeInfo,
    describe_volume,
    list_candidate_mounts,
    list_candidate_volumes,
)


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
