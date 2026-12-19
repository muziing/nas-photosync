"""
``platforms.mounting`` 自动挂载/卸载底层测试

所有外部命令都通过替换 ``mounting._run`` 模拟，sysfs 与设备节点使用
``tmp_path`` 或 monkeypatch 构造，不会挂载真实设备或触碰宿主 ``/dev``。
"""

from __future__ import annotations

import json
import runpy
import stat
import subprocess
import sys
import types
from pathlib import Path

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
        assert commands == [
            [
                mounting.MOUNT_EXECUTABLE,
                "-o",
                mounting.MOUNT_OPTIONS,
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
        assert commands == [[mounting.UMOUNT_EXECUTABLE, str(mount_point)]]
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
