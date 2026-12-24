"""``verify-card`` 命令测试

覆盖参数解析、路径/多卡错误、JSON schema、端到端 safe/not_safe、离线模式和
只读不变性。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.cli import main
from nas_photosync.cli.commands.verify import (
    _mode_label,
    _print_human,
    _state_label,
    _verdict_label,
)
from nas_photosync.cli.parser import build_parser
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

VERIFY_KEYS = {
    "schema_version",
    "status",
    "exit_code",
    "mode",
    "mount_point",
    "card_id",
    "identity_source",
    "card_reliable",
    "remote_checked",
    "offline",
    "strict_ignored",
    "counts",
    "media",
    "remote",
    "manifest",
    "sidecars",
    "outbox_pending",
    "warnings",
    "issues",
    "detail",
}


def make_card(root: Path) -> Path:
    """创建最小相机卡目录"""
    card = root / "card"
    dcf = card / "DCIM" / "100NIKON"
    dcf.mkdir(parents=True)
    (dcf / "DSC_0001.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"photo-one" * 20)
    return card


def make_config(tmp_path: Path) -> Config:
    """构造 local 后端配置并写入配置文件"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"].update(
        {
            "backend": "local",
            "local": {
                "photos_dir": str(tmp_path / "nas" / "photos"),
                "ledger_dir": str(tmp_path / "nas" / "ledger"),
            },
        }
    )
    config._config["source"]["eject"] = "never"
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["transfer"]["verify"]["mode"] = "hash"
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")
    config.save()
    return config


def read_json(capsys) -> dict:
    """读取 stdout JSON"""
    return json.loads(capsys.readouterr().out)


def test_parser_accepts_verify_card_flags() -> None:
    """verify-card 参数注册完整"""
    args = build_parser().parse_args(
        [
            "verify-card",
            "/tmp/card",
            "--quick",
            "--offline",
            "--strict-ignored",
            "--json",
            "--verbose",
        ]
    )
    assert args.path == "/tmp/card"
    assert args.quick is True
    assert args.offline is True
    assert args.strict_ignored is True
    assert args.json is True
    assert args.verbose is True


def test_path_does_not_exist_json(tmp_path, capsys) -> None:
    """路径不存在时输出 error JSON，退出码为 2"""
    config = make_config(tmp_path)

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--json",
            str(tmp_path / "missing"),
        ]
    )

    payload = read_json(capsys)
    assert code == 2
    assert set(payload) == VERIFY_KEYS
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert "does not exist" in payload["detail"]


def test_not_a_camera_card_json(tmp_path, capsys) -> None:
    """普通目录不给出安全结论"""
    config = make_config(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--json",
            str(plain),
        ]
    )

    payload = read_json(capsys)
    assert code == 1
    assert payload["status"] == "error"
    assert "not a camera card" in payload["detail"]


def test_multiple_camera_cards_require_path(tmp_path, capsys) -> None:
    """未指定路径且有多张卡时返回 2"""
    config = make_config(tmp_path)
    camera = MagicMock()
    camera.is_camera = True
    with (
        patch(
            "nas_photosync.cli.commands.verify.list_candidate_mounts",
            return_value=[tmp_path / "a", tmp_path / "b"],
        ),
        patch(
            "nas_photosync.cli.commands.verify.inspect_card",
            return_value=camera,
        ),
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "verify-card",
                "--json",
            ]
        )

    payload = read_json(capsys)
    assert code == 2
    assert payload["status"] == "error"
    assert "Multiple camera cards" in payload["detail"]


def test_end_to_end_safe_and_missing(tmp_path, capsys) -> None:
    """同步后核验 safe；删除 NAS 文件后报 missing_on_nas"""
    card = make_card(tmp_path)
    config = make_config(tmp_path)
    assert run(mount_point=card, config=config).exit_code == 0

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--json",
            str(card),
        ]
    )
    payload = read_json(capsys)
    assert code == 0
    assert payload["status"] == "safe"
    assert payload["counts"]["backed_up"] == 1
    assert payload["remote_checked"] is True
    assert payload["remote"]["content_hashed"] is False
    assert "remote_content_not_hashed" in payload["warnings"]
    assert payload["issues"] == []

    remote_files = [
        path for path in Path(config.photo_root).rglob("*") if path.is_file()
    ]
    assert len(remote_files) == 1
    remote_files[0].unlink()

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--json",
            str(card),
        ]
    )
    payload = read_json(capsys)
    assert code == 1
    assert payload["status"] == "not_safe"
    assert payload["counts"]["missing_on_nas"] == 1
    assert payload["issues"][0]["state"] == "missing_on_nas"


def test_offline_returns_likely_safe(tmp_path, capsys) -> None:
    """离线模式在缓存 present=1 时返回 likely_safe"""
    card = make_card(tmp_path)
    config = make_config(tmp_path)
    assert run(mount_point=card, config=config).exit_code == 0

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--offline",
            "--json",
            str(card),
        ]
    )
    payload = read_json(capsys)
    assert code == 1
    assert payload["status"] == "likely_safe"
    assert payload["offline"] is True
    assert "offline_presence_not_checked" in payload["warnings"]


def test_human_output_is_localized_and_json_is_stable(tmp_path, capsys) -> None:
    """中文人类输出与中英文一致的 JSON"""
    card = make_card(tmp_path)
    config = make_config(tmp_path)
    assert run(mount_point=card, config=config).exit_code == 0

    assert (
        main(
            [
                "--lang",
                "zh-Hans",
                "--config",
                str(config.config_path),
                "verify-card",
                str(card),
            ]
        )
        == 0
    )
    assert "可以格式化" in capsys.readouterr().out

    payloads = []
    for lang in ("zh-Hans", "en"):
        assert (
            main(
                [
                    "--lang",
                    lang,
                    "--config",
                    str(config.config_path),
                    "verify-card",
                    "--json",
                    str(card),
                ]
            )
            == 0
        )
        payloads.append(read_json(capsys))
    assert payloads[0] == payloads[1]


def test_config_error_json_returns_two_without_traceback(tmp_path, capsys) -> None:
    """目标后端配置非法时 verify-card 返回 2 与结构化错误 JSON"""
    card = make_card(tmp_path)
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["photos_root"] = "/photos"
    config._config["destination"]["ledger_root"] = "/ledger"
    config._config["destination"]["sftp"].update(
        {"host": "nas.local", "username": "user"}
    )
    config._config["destination"]["sftp"]["strict_host_key_checking"] = False
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")
    config.save()

    code = main(
        [
            "--config",
            str(config.config_path),
            "verify-card",
            "--json",
            str(card),
        ]
    )

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert "strict_host_key_checking" in payload["detail"]
    assert "Traceback" not in captured.err + captured.out


def test_verify_card_does_not_modify_card(tmp_path) -> None:
    """full 核验不修改卡上文件"""
    card = make_card(tmp_path)
    config = make_config(tmp_path)
    assert run(mount_point=card, config=config).exit_code == 0

    photo = next(path for path in card.rglob("*.JPG"))
    before = (
        photo.stat().st_size,
        photo.stat().st_mtime_ns,
        hashlib.sha256(photo.read_bytes()).hexdigest(),
    )

    assert (
        main(
            [
                "--config",
                str(config.config_path),
                "verify-card",
                str(card),
            ]
        )
        == 0
    )

    after = (
        photo.stat().st_size,
        photo.stat().st_mtime_ns,
        hashlib.sha256(photo.read_bytes()).hexdigest(),
    )
    assert before == after


def make_result(
    verdict: VerifyVerdict,
    *,
    state: FileState | None = None,
    count: int = 1,
    detail: str = "",
) -> CardVerifyResult:
    """构造用于输出测试的结果"""
    counts = VerifyCounts(total=count)
    issues = []
    if state is not None:
        setattr(counts, state.value, count)
        issues = [
            FileVerdict(
                relpath=f"DCIM/100TEST/IMG_{index:04d}.JPG",
                size=1,
                kind="photo",
                state=state,
            )
            for index in range(count)
        ]
    return CardVerifyResult(
        verdict=verdict,
        mode=VerifyMode.FULL,
        mount_point=Path("/card"),
        card_id="card-1",
        identity_source="linux_uuid",
        card_reliable=True,
        remote_checked=True,
        offline=False,
        strict_ignored=False,
        counts=counts,
        media=MediaCounts(total=1, jpg=1),
        remote=RemoteCounts(checked=True),
        sidecars=SidecarCounts(),
        issues=tuple(issues),
        detail=detail,
    )


def test_all_state_labels() -> None:
    """每个文件状态都有中英文标签"""
    for state in FileState:
        assert _state_label(state)
    assert _state_label(FileState.NOT_UPLOADED) == "未上传"
    assert _state_label(FileState.UNKNOWN) == "未知"


def test_all_verdict_labels_and_modes() -> None:
    """每个结论与模式都有标签"""
    for verdict in VerifyVerdict:
        assert _verdict_label(verdict)
    assert _verdict_label(VerifyVerdict.SAFE) == "可以格式化"
    assert "快速" in _mode_label(VerifyMode.QUICK)
    assert "完整" in _mode_label(VerifyMode.FULL)


def test_human_output_safe(capsys) -> None:
    """safe 输出包含范围说明"""
    _print_human(make_result(VerifyVerdict.SAFE))
    output = capsys.readouterr().out
    assert "可以格式化" in output
    assert "不会格式化或弹出卡片" in output


def test_human_output_limited_and_incomplete(capsys) -> None:
    """likely_safe、incomplete、error 各自输出提示"""
    _print_human(make_result(VerifyVerdict.LIKELY_SAFE))
    limited = capsys.readouterr().out
    assert "有限结论" in limited

    _print_human(make_result(VerifyVerdict.INCOMPLETE))
    incomplete = capsys.readouterr().out
    assert "核验不完整" in incomplete

    _print_human(make_result(VerifyVerdict.ERROR, detail="boom"))
    error = capsys.readouterr().out
    assert "boom" in error

    _print_human(make_result(VerifyVerdict.ERROR))
    empty_error = capsys.readouterr().out
    assert "错误" in empty_error


def test_human_output_not_safe_with_issues_and_warnings(capsys) -> None:
    """not_safe 输出问题条目、侧车、视频和 outbox 告警"""
    result = make_result(VerifyVerdict.NOT_SAFE, state=FileState.NOT_UPLOADED)
    result.sidecars = SidecarCounts(total=2, extensions={".xml": 2})
    result.warnings = (
        "videos_disabled_by_config",
        "unsupported_present",
        "empty_media_present",
        "manifest_missing",
        "manifest_unreliable",
        "remote_size_not_checked",
    )
    result.outbox_pending = 1

    _print_human(result)
    output = capsys.readouterr().out
    assert "未上传: 1" in output
    assert "IMG_0000.JPG" in output
    assert "侧车文件: 2" in output
    assert "视频已被" in output
    assert "不支持的其它文件" in output
    assert "0 字节" in output
    assert "没有本地清单" in output
    assert "无法信任卡片清单" in output
    assert "未校验 NAS 端文件大小" in output
    assert "outbox 段: 1" in output
    assert "请不要格式化" in output


def test_human_output_reports_unhashed_remote_content(capsys) -> None:
    """在线结果区分远端大小确认与内容哈希确认，并说明被攻陷 NAS 边界"""
    result = make_result(VerifyVerdict.SAFE, state=FileState.BACKED_UP)
    result.warnings = ("remote_content_not_hashed",)
    _print_human(result)
    output = capsys.readouterr().out
    assert "远端大小确认" in output
    assert "未重新计算 NAS 端文件内容哈希" in output
    assert "内容哈希确认" in output
    assert "被攻陷的 NAS" in output


def test_human_output_reports_untrusted_manifest_permissions(capsys) -> None:
    """清单权限异常降级时输出明确提示"""
    result = make_result(VerifyVerdict.INCOMPLETE, state=FileState.UNVERIFIED)
    result.warnings = ("manifest_permissions_untrusted",)
    _print_human(result)
    output = capsys.readouterr().out
    assert "卡片清单" in output
    assert "权限或属主不安全" in output


def test_human_output_reports_untrusted_ledger_cache_permissions(capsys) -> None:
    """本地账本缓存权限异常降级时输出明确提示"""
    result = make_result(VerifyVerdict.INCOMPLETE, state=FileState.UNVERIFIED)
    result.warnings = ("ledger_cache_permissions_untrusted",)
    _print_human(result)
    output = capsys.readouterr().out
    assert "本地账本缓存" in output
    assert "权限或属主不安全" in output


def test_human_output_truncates_and_verbose(capsys) -> None:
    """默认截断 20 条，verbose 输出全部"""
    result = make_result(VerifyVerdict.NOT_SAFE, state=FileState.NOT_UPLOADED, count=21)
    _print_human(result)
    output = capsys.readouterr().out
    assert "另有 1 个" in output

    _print_human(result, verbose=True)
    verbose = capsys.readouterr().out
    assert "另有" not in verbose


def test_resolve_file_path_is_not_directory(tmp_path, capsys) -> None:
    """路径是文件时返回 2"""
    config = tmp_path / "config.yaml"
    path = tmp_path / "file"
    path.write_text("x", encoding="utf-8")

    code = main(
        [
            "--config",
            str(config),
            "verify-card",
            "--json",
            str(path),
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 2
    assert "not a directory" in payload["detail"]


def test_resolve_no_candidate_volumes(capsys, tmp_path) -> None:
    """没有候选卷时返回 1"""
    config = tmp_path / "config.yaml"
    with patch(
        "nas_photosync.cli.commands.verify.list_candidate_mounts",
        return_value=[],
    ):
        code = main(
            [
                "--config",
                str(config),
                "verify-card",
                "--json",
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert "no camera card" in payload["detail"]


def test_resolve_single_candidate_uses_it(capsys, tmp_path) -> None:
    """未指定路径且只有一张卡时自动使用它"""
    config = tmp_path / "config.yaml"
    card = tmp_path / "card"
    card.mkdir()
    camera = MagicMock()
    camera.is_camera = True
    result = make_result(VerifyVerdict.SAFE, state=FileState.BACKED_UP)
    verify_mock = MagicMock(return_value=result)

    with (
        patch(
            "nas_photosync.cli.commands.verify.list_candidate_mounts",
            return_value=[card],
        ),
        patch(
            "nas_photosync.cli.commands.verify.inspect_card",
            return_value=camera,
        ),
        patch(
            "nas_photosync.cli.commands.verify.verify_card",
            verify_mock,
        ),
    ):
        code = main(
            [
                "--config",
                str(config),
                "verify-card",
                "--json",
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["mount_point"] == str(Path("/card"))
    assert verify_mock.call_args.kwargs["mount_point"] == card


def test_verify_card_exception_returns_error(capsys, tmp_path) -> None:
    """核验内部异常转换为 error JSON"""
    config = tmp_path / "config.yaml"
    card = tmp_path / "card"
    card.mkdir()
    camera = MagicMock()
    camera.is_camera = True

    with (
        patch(
            "nas_photosync.cli.commands.verify.inspect_card",
            return_value=camera,
        ),
        patch(
            "nas_photosync.cli.commands.verify.verify_card",
            side_effect=RuntimeError("boom"),
        ),
    ):
        code = main(
            [
                "--config",
                str(config),
                "verify-card",
                "--json",
                str(card),
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["status"] == "error"
    assert "boom" in payload["detail"]


def test_human_path_error(capsys, tmp_path) -> None:
    """非 JSON 模式输出本地化错误"""
    config = tmp_path / "config.yaml"
    code = main(
        [
            "--config",
            str(config),
            "verify-card",
            str(tmp_path / "missing"),
        ]
    )
    output = capsys.readouterr().out
    assert code == 2
    assert "路径不存在" in output
