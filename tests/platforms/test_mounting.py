"""
``platforms.mounting`` 自动挂载/卸载底层测试

所有外部命令都通过替换 ``mounting._run`` 模拟，sysfs 与设备节点使用
``tmp_path`` 或 monkeypatch 构造，不会挂载真实设备或触碰宿主 ``/dev``。
"""

from __future__ import annotations

import json
import os
import runpy
import stat
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest

from nas_photosync.platforms import mounting


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """构造模拟的命令执行结果"""
    return subprocess.CompletedProcess(
        args=["fake"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _info(
    *,
    fstype: str = "exfat",
    tran: str = "usb",
    removable: bool = False,
    hotplug: bool = False,
) -> mounting.BlockDeviceInfo:
    """构造候选块设备信息"""
    return mounting.BlockDeviceInfo(
        fstype=fstype,
        tran=tran,
        removable=removable,
        hotplug=hotplug,
    )


class TestRun:
    """外部命令执行封装"""

    def test_success(self, monkeypatch):
        """成功返回 CompletedProcess 并使用干净环境"""
        captured: dict[str, object] = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs
            return _completed(stdout="ok")

        monkeypatch.setattr(mounting.subprocess, "run", fake_run)
        assert mounting._run(["/bin/echo", "ok"]).stdout == "ok"
        assert captured["command"] == ["/bin/echo", "ok"]
        env = captured["kwargs"]["env"]
        assert env["PATH"] == mounting.CLEAN_PATH
        assert env["LC_ALL"] == "C"
        assert "LD_PRELOAD" not in env

    @pytest.mark.parametrize("command", [[], ["echo", "ok"], ["relative/tool"]])
    def test_relative_command_rejected(self, command):
        """非绝对路径命令在调用前拒绝"""
        with pytest.raises(mounting.MountHelperError, match="absolute path"):
            mounting._run(command)

    @pytest.mark.parametrize("error", [FileNotFoundError("missing"), OSError("bad")])
    def test_unavailable_command(self, monkeypatch, error):
        """命令不存在或无法执行时转换为 MountHelperError"""

        def fake_run(*_args, **_kwargs):
            raise error

        monkeypatch.setattr(mounting.subprocess, "run", fake_run)
        with pytest.raises(mounting.MountHelperError, match="command unavailable"):
            mounting._run(["/usr/bin/missing-command"])


class TestCommandDetail:
    """失败命令诊断文本"""

    def test_prefers_stderr(self):
        """优先使用 stderr"""
        assert mounting._command_detail(_completed(1, "out", "err")) == "err"

    def test_falls_back_to_stdout(self):
        """stderr 为空时使用 stdout"""
        assert mounting._command_detail(_completed(1, "out", "")) == "out"

    def test_falls_back_to_exit_status(self):
        """没有输出时给出退出码"""
        assert mounting._command_detail(_completed(7, "", "")) == "exit status 7"


class TestValidationHelpers:
    """设备名、布尔值与块设备判定"""

    def test_valid_device_name(self):
        """常见内核块设备名通过校验"""
        assert mounting.validate_device_name("sdb1") == "sdb1"
        assert mounting.validate_device_name("mmcblk0p1") == "mmcblk0p1"

    @pytest.mark.parametrize("name", ["", "../sdb1", "sdb/1", "-bad", "a b"])
    def test_invalid_device_name(self, name):
        """空名称、路径穿越和非法字符被拒绝"""
        with pytest.raises(mounting.MountHelperError, match="invalid device name"):
            mounting.validate_device_name(name)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("1", True),
            (" true ", True),
            ("0", False),
            (True, True),
            (False, False),
            (1, True),
            (0, False),
            (None, False),
        ],
    )
    def test_as_bool(self, value, expected):
        """兼容 JSON 布尔、整数和字符串布尔值"""
        assert mounting._as_bool(value) is expected

    def test_is_block_device_true(self, tmp_path, monkeypatch):
        """块设备模式返回 True"""
        monkeypatch.setattr(
            mounting.os,
            "stat",
            lambda _path: types.SimpleNamespace(st_mode=stat.S_IFBLK),
        )
        assert mounting._is_block_device(tmp_path / "sdb1") is True

    def test_is_block_device_regular_file(self, tmp_path, monkeypatch):
        """普通文件返回 False"""
        monkeypatch.setattr(
            mounting.os,
            "stat",
            lambda _path: types.SimpleNamespace(st_mode=stat.S_IFREG),
        )
        assert mounting._is_block_device(tmp_path / "sdb1") is False

    def test_is_block_device_missing(self, tmp_path, monkeypatch):
        """stat 失败返回 False"""

        def fake_stat(_path):
            raise OSError("missing")

        monkeypatch.setattr(mounting.os, "stat", fake_stat)
        assert mounting._is_block_device(tmp_path / "sdb1") is False


class TestWaitForDevicePaths:
    """设备节点短暂等待"""

    def test_ready_immediately(self, tmp_path):
        """sysfs 与设备节点都已存在时立即通过"""
        sys_path = tmp_path / "sys"
        device_path = tmp_path / "dev"
        sys_path.mkdir()
        device_path.write_text("", encoding="utf-8")
        assert mounting._wait_for_device_paths(sys_path, device_path) is True

    def test_retries_then_fails(self, tmp_path, monkeypatch):
        """重试耗尽后返回 False"""
        slept: list[float] = []
        monkeypatch.setattr(mounting, "_READY_RETRIES", 2)
        monkeypatch.setattr(mounting.time, "sleep", slept.append)
        assert (
            mounting._wait_for_device_paths(tmp_path / "sys", tmp_path / "dev") is False
        )
        assert slept == [mounting._READY_DELAY_SECONDS]


class TestLsblkParsing:
    """lsblk 输出解析"""

    def test_success(self, monkeypatch):
        """解析文件系统、传输类型与布尔标记，命令使用绝对路径"""
        payload = {
            "blockdevices": [
                {
                    "fstype": "EXFAT",
                    "tran": "USB",
                    "rm": "1",
                    "hotplug": True,
                }
            ]
        }
        commands: list[list[str]] = []

        def fake_run(command):
            commands.append(list(command))
            return _completed(stdout=json.dumps(payload))

        monkeypatch.setattr(mounting, "_run", fake_run)
        info = mounting._read_lsblk_info(Path("/dev/sdb1"))
        assert commands == [
            [
                mounting.LSBLK_EXECUTABLE,
                "--json",
                "--nodeps",
                "--output",
                "FSTYPE,TRAN,RM,HOTPLUG",
                str(Path("/dev/sdb1")),
            ]
        ]
        assert info == _info(
            fstype="exfat",
            tran="usb",
            removable=True,
            hotplug=True,
        )

    def test_command_failure(self, monkeypatch):
        """lsblk 非零退出时报错"""
        monkeypatch.setattr(
            mounting,
            "_run",
            lambda _cmd: _completed(returncode=32, stderr="not a block device"),
        )
        with pytest.raises(mounting.MountHelperError, match="lsblk failed"):
            mounting._read_lsblk_info(Path("/dev/sdb1"))

    def test_invalid_json(self, monkeypatch):
        """非 JSON 输出时报错"""
        monkeypatch.setattr(mounting, "_run", lambda _cmd: _completed(stdout="oops"))
        with pytest.raises(mounting.MountHelperError, match="invalid JSON"):
            mounting._read_lsblk_info(Path("/dev/sdb1"))

    @pytest.mark.parametrize(
        "payload",
        [
            [],
            {"blockdevices": []},
            {"blockdevices": ["bad"]},
        ],
    )
    def test_missing_device_rows(self, monkeypatch, payload):
        """缺少有效 blockdevices 行时报错"""
        monkeypatch.setattr(
            mounting, "_run", lambda _cmd: _completed(stdout=json.dumps(payload))
        )
        with pytest.raises(mounting.MountHelperError, match="no device info"):
            mounting._read_lsblk_info(Path("/dev/sdb1"))


class TestUdevProperties:
    """udev 属性读取"""

    def test_parse_properties(self, monkeypatch):
        """解析 KEY=VALUE 行并跳过无等号行，命令使用绝对路径"""
        stdout = "ID_DRIVE_FLASH_SD=1\nIGNORED LINE\nID_FS_TYPE=exfat\n"
        commands: list[list[str]] = []

        def fake_run(command):
            commands.append(list(command))
            return _completed(stdout=stdout)

        monkeypatch.setattr(mounting, "_run", fake_run)
        assert mounting._read_udev_properties(Path("/dev/sdb1")) == {
            "ID_DRIVE_FLASH_SD": "1",
            "ID_FS_TYPE": "exfat",
        }
        assert commands[0][0] == mounting.UDEVADM_EXECUTABLE

    def test_command_failure_returns_empty(self, monkeypatch):
        """udevadm 失败时返回空字典"""
        monkeypatch.setattr(
            mounting, "_run", lambda _cmd: _completed(returncode=1, stderr="no udev")
        )
        assert mounting._read_udev_properties(Path("/dev/sdb1")) == {}

    def test_command_unavailable_returns_empty(self, monkeypatch):
        """udevadm 不存在时返回空字典"""

        def fail(_cmd):
            raise mounting.MountHelperError("command unavailable")

        monkeypatch.setattr(mounting, "_run", fail)
        assert mounting._read_udev_properties(Path("/dev/sdb1")) == {}


class TestCandidateValidation:
    """候选卷校验"""

    def test_accepts_usb_transport(self, monkeypatch):
        """USB 传输类型直接接受"""

        def fail_props(_path):
            raise AssertionError("udevadm should not be called")

        monkeypatch.setattr(
            mounting, "_read_lsblk_info", lambda _path: _info(tran="usb")
        )
        monkeypatch.setattr(mounting, "_read_udev_properties", fail_props)
        assert mounting._validate_candidate_device(Path("/dev/sdb1")).tran == "usb"

    @pytest.mark.parametrize(
        "info",
        [
            _info(tran="mmc"),
            _info(tran="", removable=True),
            _info(tran="", hotplug=True),
        ],
    )
    def test_accepts_mmc_or_removable(self, monkeypatch, info):
        """mmc、可移动或热插拔设备接受"""
        monkeypatch.setattr(mounting, "_read_lsblk_info", lambda _path: info)
        assert mounting._validate_candidate_device(Path("/dev/sdb1")) == info

    def test_accepts_flash_sd_property(self, monkeypatch):
        """PCIe 读卡器通过 ID_DRIVE_FLASH_SD=1 接受"""
        info = _info(tran="", removable=False, hotplug=False)
        monkeypatch.setattr(mounting, "_read_lsblk_info", lambda _path: info)
        monkeypatch.setattr(
            mounting,
            "_read_udev_properties",
            lambda _path: {"ID_DRIVE_FLASH_SD": "1"},
        )
        assert mounting._validate_candidate_device(Path("/dev/sdb1")) == info

    @pytest.mark.parametrize("fstype", ["ext4", ""])
    def test_rejects_unsupported_filesystem(self, monkeypatch, fstype):
        """非 exFAT/vfat/NTFS 文件系统拒绝"""
        monkeypatch.setattr(
            mounting, "_read_lsblk_info", lambda _path: _info(fstype=fstype)
        )
        with pytest.raises(
            mounting.MountHelperError, match="unsupported filesystem type"
        ):
            mounting._validate_candidate_device(Path("/dev/sdb1"))

    def test_rejects_non_removable_device(self, monkeypatch):
        """非可移动、非 Flash-SD 设备拒绝"""
        info = _info(tran="sata", removable=False, hotplug=False)
        monkeypatch.setattr(mounting, "_read_lsblk_info", lambda _path: info)
        monkeypatch.setattr(mounting, "_read_udev_properties", lambda _path: {})
        with pytest.raises(mounting.MountHelperError, match="not a removable"):
            mounting._validate_candidate_device(Path("/dev/sdb1"))


class TestFindMountTargets:
    """findmnt 挂载点查询"""

    def test_lists_targets(self, monkeypatch):
        """多行输出去除空行，命令使用绝对路径"""
        commands: list[list[str]] = []

        def fake_run(command):
            commands.append(list(command))
            return _completed(stdout="/mnt/a\n\n/mnt/b\n")

        monkeypatch.setattr(mounting, "_run", fake_run)
        assert mounting._find_mount_targets(Path("/dev/sdb1")) == ["/mnt/a", "/mnt/b"]
        assert commands[0][0] == mounting.FINDMNT_EXECUTABLE

    def test_not_mounted(self, monkeypatch):
        """返回码 1 表示未挂载"""
        monkeypatch.setattr(mounting, "_run", lambda _cmd: _completed(returncode=1))
        assert mounting._find_mount_targets(Path("/dev/sdb1")) == []

    def test_error(self, monkeypatch):
        """其他非零返回码报错"""
        monkeypatch.setattr(
            mounting,
            "_run",
            lambda _cmd: _completed(returncode=2, stderr="findmnt failed"),
        )
        with pytest.raises(mounting.MountHelperError, match="findmnt failed"):
            mounting._find_mount_targets(Path("/dev/sdb1"))


class TestRemoveEmptyDir:
    """空目录清理"""

    def test_removes_empty(self, tmp_path):
        """空目录被删除"""
        path = tmp_path / "empty"
        path.mkdir()
        mounting._remove_empty_dir(path)
        assert not path.exists()

    def test_keeps_non_empty(self, tmp_path):
        """非空目录保留且不抛异常"""
        path = tmp_path / "busy"
        path.mkdir()
        (path / "file").write_text("x", encoding="utf-8")
        mounting._remove_empty_dir(path)
        assert path.exists()


class TestMountUdevDevice:
    """只读挂载流程"""

    def _prepare_device(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        """创建临时 /dev、/sys 与挂载根目录"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        mount_root = tmp_path / "mnt"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        return mount_root, device_root, sys_root

    def test_invalid_name(self, tmp_path):
        """非法设备名在执行任何操作前拒绝"""
        with pytest.raises(mounting.MountHelperError, match="invalid device name"):
            mounting.mount_udev_device("../sdb1", mount_root=tmp_path / "mnt")

    def test_device_not_ready(self, tmp_path, monkeypatch):
        """设备节点等待超时后报错"""
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: False)
        with pytest.raises(mounting.MountHelperError, match="not ready"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=tmp_path / "mnt",
                device_root=tmp_path / "dev",
                sys_block_root=tmp_path / "sys",
            )

    def test_not_block_device(self, tmp_path, monkeypatch):
        """普通文件伪装设备节点被拒绝"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: False)
        with pytest.raises(mounting.MountHelperError, match="not a block device"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )

    def test_validation_error(self, tmp_path, monkeypatch):
        """候选卷校验失败向上抛出"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)

        def fail_validate(_path):
            raise mounting.MountHelperError("unsupported")

        monkeypatch.setattr(mounting, "_validate_candidate_device", fail_validate)
        with pytest.raises(mounting.MountHelperError, match="unsupported"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )

    def test_already_mounted_skips(self, tmp_path, monkeypatch):
        """已挂载在其他路径时直接跳过"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(
            mounting, "_find_mount_targets", lambda _path: ["/mnt/camera-card"]
        )

        result = mounting.mount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=device_root,
            sys_block_root=sys_root,
        )
        assert "already mounted at /mnt/camera-card" in result
        assert not (mount_root / "sdb1").exists()

    def test_occupied_mount_point(self, tmp_path, monkeypatch):
        """挂载点已被其他挂载占用时拒绝"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        mount_point = mount_root / "sdb1"
        mount_point.mkdir(parents=True)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])
        monkeypatch.setattr(mounting.os.path, "ismount", lambda _path: True)

        with pytest.raises(mounting.MountHelperError, match="already used"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )

    def test_prepare_mount_point_error(self, tmp_path, monkeypatch):
        """挂载根目录不可创建时报错"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        mount_root = tmp_path / "mnt-file"
        mount_root.write_text("not a dir", encoding="utf-8")
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])

        with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )

    def test_mount_point_not_real_directory_wrapped(self, tmp_path, monkeypatch):
        """挂载点路径是普通文件时包装为 cannot prepare mount point"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        mount_root.mkdir()
        (mount_root / "sdb1").write_text("not a dir", encoding="utf-8")
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])
        with patch.object(mounting, "_run") as run:
            with pytest.raises(
                mounting.MountHelperError, match="cannot prepare mount point"
            ):
                mounting.mount_udev_device(
                    "sdb1",
                    mount_root=mount_root,
                    device_root=device_root,
                    sys_block_root=sys_root,
                )
        run.assert_not_called()

    def test_mount_success_with_existing_mount_point(self, tmp_path, monkeypatch):
        """成功执行只读挂载并复用已有空挂载点目录"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        mount_point = mount_root / "sdb1"
        mount_point.mkdir(parents=True)
        commands: list[list[str]] = []
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])

        def fake_run(command):
            commands.append(list(command))
            return _completed(returncode=0)

        monkeypatch.setattr(mounting, "_run", fake_run)
        result = mounting.mount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=device_root,
            sys_block_root=sys_root,
        )
        assert f"Mounted {device_root / 'sdb1'} (exfat) at {mount_point}" in result
        owner_uid, owner_gid = mounting._resolve_mount_owner(None, None)
        assert commands == [
            [
                mounting.MOUNT_EXECUTABLE,
                "-o",
                mounting.build_mount_options(owner_uid, owner_gid),
                "--",
                str(device_root / "sdb1"),
                str(mount_point),
            ]
        ]

    def test_mount_success_without_existing_mount_point(self, tmp_path, monkeypatch):
        """挂载点不存在时自动创建"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])
        monkeypatch.setattr(mounting, "_run", lambda _cmd: _completed(returncode=0))

        result = mounting.mount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=device_root,
            sys_block_root=sys_root,
        )
        assert (mount_root / "sdb1").is_dir()
        assert "with options ro,nosuid,nodev,noexec" in result

    def test_mount_command_failure_cleans_mount_point(self, tmp_path, monkeypatch):
        """mount 失败时清理新建挂载点并报错"""
        mount_root, device_root, sys_root = self._prepare_device(tmp_path)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])
        monkeypatch.setattr(
            mounting,
            "_run",
            lambda _cmd: _completed(returncode=1, stderr="mount denied"),
        )

        with pytest.raises(mounting.MountHelperError, match="mount denied"):
            mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )
        assert not (mount_root / "sdb1").exists()


class TestUnmountUdevDevice:
    """卸载流程"""

    def test_invalid_name(self, tmp_path):
        """非法设备名拒绝"""
        with pytest.raises(mounting.MountHelperError, match="invalid device name"):
            mounting.unmount_udev_device("a/b", mount_root=tmp_path / "mnt")

    def test_not_mounted_by_helper(self, tmp_path, monkeypatch):
        """挂载在别处或未挂载时良性跳过并清理空目录"""
        mount_root = tmp_path / "mnt"
        mount_point = mount_root / "sdb1"
        mount_point.mkdir(parents=True)
        monkeypatch.setattr(
            mounting, "_find_mount_targets", lambda _path: ["/mnt/other"]
        )
        result = mounting.unmount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=tmp_path / "dev",
        )
        assert "nothing to unmount" in result
        assert not mount_point.exists()

    def test_unmount_success(self, tmp_path, monkeypatch):
        """卸载 helper 自己的挂载点"""
        mount_root = tmp_path / "mnt"
        mount_point = mount_root / "sdb1"
        mount_point.mkdir(parents=True)
        device_path = tmp_path / "dev" / "sdb1"
        commands: list[list[str]] = []

        def fake_find(_path):
            return [str(mount_point)]

        def fake_run(command):
            commands.append(list(command))
            return _completed(returncode=0)

        monkeypatch.setattr(mounting, "_find_mount_targets", fake_find)
        monkeypatch.setattr(mounting, "_run", fake_run)
        result = mounting.unmount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=tmp_path / "dev",
        )
        assert "Unmounted" in result
        assert commands == [[mounting.UMOUNT_EXECUTABLE, "--", str(mount_point)]]
        assert not mount_point.exists()
        assert device_path == tmp_path / "dev" / "sdb1"

    def test_unmount_failure(self, tmp_path, monkeypatch):
        """umount 失败时报错并保留挂载点"""
        mount_root = tmp_path / "mnt"
        mount_point = mount_root / "sdb1"
        mount_point.mkdir(parents=True)
        monkeypatch.setattr(
            mounting, "_find_mount_targets", lambda _path: [str(mount_point)]
        )
        monkeypatch.setattr(
            mounting,
            "_run",
            lambda _cmd: _completed(returncode=1, stderr="target is busy"),
        )
        with pytest.raises(mounting.MountHelperError, match="target is busy"):
            mounting.unmount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=tmp_path / "dev",
            )
        assert mount_point.exists()


class TestHelperMain:
    """受保护 helper 的独立命令行入口"""

    def test_shebang_uses_isolated_system_python(self):
        """helper 源文件首行使用系统 Python 且启用 -I 隔离模式"""
        first_line = Path(mounting.__file__).read_text(encoding="utf-8").splitlines()[0]
        assert first_line == "#!/usr/bin/python3 -I"

    @pytest.mark.parametrize(
        "argv",
        [["mount"], ["mount", "sdb1", "extra"], ["bogus", "sdb1"]],
    )
    def test_invalid_arguments(self, argv, capsys):
        """参数数量或动作非法时返回 2 并输出用法"""
        assert mounting.main(argv) == 2
        assert "usage:" in capsys.readouterr().err

    def test_mount_success(self, monkeypatch, capsys):
        """mount 动作成功输出结果并返回 0"""
        monkeypatch.setattr(mounting, "mount_udev_device", lambda device: f"m:{device}")
        assert mounting.main(["mount", "sdb1"]) == 0
        assert capsys.readouterr().out.strip() == "m:sdb1"

    def test_unmount_success(self, monkeypatch, capsys):
        """unmount 动作成功输出结果并返回 0"""
        monkeypatch.setattr(
            mounting, "unmount_udev_device", lambda device: f"u:{device}"
        )
        assert mounting.main(["unmount", "sdb1"]) == 0
        assert capsys.readouterr().out.strip() == "u:sdb1"

    def test_mount_failure(self, monkeypatch, capsys):
        """mount 失败输出 udev-mount 前缀并返回 1"""

        def fail(_device):
            raise mounting.MountHelperError("broken")

        monkeypatch.setattr(mounting, "mount_udev_device", fail)
        assert mounting.main(["mount", "sdb1"]) == 1
        captured = capsys.readouterr()
        assert "udev-mount: broken" in captured.err
        assert captured.out == ""

    def test_unmount_failure(self, monkeypatch, capsys):
        """unmount 失败输出 udev-unmount 前缀并返回 1"""

        def fail(_device):
            raise mounting.MountHelperError("busy")

        monkeypatch.setattr(mounting, "unmount_udev_device", fail)
        assert mounting.main(["unmount", "sdb1"]) == 1
        captured = capsys.readouterr()
        assert "udev-unmount: busy" in captured.err
        assert captured.out == ""

    def test_script_entrypoint_runs_main(self, monkeypatch):
        """作为脚本直接运行时执行 main 并以 SystemExit 返回退出码"""
        monkeypatch.setattr(sys, "argv", ["nas-photosync-udev-helper"])
        with pytest.raises(SystemExit) as exc_info:
            runpy.run_path(str(Path(mounting.__file__)), run_name="__main__")
        assert exc_info.value.code == 2


class TestPrivateMountPermissions:
    """挂载目录权限与运行用户隔离"""

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 权限/属主语义")
    def test_build_mount_options_includes_owner_and_umask(self):
        """挂载选项包含运行用户 uid/gid 与 umask=077"""
        options = mounting.build_mount_options(1000, 1001)
        assert options == "ro,nosuid,nodev,noexec,uid=1000,gid=1001,umask=077"

    @pytest.mark.parametrize(
        ("uid", "gid"),
        [(True, 1), (1, False), (-1, 1), (1, -1), ("1000", 1), (2**32, 1)],
    )
    def test_build_mount_options_rejects_invalid_ids(self, uid, gid):
        """非整数、布尔、负数或过大 ID 被拒绝"""
        with pytest.raises(mounting.MountHelperError, match="invalid (uid|gid)"):
            mounting.build_mount_options(uid, gid)

    def test_resolve_mount_owner_uses_sudo_ids(self, monkeypatch):
        """未显式传 UID/GID 时优先使用 sudo 环境变量"""
        monkeypatch.setenv("SUDO_UID", "1000")
        monkeypatch.setenv("SUDO_GID", "1001")
        assert mounting._resolve_mount_owner(None, None) == (1000, 1001)

    def test_resolve_mount_owner_falls_back_to_effective_ids(self, monkeypatch):
        """缺少 sudo 环境变量时回退到当前进程有效 UID/GID"""
        monkeypatch.delenv("SUDO_UID", raising=False)
        monkeypatch.delenv("SUDO_GID", raising=False)
        monkeypatch.setattr(mounting.os, "geteuid", lambda: 1234, raising=False)
        monkeypatch.setattr(mounting.os, "getegid", lambda: 2345, raising=False)
        assert mounting._resolve_mount_owner(None, None) == (1234, 2345)

    def test_resolve_mount_owner_without_posix_getters(self, monkeypatch):
        """缺少 geteuid/getegid 的平台回退到 0/0"""
        monkeypatch.delenv("SUDO_UID", raising=False)
        monkeypatch.delenv("SUDO_GID", raising=False)
        monkeypatch.delattr(mounting.os, "geteuid", raising=False)
        monkeypatch.delattr(mounting.os, "getegid", raising=False)
        assert mounting._resolve_mount_owner(None, None) == (0, 0)

    def test_resolve_mount_owner_ignores_partial_or_non_numeric_sudo(self, monkeypatch):
        """sudo 变量不完整或非数字时回退，不混用来源"""
        monkeypatch.setenv("SUDO_UID", "1000")
        monkeypatch.delenv("SUDO_GID", raising=False)
        monkeypatch.setattr(mounting.os, "geteuid", lambda: 12, raising=False)
        monkeypatch.setattr(mounting.os, "getegid", lambda: 34, raising=False)
        assert mounting._resolve_mount_owner(None, None) == (12, 34)

    @pytest.mark.parametrize(("uid", "gid"), [(1, None), (None, 1)])
    def test_resolve_mount_owner_requires_both_or_neither(self, uid, gid):
        """只传 UID 或只传 GID 时安全失败"""
        with pytest.raises(mounting.MountHelperError, match="both uid and gid"):
            mounting._resolve_mount_owner(uid, gid)

    def test_resolve_mount_owner_validates_explicit_ids(self):
        """显式 UID/GID 也经过范围与类型校验"""
        with pytest.raises(mounting.MountHelperError, match="invalid uid"):
            mounting._resolve_mount_owner(-1, 0)

    def test_resolve_account_ids_numeric(self):
        """支持数字形式的用户/组 ID"""
        assert mounting._resolve_account_ids("1000", "1001") == (1000, 1001)

    @pytest.mark.skipif(os.name == "nt", reason="依赖 POSIX pwd/grp")
    def test_resolve_account_ids_names(self):
        """用户名/组名解析为数字 ID"""
        import grp
        import pwd

        name = pwd.getpwuid(os.geteuid()).pw_name
        group = grp.getgrgid(os.getegid()).gr_name
        assert mounting._resolve_account_ids(name, group) == (
            os.geteuid(),
            os.getegid(),
        )

    @pytest.mark.parametrize(
        ("user", "group"),
        [
            ("bad user", "users"),
            ("user", "bad/group"),
            ("no-such-user-xyz", "users"),
            ("root", "no-such-group-xyz"),
        ],
    )
    def test_resolve_account_ids_rejects_invalid_or_missing(self, user, group):
        """非法字符或不存在的账户安全失败"""
        with pytest.raises(mounting.MountHelperError):
            mounting._resolve_account_ids(user, group)

    def test_resolve_account_ids_import_error(self, monkeypatch):
        """缺少 pwd/grp 的平台安全失败"""
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name in {"pwd", "grp"}:
                raise ImportError("unavailable")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr("builtins.__import__", fake_import)
        with pytest.raises(mounting.MountHelperError, match="cannot resolve"):
            mounting._resolve_account_ids("alice", "users")

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 权限/属主语义")
    def test_prepare_private_mount_dir_sets_0700_and_owner(self, tmp_path, monkeypatch):
        """通过目录 fd 执行 fchown/fchmod 收紧为 0700，不使用路径 chown/chmod"""
        target = tmp_path / "mnt"
        uid, gid = mounting._effective_owner()
        calls: list[tuple[int, int, int]] = []
        monkeypatch.setattr(
            mounting.os,
            "fchown",
            lambda fd, new_uid, new_gid: calls.append((fd, new_uid, new_gid)),
        )

        def fail_path_chown(*_args, **_kwargs):
            raise AssertionError("path-based chown must not be used")

        def fail_path_chmod(*_args, **_kwargs):
            raise AssertionError("path-based chmod must not be used")

        monkeypatch.setattr(mounting.os, "chown", fail_path_chown)
        monkeypatch.setattr(mounting.os, "chmod", fail_path_chmod)
        mounting._prepare_private_mount_dir(target, uid + 1, gid + 1, "mount root")
        assert target.is_dir()
        assert len(calls) == 1
        assert calls[0][1:] == (uid + 1, gid + 1)
        assert target.stat().st_mode & 0o777 == 0o700

    def test_prepare_private_mount_dir_rejects_relative(self, tmp_path):
        """非绝对路径拒绝准备"""
        with pytest.raises(mounting.MountHelperError, match="absolute path"):
            mounting._prepare_private_mount_dir(Path("relative"), 0, 0, "mount root")

    def test_prepare_private_mount_dir_rejects_symlink_and_file(self, tmp_path):
        """符号链接与普通文件均视为非目录"""
        target = tmp_path / "target"
        target.mkdir()
        link = tmp_path / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("当前平台无法创建目录符号链接")
        with pytest.raises(mounting.MountHelperError, match="not a real directory"):
            mounting._prepare_private_mount_dir(link, 0, 0, "mount root")

        file_path = tmp_path / "file"
        file_path.write_text("x", encoding="utf-8")
        with pytest.raises(mounting.MountHelperError, match="not a real directory"):
            mounting._prepare_private_mount_dir(file_path, 0, 0, "mount point")

    @pytest.mark.skipif(os.name != "posix", reason="POSIX fd 权限语义")
    def test_prepare_private_mount_dir_error_branches(self, tmp_path, monkeypatch):
        """mkdir/open/fchmod 失败均转换为 MountHelperError"""
        target = tmp_path / "mnt"
        real_mkdir = Path.mkdir

        def fail_mkdir(path, *args, **kwargs):
            raise OSError("mkdir failed")

        monkeypatch.setattr(Path, "mkdir", fail_mkdir)
        with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
            mounting._prepare_private_mount_dir(target, 0, 0, "mount root")
        monkeypatch.setattr(Path, "mkdir", real_mkdir)

        target.mkdir()

        def fail_fchmod(*_args):
            raise OSError("fchmod")

        monkeypatch.setattr(os, "fchmod", fail_fchmod)
        with pytest.raises(mounting.MountHelperError, match="cannot secure"):
            mounting._prepare_private_mount_dir(
                target, os.geteuid(), os.getegid(), "mount root"
            )

    @pytest.mark.skipif(os.name != "posix", reason="POSIX fd 权限语义")
    def test_open_private_mount_dir_failure_branches(self, tmp_path, monkeypatch):
        """fstat 失败、非目录与 open 失败均安全失败"""
        target = tmp_path / "mnt"
        target.mkdir()
        real_fstat = os.fstat

        def fail_fstat(fd):
            raise OSError("fstat failed")

        monkeypatch.setattr(os, "fstat", fail_fstat)
        with pytest.raises(mounting.MountHelperError, match="cannot access"):
            mounting._prepare_private_mount_dir(
                target, os.geteuid(), os.getegid(), "mount root"
            )
        monkeypatch.setattr(os, "fstat", real_fstat)

        def fake_fstat(fd):
            return types.SimpleNamespace(st_mode=stat.S_IFREG, st_uid=0, st_gid=0)

        monkeypatch.setattr(os, "fstat", fake_fstat)
        with pytest.raises(mounting.MountHelperError, match="not a real directory"):
            mounting._prepare_private_mount_dir(target, 0, 0, "mount root")
        monkeypatch.setattr(os, "fstat", real_fstat)

        real_open = os.open

        def fail_open(*_args, **_kwargs):
            raise OSError("open failed")

        monkeypatch.setattr(os, "open", fail_open)
        with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
            mounting._prepare_private_mount_dir(target, 0, 0, "mount root")
        monkeypatch.setattr(os, "open", real_open)

    @pytest.mark.skipif(os.name != "posix", reason="POSIX 符号链接语义")
    def test_open_private_mount_dir_parent_branches(self, tmp_path, monkeypatch):
        """已存在子目录复用；mkdir 失败与符号链接子项被拒绝"""
        root = tmp_path / "mnt"
        root.mkdir(mode=0o711)
        root_fd = os.open(root, mounting._open_directory_flags())
        try:
            uid, gid = mounting._effective_owner()
            existing = root / "sdb1"
            existing.mkdir()
            fd, info = mounting._open_private_mount_dir(
                existing,
                uid,
                gid,
                "mount point",
                mode=0o700,
                parent=(root_fd, "sdb1"),
            )
            os.close(fd)
            assert stat.S_ISDIR(info.st_mode)

            link = root / "sdc1"
            link.symlink_to(tmp_path, target_is_directory=True)
            with pytest.raises(mounting.MountHelperError, match="not a real directory"):
                mounting._open_private_mount_dir(
                    link,
                    uid,
                    gid,
                    "mount point",
                    mode=0o700,
                    parent=(root_fd, "sdc1"),
                )

            def fail_mkdir(*_args, **_kwargs):
                raise OSError("mkdir failed")

            monkeypatch.setattr(os, "mkdir", fail_mkdir)
            with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
                mounting._open_private_mount_dir(
                    root / "sdd1",
                    uid,
                    gid,
                    "mount point",
                    mode=0o700,
                    parent=(root_fd, "sdd1"),
                )
        finally:
            os.close(root_fd)

    def test_prepare_private_mount_dir_skips_posix_ops_on_windows(
        self, tmp_path, monkeypatch
    ):
        """os.name=nt 时跳过 POSIX 属主/权限操作"""
        target = tmp_path / "mnt"
        monkeypatch.setattr(mounting.os, "name", "nt")
        real_fchmod = os.fchmod

        def fail_fchmod(*_args):
            raise AssertionError("fchmod must not run on Windows branch")

        monkeypatch.setattr(mounting.os, "fchmod", fail_fchmod)
        mounting._prepare_private_mount_dir(target, 0, 0, "mount root")
        assert target.is_dir()

        file_path = tmp_path / "file"
        file_path.write_text("x", encoding="utf-8")
        with pytest.raises(mounting.MountHelperError, match="not a real directory"):
            mounting._prepare_private_mount_dir(file_path, 0, 0, "mount root")
        monkeypatch.setattr(mounting.os, "fchmod", real_fchmod)

    def test_open_private_mount_dir_windows_error_branches(self, tmp_path, monkeypatch):
        """Windows 分支的 mkdir/lstat/非目录错误均转换为 MountHelperError"""
        monkeypatch.setattr(mounting.os, "name", "nt")
        target = tmp_path / "mnt"
        real_mkdir = Path.mkdir

        def fail_mkdir(path, *args, **kwargs):
            raise OSError("mkdir failed")

        monkeypatch.setattr(Path, "mkdir", fail_mkdir)
        with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
            mounting._open_private_mount_dir(target, 0, 0, "mount root", mode=0o711)
        monkeypatch.setattr(Path, "mkdir", real_mkdir)

        target.write_text("not a dir", encoding="utf-8")
        fake_dir = tmp_path / "fake-dir"
        monkeypatch.setattr(Path, "mkdir", lambda *_args, **_kwargs: None)
        real_lstat = Path.lstat

        def fail_lstat(path):
            if path == fake_dir:
                raise OSError("lstat failed")
            return real_lstat(path)

        monkeypatch.setattr(Path, "lstat", fail_lstat)
        with pytest.raises(mounting.MountHelperError, match="cannot prepare"):
            mounting._open_private_mount_dir(fake_dir, 0, 0, "mount root", mode=0o711)
        monkeypatch.setattr(Path, "lstat", real_lstat)

        # mkdir 被替换为 no-op 时 lstat 仍发现普通文件/符号链接并拒绝
        with pytest.raises(mounting.MountHelperError, match="not a real directory"):
            mounting._open_private_mount_dir(target, 0, 0, "mount root", mode=0o711)

    @pytest.mark.skipif(os.name != "posix", reason="POSIX 目录 fd 语义")
    def test_open_private_mount_dir_parent_open_error(self, tmp_path, monkeypatch):
        """子目录项打开失败（非目录/符号链接错误）被映射为 not a real directory"""
        root = tmp_path / "mnt"
        root.mkdir()
        root_fd = os.open(root, mounting._open_directory_flags())
        try:
            bad = root / "bad"
            bad.write_text("file", encoding="utf-8")
            with pytest.raises(mounting.MountHelperError, match="not a real directory"):
                mounting._open_private_mount_dir(
                    bad,
                    0,
                    0,
                    "mount point",
                    mode=0o700,
                    parent=(root_fd, "bad"),
                )
        finally:
            os.close(root_fd)

    @pytest.mark.skipif(os.name != "posix", reason="POSIX 符号链接语义")
    def test_verify_mount_paths_oserror_and_mismatch(self, tmp_path, monkeypatch):
        """inode 复核遇到 lstat 失败或替换为符号链接时拒绝"""
        root = tmp_path / "mnt"
        point = root / "sdb1"
        point.mkdir(parents=True)
        root_info = root.lstat()
        point_info = point.lstat()
        root_fd = os.open(root, mounting._open_directory_flags())
        point_fd = os.open(point, mounting._open_directory_flags())
        try:
            point.rmdir()
            point.symlink_to(tmp_path, target_is_directory=True)
            with pytest.raises(mounting.MountHelperError, match="changed before mount"):
                mounting._verify_mount_paths(
                    root, root_fd, root_info, point, "sdb1", point_fd, point_info
                )
            point.unlink()
            root.rmdir()
            with pytest.raises(mounting.MountHelperError, match="changed before mount"):
                mounting._verify_mount_paths(
                    root, root_fd, root_info, point, "sdb1", point_fd, point_info
                )
        finally:
            os.close(point_fd)
            os.close(root_fd)

    @pytest.mark.skipif(os.name != "posix", reason="POSIX 符号链接语义")
    def test_verify_mount_paths_fallback_link_changed(self, tmp_path, monkeypatch):
        """非 fd 分支路径变为符号链接时拒绝"""
        root = tmp_path / "mnt"
        point = root / "sdb1"
        point.mkdir(parents=True)
        root_info = root.lstat()
        point_info = point.lstat()
        monkeypatch.setattr(mounting.os, "name", "nt")
        point.rmdir()
        point.symlink_to(tmp_path, target_is_directory=True)
        with pytest.raises(mounting.MountHelperError, match="changed before mount"):
            mounting._verify_mount_paths(
                root, -1, root_info, point, "sdb1", -1, point_info
            )

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 权限语义")
    def test_mount_udev_device_windows_fd_fallback(self, tmp_path, monkeypatch):
        """_open_private_mount_dir 返回占位 fd 时走路径分支并完成挂载调用"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        mount_root = tmp_path / "mnt"
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])

        def fake_open(path, uid, gid, label, *, mode, parent=None):
            """模拟 Windows 占位 fd 分支（路径仍真实创建）"""
            del uid, gid, label, parent
            path.mkdir(parents=True, exist_ok=True, mode=mode)
            return -1, path.lstat()

        monkeypatch.setattr(mounting, "_open_private_mount_dir", fake_open)
        with patch.object(
            mounting, "_run", return_value=_completed(returncode=0)
        ) as run:
            result = mounting.mount_udev_device(
                "sdb1",
                mount_root=mount_root,
                device_root=device_root,
                sys_block_root=sys_root,
            )
        assert "Mounted" in result
        assert run.called

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 权限语义")
    def test_mount_creates_private_root_with_owner_options(self, tmp_path, monkeypatch):
        """挂载根为 root/helper 所有 0711，挂载点 0700，mount 参数带 -- 与权限选项"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        mount_root = tmp_path / "mnt"
        commands: list[list[str]] = []
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])

        def fake_run(command):
            """记录挂载命令"""
            commands.append(list(command))
            return _completed(returncode=0)

        monkeypatch.setattr(mounting, "_run", fake_run)
        uid, gid = os.geteuid(), os.getegid()
        mounting.mount_udev_device(
            "sdb1",
            mount_root=mount_root,
            device_root=device_root,
            sys_block_root=sys_root,
            run_uid=uid,
            run_gid=gid,
        )
        assert mount_root.stat().st_mode & 0o777 == 0o711
        assert (mount_root / "sdb1").stat().st_mode & 0o777 == 0o700
        assert commands[0] == [
            mounting.MOUNT_EXECUTABLE,
            "-o",
            mounting.build_mount_options(uid, gid),
            "--",
            str(device_root / "sdb1"),
            str(mount_root / "sdb1"),
        ]

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 符号链接语义")
    def test_mount_rejects_preexisting_symlink_mount_point(self, tmp_path, monkeypatch):
        """预置为符号链接的挂载点在 mount 前被拒绝"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        mount_root = tmp_path / "mnt"
        mount_root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        outside_mode = outside.stat().st_mode & 0o777
        (mount_root / "sdb1").symlink_to(outside, target_is_directory=True)
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])
        with patch.object(mounting, "_run") as run:
            with pytest.raises(
                mounting.MountHelperError, match="cannot prepare mount point"
            ):
                mounting.mount_udev_device(
                    "sdb1",
                    mount_root=mount_root,
                    device_root=device_root,
                    sys_block_root=sys_root,
                )
        run.assert_not_called()
        assert outside.stat().st_mode & 0o777 == outside_mode

    @pytest.mark.skipif(os.name == "nt", reason="POSIX 符号链接语义")
    def test_mount_detects_mount_point_replaced_after_prepare(
        self, tmp_path, monkeypatch
    ):
        """准备完成到 mount 之间挂载点被替换为符号链接时 inode 复核拒绝"""
        device_root = tmp_path / "dev"
        sys_root = tmp_path / "sys"
        device_root.mkdir()
        (sys_root / "sdb1").mkdir(parents=True)
        (device_root / "sdb1").write_text("", encoding="utf-8")
        mount_root = tmp_path / "mnt"
        outside = tmp_path / "outside"
        outside.mkdir()
        monkeypatch.setattr(mounting, "_wait_for_device_paths", lambda *_args: True)
        monkeypatch.setattr(mounting, "_is_block_device", lambda _path: True)
        monkeypatch.setattr(
            mounting, "_validate_candidate_device", lambda _path: _info()
        )
        monkeypatch.setattr(mounting, "_find_mount_targets", lambda _path: [])

        original_open = mounting._open_private_mount_dir

        def racing_open(path, uid, gid, label, *, mode, parent=None):
            """返回 fd 后在挂载点路径上放置符号链接模拟竞态替换"""
            fd, info = original_open(path, uid, gid, label, mode=mode, parent=parent)
            if label == "mount point":
                os.rmdir(path)
                path.symlink_to(outside, target_is_directory=True)
            return fd, info

        monkeypatch.setattr(mounting, "_open_private_mount_dir", racing_open)
        with patch.object(mounting, "_run") as run:
            with pytest.raises(mounting.MountHelperError, match="changed before mount"):
                mounting.mount_udev_device(
                    "sdb1",
                    mount_root=mount_root,
                    device_root=device_root,
                    sys_block_root=sys_root,
                )
        run.assert_not_called()
        assert outside.is_dir()

    def test_verify_mount_paths_fallback_and_failures(self, tmp_path, monkeypatch):
        """非 POSIX fd 分支与目录替换/缺失错误均可处理"""
        root = tmp_path / "mnt"
        point = root / "sdb1"
        point.mkdir(parents=True)
        root_info = root.lstat()
        point_info = point.lstat()
        monkeypatch.setattr(mounting.os, "name", "nt")
        mounting._verify_mount_paths(root, -1, root_info, point, "sdb1", -1, point_info)
        point.rmdir()
        with pytest.raises(mounting.MountHelperError, match="changed before mount"):
            mounting._verify_mount_paths(
                root, -1, root_info, point, "sdb1", -1, point_info
            )

    def test_main_accepts_run_user_group_arguments(self, monkeypatch, capsys):
        """helper 入口支持 mount <device> <user> <group> 并转发 UID/GID"""
        calls: list[tuple[str, int, int]] = []
        monkeypatch.setattr(
            mounting, "_resolve_account_ids", lambda _user, _group: (1000, 1001)
        )

        def fake_mount(device, *, run_uid, run_gid):
            """记录设备与解析后的 UID/GID"""
            calls.append((device, run_uid, run_gid))
            return f"m:{device}:{run_uid}:{run_gid}"

        monkeypatch.setattr(mounting, "mount_udev_device", fake_mount)
        assert mounting.main(["mount", "sdb1", "alice", "users"]) == 0
        assert calls == [("sdb1", 1000, 1001)]
        assert capsys.readouterr().out.strip() == "m:sdb1:1000:1001"

    def test_main_invalid_account_returns_error(self, monkeypatch, capsys):
        """运行用户/组无法解析时输出错误并返回 1"""

        def fail(_user, _group):
            raise mounting.MountHelperError("cannot resolve")

        monkeypatch.setattr(mounting, "_resolve_account_ids", fail)
        assert mounting.main(["mount", "sdb1", "alice", "users"]) == 1
        captured = capsys.readouterr()
        assert "udev-mount: cannot resolve" in captured.err
