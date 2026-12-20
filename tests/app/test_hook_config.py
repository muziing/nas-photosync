"""
外部命令钩子配置解析与 doctor 检查测试
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.config_models import HookCommandSettings
from nas_photosync.app.doctor import (
    DOCTOR_OK,
    DOCTOR_WARNING,
    _check_hook_commands,
)


def make_config(tmp_path: Path) -> Config:
    """创建带临时配置文件的 Config"""
    return Config(config_path=str(tmp_path / "config.yaml"))


def set_commands(config: Config, commands: object) -> None:
    """替换原始 hooks.commands 配置"""
    config._config["hooks"]["commands"] = commands


class TestHookConfigDefaults:
    """默认配置与属性测试"""

    def test_default_hooks_disabled(self, tmp_path):
        """默认没有外部命令钩子"""
        config = make_config(tmp_path)
        assert config.hooks["commands"] == []
        assert config.hook_command_settings() == ()

    def test_hooks_non_mapping_falls_back_empty(self, tmp_path):
        """hooks 不是映射时按空配置处理"""
        config = make_config(tmp_path)
        config._config["hooks"] = "bad"
        assert config.hooks == {}
        assert config.hook_command_settings() == ()

    def test_commands_not_list_disables_all(self, tmp_path, caplog):
        """commands 不是列表时禁用所有钩子并告警"""
        config = make_config(tmp_path)
        set_commands(config, {"command": ["hook"]})
        with caplog.at_level(logging.WARNING):
            assert config.hook_command_settings() == ()
        assert "hooks.commands must be a list" in caplog.text


class TestHookConfigValid:
    """合法钩子配置解析"""

    def test_parses_list_and_string_commands(self, tmp_path):
        """支持 argv 列表与字符串，事件规范化并去重，默认超时 10 秒"""
        config = make_config(tmp_path)
        set_commands(
            config,
            [
                {
                    "command": ["/usr/bin/hook", "--flag", ""],
                    "events": [" FAILURE ", "partial", "failure"],
                },
                {
                    "command": "python -m hook --flag",
                    "events": ["success"],
                    "timeout_sec": 2.5,
                },
            ],
        )

        settings = config.hook_command_settings()

        assert settings == (
            HookCommandSettings(
                command=("/usr/bin/hook", "--flag", ""),
                events=("failure", "partial"),
                timeout_sec=10.0,
            ),
            HookCommandSettings(
                command=("python", "-m", "hook", "--flag"),
                events=("success",),
                timeout_sec=2.5,
            ),
        )

    def test_int_timeout_is_normalized(self, tmp_path):
        """整数超时转换为浮点数"""
        config = make_config(tmp_path)
        set_commands(
            config,
            [{"command": ["hook"], "events": ["dry_run"], "timeout_sec": 3}],
        )
        assert config.hook_command_settings()[0].timeout_sec == 3.0

    def test_lifecycle_events_are_valid_and_normalized(self, tmp_path):
        """started/ejected 为合法事件，支持大小写规范化与去重"""
        config = make_config(tmp_path)
        set_commands(
            config,
            [
                {
                    "command": ["hook"],
                    "events": [" STARTED ", "ejected", "started"],
                }
            ],
        )

        settings = config.hook_command_settings()

        assert len(settings) == 1
        assert settings[0].events == ("started", "ejected")


class TestHookConfigInvalid:
    """非法钩子配置禁用并告警"""

    @pytest.mark.parametrize(
        "raw",
        [
            "not-a-mapping",
            {"events": ["failure"]},
            {"command": "", "events": ["failure"]},
            {"command": "   ", "events": ["failure"]},
            {"command": '"unterminated', "events": ["failure"]},
            {"command": [], "events": ["failure"]},
            {"command": ["hook", 1], "events": ["failure"]},
            {"command": [""], "events": ["failure"]},
            {"command": 123, "events": ["failure"]},
            {"command": ["hook"]},
            {"command": ["hook"], "events": "failure"},
            {"command": ["hook"], "events": []},
            {"command": ["hook"], "events": [1]},
            {"command": ["hook"], "events": ["unknown"]},
            {"command": ["hook"], "events": ["failure"], "timeout_sec": True},
            {"command": ["hook"], "events": ["failure"], "timeout_sec": "10"},
            {"command": ["hook"], "events": ["failure"], "timeout_sec": 0},
            {"command": ["hook"], "events": ["failure"], "timeout_sec": -1},
            {
                "command": ["hook"],
                "events": ["failure"],
                "timeout_sec": float("nan"),
            },
            {
                "command": ["hook"],
                "events": ["failure"],
                "timeout_sec": float("inf"),
            },
            {
                "command": ["hook"],
                "events": ["failure"],
                "timeout_sec": 10**400,
            },
        ],
    )
    def test_invalid_entry_is_disabled(self, tmp_path, raw, caplog):
        """条目任意字段非法时整条禁用"""
        config = make_config(tmp_path)
        set_commands(config, [raw])
        with caplog.at_level(logging.WARNING):
            assert config.hook_command_settings() == ()
        assert "disabling hook" in caplog.text

    def test_mixed_valid_and_invalid_keeps_only_valid(self, tmp_path, caplog):
        """混合配置只保留合法条目"""
        config = make_config(tmp_path)
        set_commands(
            config,
            [
                {"command": ["good"], "events": ["failure"]},
                {"command": ["bad"], "events": ["unknown"]},
            ],
        )
        with caplog.at_level(logging.WARNING):
            settings = config.hook_command_settings()
        assert len(settings) == 1
        assert settings[0].command == ("good",)
        assert "hooks.commands[2]" in caplog.text


class TestDoctorHookCheck:
    """doctor 对钩子配置与可执行文件的检查"""

    def test_empty_commands_ok(self):
        """未配置钩子时返回 ok"""
        check = _check_hook_commands([], ())
        assert check.status == DOCTOR_OK
        assert "no hook commands" in check.detail

    def test_non_list_warns(self):
        """原始 commands 不是列表时告警"""
        check = _check_hook_commands("bad", ())
        assert check.status == DOCTOR_WARNING
        assert "must be a list" in check.detail

    def test_all_invalid_warns(self):
        """有配置但全部非法时告警"""
        check = _check_hook_commands([{"command": ["hook"]}], ())
        assert check.status == DOCTOR_WARNING
        assert "all hook commands are invalid" in check.detail

    def test_missing_executable_warns(self):
        """命令不存在时告警"""
        setting = HookCommandSettings(
            command=("/missing/hook",), events=("failure",), timeout_sec=10.0
        )
        with patch("nas_photosync.app.doctor.shutil.which", return_value=None):
            check = _check_hook_commands([{"command": ["/missing/hook"]}], (setting,))
        assert check.status == DOCTOR_WARNING
        assert "command not found: /missing/hook" in check.detail

    def test_partial_invalid_warns(self):
        """部分条目非法并被禁用时告警"""
        setting = HookCommandSettings(
            command=("/usr/bin/hook",), events=("failure",), timeout_sec=10.0
        )
        with patch(
            "nas_photosync.app.doctor.shutil.which", return_value="/usr/bin/hook"
        ):
            check = _check_hook_commands(
                [{"command": ["/usr/bin/hook"]}, {"bad": True}],
                (setting,),
            )
        assert check.status == DOCTOR_WARNING
        assert "1 hook command(s) invalid" in check.detail

    def test_valid_commands_ok(self):
        """全部合法且可执行时返回 ok"""
        setting = HookCommandSettings(
            command=("/usr/bin/hook",), events=("failure",), timeout_sec=10.0
        )
        with patch(
            "nas_photosync.app.doctor.shutil.which", return_value="/usr/bin/hook"
        ):
            check = _check_hook_commands(
                [{"command": ["/usr/bin/hook"]}],
                (setting,),
            )
        assert check.status == DOCTOR_OK
        assert "1 hook command(s) configured" in check.detail

    def test_doctor_json_reports_hooks_check(self, tmp_path, capsys):
        """doctor 输出包含 hooks 检查项"""
        from nas_photosync.cli.commands.doctor import cmd_doctor

        path = tmp_path / "config.yaml"
        config = Config(str(path))
        config._config["destination"]["photos_root"] = "/photos"
        config._config["destination"]["ledger_root"] = "/ledger"
        config._config["destination"]["sftp"].update(
            {"host": "nas.local", "username": "user"}
        )
        config._config["hooks"]["commands"] = [
            {"command": ["definitely-missing-hook-xyz"], "events": ["failure"]}
        ]
        config.save()
        capsys.readouterr()
        args = argparse.Namespace(config=str(path), lang="en", json=True, offline=True)

        with patch("nas_photosync.app.doctor.shutil.which", return_value=None):
            code = cmd_doctor(args)

        payload = json.loads(capsys.readouterr().out)
        names = {check["name"]: check for check in payload["checks"]}
        assert "hooks" in names
        assert names["hooks"]["status"] == DOCTOR_WARNING
        assert code == 0

    def test_doctor_default_hooks_check_ok(self, tmp_path, capsys):
        """默认无钩子时 doctor 的 hooks 检查为 ok"""
        from nas_photosync.cli.commands.doctor import cmd_doctor

        path = tmp_path / "config.yaml"
        Config(str(path)).save()
        capsys.readouterr()
        args = argparse.Namespace(config=str(path), lang="en", json=True, offline=True)
        cmd_doctor(args)
        payload = json.loads(capsys.readouterr().out)
        names = {check["name"]: check for check in payload["checks"]}
        assert names["hooks"]["status"] == DOCTOR_OK
