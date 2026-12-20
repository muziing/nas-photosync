"""
``verify-card`` 命令测试

覆盖参数解析、路径/多卡错误、JSON schema、端到端 safe/not_safe、离线模式和
只读不变性。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.cli import main
from nas_photosync.cli.parser import build_parser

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
