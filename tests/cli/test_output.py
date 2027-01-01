"""CLI 机器可读输出测试

覆盖 ``sync --json`` 与 ``status --json`` 的固定 schema、退出码、锁冲突，
以及日志不污染 stdout 的约束。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app import i18n as app_i18n
from nas_photosync.app.config import Config
from nas_photosync.app.services import LockPathError
from nas_photosync.app.system import (
    ACTION_CREATE,
    FileAction,
    InstallReport,
    SystemIntegrationError,
)
from nas_photosync.cli import build_parser, main
from nas_photosync.cli.commands import config as config_command
from nas_photosync.cli.commands import doctor as doctor_command
from nas_photosync.cli.commands import ledger as ledger_command
from nas_photosync.cli.commands import system as system_command
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import (
    _ensure_known_host,
    _preview_payload,
    _print_json,
    _print_preview_human,
    _print_status,
    _verify_card_payload,
)
from nas_photosync.core.events import RevisionLimitError
from nas_photosync.core.filenames import (
    InvalidHostIdError,
    escape_control_characters,
    is_control_character,
)
from nas_photosync.core.preview import PreviewItem, PreviewResult, PreviewStatus
from nas_photosync.core.results import SyncResult, SyncStatus
from nas_photosync.core.verify import (
    CardVerifyResult,
    FileState,
    FileVerdict,
    MediaCounts,
    RemoteCounts,
    SidecarCounts,
    VerifyCounts,
    VerifyMode,
    VerifyVerdict,
)
from nas_photosync.ledger.client import LedgerPushError
from nas_photosync.media.exif import ExifInfo
from nas_photosync.platforms.locking import operation_lock
from nas_photosync.source.cardcheck import CardVerdict
from nas_photosync.source.cardid import CardIdentity

SYNC_KEYS = {
    "status",
    "uploaded",
    "failed",
    "verified",
    "size_only",
    "mount_point",
    "detail",
    "exit_code",
}

STATUS_KEYS = {"status", "counts", "segments", "recent", "detail"}

COUNT_KEYS = {
    "total",
    "processed",
    "forgotten",
    "present",
    "missing",
    "unknown_presence",
}


def make_config(tmp_path: Path) -> Config:
    """创建带隔离状态目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "nasphotosync.log")
    config.save()
    return config


def read_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """读取 stdout 并解析为 JSON 对象"""
    captured = capsys.readouterr()
    return json.loads(captured.out)


def make_runtime() -> MagicMock:
    """构造可作为上下文管理器使用的 runtime mock"""
    runtime = MagicMock()
    runtime.__enter__.return_value = runtime
    runtime.__exit__.return_value = False
    runtime.backend.check_known_host.return_value = True
    runtime.store.status_counts.return_value = {
        "total": 10,
        "processed": 8,
        "forgotten": 1,
        "present": 7,
        "missing": 2,
        "unknown_presence": 1,
    }
    runtime.store.list_segments.return_value = [{"path": "a"}, {"path": "b"}]
    runtime.store.get_recent_photos.return_value = [
        {
            "last_event": "uploaded",
            "captured_at_utc": "2026-12-01T09:12:30Z",
            "event_ts": "2026-12-01T09:13:00Z",
            "utc_offset_minutes": 480,
            "name": "photo.jpg",
        }
    ]
    return runtime


class TestSyncJson:
    """``sync --json`` 输出"""

    def test_parser_accepts_json_flag(self):
        """sync 与 status 都注册了 --json"""
        parser = build_parser()
        assert parser.parse_args(["sync", "--json"]).json is True
        assert parser.parse_args(["status", "--json"]).json is True

    def test_success_schema_and_exit_code(self, tmp_path, capsys):
        """成功时输出固定 schema，退出码保持 0"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=2,
            verified=1,
            size_only=1,
            mount_point=tmp_path / "card",
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == SYNC_KEYS
        assert payload["status"] == "success"
        assert payload["uploaded"] == 2
        assert payload["failed"] == 0
        assert payload["verified"] == 1
        assert payload["size_only"] == 1
        assert payload["mount_point"] == str(tmp_path / "card")
        assert payload["detail"] == ""
        assert payload["exit_code"] == 0

    def test_ejected_is_internal_and_not_in_json_schema(self, tmp_path, capsys):
        """ejected 是内部字段，不加入 sync --json 输出 schema"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SUCCESS,
            uploaded=1,
            mount_point=tmp_path / "card",
            ejected=True,
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == SYNC_KEYS
        assert "ejected" not in payload

    def test_failure_keeps_exit_code_and_detail(self, tmp_path, capsys):
        """上传失败时输出失败状态与 detail，退出码仍为 1"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            uploaded=1,
            failed=2,
            message="Upload failed for 2 photos",
            detail="1 source file(s) changed during sync",
        )

        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "upload_failed"
        assert payload["failed"] == 2
        assert payload["detail"] == "1 source file(s) changed during sync"
        assert payload["exit_code"] == 1

    @pytest.mark.parametrize(
        ("status", "exit_code"),
        [
            (SyncStatus.NO_PHOTOS, 0),
            (SyncStatus.NOT_CAMERA_CARD, 1),
            (SyncStatus.TARGET_UNWRITABLE, 1),
            (SyncStatus.TARGET_UNSUPPORTED, 1),
            (SyncStatus.SOURCE_CHANGED, 1),
            (SyncStatus.LOCAL_CACHE_FULL, 1),
        ],
    )
    def test_status_values_are_stable(self, tmp_path, capsys, status, exit_code):
        """关键状态都使用枚举值，退出码与进程一致"""
        config = make_config(tmp_path)

        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=status),
        ):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == exit_code
        assert payload["status"] == status.value
        assert payload["exit_code"] == exit_code

    def test_lock_busy_manual_returns_json(self, tmp_path, capsys):
        """手动模式锁冲突输出 lock_busy 并返回 1"""
        config = make_config(tmp_path)

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            code = main(["--config", str(config.config_path), "sync", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "lock_busy"
        assert payload["exit_code"] == 1
        assert payload["mount_point"] is None
        assert payload["detail"]
        run_mock.assert_not_called()

    def test_lock_busy_udev_is_benign(self, tmp_path, capsys):
        """udev 模式锁冲突输出 lock_busy 但退出码为 0"""
        config = make_config(tmp_path)

        with (
            operation_lock(config.lock_path, blocking=False),
            patch("nas_photosync.cli.commands.sync.run") as run_mock,
        ):
            code = main(
                [
                    "--config",
                    str(config.config_path),
                    "sync",
                    "--udev",
                    "--json",
                    "sda1",
                ]
            )

        payload = read_json(capsys)
        assert code == 0
        assert payload["status"] == "lock_busy"
        assert payload["exit_code"] == 0
        run_mock.assert_not_called()

    def test_explicit_mount_point_is_echoed(self, tmp_path, capsys):
        """显式挂载点写入 mount_point 字段"""
        config = make_config(tmp_path)
        card = tmp_path / "card"
        card.mkdir()

        with patch(
            "nas_photosync.cli.commands.sync.run",
            return_value=SyncResult(status=SyncStatus.SUCCESS, mount_point=card),
        ):
            main(
                [
                    "--config",
                    str(config.config_path),
                    "sync",
                    "--mount-point",
                    str(card),
                    "--json",
                ]
            )

        payload = read_json(capsys)
        assert payload["mount_point"] == str(card)

    def test_stdout_contains_only_json(self, tmp_path, capsys, caplog):
        """日志走 stderr/日志文件，stdout 只有单个 JSON 对象"""
        config = make_config(tmp_path)

        with (
            caplog.at_level("ERROR"),
            patch(
                "nas_photosync.cli.commands.sync.run",
                return_value=SyncResult(
                    status=SyncStatus.UPLOAD_FAILED, failed=1, message="failed"
                ),
            ),
        ):
            main(["--config", str(config.config_path), "sync", "--json"])

        # 直接按 JSON 解析成功即证明 stdout 没有混入日志
        payload = read_json(capsys)
        assert payload["status"] == "upload_failed"
        assert any("Sync failed" in record.message for record in caplog.records)


class TestStatusJson:
    """``status --json`` 输出"""

    def test_success_schema(self, tmp_path, capsys):
        """输出计数、段数量和最近记录"""
        config = make_config(tmp_path)
        runtime = make_runtime()

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 0
        assert set(payload) == STATUS_KEYS
        assert payload["status"] == "ok"
        assert set(payload["counts"]) == COUNT_KEYS
        assert payload["counts"]["total"] == 10
        assert payload["counts"]["processed"] == 8
        assert payload["segments"] == 2
        assert payload["recent"] == [
            {
                "event": "uploaded",
                "time": "2026-12-01T09:12:30Z",
                "utc_offset": "+08:00",
                "name": "photo.jpg",
            }
        ]
        assert payload["detail"] == ""

    def test_recent_record_fallbacks(self, tmp_path, capsys):
        """最近记录缺少时区或名称时输出 null"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.store.get_recent_photos.return_value = [
            {
                "last_event": "forgotten",
                "captured_at_utc": None,
                "event_ts": "2026-12-01T09:13:00Z",
                "utc_offset_minutes": None,
                "name": None,
            }
        ]

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert payload["recent"][0] == {
            "event": "forgotten",
            "time": "2026-12-01T09:13:00Z",
            "utc_offset": None,
            "name": None,
        }

    def test_host_key_missing_outputs_error_json(self, tmp_path, capsys):
        """主机密钥缺失时仍输出 JSON，并从退出码体现失败"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.backend.check_known_host.return_value = False
        runtime.ssh_config.host = "nas.local"
        runtime.ssh_config.port = 22
        runtime.ssh_config.known_hosts_path = "/tmp/known_hosts"

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "error"
        assert "nas.local:22" in payload["detail"]
        assert payload["counts"]["total"] == 10
        runtime.ledger.pull.assert_not_called()

    def test_human_status_output_unchanged(self, tmp_path, capsys):
        """不带 --json 时仍是人类可读输出"""
        config = make_config(tmp_path)
        runtime = make_runtime()

        with patch(
            "nas_photosync.cli.commands.ledger.build_runtime", return_value=runtime
        ):
            main(["--config", str(config.config_path), "status"])

        out = capsys.readouterr().out
        assert "total: 10" in out
        assert not out.lstrip().startswith("{")


class TestJsonLanguageIndependence:
    """JSON 输出与界面语言无关"""

    def test_sync_json_is_not_translated(self, tmp_path, capsys):
        """中英文界面的 JSON 输出逐字节一致"""
        config = make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.SOURCE_CHANGED,
            detail="The source card changed during sync",
        )
        outputs: list[str] = []

        for lang in ("en", "zh-Hans"):
            with patch("nas_photosync.cli.commands.sync.run", return_value=result):
                main(
                    [
                        "--lang",
                        lang,
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--json",
                    ]
                )
            outputs.append(capsys.readouterr().out)

        assert outputs[0] == outputs[1]
        assert json.loads(outputs[0])["status"] == "source_changed"


class TestStatusJsonFailures:
    """``status --json`` 的失败路径"""

    def test_ledger_pull_failure_outputs_error_json(self, tmp_path, capsys, caplog):
        """账本拉取失败时仍输出 JSON 并返回 1"""
        config = make_config(tmp_path)
        runtime = make_runtime()
        runtime.ledger.pull.side_effect = RuntimeError("ssh: connection refused")

        with (
            caplog.at_level("ERROR"),
            # setup_logging 会重置根 logger handler，先替换掉以保留 caplog
            patch("nas_photosync.cli.commands.ledger.setup_logging"),
            patch(
                "nas_photosync.cli.commands.ledger.build_runtime",
                return_value=runtime,
            ),
        ):
            code = main(["--config", str(config.config_path), "status", "--json"])

        payload = read_json(capsys)
        assert code == 1
        assert payload["status"] == "error"
        assert "connection refused" in payload["detail"]
        assert any("Ledger pull failed" in record.message for record in caplog.records)


def test_host_key_helpers_without_ssh_config():
    """非 SSH 后端的主机认证诊断与提示"""
    from nas_photosync.cli.output import _ensure_known_host, _host_key_error

    runtime = MagicMock()
    runtime.ssh_config = None
    assert _host_key_error(runtime) == "target authentication failed"
    runtime.backend.check_known_host.return_value = False
    assert _ensure_known_host(runtime) is False


def _card_root(tmp_path: Path) -> Path:
    """
    构造最小相机卡目录

    Args:
        tmp_path: 临时目录

    Returns:
        含 DCIM/DCF/JPG 的卡根目录
    """
    dcf = tmp_path / "DCIM" / "100NZ502"
    dcf.mkdir(parents=True)
    (dcf / "DSC_0001.JPG").write_bytes(b"fake-jpeg")
    return tmp_path


def _iter_subcommands(parser: argparse.ArgumentParser, prefix: str = ""):
    """递归遍历解析器的所有子命令及其路径"""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, subparser in action.choices.items():
                path = f"{prefix} {name}".strip()
                yield path, subparser
                yield from _iter_subcommands(subparser, path)


class TestHelpLanguage:
    """帮助文本"""

    def test_chinese_help(self) -> None:
        """中文帮助包含中文描述与 argparse 内置文案"""
        app_i18n.activate("zh-Hans")
        text = build_parser().format_help()
        assert "相机 SD 卡照片自动同步到 NAS" in text
        assert "同步 SD 卡照片" in text
        assert "用法: " in text
        assert "位置参数:" in text
        assert "选项:" in text
        assert "显示此帮助信息并退出" in text
        assert "不带子命令运行 nasphotosync 等价于运行 nasphotosync sync。" in text
        assert "查看具体子命令的帮助时" in text
        assert "放在子命令后面" in text
        assert "例如：nasphotosync sync --help" in text
        assert "在线文档：https://nas-photosync.muzing.top/" in text
        assert "开源地址：https://github.com/muziing/nas-photosync" in text
        assert "许可证：GPL-3.0-or-later" in text
        assert "--license" in text
        assert "show this help message and exit" not in text
        assert "positional arguments" not in text

    def test_chinese_subcommand_help(self, capsys) -> None:
        """中文子命令帮助同样翻译 argparse 内置文案"""
        app_i18n.activate("zh-Hans")
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["sync", "--help"])
        assert exc_info.value.code == 0
        text = capsys.readouterr().out
        assert "用法: nasphotosync sync" in text
        assert "显示此帮助信息并退出" in text

    def test_english_help(self) -> None:
        """英文帮助包含英文描述"""
        app_i18n.activate("en")
        text = build_parser().format_help()
        assert "Automatically sync photos from camera SD cards to a NAS" in text
        assert "Sync photos from an SD card" in text
        assert "usage: " in text
        assert "positional arguments:" in text
        assert "options:" in text
        assert "show this help message and exit" in text
        assert (
            "Running without a subcommand is equivalent to nasphotosync sync." in text
        )
        assert "put --help after the subcommand" in text
        assert "nasphotosync sync --help" in text
        assert "Documentation: https://nas-photosync.muzing.top/en/" in text
        assert "Source code: https://github.com/muziing/nas-photosync" in text
        assert "License: GPL-3.0-or-later" in text
        assert "--license" in text

    def test_all_subcommand_help_show_project_links(self) -> None:
        """所有层级子命令帮助都展示在线文档与源码仓库地址"""
        app_i18n.activate("zh-Hans")
        for path, subparser in _iter_subcommands(build_parser()):
            text = subparser.format_help()
            assert "在线文档：https://nas-photosync.muzing.top/" in text, path
            assert "开源地址：https://github.com/muziing/nas-photosync" in text, path
            assert "许可证：GPL-3.0-or-later" in text, path

        app_i18n.activate("en")
        for path, subparser in _iter_subcommands(build_parser()):
            text = subparser.format_help()
            assert "Documentation: https://nas-photosync.muzing.top/en/" in text, path
            assert "Source code: https://github.com/muziing/nas-photosync" in text, path
            assert "License: GPL-3.0-or-later" in text, path

    def test_all_subcommand_help_have_descriptions(self) -> None:
        """每个子命令均提供当前语言的帮助描述"""
        app_i18n.activate("zh-Hans")
        commands = list(_iter_subcommands(build_parser()))
        assert len(commands) == 28
        for path, subparser in commands:
            description = subparser.description or ""
            assert description, path
            assert any("\u4e00" <= char <= "\u9fff" for char in description), path

        app_i18n.activate("en")
        for path, subparser in _iter_subcommands(build_parser()):
            description = subparser.description or ""
            assert description, path
            assert not any("\u4e00" <= char <= "\u9fff" for char in description), path

    def test_nested_subcommand_help_hints(self) -> None:
        """带子命令的中间层级提示如何查看下一层帮助"""
        app_i18n.activate("zh-Hans")
        commands = dict(_iter_subcommands(build_parser()))
        assert "nasphotosync ledger pull --help" in commands["ledger"].format_help()
        assert "nasphotosync config init --help" in commands["config"].format_help()
        assert "nasphotosync system status --help" in commands["system"].format_help()

    def test_parser_without_default_help(self) -> None:
        """关闭 add_help 时仍保留本地化分组标题"""
        from nas_photosync.cli.parser import _LocalizedArgumentParser

        app_i18n.activate("zh-Hans")
        parser = _LocalizedArgumentParser(prog="demo", add_help=False)
        text = parser.format_help()
        assert "用法: demo" in text
        assert parser._positionals.title == "位置参数"
        assert parser._optionals.title == "选项"
        assert "-h, --help" not in text

    def test_system_help_hides_internal_subcommands(self) -> None:
        """内部 udev helper 不出现在 system 帮助与用法中"""
        app_i18n.activate("zh-Hans")
        commands = dict(_iter_subcommands(build_parser()))
        text = commands["system"].format_help()
        assert "udev-mount" not in text
        assert "udev-unmount" not in text
        assert "==SUPPRESS==" not in text

    def test_subcommand_errors_use_nearest_parser(self, capsys) -> None:
        """子命令参数错误显示对应子命令用法"""
        app_i18n.activate("zh-Hans")
        with pytest.raises(SystemExit) as exc_info:
            main(["--lang", "zh-Hans", "sync", "--bad"])
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "用法: nasphotosync sync" in err
        assert "无法识别的参数: --bad" in err

        with pytest.raises(SystemExit) as exc_info:
            main(["--lang", "zh-Hans", "ledger", "pull", "--out", "x"])
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "用法: nasphotosync ledger pull" in err


class TestArgumentErrorLanguage:
    """参数错误信息本地化"""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--lang", "zh-Hans", "--bad"], "无法识别的参数: --bad"),
            (
                ["--lang", "zh-Hans", "--config"],
                "参数 --config: 需要一个参数值",
            ),
            (
                ["--lang", "zh-Hans", "--lang", "xx"],
                "无效选项: 'xx'",
            ),
            (
                ["--lang", "zh-Hans", "ledger", "export"],
                "缺少必需的参数: --out",
            ),
            (
                ["--lang", "zh-Hans", "watch", "--timeout", "abc"],
                "参数 --timeout: --timeout 必须是数字: 'abc'",
            ),
            (
                ["--lang", "zh-Hans", "watch", "--timeout", "inf"],
                "有限数值",
            ),
            (
                ["--lang", "zh-Hans", "watch", "--interval", "0"],
                "必须 > 0",
            ),
            (
                ["--lang", "zh-Hans", "preview", "--limit", "abc"],
                "需要非负整数",
            ),
            (
                ["--lang", "zh-Hans", "preview", "--limit", "-1"],
                "需要范围内的非负整数",
            ),
        ],
    )
    def test_chinese_parse_errors(self, argv, expected, capsys) -> None:
        """中文模式下参数错误使用中文提示"""
        with pytest.raises(SystemExit) as exc_info:
            main(argv)
        assert exc_info.value.code == 2
        assert expected in capsys.readouterr().err

    def test_english_parse_error(self, capsys) -> None:
        """英文模式下保持英文错误提示"""
        with pytest.raises(SystemExit) as exc_info:
            main(["--lang", "en", "--bad"])
        assert exc_info.value.code == 2
        assert "unrecognized arguments: --bad" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("expected one argument", "需要一个参数值"),
            ("expected at most one argument", "最多需要一个参数值"),
            ("expected at least one argument", "至少需要一个参数值"),
            ("expected 1 argument", "需要 1 个参数值"),
            ("expected 2 arguments", "需要 2 个参数值"),
            (
                "one of the arguments --foo --bar is required",
                "必须提供以下参数之一: --foo --bar",
            ),
            ("not allowed with argument --foo", "不能与参数 --foo 一起使用"),
            (
                "ambiguous option: --foo could match --foobar, --foo2",
                "选项不明确: --foo 可能匹配 --foobar, --foo2",
            ),
            ("ambiguous option: --foo", "ambiguous option: --foo"),
            ("ignored explicit argument --foo=bar", "忽略了显式参数 --foo=bar"),
            ("unexpected option string: --x", "意外的选项字符串: --x"),
            (
                "unknown parser 'x' (choices: a, b)",
                "未知子命令 'x'（可选: a, b）",
            ),
            ("unknown parser 'x'", "unknown parser 'x'"),
            (
                "unknown parser 'x' (choices: a",
                "unknown parser 'x' (choices: a",
            ),
            ("conflicting option string: --x", "冲突的选项字符串: --x"),
            ("conflicting option strings: --x, --y", "冲突的选项字符串: --x, --y"),
            ("command 'old' is deprecated", "子命令 'old' 已弃用"),
            ("option '--old' is deprecated", "选项 '--old' 已弃用"),
            ("argument '--old' is deprecated", "参数 '--old' 已弃用"),
            (
                "invalid choice: 'x', maybe you meant 'y'? (choose from x, y)",
                "无效选项: 'x'，是否想输入 'y'？（可选值: x, y）",
            ),
            (
                "invalid choice: x (weird)",
                "invalid choice: x (weird)",
            ),
            ("invalid int value: 'abc'", "int 值无效: 'abc'"),
            ("argument \"-\" with mode 'r'", "参数 \"-\" 的模式为 'r'"),
            (
                "can't open 'missing.yaml': not found",
                "无法打开 'missing.yaml': not found",
            ),
            ("can't open 'unterminated", "can't open 'unterminated"),
            ("some unknown argparse message", "some unknown argparse message"),
        ],
    )
    def test_localize_argument_error_patterns(self, message, expected) -> None:
        """覆盖 argparse 错误模板与未匹配回退"""
        from nas_photosync.cli.parser import _localize_argument_error

        app_i18n.activate("zh-Hans")
        assert _localize_argument_error(message) == expected


class TestStatusOutput:
    """status 输出"""

    def _runtime(self) -> MagicMock:
        """
        构造 status 输出所需的替身运行时

        Returns:
            带计数与最近记录的 MagicMock
        """
        runtime = MagicMock()
        runtime.store.status_counts.return_value = {"total": 3, "processed": 2}
        runtime.store.list_segments.return_value = [{"path": "a.jsonl"}]
        runtime.store.get_recent_photos.return_value = []
        return runtime

    def test_chinese_labels(self, capsys) -> None:
        """中文标签"""
        app_i18n.activate("zh-Hans")
        _print_status(self._runtime())
        output = capsys.readouterr().out
        assert "账本缓存状态" in output
        assert "段数量: 1" in output

    def test_english_labels(self, capsys) -> None:
        """英文标签"""
        app_i18n.activate("en")
        _print_status(self._runtime())
        output = capsys.readouterr().out
        assert "Ledger cache status" in output
        assert "Segments: 1" in output


class TestInspectOutput:
    """inspect 人类输出与 JSON 输出"""

    def _inspect(self, tmp_path: Path, lang: str) -> None:
        """
        以指定语言运行 inspect

        Args:
            tmp_path: 临时目录
            lang: 语言标签
        """
        card = _card_root(tmp_path / lang)
        config = tmp_path / "config.yaml"
        assert (
            main(
                [
                    "--lang",
                    lang,
                    "--config",
                    str(config),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )

    def test_chinese_labels(self, tmp_path: Path, capsys) -> None:
        """中文 inspect 输出使用中文标签"""
        self._inspect(tmp_path, "zh-Hans")
        output = capsys.readouterr().out
        assert "卷:" in output
        assert "判定:" in output
        assert "接受" in output or "拒绝" in output

    def test_english_labels(self, tmp_path: Path, capsys) -> None:
        """英文 inspect 输出使用英文标签"""
        self._inspect(tmp_path, "en")
        output = capsys.readouterr().out
        assert "Volume:" in output
        assert "Verdict:" in output
        assert "accepted" in output or "rejected" in output

    def test_json_is_language_independent(self, tmp_path: Path, capsys) -> None:
        """--json 在两种语言下一致（忽略随磁盘实时变化的容量字段）"""
        card = _card_root(tmp_path / "card")
        config = tmp_path / "config.yaml"
        payloads: list[dict] = []
        for lang in ("zh-Hans", "en"):
            assert (
                main(
                    [
                        "--lang",
                        lang,
                        "--config",
                        str(config),
                        "inspect",
                        "--json",
                        str(card),
                    ]
                )
                == 0
            )
            output = capsys.readouterr().out.strip()
            payloads.append(json.loads(output))

        # 两次调用之间磁盘空闲空间可能变化，容量字段不属于语言相关内容，
        # 比较前剔除，避免与真实磁盘活动耦合造成偶发失败。
        for payload in payloads:
            for volume in payload["volumes"]:
                for policy in ("strict", "balanced", "manual"):
                    volume[policy].pop("total_bytes", None)
                    volume[policy].pop("free_bytes", None)

        assert payloads[0] == payloads[1]


class TestInspectMediaFormats:
    """inspect 对 HEIF/视频/侧车文件的输出"""

    def test_inspect_reports_heif_video_and_sidecars(
        self,
        tmp_path: Path,
        capsys,
        make_heif,
        make_mp4,
    ) -> None:
        """人类输出包含 heif/video 数量与侧车统计"""
        from datetime import UTC, datetime

        card = tmp_path / "card"
        dcf = card / "DCIM" / "100NZ502"
        dcf.mkdir(parents=True)
        (dcf / "DSC_0001.JPG").write_bytes(b"jpg")
        make_heif(dcf / "IMG_0002.HEIC")
        make_mp4(dcf / "C0001.MP4", datetime(2026, 12, 1, tzinfo=UTC))
        (dcf / "C0001.LRV").write_bytes(b"proxy")

        assert (
            main(
                [
                    "--lang",
                    "zh-Hans",
                    "--config",
                    str(tmp_path / "config.yaml"),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )
        output = capsys.readouterr().out
        assert "heif=1" in output
        assert "video=1" in output
        assert "侧车文件: 1" in output

    def test_inspect_disabled_videos(
        self,
        tmp_path: Path,
        capsys,
        make_mp4,
    ) -> None:
        """配置关闭视频时 JSON 与文本都说明视频未启用"""
        import json
        from datetime import UTC, datetime

        card = tmp_path / "card"
        dcf = card / "DCIM" / "100NZ502"
        dcf.mkdir(parents=True)
        (dcf / "DSC_0001.JPG").write_bytes(b"jpg")
        make_mp4(dcf / "C0001.MP4", datetime(2026, 12, 1, tzinfo=UTC))
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            "config_version: 2\nmedia:\n  include_videos: false\n",
            encoding="utf-8",
        )

        assert (
            main(
                [
                    "--lang",
                    "zh-Hans",
                    "--config",
                    str(config_path),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )
        output = capsys.readouterr().out
        assert "视频: 已被 media.include_videos 关闭" in output

        assert (
            main(
                [
                    "--config",
                    str(config_path),
                    "inspect",
                    "--json",
                    str(card),
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        balanced = payload["volumes"][0]["balanced"]
        assert balanced["videos_enabled"] is False
        assert balanced["video_count"] == 1
        assert balanced["media_total"] == 1


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX filesystems allow control-character file and directory names",
)


def _assert_no_raw_controls(text: str) -> None:
    """断言文本除结构换行外不包含任何原始控制字符"""
    for char in text:
        if char == "\n":
            continue
        assert not is_control_character(char), (
            f"raw control U+{ord(char):04X} in output: {text!r}"
        )


def _make_config(tmp_path: Path) -> Config:
    """创建隔离目录、关闭文件日志的测试配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["logging"]["file"] = ""
    config.save()
    return config


def _runtime() -> MagicMock:
    """构造可作为上下文管理器的运行时替身"""
    runtime = MagicMock()
    runtime.__enter__.return_value = runtime
    runtime.__exit__.return_value = False
    runtime.backend.check_known_host.return_value = True
    runtime.store.status_counts.return_value = {}
    runtime.store.list_segments.return_value = []
    runtime.store.get_recent_photos.return_value = []
    runtime.store.get_missing.return_value = []
    runtime.host_id = "host-1"
    return runtime


def _verify_result() -> CardVerifyResult:
    """构造包含控制字符文件路径、卡标识和详情的核验结果"""
    counts = VerifyCounts(total=1, not_uploaded=1)
    issue = FileVerdict(
        relpath="DCIM/100TEST/bad\x1b[31m\r\n.JPG",
        size=1,
        kind="photo",
        state=FileState.NOT_UPLOADED,
    )
    return CardVerifyResult(
        verdict=VerifyVerdict.ERROR,
        mode=VerifyMode.FULL,
        mount_point=Path("/card\x1b\n"),
        card_id="card\x1b[31m",
        identity_source="linux_uuid",
        card_reliable=True,
        remote_checked=True,
        offline=False,
        strict_ignored=False,
        counts=counts,
        media=MediaCounts(total=1, jpg=1),
        remote=RemoteCounts(checked=True),
        sidecars=SidecarCounts(),
        issues=(issue,),
        detail="detail\r\n\x1b[0m",
    )


class TestPreviewOutputEscaping:
    """preview 输出转义"""

    def test_human_output_escapes_paths_and_warnings(self, capsys) -> None:
        """source/target、目录汇总、卡标识、warning 与错误文本均转义"""
        result = PreviewResult(
            status=PreviewStatus.SUCCESS,
            mount_point=Path("/card\r\n\x1b"),
            card_id="card\x1b[31m",
            layout="monthly",
            total=1,
            candidate_count=1,
            classification_reasons=(("bad\x1b\r", 2),),
            candidates=(
                PreviewItem(
                    source=Path("/card/evil\x1b\n.JPG"),
                    target="/photos/2026-12/dir\x1b\n/evil\x1b.JPG",
                    size=1,
                    relative_path="2026-12/dir\x1b\n/evil\x1b.JPG",
                ),
            ),
            warnings=("unknown\r\n\x1b",),
        )
        _print_preview_human(result, verbose=True)
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "card\\x1b[31m" in out
        assert "evil\\x1b\\n.JPG" in out
        assert "dir\\x1b\\n" in out
        assert "bad\\x1b\\r=2" in out
        assert "unknown\\r\\n\\x1b" in out

        error_result = PreviewResult(
            status=PreviewStatus.ERROR,
            mount_point=Path("/card\x1b"),
            layout="flat",
            detail="bad\r\n\x1b",
        )
        _print_preview_human(error_result)
        error_out = capsys.readouterr().out
        _assert_no_raw_controls(error_out)
        assert "bad\\r\\n\\x1b" in error_out

    def test_json_output_stays_valid_and_escaped(self, capsys) -> None:
        """JSON 输出合法且控制字符以 JSON 转义存在，解析后保留原值"""
        result = PreviewResult(
            status=PreviewStatus.SUCCESS,
            mount_point=Path("/card\x1b\n"),
            card_id="card\x1b",
            layout="flat",
            candidate_count=1,
            classification_reasons=(("bad\x1b", 1),),
            candidates=(
                PreviewItem(
                    source=Path("/card/evil\x1b\n.JPG"),
                    target="/photos/evil\x1b\r.JPG",
                    size=1,
                    relative_path="evil\x1b\n.JPG",
                ),
            ),
            warnings=("custom\x1b",),
            detail="bad\r\x1b",
        )
        _print_json(_preview_payload(result))
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "\\u001b" in out
        payload = json.loads(out)
        assert payload["card_id"] == "card\x1b"
        assert payload["candidates"][0]["source"].endswith("evil\x1b\n.JPG")
        assert payload["warnings"] == ["custom\x1b"]
        assert payload["detail"] == "bad\r\x1b"
        assert payload["classification"]["reasons"] == {"bad\x1b": 1}


class TestStatusOutputEscaping:
    """status 输出转义"""

    @staticmethod
    def _status_runtime() -> MagicMock:
        """构造带控制字符最近记录的运行时替身"""
        runtime = MagicMock()
        runtime.store.status_counts.return_value = {"total": 1}
        runtime.store.list_segments.return_value = [{"path": "seg\x1b.jsonl"}]
        runtime.store.get_recent_photos.return_value = [
            {
                "last_event": "uploaded\x1b",
                "captured_at_utc": "2026-12-01\r\n",
                "event_ts": "",
                "utc_offset_minutes": 0,
                "name": "evil\x1b\n.JPG",
            }
        ]
        return runtime

    def test_human_output_escapes_recent_records(self, capsys) -> None:
        """最近记录的事件、时间、时区、文件名均转义"""
        _print_status(self._status_runtime())
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "evil\\x1b\\n.JPG" in out
        assert "+00:00" in out
        assert "uploaded\\x1b" in out

    def test_json_output_stays_valid_and_escaped(self, capsys) -> None:
        """status JSON 转义控制字符且解析后保留原始记录"""
        _print_status(self._status_runtime(), as_json=True)
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        payload = json.loads(out)
        assert payload["recent"][0]["name"] == "evil\x1b\n.JPG"
        assert payload["recent"][0]["utc_offset"] == "+00:00"

    def test_known_host_error_escapes_host_and_path(self, capsys) -> None:
        """host key 缺失提示中的主机名与 known_hosts 路径转义"""
        runtime = MagicMock()
        runtime.backend.check_known_host.return_value = False
        runtime.ssh_config.host = "nas\x1b\n"
        runtime.ssh_config.port = 22
        runtime.ssh_config.known_hosts_path = "/tmp/known\x1b\r"

        assert _ensure_known_host(runtime) is False
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "nas\\x1b\\n" in out
        assert "/tmp/known\\x1b\\r" in out


class TestVerifyOutputEscaping:
    """verify-card 输出转义"""

    def test_human_output_escapes_issues_and_detail(self, capsys) -> None:
        """卡路径、标识、问题路径与错误详情转义"""
        from nas_photosync.cli.commands.verify import _print_human

        _print_human(_verify_result())
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "DCIM/100TEST/bad\\x1b[31m\\r\\n.JPG" in out
        assert "card\\x1b[31m" in out
        assert "detail\\r\\n\\x1b[0m" in out

    def test_json_output_stays_valid_and_escaped(self, capsys) -> None:
        """verify-card JSON 输出使用标准转义并保留原值"""
        _print_json(_verify_card_payload(_verify_result()))
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        payload = json.loads(out)
        assert payload["card_id"] == "card\x1b[31m"
        assert payload["issues"][0]["path"] == "DCIM/100TEST/bad\x1b[31m\r\n.JPG"
        assert payload["detail"] == "detail\r\n\x1b[0m"

    def test_fail_message_escapes_controls(self, capsys) -> None:
        """_fail 人类可读消息转义，JSON 分支仍为合法 JSON"""
        from nas_photosync.cli.commands.verify import _fail

        assert (
            _fail(
                SimpleNamespace(json=False),
                "Error: bad\x1b\r\npath",
                "detail\x1b",
                2,
                None,
            )
            == 2
        )
        human = capsys.readouterr().out
        _assert_no_raw_controls(human)
        assert "bad\\x1b\\r\\npath" in human

        assert (
            _fail(
                SimpleNamespace(
                    json=True,
                    quick=False,
                    offline=False,
                    strict_ignored=False,
                ),
                "ignored",
                "detail\x1b\n",
                1,
                Path("/card\x1b"),
            )
            == 1
        )
        payload_out = capsys.readouterr().out
        _assert_no_raw_controls(payload_out)
        payload = json.loads(payload_out)
        assert payload["detail"] == "detail\x1b\n"
        assert payload["mount_point"] == str(Path("/card\x1b"))


class TestInspectOutputEscaping:
    """inspect 输出转义"""

    def _run_inspect(self, tmp_path: Path, capsys, *, as_json: bool) -> str:
        """用替身识别结果运行 inspect 人类或 JSON 输出"""
        card = tmp_path / "card"
        card.mkdir()
        verdict = CardVerdict(
            is_camera=True,
            policy="balanced",
            reason="reason\x1b\r\n",
            mount_point=card,
            has_dcim=True,
            dcf_dirs=("100\x1b\nTEST",),
            media_total=1,
            jpg_count=1,
            exif=ExifInfo(make="NIK\x1b[31m", model="Z\r\n50"),
        )
        identity = CardIdentity(
            card_id="cid\x1b\n",
            source="linux_uuid",
            reliable=True,
        )
        config = _make_config(tmp_path)
        args = ["--config", str(config.config_path), "inspect", str(card), "--verbose"]
        if as_json:
            args.append("--json")
        with (
            patch(
                "nas_photosync.cli.output.inspect_card",
                return_value=verdict,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=identity,
            ),
        ):
            assert main(args) == 0
        return capsys.readouterr().out

    def test_human_output_escapes_exif_and_dcf_names(self, tmp_path, capsys) -> None:
        """inspect 人类输出转义 DCF 目录、EXIF、原因与卡标识"""
        out = self._run_inspect(tmp_path, capsys, as_json=False)
        _assert_no_raw_controls(out)
        assert "NIK\\x1b[31m" in out
        assert "Z\\r\\n50" in out
        assert "reason\\x1b\\r\\n" in out
        assert "100\\x1b\\nTEST" in out
        assert "cid\\x1b\\n" in out

    def test_json_output_stays_valid_and_escaped(self, tmp_path, capsys) -> None:
        """inspect JSON 使用 ensure_ascii 转义并保留原始字段"""
        out = self._run_inspect(tmp_path, capsys, as_json=True)
        _assert_no_raw_controls(out)
        payload = json.loads(out)
        volume = payload["volumes"][0]
        assert volume["balanced"]["reason"] == "reason\x1b\r\n"
        assert volume["balanced"]["exif"]["make"] == "NIK\x1b[31m"
        assert volume["balanced"]["dcf_dirs"] == ["100\x1b\nTEST"]
        assert volume["balanced"]["card_id"] == "cid\x1b\n"

    @posix_only
    def test_human_output_escapes_mount_point_path(self, tmp_path, capsys) -> None:
        """挂载点路径中的控制字符在 inspect 人类输出中转义"""
        card = tmp_path / "card\x1b\n"
        card.mkdir()
        config = _make_config(tmp_path)
        assert main(["--config", str(config.config_path), "inspect", str(card)]) == 1
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "\\x1b\\n" in out


class TestMaintenanceOutputEscaping:
    """reconcile / audit / restore / ignore 输出转义"""

    def test_reconcile_escapes_missing_names(self, tmp_path, capsys) -> None:
        """reconcile missing 列表转义文件名"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        runtime.backend.list_files.return_value = []
        runtime.store.get_missing.return_value = [
            {"name": "bad\x1b\r\n.JPG", "src_name": None, "hash": "h"}
        ]
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert main(["--config", str(config.config_path), "reconcile"]) == 0
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "bad\\x1b\\r\\n.JPG" in captured.out

    def test_audit_escapes_segments_and_diff_lists(self, tmp_path, capsys) -> None:
        """audit 段路径与 missing/changed/unknown 列表转义"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        runtime.store.list_segments.return_value = [
            {"path": "seg\x1b\n.jsonl", "size": 3}
        ]
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert main(["--config", str(config.config_path), "audit"]) == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "seg\\x1b\\n.jsonl" in out

        runtime = _runtime()
        runtime.store.audit_locations.return_value = [
            {
                "name": "missing\r\x1b.JPG",
                "hash": "old",
                "size": 1,
                "captured_at_utc": "2026-12-01T00:00:00Z",
            },
            {
                "name": "changed\x1b.JPG",
                "hash": "old2",
                "size": 1,
                "captured_at_utc": "2026-12-01T00:00:00Z",
            },
        ]
        runtime.backend.hash_files.return_value = {
            "changed\x1b.JPG": "new2",
            "unknown\n\x1b.JPG": "h3",
        }
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "audit",
                        "--hash",
                    ]
                )
                == 0
            )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "missing\\r\\x1b.JPG" in out
        assert "changed\\x1b.JPG" in out
        assert "unknown\\n\\x1b.JPG" in out

    def test_audit_adopt_failure_escapes_error(self, tmp_path, capsys) -> None:
        """audit --adopt 失败信息转义"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        runtime.store.audit_locations.return_value = []
        runtime.backend.hash_files.return_value = {"unknown.JPG": "h"}
        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas",
                side_effect=RuntimeError("adopt\x1b\r\nfailed"),
            ),
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "audit",
                        "--hash",
                        "--adopt",
                    ]
                )
                == 1
            )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "adopt\\x1b\\r\\nfailed" in out

    def test_restore_escapes_revision_and_push_errors(self, tmp_path, capsys) -> None:
        """restore 修订上限与 outbox 推送失败信息转义"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        runtime.store.next_rev.side_effect = RevisionLimitError("limit\x1b")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "restore",
                        "hash\x1b\r\n",
                    ]
                )
                == 1
            )
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "hash\\x1b\\r\\n" in captured.out

        runtime = _runtime()
        runtime.store.next_rev.return_value = 1
        runtime.ledger.append.side_effect = LedgerPushError("push\x1b\nfailed")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "restore",
                        "a" * 64,
                    ]
                )
                == 1
            )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "push\\x1b\\nfailed" in out

    def test_ignore_escapes_revision_and_push_errors(self, tmp_path, capsys) -> None:
        """ignore 修订上限与 outbox 推送失败信息转义"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        runtime.store.next_rev.side_effect = RevisionLimitError("limit\x1b")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ignore",
                        "hash\x1b\n",
                    ]
                )
                == 1
            )
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "hash\\x1b\\n" in captured.out

        runtime = _runtime()
        runtime.store.next_rev.return_value = 1
        runtime.ledger.append.side_effect = LedgerPushError("push\x1b\r\nfailed")
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ignore",
                        "a" * 64,
                    ]
                )
                == 1
            )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "push\\x1b\\r\\nfailed" in out


class TestSystemAndDoctorOutputEscaping:
    """system 与 doctor 输出转义"""

    def test_system_report_escapes_paths_and_commands(self, capsys) -> None:
        """安装报告中的路径、备份与命令转义（dry-run 与执行分支）"""
        new_path = Path("/tmp/new\x1b\r\n")
        backup_path = Path("/tmp/backup\x1b\n")
        actions = [
            FileAction(
                new_path,
                ACTION_CREATE,
                backup_path,
            )
        ]
        commands = [["systemctl", "daemon-reload\x1b\n"]]
        system_command._print_report(
            InstallReport(actions=actions, commands=commands, dry_run=True)
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert escape_control_characters(str(new_path)) in out
        assert escape_control_characters(str(backup_path)) in out
        assert "daemon-reload\\x1b\\n" in out

        system_command._print_report(
            InstallReport(actions=actions, commands=commands, dry_run=False)
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "daemon-reload\\x1b\\n" in out

    def test_system_status_and_error_escape_controls(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        """system status 路径与安装错误转义"""
        monkeypatch.setattr(system_command.system_app, "is_linux", lambda: True)
        monkeypatch.setattr(
            system_command,
            "resolve_executable",
            lambda _explicit: tmp_path / "bin\x1b\n",
        )
        monkeypatch.setattr(
            system_command,
            "managed_paths",
            lambda: [tmp_path / "managed\x1b\r"],
        )
        assert (
            system_command.cmd_system(
                SimpleNamespace(system_command="status", executable=None)
            )
            == 0
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "bin\\x1b\\n" in out
        assert "managed\\x1b\\r" in out

        monkeypatch.setattr(system_command.system_app, "is_root", lambda: True)
        monkeypatch.setattr(
            system_command,
            "build_context",
            lambda *_args: MagicMock(),
        )

        def fail_install(*_args, **_kwargs):
            """模拟安装模板渲染失败"""
            raise SystemIntegrationError("install\x1b\r\nfailed")

        monkeypatch.setattr(system_command, "install_udev", fail_install)
        assert (
            system_command.cmd_system(
                SimpleNamespace(
                    system_command="install-udev",
                    dry_run=False,
                    user=None,
                    executable=None,
                )
            )
            == 1
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "install\\x1b\\r\\nfailed" in out

    def test_doctor_human_and_json_escape_controls(self, capsys) -> None:
        """doctor 人类输出与 JSON 输出均安全转义控制字符"""
        report = {
            "status": "warning",
            "config": "/tmp/config\x1b\n.yaml",
            "backend": "local\x1b",
            "checks": [
                {
                    "name": "check\x1b",
                    "status": "warning",
                    "detail": "detail\r\n\x1b",
                }
            ],
        }
        with (
            patch.object(doctor_command, "get_config", return_value=MagicMock()),
            patch.object(doctor_command, "run_doctor", return_value=report),
        ):
            code = doctor_command.cmd_doctor(
                argparse.Namespace(config="x", json=False, offline=True)
            )
        assert code == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "/tmp/config\\x1b\\n.yaml" in out
        assert "detail\\r\\n\\x1b" in out

        with (
            patch.object(doctor_command, "get_config", return_value=MagicMock()),
            patch.object(doctor_command, "run_doctor", return_value=report),
        ):
            assert (
                doctor_command.cmd_doctor(
                    argparse.Namespace(config="x", json=True, offline=True)
                )
                == 0
            )
        json_out = capsys.readouterr().out
        _assert_no_raw_controls(json_out)
        payload = json.loads(json_out)
        assert payload["checks"][0]["detail"] == "detail\r\n\x1b"


class TestConfigAndLedgerOutputEscaping:
    """config、ledger 与 rebuild 输出转义"""

    @posix_only
    def test_config_messages_escape_control_paths(self, tmp_path, capsys) -> None:
        """config init/migrate 输出路径转义"""
        app_i18n.activate("en")
        path = tmp_path / "config\x1b\n.yaml"
        assert (
            config_command.cmd_config_init(
                argparse.Namespace(
                    config=str(path),
                    profile="client-sftp",
                    force=False,
                    lang="en",
                )
            )
            == 0
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "config\\x1b\\n.yaml" in out

        assert (
            config_command.cmd_config_init(
                argparse.Namespace(
                    config=str(path),
                    profile="client-sftp",
                    force=False,
                    lang="en",
                )
            )
            == 2
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "already exists" in out

        missing = tmp_path / "missing\x1b\r.yaml"
        assert (
            config_command.cmd_config_migrate(
                argparse.Namespace(config=str(missing), dry_run=False, lang="en")
            )
            == 2
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "missing\\x1b\\r.yaml" in out

        path.write_text("config_version: 2\n", encoding="utf-8")
        assert (
            config_command.cmd_config_migrate(
                argparse.Namespace(config=str(path), dry_run=False, lang="en")
            )
            == 0
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "already v2" in out

        path.write_text("nas:\n  host: legacy.host\n", encoding="utf-8")
        assert (
            config_command.cmd_config_migrate(
                argparse.Namespace(config=str(path), dry_run=False, lang="en")
            )
            == 0
        )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "Migrated config" in out

    def test_ledger_import_and_rebuild_errors_escape_controls(
        self, tmp_path, capsys
    ) -> None:
        """ledger import 失败与 rebuild 远端校验失败信息转义"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        with (
            patch.object(ledger_command, "build_runtime", return_value=runtime),
            patch.object(
                ledger_command,
                "import_from_nas",
                side_effect=RuntimeError("import\x1b\r\nfailed"),
            ),
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "ledger",
                        "import",
                        "--from-nas",
                    ]
                )
                == 1
            )
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "import\\x1b\\r\\nfailed" in captured.out

        runtime = _runtime()
        runtime.store.rebuild_from_mirror.return_value = 2
        runtime.ledger.pull.side_effect = RuntimeError("remote\x1b\nfailed")
        with patch.object(ledger_command, "build_runtime", return_value=runtime):
            assert main(["--config", str(config.config_path), "rebuild"]) == 0
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "remote\\x1b\\nfailed" in captured.out

    @posix_only
    def test_ledger_export_escapes_control_paths(self, tmp_path, capsys) -> None:
        """ledger export 输出路径与段名错误转义"""
        config = _make_config(tmp_path)
        local_root = tmp_path / "ledger"
        local_root.mkdir()
        (local_root / "seg\x1b\n.jsonl").write_text("line\n", encoding="utf-8")
        output = tmp_path / "export\x1b\r.jsonl"
        runtime = MagicMock()
        runtime.__enter__.return_value = runtime
        runtime.__exit__.return_value = False
        runtime.paths.local_root = local_root
        with patch.object(ledger_command, "build_runtime", return_value=runtime):
            code = ledger_command.cmd_ledger_export(
                argparse.Namespace(
                    config=str(config.config_path),
                    out=str(output),
                    lang="en",
                )
            )
        assert code == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "export\\x1b\\r.jsonl" in out

        # 触发段大小上限，让错误信息包含段名
        with (
            patch.object(ledger_command, "build_runtime", return_value=runtime),
            patch.object(ledger_command, "MAX_LEDGER_EXPORT_SEGMENT_BYTES", 1),
        ):
            code = ledger_command.cmd_ledger_export(
                argparse.Namespace(
                    config=str(config.config_path),
                    out=str(output),
                    lang="en",
                )
            )
        assert code == 1
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "seg\\x1b\\n.jsonl" in captured.err


class TestCommandErrorEscaping:
    """CLI 入口、锁与 sync 错误输出转义"""

    def test_cli_entry_error_escapes_controls(self, capsys) -> None:
        """CLI 入口异常打印转义控制字符"""
        with patch(
            "nas_photosync.cli.parser.cmd_sync",
            side_effect=InvalidHostIdError("bad\x1b\r\nhost"),
        ):
            assert main(["--config", "/tmp/config.yaml", "sync"]) == 2
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.err + captured.out)
        assert "bad\\x1b\\r\\nhost" in captured.err

    def test_sync_json_output_escapes_controls(self, tmp_path, capsys) -> None:
        """sync --json 的 detail 与 mount_point 使用合法 JSON 转义"""
        config = _make_config(tmp_path)
        result = SyncResult(
            status=SyncStatus.UPLOAD_FAILED,
            failed=1,
            detail="bad\x1b\r\n",
            mount_point=Path("/card\x1b\n"),
        )
        with patch("nas_photosync.cli.commands.sync.run", return_value=result):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--json",
                    ]
                )
                == 1
            )
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        payload = json.loads(out)
        assert payload["detail"] == "bad\x1b\r\n"
        assert payload["mount_point"] == str(Path("/card\x1b\n"))

    def test_sync_lock_path_error_escapes_controls(self, tmp_path, capsys) -> None:
        """sync 锁路径错误转义"""
        config = _make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.operation_lock",
            side_effect=LockPathError("lock\x1b\nfailed"),
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--mount-point",
                        str(tmp_path),
                    ]
                )
                == 1
            )
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.err + captured.out)
        assert "lock\\x1b\\nfailed" in captured.err

    def test_decorator_lock_error_escapes_controls(self, capsys) -> None:
        """维护命令锁装饰器错误转义（普通与 JSON 模式）"""

        @_locked(blocking=True)
        def command(_args: argparse.Namespace) -> int:
            """测试桩命令"""
            return 0

        with (
            patch(
                "nas_photosync.cli.decorators.get_config",
                return_value=SimpleNamespace(lock_path=Path("/tmp/lock")),
            ),
            patch(
                "nas_photosync.cli.decorators.operation_lock",
                side_effect=LockPathError("lock\x1b\r\nfailed"),
            ),
        ):
            assert command(SimpleNamespace(json=False)) == 1
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "lock\\x1b\\r\\nfailed" in out

        with (
            patch(
                "nas_photosync.cli.decorators.get_config",
                return_value=SimpleNamespace(lock_path=Path("/tmp/lock")),
            ),
            patch(
                "nas_photosync.cli.decorators.operation_lock",
                side_effect=LockPathError("lock\x1b\r\nfailed"),
            ),
        ):
            assert command(SimpleNamespace(json=True)) == 1
        err = capsys.readouterr().err
        _assert_no_raw_controls(err)
        assert "lock\\x1b\\r\\nfailed" in err

    def test_preview_command_exception_output_escapes_controls(
        self, tmp_path, capsys
    ) -> None:
        """preview 命令异常的人类输出与日志均不产生原始控制字符"""
        config = _make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.preview.preview_card",
            side_effect=RuntimeError("boom\x1b\r\n"),
        ):
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "preview",
                        "--mount-point",
                        str(tmp_path),
                    ]
                )
                == 1
            )
        captured = capsys.readouterr()
        _assert_no_raw_controls(captured.out + captured.err)
        assert "boom\\x1b\\r\\n" in captured.out

    def test_inspect_config_error_escapes_controls(self, tmp_path, capsys) -> None:
        """inspect 配置加载失败输出转义"""
        with patch(
            "nas_photosync.cli.commands.sync.get_config",
            side_effect=RuntimeError("config\x1b\nbad"),
        ):
            assert main(["inspect", str(tmp_path)]) == 2
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "config\\x1b\\nbad" in out

    def test_restore_missing_or_no_records_branches_are_safe(
        self, tmp_path, capsys
    ) -> None:
        """restore 参数提示分支不包含用户输入控制字符"""
        config = _make_config(tmp_path)
        runtime = _runtime()
        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert main(["--config", str(config.config_path), "restore"]) == 2
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)

    def test_udev_mount_helper_output_escapes_controls(
        self, monkeypatch, capsys
    ) -> None:
        """udev 挂载 CLI 包装层转义成功与错误消息"""
        from nas_photosync.app import udev_mount

        monkeypatch.setattr(
            udev_mount.mounting,
            "mount_udev_device",
            lambda device, **kwargs: f"Mounted {device}\x1b\n",
        )
        assert udev_mount.mount_udev_device("sdb1") == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "Mounted sdb1\\x1b\\n" in out

        def fail(_device, **kwargs):
            """模拟挂载失败"""
            raise udev_mount.mounting.MountHelperError("broken\x1b\r\n")

        monkeypatch.setattr(udev_mount.mounting, "mount_udev_device", fail)
        assert udev_mount.mount_udev_device("sdb1") == 1
        err = capsys.readouterr().err
        _assert_no_raw_controls(err)
        assert "broken\\x1b\\r\\n" in err

        monkeypatch.setattr(
            udev_mount.mounting,
            "unmount_udev_device",
            lambda device, **kwargs: f"Unmounted {device}\x1b\n",
        )
        assert udev_mount.unmount_udev_device("sdb1") == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "Unmounted sdb1\\x1b\\n" in out

    def test_mounting_helper_main_escapes_controls(self, monkeypatch, capsys) -> None:
        """独立挂载 helper 输出转义控制字符并保持字节上限安全"""
        from nas_photosync.platforms import mounting

        monkeypatch.setattr(
            mounting,
            "mount_udev_device",
            lambda device, **kwargs: "m\x1b\n\r\t\x00\x7f\x85\u2028\udcff\U000e0001",
        )
        assert mounting.main(["mount", "sdb1"]) == 0
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        assert "m\\x1b\\n\\r\\t\\x00\\x7f\\x85\\u2028\\udcff\\U000e0001" in out

        def fail(_device, **kwargs):
            """模拟卸载失败"""
            raise mounting.MountHelperError("bad\x1b\r\n")

        monkeypatch.setattr(mounting, "unmount_udev_device", fail)
        assert mounting.main(["unmount", "sdb1"]) == 1
        err = capsys.readouterr().err
        _assert_no_raw_controls(err)
        assert "bad\\x1b\\r\\n" in err
