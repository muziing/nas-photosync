"""
CLI 人类可读与 JSON 输出的控制字符转义测试

覆盖 preview、verify-card、inspect、status、reconcile、audit、restore、
ignore、system、doctor、config、ledger、sync 和 udev helper 等输出路径：
不可信文件名、路径、EXIF 与错误文本中的 ``\\x1b``/``\\r``/``\\n`` 不得以
原始控制字符出现在终端或 JSON 输出中。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.services import LockPathError
from nas_photosync.app.system import (
    ACTION_CREATE,
    FileAction,
    InstallReport,
    SystemIntegrationError,
)
from nas_photosync.cli import main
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
from nas_photosync.source.cardcheck import CardVerdict
from nas_photosync.source.cardid import CardIdentity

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
                "taken_at": "2026-12-01\r\n",
                "event_ts": "",
                "tz": "UTC\x1b",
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
        assert "UTC\\x1b" in out
        assert "uploaded\\x1b" in out

    def test_json_output_stays_valid_and_escaped(self, capsys) -> None:
        """status JSON 转义控制字符且解析后保留原始记录"""
        _print_status(self._status_runtime(), as_json=True)
        out = capsys.readouterr().out
        _assert_no_raw_controls(out)
        payload = json.loads(out)
        assert payload["recent"][0]["name"] == "evil\x1b\n.JPG"
        assert payload["recent"][0]["tz"] == "UTC\x1b"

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
                "taken_at": "2026-12-01T00:00:00Z",
            },
            {
                "name": "changed\x1b.JPG",
                "hash": "old2",
                "size": 1,
                "taken_at": "2026-12-01T00:00:00Z",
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
