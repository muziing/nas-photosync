"""
--lang 全局参数与语言装配测试
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from unittest.mock import patch

import pytest

import nas_photosync.cli as cli
from nas_photosync.app.config import Config
from nas_photosync.cli.context import get_config
from nas_photosync.cli.parser import build_parser


class TestParserOption:
    """解析器层行为"""

    def test_accepts_supported_language(self) -> None:
        """--lang 接受注册表中的标签"""
        args = build_parser().parse_args(["--lang", "en", "status"])
        assert args.lang == "en"

    def test_default_is_auto(self) -> None:
        """默认值为 auto"""
        args = build_parser().parse_args(["status"])
        assert args.lang == "auto"

    def test_rejects_unknown_language(self) -> None:
        """未知语言由 argparse 拒绝"""
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["--lang", "ja-JP", "status"])
        assert exc_info.value.code == 2

    def test_must_precede_subcommand(self) -> None:
        """--lang 与 --config 一样必须放在子命令之前"""
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["status", "--lang", "en"])
        assert exc_info.value.code == 2


class TestMainWiring:
    """main() 的语言装配"""

    def _run(self, args: argparse.Namespace) -> list[str]:
        """
        以假解析器运行 main 并返回 activate 的调用参数

        Args:
            args: 假解析器返回的命名空间

        Returns:
            每次 activate 调用的语言标签
        """

        class FakeParser:
            """返回固定命名空间的假解析器"""

            def parse_args(self, _argv: list[str]) -> argparse.Namespace:
                """忽略输入参数"""
                return args

        captured: list[str] = []

        def fake_activate(tag: str) -> str:
            """记录激活的语言"""
            captured.append(tag)
            return tag

        def fake_command(namespace: argparse.Namespace) -> int:
            """模拟命令体：加载配置后结束"""
            get_config(namespace)
            return 0

        args.func = fake_command
        with (
            patch.object(cli, "build_parser", return_value=FakeParser()),
            patch.object(cli.i18n, "activate", fake_activate),
            patch.object(cli.i18n, "detect_system_language", return_value="en"),
            patch.dict(os.environ, {}, clear=True),
        ):
            assert cli.main(["status"]) == 0
        return captured

    def test_cli_language_overrides_config(self, tmp_path: Path) -> None:
        """--lang 优先于配置文件"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("language: en\n", encoding="utf-8")
        args = argparse.Namespace(
            config=str(config_path),
            lang="zh-Hans",
            func=lambda _args: 0,
        )
        assert self._run(args)[-1] == "zh-Hans"

    def test_config_language_applies(self, tmp_path: Path) -> None:
        """没有 --lang 时使用配置语言"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("language: en\n", encoding="utf-8")
        args = argparse.Namespace(
            config=str(config_path),
            lang="auto",
            func=lambda _args: 0,
        )
        assert self._run(args)[-1] == "en"

    def test_invalid_config_language_falls_back(self, tmp_path: Path) -> None:
        """非法配置语言回退 auto 并跟随系统"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("language: ja-JP\n", encoding="utf-8")
        args = argparse.Namespace(
            config=str(config_path),
            lang="auto",
            func=lambda _args: 0,
        )
        assert self._run(args)[-1] == "en"


class TestConfigProperty:
    """Config.language 属性"""

    def test_default_auto(self, tmp_path: Path) -> None:
        """默认 auto"""
        config = Config(str(tmp_path / "config.yaml"))
        assert config.language == "auto"

    def test_reads_supported_value(self, tmp_path: Path) -> None:
        """读取合法语言并规范化"""
        path = tmp_path / "config.yaml"
        path.write_text("language: zh_CN.UTF-8\n", encoding="utf-8")
        assert Config(str(path)).language == "zh-Hans"

    def test_invalid_value_warns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """非法值回退 auto"""
        path = tmp_path / "config.yaml"
        path.write_text("language: 123\n", encoding="utf-8")
        assert Config(str(path)).language == "auto"
        assert "Invalid language value" in caplog.text
