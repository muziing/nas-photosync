"""
``app.system`` 系统集成的模板渲染与文件操作测试

所有文件操作使用 tmp_path；systemd/udev 命令通过 monkeypatch 替换，
不会触碰真实系统目录。
"""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from nas_photosync.app import system
from nas_photosync.platforms import mounting, systemd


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
            "@CLI_COMMAND@ @CLI_BIN_DIR@ @RUN_USER@ @RUN_GROUP@ @RUN_HOME@",
            context,
        )
        assert str(context.executable) in rendered
        assert "@" not in rendered
        assert context.user in rendered

    def test_render_unknown_token(self, context: system.SystemContext):
        """未知占位符视为模板错误"""
        with pytest.raises(systemd.SystemIntegrationError, match="placeholder"):
            system.render_template("@UNKNOWN@", context)

    def test_render_escapes_systemd_specifiers(self, context):
        """路径和用户值中的 % 被转义为 %%，模板自身的 %i 保持不变"""
        special = system.SystemContext(
            executable=context.home / "100%" / "nasphotosync",
            user="alice%ops",
            group="users%team",
            home=context.home / "home%",
            udev_helper=context.home / "libexec%" / "helper",
        )
        rendered = system.render_template(
            "ExecStart=@CLI_COMMAND@ @RUN_USER@ @RUN_GROUP@ @RUN_HOME@ "
            "@UDEV_HELPER@ %i",
            special,
        )
        assert "100%%" in rendered
        assert "alice%%ops" in rendered
        assert "users%%team" in rendered
        assert "home%%" in rendered
        assert "libexec%%" in rendered
        assert rendered.endswith(" %i")

    def test_render_automount_escapes_user_group_percent(self, context):
        """automount drop-in 的用户/组特殊字符经过 % 转义并保留 %i"""
        special = replace(
            context,
            user="alice%ops",
            group="users%team",
            udev_helper=context.home / "libexec%" / "helper",
        )
        rendered = system.render_template(
            system.read_template(system.AUTOMOUNT_DROPIN_TEMPLATE), special
        )
        helper_rendered = str(special.udev_helper).replace("%", "%%")
        assert (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper_rendered} mount %i alice%%ops users%%team"
        ) in rendered
        assert (
            "ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin"
            in rendered
        )
        assert helper_rendered in rendered

    @pytest.mark.parametrize(
        ("field", "bad_value"),
        [
            ("user", "alice\nExecStart=/bin/sh"),
            ("group", "users\r"),
            ("home", "/home/\x00evil"),
            ("executable", "/tmp/evil\x1b"),
            ("udev_helper", "/usr/libexec/evil\x7f"),
        ],
    )
    def test_render_rejects_control_characters(self, context, field, bad_value):
        """占位符取值含换行、NUL、ESC、DEL 等控制字符时拒绝渲染"""
        if field == "user":
            broken = replace(context, user=bad_value)
        elif field == "group":
            broken = replace(context, group=bad_value)
        elif field == "home":
            broken = replace(context, home=Path(bad_value))
        elif field == "executable":
            broken = replace(context, executable=Path(bad_value))
        else:
            broken = replace(context, udev_helper=Path(bad_value))
        with pytest.raises(systemd.SystemIntegrationError, match="control character"):
            system.render_template(
                "@RUN_USER@ @RUN_GROUP@ @RUN_HOME@ @CLI_COMMAND@ @UDEV_HELPER@", broken
            )

    def test_render_rejects_c1_control_character(self, context):
        """C1 控制字符同样拒绝"""
        broken = replace(context, user="alice\u0085")
        with pytest.raises(systemd.SystemIntegrationError, match="control character"):
            system.render_template("@RUN_USER@", broken)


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

    def test_atomic_write_cleans_temp_on_replace_failure(self, tmp_path, monkeypatch):
        """os.replace 失败时清理随机临时文件"""
        path = tmp_path / "file.conf"

        def fail_replace(_src, _dst):
            raise OSError("replace failed")

        monkeypatch.setattr(system.os, "replace", fail_replace)
        with pytest.raises(OSError, match="replace failed"):
            system.write_file(path, "data", dry_run=False)
        assert not path.exists()
        assert list(tmp_path.glob(".file.conf.*.tmp")) == []

    def test_atomic_write_closes_fd_on_fdopen_failure(self, tmp_path, monkeypatch):
        """fdopen 失败时关闭 mkstemp 打开的 fd 并清理临时文件"""

        def fail_fdopen(_fd, *_args, **_kwargs):
            raise OSError("fdopen failed")

        monkeypatch.setattr(system.os, "fdopen", fail_fdopen)
        path = tmp_path / "file.conf"
        with pytest.raises(OSError, match="fdopen failed"):
            system._atomic_write(path, "data")
        assert list(tmp_path.glob(".file.conf.*.tmp")) == []

    def test_atomic_write_handles_mkstemp_failure(self, tmp_path, monkeypatch):
        """mkstemp 失败时不触及目标文件"""

        def fail_mkstemp(*_args, **_kwargs):
            raise OSError("mkstemp failed")

        monkeypatch.setattr("nas_photosync.core.fsutil.tempfile.mkstemp", fail_mkstemp)
        path = tmp_path / "file.conf"
        with pytest.raises(OSError, match="mkstemp failed"):
            system._atomic_write(path, "data")
        assert list(tmp_path.glob(".file.conf.*.tmp")) == []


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
            [systemd.UDEVADM_EXECUTABLE, "control", "--reload-rules"],
            [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"],
        ]
        rule = (tmp_path / "rules" / system.UDEV_RULE_NAME).read_text(encoding="utf-8")
        unit = (tmp_path / "units" / system.TRIGGER_UNIT_NAME).read_text(
            encoding="utf-8"
        )
        assert system.TOKEN_RE.search(rule) is None
        assert f"ExecStart={context.executable}" in unit
        assert f"User={context.user}" in unit
        assert "XDG_RUNTIME_DIR=" not in unit
        assert "DBUS_SESSION_BUS_ADDRESS=" not in unit
        assert not system.automount_dropin_path(tmp_path / "units").exists()

    def test_install_automount(self, context, tmp_path, monkeypatch):
        """启用 automount 时安装受保护 helper 与 drop-in 且不残留占位符"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )

        assert [action.action for action in report.actions] == [
            system.ACTION_CREATE,
            system.ACTION_CREATE,
            system.ACTION_CREATE,
            system.ACTION_CREATE,
        ]
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        assert helper.is_file()
        helper_text = helper.read_text(encoding="utf-8")
        assert helper_text.startswith("#!/usr/bin/python3 -I\n")
        source_path = Path(mounting.__file__).resolve()
        assert helper_text == source_path.read_text(encoding="utf-8")
        if sys.platform != "win32":
            assert helper.stat().st_mode & 0o777 == 0o755
            assert helper_dir.stat().st_mode & 0o777 == 0o755

        dropin = system.automount_dropin_path(tmp_path / "units")
        text = dropin.read_text(encoding="utf-8")
        assert system.TOKEN_RE.search(text) is None
        clean_prefix = (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin"
        )
        assert (
            f"{clean_prefix} {helper} mount %i {context.user} {context.group}" in text
        )
        stop_prefix = "ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin"
        assert f"{stop_prefix} {helper} unmount %i" in text
        assert "@CLI_BIN_DIR@" not in text
        assert str(context.executable) not in text

        unit = (tmp_path / "units" / system.TRIGGER_UNIT_NAME).read_text(
            encoding="utf-8"
        )
        assert "Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin" in unit
        assert f"Environment=PATH={context.executable_dir}" not in unit

    def test_install_without_automount_preserves_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """不带 --automount 重新安装不删除已有 drop-in 与 helper"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        before = dropin.read_text(encoding="utf-8")
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        helper_before = helper.read_text(encoding="utf-8")

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
        )

        assert len(report.actions) == 2
        assert dropin.read_text(encoding="utf-8") == before
        assert helper.read_text(encoding="utf-8") == helper_before

    def test_install_without_automount_migrates_legacy_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """旧版不安全 drop-in 在不带 --automount 重装时自动迁移"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.parent.mkdir(parents=True)
        legacy = (
            "[Unit]\nAfter=dev-%i.device\n\n[Service]\n"
            f"ExecStartPre=+{context.executable} system udev-mount %i\n"
            f"ExecStopPost=+{context.executable} system udev-unmount %i\n"
        )
        dropin.write_text(legacy, encoding="utf-8")

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert [action.action for action in report.actions] == [
            system.ACTION_CREATE,
            system.ACTION_CREATE,
            system.ACTION_CREATE,
            system.ACTION_UPDATE,
        ]
        update = report.actions[-1]
        assert update.backup is not None
        assert update.backup.read_text(encoding="utf-8") == legacy
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        assert helper.exists()
        text = dropin.read_text(encoding="utf-8")
        assert "system udev-mount" not in text
        assert "system udev-unmount" not in text
        assert f"{helper} mount %i {context.user} {context.group}" in text
        assert str(context.executable) not in text

    def test_install_without_automount_migrates_user_cli_path(
        self, context, tmp_path, monkeypatch
    ):
        """root 前缀引用当前 CLI 路径时也触发迁移"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        opt_executable = Path("/opt/nasphotosync/bin/nasphotosync")
        opt_context = replace(context, executable=opt_executable)
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.parent.mkdir(parents=True)
        dropin.write_text(
            f"[Service]\nExecStartPre=+{opt_executable.as_posix()} custom-mount %i\n",
            encoding="utf-8",
        )

        report = system.install_udev(
            opt_context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert len(report.actions) == 4
        text = dropin.read_text(encoding="utf-8")
        assert "custom-mount" not in text
        assert opt_executable.as_posix() not in text

    def test_install_without_automount_no_migration_for_usr_bin_cli(
        self, context, tmp_path, monkeypatch
    ):
        """/usr/bin/nasphotosync 上下文下新格式 drop-in 不应因 /usr/bin/env 误迁移"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        usr_bin_context = replace(context, executable=Path("/usr/bin/nasphotosync"))
        system.install_udev(
            usr_bin_context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        before = dropin.read_text(encoding="utf-8")

        report = system.install_udev(
            usr_bin_context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert [action.action for action in report.actions] == [
            system.ACTION_UNCHANGED,
            system.ACTION_UNCHANGED,
        ]
        assert dropin.read_text(encoding="utf-8") == before

    def test_install_without_automount_preserves_safe_custom_usr_bin_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """/usr/bin/* 安全自定义 root 指令不会被误迁移"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        usr_bin_context = replace(context, executable=Path("/usr/bin/nasphotosync"))
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.parent.mkdir(parents=True)
        custom = (
            "[Service]\n"
            "ExecStartPre=+/usr/bin/true\n"
            "ExecReload=+/usr/bin/custom-helper reload\n"
        )
        dropin.write_text(custom, encoding="utf-8")

        report = system.install_udev(
            usr_bin_context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert len(report.actions) == 2
        assert dropin.read_text(encoding="utf-8") == custom
        assert not helper_dir.exists()

    def test_install_without_automount_preserves_safe_custom_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """安全的自定义 drop-in 不被自动迁移或覆盖"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.parent.mkdir(parents=True)
        custom = (
            "[Service]\n# custom safe drop-in\n"
            "ExecStart=/bin/true\nExecStartPre=+/bin/true\n"
        )
        dropin.write_text(custom, encoding="utf-8")

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert len(report.actions) == 2
        assert dropin.read_text(encoding="utf-8") == custom
        assert not helper_dir.exists()

    def test_dropin_legacy_detector_flags_user_path_marker(self, context):
        """root 前缀引用用户可写目录时判定为需要迁移"""
        content = "ExecStartPre=+/home/alice/tools/mount-helper mount %i\n"
        assert system._dropin_needs_migration(content, context) is True

    def test_dropin_legacy_detector_matches_exec_token_exactly(self, context):
        """Exec 指令族全部识别，CLI 路径按首命令 token 精确匹配"""
        usr_bin_context = replace(context, executable=Path("/usr/bin/nasphotosync"))
        assert (
            system._dropin_needs_migration(
                "ExecCondition=+/usr/bin/nasphotosync condition\n",
                usr_bin_context,
            )
            is True
        )
        assert (
            system._dropin_needs_migration(
                'ExecReload=+"/usr/bin/nasphotosync" reload\n',
                usr_bin_context,
            )
            is True
        )
        assert (
            system._dropin_needs_migration(
                "ExecReload=+/home/alice/.venv/bin/python -m nas_photosync "
                "system udev-mount %i\n",
                usr_bin_context,
            )
            is True
        )
        assert (
            system._dropin_needs_migration(
                "ExecStartPre=+/usr/bin/nasphotosync-helper mount %i\n",
                usr_bin_context,
            )
            is False
        )
        assert (
            system._dropin_needs_migration(
                'ExecStartPre=+"/usr/bin/nasphotosync unmatched\n',
                usr_bin_context,
            )
            is False
        )

    def test_dropin_legacy_detector_migrates_old_helper_without_run_user(self, context):
        """SEC-03 helper drop-in 未传运行用户/组时判定为需要迁移"""
        helper = context.udev_helper.as_posix()
        old = (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper} mount %i\n"
            "ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper} unmount %i\n"
        )
        assert system._dropin_needs_migration(old, context) is True
        new = (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper} mount %i {context.user} {context.group}\n"
            "ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper} unmount %i\n"
        )
        assert system._dropin_needs_migration(new, context) is False

    def test_dropin_legacy_detector_handles_malformed_quotes_for_old_helper(
        self, context
    ):
        """含未闭合引号的旧 helper 行仍按首 token/末尾 %i 判定迁移"""
        content = (
            f'ExecStartPre=+"/usr/bin/env {context.udev_helper.as_posix()} mount %i\n'
        )
        assert system._dropin_needs_migration(content, context) is True

    def test_install_without_automount_migrates_old_helper_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """旧 helper 格式 drop-in 在不带 --automount 重装时自动升级"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.parent.mkdir(parents=True)
        old = (
            "[Service]\n"
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            f"{helper.as_posix()} mount %i\n"
        )
        dropin.write_text(old, encoding="utf-8")

        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=False,
        )

        assert len(report.actions) == 4
        updated = dropin.read_text(encoding="utf-8")
        assert f"{helper} mount %i {context.user} {context.group}" in updated
        assert report.actions[-1].backup is not None
        assert report.actions[-1].backup.read_text(encoding="utf-8") == old

    def test_existing_dropin_unreadable_fails_closed(
        self, context, tmp_path, monkeypatch
    ):
        """已有 drop-in 存在但不可读取时安全失败"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        dropin = system.automount_dropin_path(tmp_path / "units")
        dropin.mkdir(parents=True)

        with pytest.raises(
            systemd.SystemIntegrationError, match="cannot inspect existing"
        ):
            system.install_udev(
                context,
                unit_dir=tmp_path / "units",
                rules_dir=tmp_path / "rules",
                helper_dir=tmp_path / "libexec",
                automount=False,
            )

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
        """automount 预览模式不写 drop-in 或 helper"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        report = system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
            dry_run=True,
        )
        assert len(report.actions) == 4
        assert all(action.action == system.ACTION_CREATE for action in report.actions)
        assert not system.automount_dropin_path(tmp_path / "units").exists()
        assert not helper_dir.exists()

    def test_uninstall(self, context, tmp_path, monkeypatch):
        """删除已安装文件、helper 与 drop-in 并重载"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        assert dropin.exists()
        assert helper.exists()
        calls: list[str] = []
        monkeypatch.setattr(systemd, "reload_udev", lambda: calls.append("udev"))
        monkeypatch.setattr(systemd, "reload_systemd", lambda: calls.append("systemd"))

        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
        )
        assert calls == ["udev", "systemd"]
        assert [action.action for action in report.actions] == [
            system.ACTION_REMOVE,
            system.ACTION_REMOVE,
            system.ACTION_REMOVE,
            system.ACTION_REMOVE,
        ]
        assert not dropin.exists()
        assert not dropin.parent.exists()
        assert not helper.exists()
        assert not helper_dir.exists()

    def test_uninstall_keeps_non_empty_dropin_dir(self, context, tmp_path, monkeypatch):
        """drop-in 目录中还有其他文件时只删除受管文件"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        extra = dropin.parent / "custom.conf"
        extra.write_text("[Service]\n", encoding="utf-8")

        system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
        )
        assert not dropin.exists()
        assert extra.exists()
        assert not (helper_dir / systemd.UDEV_HELPER_NAME).exists()
        assert not helper_dir.exists()

    def test_uninstall_keeps_non_empty_helper_dir(self, context, tmp_path, monkeypatch):
        """helper 目录中有额外文件时保留目录"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        extra = helper_dir / "custom.file"
        extra.write_text("keep", encoding="utf-8")

        system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
        )
        assert not (helper_dir / systemd.UDEV_HELPER_NAME).exists()
        assert extra.exists()
        assert helper_dir.exists()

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
            helper_dir=tmp_path / "libexec",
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
            helper_dir=tmp_path / "libexec",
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
            helper_dir=tmp_path / "libexec",
            dry_run=True,
        )
        assert report.dry_run is True
        assert (tmp_path / "units" / system.TRIGGER_UNIT_NAME).exists()

    def test_uninstall_automount_dry_run_keeps_dropin(
        self, context, tmp_path, monkeypatch
    ):
        """预览卸载不删除 drop-in、helper 或目录"""
        monkeypatch.setattr(systemd, "reload_udev", lambda: None)
        monkeypatch.setattr(systemd, "reload_systemd", lambda: None)
        helper_dir = tmp_path / "libexec"
        system.install_udev(
            context,
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            automount=True,
        )
        dropin = system.automount_dropin_path(tmp_path / "units")
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        report = system.uninstall_udev(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=helper_dir,
            dry_run=True,
        )
        assert report.dry_run is True
        assert dropin.exists()
        assert dropin.parent.exists()
        assert helper.exists()
        assert helper_dir.exists()

    def test_remove_empty_dir_missing(self, tmp_path):
        """目录不存在时静默跳过清理"""
        system._remove_empty_dir(tmp_path / "missing", dry_run=False)


class TestHelperSecurity:
    """受保护 udev helper 安装的安全校验"""

    def test_install_uid_returns_current_euid(self):
        """POSIX 上返回 effective uid"""
        if sys.platform == "win32":
            assert system._install_uid() == 0
        else:
            assert system._install_uid() == os.geteuid()

    def test_install_uid_fallback_without_geteuid(self, monkeypatch):
        """缺少 geteuid 的平台回退为 0"""
        monkeypatch.setattr(system, "os", object())
        assert system._install_uid() == 0

    @pytest.mark.skipif(sys.platform == "win32", reason="符号链接测试仅适用于 POSIX")
    def test_helper_dir_symlink_rejected(self, tmp_path):
        """helper 目录是符号链接时拒绝安装"""
        target = tmp_path / "real-dir"
        target.mkdir()
        link = tmp_path / "libexec"
        link.symlink_to(target, target_is_directory=True)
        with pytest.raises(systemd.SystemIntegrationError, match="real directory"):
            system._ensure_helper_dir(link)

    def test_helper_dir_non_directory_rejected(self, tmp_path):
        """helper 目录位置是普通文件时拒绝"""
        path = tmp_path / "libexec"
        path.write_text("file", encoding="utf-8")
        with pytest.raises(systemd.SystemIntegrationError, match="real directory"):
            system._ensure_helper_dir(path)

    def test_helper_dir_owner_untrusted_rejected(self, tmp_path, monkeypatch):
        """helper 目录属主不是安装用户时拒绝"""
        path = tmp_path / "libexec"
        path.mkdir()
        monkeypatch.setattr(system, "_install_uid", lambda: 424242)
        with pytest.raises(systemd.SystemIntegrationError, match="untrusted owner"):
            system._ensure_helper_dir(path)

    def test_helper_dir_mkdir_error_wrapped(self, tmp_path, monkeypatch):
        """创建 helper 目录本身失败时转换为系统集成错误"""
        path = tmp_path / "libexec"
        original_mkdir = Path.mkdir

        def fail_mkdir(self, *args, **kwargs):
            if self == path:
                raise PermissionError("denied")
            return original_mkdir(self, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", fail_mkdir)
        with pytest.raises(
            systemd.SystemIntegrationError, match="cannot create udev helper"
        ):
            system._ensure_helper_dir(path)

    def test_helper_dir_create_error_wrapped(self, tmp_path):
        """父路径不可创建时转换为系统集成错误"""
        blocker = tmp_path / "blocker"
        blocker.write_text("file", encoding="utf-8")
        with pytest.raises(
            systemd.SystemIntegrationError, match="cannot create udev helper"
        ):
            system._ensure_helper_dir(blocker / "libexec")

    @pytest.mark.skipif(sys.platform == "win32", reason="权限位测试仅适用于 POSIX")
    def test_helper_dir_permissions_restricted(self, tmp_path):
        """已存在且组/其他可写的 helper 目录会被收紧为 0755"""
        path = tmp_path / "libexec"
        path.mkdir()
        path.chmod(0o777)
        system._ensure_helper_dir(path)
        assert path.stat().st_mode & 0o777 == 0o755

    @pytest.mark.skipif(sys.platform == "win32", reason="权限位测试仅适用于 POSIX")
    def test_helper_dir_chmod_failure_wrapped(self, tmp_path, monkeypatch):
        """收紧权限失败时转换为系统集成错误"""
        path = tmp_path / "libexec"
        path.mkdir()
        path.chmod(0o777)
        monkeypatch.setattr(
            system.os,
            "chmod",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("denied")),
        )
        with pytest.raises(
            systemd.SystemIntegrationError, match="cannot restrict udev helper"
        ):
            system._ensure_helper_dir(path)

    @pytest.mark.skipif(sys.platform == "win32", reason="符号链接测试仅适用于 POSIX")
    def test_helper_target_symlink_rejected(self, tmp_path):
        """helper 目标为符号链接时拒绝覆盖"""
        target = tmp_path / "elsewhere"
        target.write_text("keep", encoding="utf-8")
        link = tmp_path / "helper"
        link.symlink_to(target)
        with pytest.raises(systemd.SystemIntegrationError, match="not a regular file"):
            system._validate_helper_target(link)

    def test_helper_target_directory_rejected(self, tmp_path):
        """helper 目标是目录时拒绝"""
        path = tmp_path / "helper"
        path.mkdir()
        with pytest.raises(systemd.SystemIntegrationError, match="not a regular file"):
            system._validate_helper_target(path)

    def test_helper_target_owner_untrusted_rejected(self, tmp_path, monkeypatch):
        """helper 目标属主不可信时拒绝"""
        path = tmp_path / "helper"
        path.write_text("x", encoding="utf-8")
        monkeypatch.setattr(system, "_install_uid", lambda: 424242)
        with pytest.raises(systemd.SystemIntegrationError, match="untrusted owner"):
            system._validate_helper_target(path)

    def test_helper_unchanged_path_tightens_mode(self, tmp_path):
        """helper 内容相同但权限被放宽时重新收紧为 0755"""
        helper_dir = tmp_path / "libexec"
        action = system._install_udev_helper(helper_dir, dry_run=False)
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        assert action.action == system.ACTION_CREATE
        if sys.platform != "win32":
            helper.chmod(0o644)
            second = system._install_udev_helper(helper_dir, dry_run=False)
            assert second.action == system.ACTION_UNCHANGED
            assert helper.stat().st_mode & 0o777 == 0o755

    def test_helper_unchanged_chmod_failure_wrapped(self, tmp_path, monkeypatch):
        """重新收紧 helper 权限失败时转换为系统集成错误"""
        if sys.platform == "win32":
            pytest.skip("权限位测试仅适用于 POSIX")
        helper_dir = tmp_path / "libexec"
        system._install_udev_helper(helper_dir, dry_run=False)
        helper = helper_dir / systemd.UDEV_HELPER_NAME
        original_chmod = system.os.chmod

        def fail_helper_chmod(path, mode, *args, **kwargs):
            if Path(path) == helper:
                raise OSError("chmod denied")
            return original_chmod(path, mode, *args, **kwargs)

        monkeypatch.setattr(system.os, "chmod", fail_helper_chmod)
        with pytest.raises(
            systemd.SystemIntegrationError, match="cannot secure udev helper"
        ):
            system._install_udev_helper(helper_dir, dry_run=False)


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
        assert report.commands == [[systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"]]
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
        """受管路径包含规则、触发服务、drop-in、helper 与四个定时单元"""
        paths = system.managed_paths(
            unit_dir=tmp_path / "units",
            rules_dir=tmp_path / "rules",
            helper_dir=tmp_path / "libexec",
        )
        assert paths[0] == tmp_path / "rules" / system.UDEV_RULE_NAME
        assert paths[1] == tmp_path / "units" / system.TRIGGER_UNIT_NAME
        assert paths[2] == system.automount_dropin_path(tmp_path / "units")
        assert paths[3] == tmp_path / "libexec" / systemd.UDEV_HELPER_NAME
        assert len(paths) == 8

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
