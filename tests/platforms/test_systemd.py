"""
``platforms.systemd`` 平台操作测试

只测试纯逻辑与命令封装；不会真的调用 systemctl、udevadm 或写入 /etc。
"""

from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace

import pytest

from nas_photosync.platforms import systemd

# systemd 集成仅在 Linux 上有意义；pwd 在 Windows 上不存在，
# 整个模块在非 POSIX 平台跳过，避免收集阶段失败。
pwd = pytest.importorskip("pwd")


class TestPlatformChecks:
    """平台与权限判断"""

    def test_is_linux(self, monkeypatch):
        """当前测试机按 sys.platform 判断"""
        monkeypatch.setattr(systemd.sys, "platform", "linux")
        assert systemd.is_linux() is True
        monkeypatch.setattr(systemd.sys, "platform", "win32")
        assert systemd.is_linux() is False

    def test_is_root(self, monkeypatch):
        """euid 为 0 时视为 root"""
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        assert systemd.is_root() is True
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        assert systemd.is_root() is False

    def test_is_root_without_geteuid(self, monkeypatch):
        """没有 geteuid 的平台不视为 root"""
        monkeypatch.delattr(os, "geteuid")
        assert systemd.is_root() is False


class TestResolveRunUser:
    """运行用户解析"""

    def test_explicit_user(self):
        """显式用户名优先于 SUDO_USER"""
        name = pwd.getpwuid(os.getuid()).pw_name
        user, group, home = systemd.resolve_run_user(name, {"SUDO_USER": "other"})
        assert user == name
        assert group
        assert home.is_dir()

    def test_sudo_user(self, monkeypatch):
        """没有 --user 时使用 SUDO_USER"""
        name = pwd.getpwuid(os.getuid()).pw_name
        monkeypatch.setenv("SUDO_USER", name)
        user, _group, _home = systemd.resolve_run_user(None, os.environ)
        assert user == name

    def test_missing_user_is_rejected(self):
        """无法确定用户时拒绝继续"""
        with pytest.raises(systemd.SystemIntegrationError):
            systemd.resolve_run_user(None, {})

    def test_root_is_rejected(self):
        """直接以 root 运行且没有 --user 时拒绝"""
        with pytest.raises(systemd.SystemIntegrationError):
            systemd.resolve_run_user(None, {"SUDO_USER": "root"})

    def test_unknown_user(self, monkeypatch):
        """用户不存在"""
        monkeypatch.setattr(
            pwd, "getpwnam", lambda _name: (_ for _ in ()).throw(KeyError)
        )
        with pytest.raises(systemd.SystemIntegrationError):
            systemd.resolve_run_user("nobody", {})

    def test_home_missing(self, monkeypatch, tmp_path):
        """主目录不存在"""
        entry = SimpleNamespace(pw_dir=str(tmp_path / "missing"), pw_gid=1000)
        monkeypatch.setattr(pwd, "getpwnam", lambda _name: entry)
        with pytest.raises(systemd.SystemIntegrationError):
            systemd.resolve_run_user("someone", {})

    def test_group_missing(self, monkeypatch, tmp_path):
        """主组不存在"""
        entry = SimpleNamespace(pw_dir=str(tmp_path), pw_gid=1000)
        monkeypatch.setattr(pwd, "getpwnam", lambda _name: entry)
        import grp

        monkeypatch.setattr(
            grp, "getgrgid", lambda _gid: (_ for _ in ()).throw(KeyError)
        )
        with pytest.raises(systemd.SystemIntegrationError):
            systemd.resolve_run_user("someone", {})


class TestRunCommand:
    """系统命令封装"""

    def test_success(self, monkeypatch):
        """普通命令以最小干净环境执行成功"""
        captured: dict[str, object] = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            captured["kwargs"] = kwargs

        monkeypatch.setattr(systemd.subprocess, "run", fake_run)
        systemd.run_command(["/usr/bin/true"])
        assert captured["command"] == ["/usr/bin/true"]
        env = captured["kwargs"]["env"]
        assert env["PATH"] == systemd.CLEAN_PATH
        assert env["LC_ALL"] == "C"
        assert "LD_PRELOAD" not in env

    @pytest.mark.parametrize("command", [[], ["true"], ["systemctl", "daemon-reload"]])
    def test_relative_command_rejected(self, command):
        """相对命令名在调用前拒绝"""
        with pytest.raises(systemd.SystemIntegrationError, match="absolute path"):
            systemd.run_command(command)

    def test_missing_command(self):
        """命令不存在"""
        with pytest.raises(systemd.SystemIntegrationError, match="command not found"):
            systemd.run_command(["/usr/bin/definitely-not-a-real-command"])

    def test_non_zero_exit_reports_stderr(self):
        """非零返回码带出 stderr"""
        with pytest.raises(systemd.SystemIntegrationError, match="failed"):
            systemd.run_command(["/bin/sh", "-c", "echo boom >&2; exit 3"])

    def test_non_zero_exit_without_output(self, monkeypatch):
        """非零返回码没有输出时也给出可读错误"""
        command = [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"]
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                subprocess.CalledProcessError(1, command)
            ),
        )
        with pytest.raises(systemd.SystemIntegrationError, match="command failed"):
            systemd.run_command(command)

    def test_os_error_is_wrapped(self, monkeypatch):
        """底层 OSError 转换为系统集成错误"""
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("denied")),
        )
        with pytest.raises(systemd.SystemIntegrationError, match="cannot run"):
            systemd.run_command([systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"])


class TestCommandWrappers:
    """重载与定时器包装函数"""

    def test_reload_commands(self, monkeypatch):
        """重载 systemd 与 udev 使用绝对路径"""
        calls: list[list[str]] = []
        monkeypatch.setattr(systemd, "run_command", calls.append)
        systemd.reload_systemd()
        systemd.reload_udev()
        assert calls == [
            [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"],
            [systemd.UDEVADM_EXECUTABLE, "control", "--reload-rules"],
        ]

    def test_timer_commands(self, monkeypatch):
        """启用与禁用定时器使用绝对路径和固定单元"""
        calls: list[list[str]] = []
        monkeypatch.setattr(systemd, "run_command", calls.append)
        systemd.enable_timers()
        systemd.disable_timers()
        assert calls[0][:3] == [
            systemd.SYSTEMCTL_EXECUTABLE,
            "enable",
            "--now",
        ]
        assert calls[1][:3] == [
            systemd.SYSTEMCTL_EXECUTABLE,
            "disable",
            "--now",
        ]
        assert list(systemd.TIMER_UNITS) == calls[0][3:]
