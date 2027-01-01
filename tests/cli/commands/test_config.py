"""
config init/migrate 与 doctor 命令测试
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
import yaml

from nas_photosync.app import i18n as app_i18n
from nas_photosync.app.config import Config, ConfigLoadError
from nas_photosync.cli import main
from nas_photosync.cli.commands.config import (
    PROFILE_NAS_DOCKER,
    cmd_config_init,
    cmd_config_migrate,
)


def _args(path: Path, **kwargs: object) -> argparse.Namespace:
    """构造命令参数并切换当前语言"""
    lang = str(kwargs.pop("lang", "en"))
    app_i18n.activate(lang)
    return argparse.Namespace(config=str(path), lang=lang, **kwargs)


class TestConfigInit:
    """配置模板生成"""

    def test_nas_docker_profile(self, tmp_path):
        """docker 模板使用 local 后端与容器路径"""
        path = tmp_path / "config.yaml"
        assert (
            cmd_config_init(_args(path, profile=PROFILE_NAS_DOCKER, force=False)) == 0
        )

        config = Config(str(path))
        assert config.destination_backend == "local"
        assert config.photo_root == "/photos"
        assert config.ledger_root == "/ledger"
        assert config.source["scan_roots"] == ["/cards"]
        assert config.source["watch"]["loop"] is True
        assert config.storage["eject_after_sync"] == "never"

    def test_refuses_overwrite_without_force(self, tmp_path, capsys):
        """已有配置时默认不覆盖"""
        path = tmp_path / "config.yaml"
        path.write_text("config_version: 2\n", encoding="utf-8")

        assert (
            cmd_config_init(_args(path, profile=PROFILE_NAS_DOCKER, force=False)) == 2
        )
        assert "already exists" in capsys.readouterr().out


class TestConfigMigrate:
    """旧配置迁移"""

    def test_migrates_legacy_and_creates_backup(self, tmp_path, capsys):
        """旧配置写回 v2，并保留 .bak"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "nas:\n  host: legacy.host\nphotos:\n  root: /legacy/photos\n"
            "ledger:\n  remote_path: /legacy/ledger\n",
            encoding="utf-8",
        )

        assert cmd_config_migrate(_args(path, dry_run=False)) == 0
        assert (tmp_path / "config.yaml.bak").exists()

        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert loaded["config_version"] == 2
        assert loaded["destination"]["sftp"]["host"] == "legacy.host"
        assert loaded["destination"]["photos_root"] == "/legacy/photos"
        assert loaded["destination"]["ledger_root"] == "/legacy/ledger"
        assert "migrated" in capsys.readouterr().out.lower()

    def test_dry_run_does_not_write(self, tmp_path):
        """--dry-run 只报告"""
        path = tmp_path / "config.yaml"
        original = "nas:\n  host: legacy.host\n"
        path.write_text(original, encoding="utf-8")

        assert cmd_config_migrate(_args(path, dry_run=True)) == 0
        assert path.read_text(encoding="utf-8") == original


class TestConfigInitProfiles:
    """其余配置模板与覆盖分支"""

    def test_client_local_profile(self, tmp_path):
        """client-local 使用本地目录"""
        path = tmp_path / "config.yaml"
        assert cmd_config_init(_args(path, profile="client-local", force=False)) == 0
        config = Config(str(path))
        assert config.destination_backend == "local"
        assert config.destination["local"]["photos_dir"] == ""
        assert config.destination["local"]["ledger_dir"] == ""

    def test_force_overwrites(self, tmp_path):
        """--force 覆盖已有文件"""
        path = tmp_path / "config.yaml"
        path.write_text("config_version: 2\n", encoding="utf-8")
        assert cmd_config_init(_args(path, profile="client-sftp", force=True)) == 0
        assert "source" in yaml.safe_load(path.read_text(encoding="utf-8"))

    def test_chinese_output(self, tmp_path, capsys):
        """中文模式下配置命令输出中文提示"""
        path = tmp_path / "config.yaml"
        assert (
            cmd_config_init(
                _args(path, profile="client-sftp", force=False, lang="zh-Hans")
            )
            == 0
        )
        assert "已创建配置" in capsys.readouterr().out
        assert (
            cmd_config_init(
                _args(path, profile="client-sftp", force=False, lang="zh-Hans")
            )
            == 2
        )
        assert "配置已存在" in capsys.readouterr().out


class TestConfigMigrateBranches:
    """迁移命令的异常与无需迁移分支"""

    def test_missing_config(self, tmp_path, capsys):
        """配置文件不存在时返回 2"""
        assert cmd_config_migrate(_args(tmp_path / "missing.yaml", dry_run=False)) == 2
        assert "not found" in capsys.readouterr().out

    def test_non_mapping_config(self, tmp_path, capsys):
        """YAML 不是字典时返回 2"""
        path = tmp_path / "config.yaml"
        path.write_text("- a\n- b\n", encoding="utf-8")
        assert cmd_config_migrate(_args(path, dry_run=False)) == 2
        assert "not a mapping" in capsys.readouterr().out

    def test_already_v2(self, tmp_path, capsys):
        """已是 v2 时不写备份"""
        path = tmp_path / "config.yaml"
        path.write_text("config_version: 2\n", encoding="utf-8")
        assert cmd_config_migrate(_args(path, dry_run=False)) == 0
        assert "already v2" in capsys.readouterr().out


class TestMigrateV2:
    """v2 配置不应被重复迁移"""

    def test_v2_config_is_not_migrated(self, tmp_path, capsys):
        """config_version=2 时只报告已是最新，不创建新备份"""
        path = tmp_path / "config.yaml"
        original = "config_version: 2\nphotos:\n  layout: flat\n"
        path.write_text(original, encoding="utf-8")

        assert cmd_config_migrate(_args(path, dry_run=False)) == 0
        assert "already v2" in capsys.readouterr().out
        assert path.read_text(encoding="utf-8") == original
        assert not (tmp_path / "config.yaml.bak").exists()

    def test_v2_with_deprecated_fields_is_cleaned(self, tmp_path, capsys):
        """v2 配置含废弃字段时也能迁移清理并保留备份"""
        path = tmp_path / "config.yaml"
        path.write_text(
            "config_version: 2\n"
            "source:\n  policy: balanced\n"
            "audit:\n  hash_mode: auto\n"
            "destination:\n  smb:\n    server: nas\n  ftp:\n    host: nas\n",
            encoding="utf-8",
        )

        assert cmd_config_migrate(_args(path, dry_run=False)) == 0
        assert (tmp_path / "config.yaml.bak").exists()
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "policy" not in loaded["source"]
        assert "hash_mode" not in loaded["audit"]
        assert "smb" not in loaded["destination"]
        assert "ftp" not in loaded["destination"]
        assert "migrated" in capsys.readouterr().out.lower()

    def test_parser_accepts_write_flag(self):
        """文档中的 --write 参数应被接受"""
        from nas_photosync.cli.parser import build_parser

        args = build_parser().parse_args(["config", "migrate", "--write"])
        assert args.write is True


class TestConfigEncodingErrors:
    """配置文件编码与 BOM 处理"""

    def test_utf8_bom_config_loads(self, tmp_path):
        """带 UTF-8 BOM 的配置可正常加载"""
        path = tmp_path / "config.yaml"
        path.write_bytes(b"\xef\xbb\xbf" + b"config_version: 2\nlanguage: zh-Hans\n")
        config = Config(str(path))
        assert config.config_version == 2
        assert config.language == "zh-Hans"

    @pytest.mark.parametrize(
        "content",
        [
            "# 中文\nconfig_version: 2\n".encode("gbk"),
            "config_version: 2\n".encode("utf-16"),
        ],
        ids=["gbk", "utf-16"],
    )
    def test_config_load_error_contains_encoding_hint(self, tmp_path, content):
        """GBK/UTF-16 配置抛出带 UTF-8 提示的 ConfigLoadError"""
        path = tmp_path / "config.yaml"
        path.write_bytes(content)
        with pytest.raises(ConfigLoadError, match="UTF-8"):
            Config(str(path))

    @pytest.mark.parametrize(
        "command",
        [
            ["status"],
            ["config", "migrate", "--dry-run"],
            ["config", "init", "--force"],
        ],
        ids=["status", "migrate", "init-force"],
    )
    def test_cli_rejects_non_utf8_config_without_traceback(
        self, tmp_path, capsys, command
    ):
        """非 UTF-8 配置在 CLI 返回 2、输出编码提示且不打印 Traceback"""
        path = tmp_path / "config.yaml"
        original = "# 中文\nconfig_version: 2\n".encode("gbk")
        path.write_bytes(original)

        code = main(["--config", str(path), *command])

        captured = capsys.readouterr()
        output = captured.out + captured.err
        assert code == 2
        assert "Traceback" not in output
        assert "UTF-8" in output
        assert path.read_bytes() == original


class TestConfigInitInteractive:
    """config init --interactive 的 CLI 适配"""

    def test_parser_accepts_interactive_flag(self):
        """parser 接受 --interactive 参数"""
        from nas_photosync.cli.parser import build_parser

        args = build_parser().parse_args(["config", "init", "--interactive"])
        assert args.interactive is True

    def test_non_tty_rejects_interactive(self, tmp_path, capsys, monkeypatch):
        """非交互终端直接报错并提示模板用法"""
        import nas_photosync.cli.commands.config as config_command

        path = tmp_path / "config.yaml"
        monkeypatch.setattr(config_command, "_interactive_terminal", lambda: False)
        assert (
            cmd_config_init(
                _args(path, profile="client-sftp", force=False, interactive=True)
            )
            == 2
        )
        assert not path.exists()
        output = capsys.readouterr().out
        assert "interactive terminal" in output or "交互式终端" in output

    def test_interactive_calls_wizard(self, tmp_path, monkeypatch):
        """TTY 环境调用 app 层向导并转发 profile"""
        import nas_photosync.cli.commands.config as config_command

        path = tmp_path / "config.yaml"
        seen: dict[str, object] = {}

        def fake_wizard(target, *, profile=None, input_fn=None, output_fn=None):
            """记录参数并返回成功码"""
            seen["target"] = target
            seen["profile"] = profile
            return 0

        monkeypatch.setattr(config_command, "_interactive_terminal", lambda: True)
        monkeypatch.setattr(config_command, "run_config_wizard", fake_wizard)
        args = _args(path, profile="client-local", force=False, interactive=True)
        assert cmd_config_init(args) == 0
        assert seen == {"target": path, "profile": "client-local"}

    def test_interactive_terminal_helper(self, monkeypatch):
        """终端检查同时要求 stdin 与 stdout 为 TTY"""
        import sys

        import nas_photosync.cli.commands.config as config_command

        class Stream:
            """可控 isatty 的假流"""

            def __init__(self, tty: bool):
                """保存返回值"""
                self.tty = tty

            def isatty(self) -> bool:
                """返回预设值"""
                return self.tty

        monkeypatch.setattr(sys, "stdin", Stream(True))
        monkeypatch.setattr(sys, "stdout", Stream(True))
        assert config_command._interactive_terminal() is True
        monkeypatch.setattr(sys, "stdout", Stream(False))
        assert config_command._interactive_terminal() is False
