"""
``nasphotosync system`` 命令测试

只验证参数分发、权限检查和输出；安装函数本身由 ``tests/app/test_system.py``
覆盖，这里全部用 monkeypatch 替换。
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock

from nas_photosync.app import system as system_app
from nas_photosync.app.system import (
    ACTION_CREATE,
    ACTION_MISSING,
    ACTION_REMOVE,
    ACTION_UNCHANGED,
    ACTION_UPDATE,
    FileAction,
    InstallReport,
)
from nas_photosync.cli.commands import system as command
from nas_photosync.cli.parser import build_parser


def _args(action: str, **overrides: object) -> Namespace:
    """构造 system 子命令参数"""
    values: dict[str, object] = {
        "system_command": action,
        "dry_run": False,
        "user": None,
        "executable": None,
        "config": None,
        "lang": "auto",
    }
    values.update(overrides)
    return Namespace(**values)


def _report(*, dry_run: bool = False) -> InstallReport:
    """构造包含各种文件动作的安装报告"""
    actions = [
        FileAction(Path("/tmp/new"), ACTION_CREATE),
        FileAction(Path("/tmp/changed"), ACTION_UPDATE, Path("/tmp/changed.bak")),
        FileAction(Path("/tmp/gone"), ACTION_REMOVE),
        FileAction(Path("/tmp/absent"), ACTION_MISSING),
        FileAction(Path("/tmp/same"), ACTION_UNCHANGED),
    ]
    commands = [["systemctl", "daemon-reload"]]
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


class TestSystemParser:
    """system 子命令参数解析"""

    def test_install_options(self):
        """install 子命令支持 dry-run/user/executable/automount"""
        args = build_parser().parse_args(
            [
                "system",
                "install-udev",
                "--dry-run",
                "--user",
                "alice",
                "--executable",
                "/opt/bin/nasphotosync",
                "--automount",
            ]
        )
        assert args.system_command == "install-udev"
        assert args.dry_run is True
        assert args.user == "alice"
        assert args.executable == "/opt/bin/nasphotosync"
        assert args.automount is True
        assert args.func is command.cmd_system

    def test_udev_helper_parsers(self):
        """内部 udev-mount / udev-unmount 接收设备名"""
        mount_args = build_parser().parse_args(["system", "udev-mount", "sdb1"])
        assert mount_args.system_command == "udev-mount"
        assert mount_args.device == "sdb1"
        assert mount_args.func is command.cmd_system

        unmount_args = build_parser().parse_args(
            ["system", "udev-unmount", "mmcblk0p1"]
        )
        assert unmount_args.system_command == "udev-unmount"
        assert unmount_args.device == "mmcblk0p1"
        assert unmount_args.func is command.cmd_system

    def test_status_options(self):
        """status 支持显式可执行文件"""
        args = build_parser().parse_args(
            ["system", "status", "--executable", "/opt/bin/nasphotosync"]
        )
        assert args.system_command == "status"
        assert args.executable == "/opt/bin/nasphotosync"

    def test_uninstall_options(self):
        """uninstall 子命令支持 dry-run"""
        args = build_parser().parse_args(["system", "uninstall-timers", "--dry-run"])
        assert args.system_command == "uninstall-timers"
        assert args.dry_run is True


class TestSystemStatus:
    """status 输出"""

    def test_non_linux(self, monkeypatch, capsys):
        """非 Linux 返回 2"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: False)
        assert command.cmd_system(_args("status")) == 2
        assert "Linux" in capsys.readouterr().out

    def test_status_lists_managed_files(self, monkeypatch, tmp_path, capsys):
        """列出已安装与未安装的受管文件"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        existing = tmp_path / "existing"
        existing.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            command,
            "resolve_executable",
            lambda _explicit: tmp_path / "nasphotosync",
        )
        monkeypatch.setattr(
            command,
            "managed_paths",
            lambda: [existing, tmp_path / "missing"],
        )

        assert command.cmd_system(_args("status")) == 0
        output = capsys.readouterr().out
        assert "已安装" in output
        assert "未安装" in output
        assert str(existing) in output

    def test_status_without_executable(self, monkeypatch, tmp_path, capsys):
        """找不到可执行文件时仍然显示文件状态"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(
            command,
            "resolve_executable",
            lambda _explicit: (_ for _ in ()).throw(
                system_app.SystemIntegrationError("missing")
            ),
        )
        monkeypatch.setattr(command, "managed_paths", lambda: [])

        assert command.cmd_system(_args("status")) == 0
        assert "未找到" in capsys.readouterr().out


class TestSystemDispatch:
    """安装与卸载分发"""

    def test_root_required(self, monkeypatch, capsys):
        """非 root 且不是 dry-run 时返回 2"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: False)
        assert command.cmd_system(_args("install-udev")) == 2
        assert "sudo" in capsys.readouterr().out

    def test_install_udev(self, monkeypatch, capsys):
        """安装 udev 调用渲染函数并输出结果"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        context = MagicMock()
        monkeypatch.setattr(command, "build_context", lambda *_args: context)
        calls: list[object] = []

        def fake_install(ctx, *, dry_run, automount):
            calls.append((ctx, dry_run, automount))
            return _report()

        monkeypatch.setattr(command, "install_udev", fake_install)

        assert command.cmd_system(_args("install-udev", automount=True)) == 0
        assert calls == [(context, False, True)]
        output = capsys.readouterr().out
        assert "创建" in output
        assert "备份" in output
        assert "udev 规则与触发服务已安装" in output

    def test_udev_mount_dispatch(self, monkeypatch):
        """udev-mount 以 root 执行并转发设备名"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        calls: list[str] = []
        monkeypatch.setattr(
            command,
            "mount_udev_device",
            lambda device: calls.append(device) or 0,
        )

        assert command.cmd_system(_args("udev-mount", device="sdb1")) == 0
        assert calls == ["sdb1"]

    def test_udev_unmount_dispatch(self, monkeypatch):
        """udev-unmount 以 root 执行并转发设备名"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        calls: list[str] = []
        monkeypatch.setattr(
            command,
            "unmount_udev_device",
            lambda device: calls.append(device) or 0,
        )

        assert command.cmd_system(_args("udev-unmount", device="sdb1")) == 0
        assert calls == ["sdb1"]

    def test_udev_mount_requires_root(self, monkeypatch, capsys):
        """非 root 手工调用 helper 返回 2"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: False)
        assert command.cmd_system(_args("udev-mount", device="sdb1")) == 2
        assert "sudo" in capsys.readouterr().out

    def test_install_timers(self, monkeypatch, capsys):
        """安装定时任务"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        monkeypatch.setattr(command, "build_context", lambda *_args: MagicMock())
        monkeypatch.setattr(
            command, "install_timers", lambda *_args, **_kwargs: _report()
        )

        assert command.cmd_system(_args("install-timers")) == 0
        assert "定时维护任务已安装并启用" in capsys.readouterr().out

    def test_uninstall_udev(self, monkeypatch, capsys):
        """卸载 udev"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        monkeypatch.setattr(command, "uninstall_udev", lambda **_kwargs: _report())

        assert command.cmd_system(_args("uninstall-udev")) == 0
        assert "udev 规则与触发服务已移除" in capsys.readouterr().out

    def test_uninstall_timers(self, monkeypatch, capsys):
        """卸载定时任务"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        monkeypatch.setattr(command, "uninstall_timers", lambda **_kwargs: _report())

        assert command.cmd_system(_args("uninstall-timers")) == 0
        assert "定时维护任务已停止并移除" in capsys.readouterr().out

    def test_dry_run_as_normal_user(self, monkeypatch, capsys):
        """普通用户可以预览并看到将执行的命令"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: False)
        monkeypatch.setattr(command, "build_context", lambda *_args: MagicMock())
        monkeypatch.setattr(
            command,
            "install_udev",
            lambda *_args, **_kwargs: _report(dry_run=True),
        )

        assert command.cmd_system(_args("install-udev", dry_run=True)) == 0
        output = capsys.readouterr().out
        assert "将执行" in output
        assert "预览模式" in output
        assert "installed" not in output

    def test_error_is_reported(self, monkeypatch, capsys):
        """系统集成错误返回 1"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        monkeypatch.setattr(command, "build_context", lambda *_args: MagicMock())
        monkeypatch.setattr(
            command,
            "install_udev",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                system_app.SystemIntegrationError("boom")
            ),
        )

        assert command.cmd_system(_args("install-udev")) == 1
        assert "boom" in capsys.readouterr().out

    def test_unknown_action(self, monkeypatch, capsys):
        """未知动作返回 2"""
        monkeypatch.setattr(command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(command.system_app, "is_root", lambda: True)
        assert command.cmd_system(_args("bogus")) == 2
        assert "未知" in capsys.readouterr().out


class TestReportOutput:
    """_print_report 输出分支"""

    def test_dry_run_report(self, capsys):
        """预览报告列出所有动作和命令"""
        command._print_report(_report(dry_run=True))
        output = capsys.readouterr().out
        for marker in ("创建", "更新", "删除", "已不存在", "未变化"):
            assert marker in output
        assert "将执行" in output
        assert "预览模式" in output

    def test_executed_report(self, capsys):
        """实际执行后报告命令"""
        command._print_report(_report(dry_run=False))
        output = capsys.readouterr().out
        assert "已执行:" in output
        assert "预览模式" not in output
