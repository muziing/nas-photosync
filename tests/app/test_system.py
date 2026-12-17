"""
``app.system`` 系统集成的模板渲染与文件操作测试

所有文件操作使用 tmp_path；systemd/udev 命令通过 monkeypatch 替换，
不会触碰真实系统目录。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from nas_photosync.app import system
from nas_photosync.platforms import systemd


@pytest.fixture
def context(tmp_path: Path) -> system.SystemContext:
    """构造渲染上下文，可执行文件与主目录都位于临时目录"""
    executable = tmp_path / "bin" / "nasphotosync"
    executable.parent.mkdir()
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    return system.SystemContext(
        executable=executable,
        user="alice",
        group="users",
        home=home,
    )


class TestPlatformWrappers:
    """对 CLI 暴露的平台判断包装"""

    def test_wrappers_delegate(self, monkeypatch):
        """包装函数只转发到 platforms.systemd"""
        monkeypatch.setattr(systemd, "is_linux", lambda: True)
        monkeypatch.setattr(systemd, "is_root", lambda: True)
        assert system.is_linux() is True
        assert system.is_root() is True


class TestResolveExecutable:
    """可执行文件解析"""

    def test_explicit_path(self, tmp_path):
        """显式路径优先"""
        executable = tmp_path / "nasphotosync"
        executable.write_text("", encoding="utf-8")
        assert system.resolve_executable(str(executable)) == executable.resolve()

    def test_path_lookup(self, monkeypatch, tmp_path):
        """未指定时使用 PATH 中的 nasphotosync"""
        executable = tmp_path / "nasphotosync"
        executable.write_text("", encoding="utf-8")
        monkeypatch.setattr(system.shutil, "which", lambda _name: str(executable))
        assert system.resolve_executable(None) == executable.resolve()

    def test_fallback_to_argv0(self, monkeypatch, tmp_path):
        """PATH 中没有时回退到 sys.argv[0]"""
        executable = tmp_path / "nasphotosync"
        executable.write_text("", encoding="utf-8")
        monkeypatch.setattr(system.shutil, "which", lambda _name: None)
        monkeypatch.setattr(system.sys, "argv", [str(executable)])
        assert system.resolve_executable(None) == executable.resolve()

    def test_missing_file(self, tmp_path):
        """路径不存在时报错"""
        with pytest.raises(systemd.SystemIntegrationError, match="not found"):
            system.resolve_executable(str(tmp_path / "missing"))


class TestBuildContext:
    """渲染上下文构建"""

    def test_build_context(self, monkeypatch, tmp_path):
        """组合用户信息与可执行文件"""
        executable = tmp_path / "nasphotosync"
        executable.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            systemd,
            "resolve_run_user",
            lambda _user, _env: ("alice", "users", tmp_path),
        )
        context = system.build_context(
            None,
            str(executable),
            environ={},
        )
        assert context.user == "alice"
        assert context.group == "users"
        assert context.home == tmp_path
        assert context.executable == executable.resolve()
        assert context.executable_dir == executable.resolve().parent


class TestTemplates:
    """包内模板读取与渲染"""

    @pytest.mark.parametrize(
        "name",
        [
            system.UDEV_RULE_TEMPLATE,
            system.TRIGGER_UNIT_TEMPLATE,
            system.AUTOMOUNT_DROPIN_TEMPLATE,
            *system.TIMER_TEMPLATES,
        ],
    )
    def test_read_all_templates(self, name: str):
        """所有发布模板都能从包内读取"""
        text = system.read_template(name)
        assert text and not text.startswith("\n")

    def test_missing_template(self):
        """模板缺失时报错"""
        with pytest.raises(systemd.SystemIntegrationError, match="template not found"):
            system.read_template("systemd/does-not-exist.service")

    def test_render_replaces_all_tokens(self, context: system.SystemContext):
        """渲染后不残留占位符"""
        rendered = system.render_template(
            "@EXECUTABLE@ @EXECUTABLE_DIR@ @RUN_USER@ @RUN_GROUP@ @RUN_HOME@",
            context,
        )
        assert str(context.executable) in rendered
        assert "@" not in rendered
        assert context.user in rendered

    def test_render_unknown_token(self, context: system.SystemContext):
        """未知占位符视为模板错误"""
        with pytest.raises(systemd.SystemIntegrationError, match="placeholder"):
            system.render_template("@UNKNOWN@", context)


class TestFileOperations:
    """受管文件写入与删除"""

    def test_create_file(self, tmp_path):
        """新文件被创建并设置权限"""
        path = tmp_path / "sub" / "file.conf"
        action = system.write_file(path, "hello\n", dry_run=False)
        assert action.action == system.ACTION_CREATE
        assert path.read_text(encoding="utf-8") == "hello\n"
        mode = path.stat().st_mode & 0o777
        if sys.platform == "win32":
            # Windows 的 chmod 只可靠表达只读位，不保留 Unix 的 0644 组合。
            assert mode & 0o600 == 0o600
        else:
            assert mode == 0o644

    def test_create_file_dry_run(self, tmp_path):
        """预览模式不创建文件"""
        path = tmp_path / "file.conf"
        action = system.write_file(path, "hello\n", dry_run=True)
        assert action.action == system.ACTION_CREATE
        assert not path.exists()

    def test_unchanged_file(self, tmp_path):
        """内容一致时保持原文件与 mtime"""
        path = tmp_path / "file.conf"
        path.write_text("same\n", encoding="utf-8")
        before = path.stat().st_mtime_ns
        action = system.write_file(path, "same\n", dry_run=False)
        assert action.action == system.ACTION_UNCHANGED
        assert path.stat().st_mtime_ns == before

    def test_update_file_creates_backup(self, tmp_path):
        """内容变化时先备份再原子替换"""
        path = tmp_path / "file.conf"
        path.write_text("old\n", encoding="utf-8")
        action = system.write_file(path, "new\n", dry_run=False)
        assert action.action == system.ACTION_UPDATE
        assert action.backup is not None
        assert action.backup.read_text(encoding="utf-8") == "old\n"
        assert path.read_text(encoding="utf-8") == "new\n"

    def test_update_file_dry_run(self, tmp_path):
        """预览模式报告备份路径但不写文件"""
        path = tmp_path / "file.conf"
        path.write_text("old\n", encoding="utf-8")
        action = system.write_file(path, "new\n", dry_run=True)
        assert action.action == system.ACTION_UPDATE
        assert action.backup is not None
        assert not action.backup.exists()
        assert path.read_text(encoding="utf-8") == "old\n"

    def test_unreadable_file_is_replaced(self, tmp_path, monkeypatch):
        """读取旧内容失败时仍按更新处理"""
        path = tmp_path / "file.conf"
        path.write_text("old\n", encoding="utf-8")
        original = Path.read_text

        def fake_read_text(self, *args, **kwargs):
            if self == path:
                raise OSError("unreadable")
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", fake_read_text)
        action = system.write_file(path, "new\n", dry_run=True)
        assert action.action == system.ACTION_UPDATE
        assert action.backup is not None

    def test_remove_file(self, tmp_path):
        """删除存在的受管文件"""
        path = tmp_path / "file.conf"
        path.write_text("x", encoding="utf-8")
        action = system.remove_file(path, dry_run=False)
        assert action.action == system.ACTION_REMOVE
        assert not path.exists()

    def test_remove_missing_file(self, tmp_path):
        """文件不存在时报告 already absent"""
        action = system.remove_file(tmp_path / "missing", dry_run=False)
        assert action.action == system.ACTION_MISSING

    def test_remove_dry_run(self, tmp_path):
        """预览模式不删除文件"""
        path = tmp_path / "file.conf"
        path.write_text("x", encoding="utf-8")
        action = system.remove_file(path, dry_run=True)
        assert action.action == system.ACTION_REMOVE
        assert path.exists()


class TestInstallUdev:
    """udev 规则与触发服务安装"""

    def test_install(self, context, tmp_path, monkeypatch):
        """写入规则与服务并重载"""
        calls: list[str] = []
        monkeypatch.setattr(systemd, "reload_udev", lambda: calls.append("udev"))
        monkeypatch.setattr(systemd, "reload_systemd", lambda: calls.append("systemd"))

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )

        assert calls == ["udev", "systemd"]
        assert [action.action for action in report.actions] == [
            system.ACTION_CREATE,
            system.ACTION_CREATE,
        ]
        assert report.commands == [
            ["udevadm", "control", "--reload-rules"],
            ["systemctl", "daemon-reload"],
        ]
        rule = (tmp_path / "rules" / system.UDEV_RULE_NAME).read_text(encoding="utf-8")
        unit = (tmp_path / "units" / system.TRIGGER_UNIT_NAME).read_text(
            encoding="utf-8"
        )
        assert system.TOKEN_RE.search(rule) is None
        assert f"ExecStart={context.executable}" in unit
        assert f"User={context.user}" in unit
        assert not system.automount_dropin_path(tmp_path / "units").exists()

    def test_install_automount(self, context, tmp_path, monkeypatch):
        """启用 automount 时写入 drop-in 且不残留占位符"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
        )

        assert [action.action for action in report.actions] == [
            system.ACTION_CREATE,
            system.ACTION_CREATE,
            system.ACTION_CREATE,
        ]
        dropin = system.automount_dropin_path(tmp_path / "units")
        text = dropin.read_text(encoding="utf-8")
        assert system.TOKEN_RE.search(text) is None
        assert f"ExecStartPre=+{context.executable} system udev-mount %i" in text
        assert f"ExecStopPost=+{context.executable} system udev-unmount %i" in text

    def test_install_without_automount_preserves_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """不带 --automount 重新安装不删除已有 drop-in"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        before = dropin.read_text(encoding="utf-8")

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )

        assert len(report.actions) == 2
        assert dropin.read_text(encoding="utf-8") == before

    def test_install_dry_run(self, context, tmp_path, monkeypatch):
        """预览模式不写文件、不重载"""
        monkeypatch.setattr(
            systemd, "reload_udev", lambda: pytest.fail("must not reload")
        )
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            dry_run=True,
        )
        assert report.dry_run is True
        assert not (tmp_path / "rules" / system.UDEV_RULE_NAME).exists()
        assert not (tmp_path / "units" / system.TRIGGER_UNIT_NAME).exists()
        assert not system.automount_dropin_path(tmp_path / "units").exists()

    def test_install_automount_dry_run(self, context, tmp_path, monkeypatch):
        """automount 预览模式同样不写 drop-in"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
            dry_run=True,
        )
        assert len(report.actions) == 3
        assert all(action.action == system.ACTION_CREATE for action in report.actions)
        assert not system.automount_dropin_path(tmp_path / "units").exists()

    def test_uninstall(self, context, tmp_path, monkeypatch):
        """删除已安装文件与 drop-in 并重载"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        assert dropin.exists()
        calls: list[str] = []
        monkeypatch.setattr(systemd, "reload_udev", lambda: calls.append("udev"))
        monkeypatch.setattr(systemd, "reload_systemd", lambda: calls.append("systemd"))

        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )
        assert calls == ["udev", "systemd"]
        assert [action.action for action in report.actions] == [
            system.ACTION_REMOVE,
            system.ACTION_REMOVE,
            system.ACTION_REMOVE,
        ]
        assert not dropin.exists()
        assert not dropin.parent.exists()

    def test_uninstall_keeps_non_empty_dropin_dir(self, context, tmp_path, monkeypatch):
        """drop-in 目录中还有其他文件时只删除受管文件"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        extra = dropin.parent / "custom.conf"
        extra.write_text("[Service]\n", encoding="utf-8")

        system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )
        assert not dropin.exists()
        assert extra.exists()

    def test_uninstall_when_missing(self, tmp_path, monkeypatch):
        """没有受管文件时不执行命令"""
        monkeypatch.setattr(
            systemd, "reload_udev", lambda: pytest.fail("must not reload")
        )
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )
        assert report.commands == []
        assert all(action.action == system.ACTION_MISSING for action in report.actions)

    def test_uninstall_dry_run(self, context, tmp_path, monkeypatch):
        """预览模式不删除文件"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )
        monkeypatch.setattr(
            systemd, "reload_udev", lambda: pytest.fail("must not reload")
        )
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            dry_run=True,
        )
        assert report.dry_run is True
        assert (tmp_path / "units" / system.TRIGGER_UNIT_NAME).exists()

    def test_uninstall_automount_dry_run_keeps_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """预览卸载不删除 drop-in 或目录"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            dry_run=True,
        )
        assert report.dry_run is True
        assert dropin.exists()
        assert dropin.parent.exists()

    def test_remove_empty_dir_missing(self, tmp_path):
        """目录不存在时静默跳过清理"""
        system._remove_empty_dir(tmp_path / "missing", dry_run=False)


class TestInstallTimers:
    """定时维护任务安装"""

    def test_install(self, context, tmp_path, monkeypatch):
        """写入四个单元并启用 timer"""
        calls: list[str] = []
        monkeypatch.setattr(systemd, "reload_systemd", lambda: calls.append("reload"))
        monkeypatch.setattr(systemd, "enable_timers", lambda: calls.append("enable"))

        report = system.install_timers(context, unit_dir=tmp_path / "units")

        assert calls == ["reload", "enable"]
        assert len(report.actions) == 4
        assert all(action.action == system.ACTION_CREATE for action in report.actions)
        for name in system.TIMER_FILE_NAMES:
            text = (tmp_path / "units" / name).read_text(encoding="utf-8")
            assert system.TOKEN_RE.search(text) is None
        service_text = (tmp_path / "units" / systemd.RECONCILE_SERVICE).read_text(
            encoding="utf-8"
        )
        assert context.user in service_text

    def test_install_dry_run(self, context, tmp_path, monkeypatch):
        """预览模式不写文件、不启用"""
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        monkeypatch.setattr(
            systemd, "enable_timers", lambda: pytest.fail("must not enable")
        )
        report = system.install_timers(
            context,
            unit_dir=tmp_path / "units",
            dry_run=True,
        )
        assert report.dry_run is True
        assert not (tmp_path / "units").exists()

    def test_uninstall(self, context, tmp_path, monkeypatch):
        """停止并删除已安装单元"""
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        monkeypatch.setattr(systemd, "enable_timers", lambda: None)
        system.install_timers(context, unit_dir=tmp_path / "units")
        calls: list[str] = []
        monkeypatch.setattr(systemd, "disable_timers", lambda: calls.append("disable"))
        monkeypatch.setattr(systemd, "reload_systemd", lambda: calls.append("reload"))

        report = system.uninstall_timers(unit_dir=tmp_path / "units")
        assert calls == ["disable", "reload"]
        assert all(action.action == system.ACTION_REMOVE for action in report.actions)

    def test_uninstall_when_missing(self, tmp_path, monkeypatch):
        """没有受管单元时不执行 systemctl"""
        monkeypatch.setattr(
            systemd, "disable_timers", lambda: pytest.fail("must not disable")
        )
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        report = system.uninstall_timers(unit_dir=tmp_path / "units")
        assert report.commands == []
        assert all(action.action == system.ACTION_MISSING for action in report.actions)

    def test_uninstall_without_timer_files_skips_disable(self, tmp_path, monkeypatch):
        """只剩 service 文件时不调用 disable"""
        unit_dir = tmp_path / "units"
        unit_dir.mkdir()
        (unit_dir / systemd.RECONCILE_SERVICE).write_text("[Unit]\n", encoding="utf-8")
        monkeypatch.setattr(
            systemd, "disable_timers", lambda: pytest.fail("must not disable")
        )
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)

        report = system.uninstall_timers(unit_dir=unit_dir)
        assert report.commands == [["systemctl", "daemon-reload"]]
        assert not (unit_dir / systemd.RECONCILE_SERVICE).exists()

    def test_uninstall_dry_run(self, context, tmp_path, monkeypatch):
        """预览模式不删除单元"""
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        monkeypatch.setattr(systemd, "enable_timers", lambda: None)
        system.install_timers(context, unit_dir=tmp_path / "units")
        monkeypatch.setattr(
            systemd, "disable_timers", lambda: pytest.fail("must not disable")
        )
        monkeypatch.setattr(
            systemd, "reload_systemd", lambda: pytest.fail("must not reload")
        )
        report = system.uninstall_timers(
            unit_dir=tmp_path / "units",
            dry_run=True,
        )
        assert report.dry_run is True
        assert (tmp_path / "units" / system.TIMER_FILE_NAMES[0]).exists()


class TestHelpers:
    """辅助函数"""

    def test_managed_paths(self, tmp_path):
        """受管路径包含规则、触发服务、automount drop-in 与四个定时单元"""
        paths = system.managed_paths(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
        )
        assert paths[0] == tmp_path / "rules" / system.UDEV_RULE_NAME
        assert paths[1] == tmp_path / "units" / system.TRIGGER_UNIT_NAME
        assert paths[2] == system.automount_dropin_path(tmp_path / "units")
        assert len(paths) == 7

    def test_command_text(self):
        """命令格式化为可读文本"""
        assert system.command_text(["systemctl", "daemon-reload"]) == (
            "systemctl daemon-reload"
        )

    def test_timestamp(self):
        """备份时间戳格式稳定"""
        value = system._timestamp()
        assert len(value) == 15
        assert value[8] == "-"
