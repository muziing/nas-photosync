"""
``preview`` 命令与输出测试

覆盖 CLI 参数、人类可读/JSON 输出、退出码、完全离线运行、错误处理,
以及不触发 feedback/hooks/卸载的约束。
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.cli import main
from nas_photosync.cli.commands.preview import cmd_preview
from nas_photosync.cli.output import (
    _preview_payload,
    _preview_warning_label,
    _print_preview_human,
)
from nas_photosync.cli.parser import build_parser
from nas_photosync.core import i18n as core_i18n
from nas_photosync.core.preview import (
    PREVIEW_DEFAULT_LIMIT,
    PREVIEW_WARNING_ITEM_FAILED,
    PreviewItem,
    PreviewResult,
    PreviewStatus,
)
from nas_photosync.platforms.locking import LockBusyError, operation_lock

PREVIEW_KEYS = {
    "schema_version",
    "status",
    "exit_code",
    "mount_point",
    "card_id",
    "card_identity_source",
    "card_reliable",
    "offline",
    "layout",
    "local_state",
    "counts",
    "classification",
    "candidates",
    "warnings",
    "detail",
}


# 固定 mtime，避免目标路径随运行日期变化；Asia/Shanghai 下为 2026-12-01 17:12:30
FIXED_PHOTO_MTIME = datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC).timestamp()


def make_card(root: Path) -> Path:
    """创建最小相机卡目录，并固定照片 mtime 使目标路径可重复"""
    card = root / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    photo = dcf / "DSC_0001.JPG"
    photo.write_bytes(b"\xff\xd8\xff\xe0" + b"photo" * 20)
    os.utime(photo, (FIXED_PHOTO_MTIME, FIXED_PHOTO_MTIME))
    return card


def make_config(tmp_path: Path) -> Config:
    """构造隔离配置；backend 保持默认 SFTP 但不应被访问"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["photos_root"] = "/photos"
    config._config["photos"]["layout"] = "monthly"
    config._config["source"]["eject"] = "always"
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config.save()
    return config


def read_json(capsys) -> dict:
    """读取 stdout JSON"""
    return json.loads(capsys.readouterr().out)


def test_parser_accepts_preview_options():
    """preview 注册设备、挂载点、快速跳过、展示控制与 JSON 参数"""
    args = build_parser().parse_args(
        ["preview", "sda1", "--mount-point", "/mnt/card", "--full-hash", "--json"]
    )
    assert args.command == "preview"
    assert args.device == "sda1"
    assert args.mount_point == "/mnt/card"
    assert args.full_hash is True
    assert args.no_fast_path is False
    assert args.limit == PREVIEW_DEFAULT_LIMIT
    assert args.verbose is False
    assert args.json is True


def test_parser_preview_limit_and_verbose():
    """--limit 支持 0 与非负整数边界，--verbose 可组合"""
    args = build_parser().parse_args(["preview", "--limit", "0", "--verbose"])
    assert args.limit == 0
    assert args.verbose is True
    args = build_parser().parse_args(["preview", "--limit", str(2**31 - 1)])
    assert args.limit == 2**31 - 1


@pytest.mark.parametrize("value", ["abc", "-1", "1.5", str(2**31), str(10**400)])
def test_parser_preview_limit_rejects_invalid(value, capsys):
    """--limit 拒绝非整数、负数与超范围值，argparse 退出 2"""
    with pytest.raises(SystemExit) as exc_info:
        build_parser().parse_args(["preview", "--limit", value])
    assert exc_info.value.code == 2
    assert "--limit" in capsys.readouterr().err


def test_preview_offline_success_human_and_json(tmp_path, capsys):
    """preview 在无 NAS 配置/无状态文件时可完成并输出人类与 JSON 结果"""
    config = make_config(tmp_path)
    card = make_card(tmp_path)

    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "--mount-point",
            str(card),
        ]
    )
    human = capsys.readouterr().out
    assert code == 0
    assert "离线预览" in human
    assert "-> /photos/" in human
    assert "目标目录" in human
    assert "本地账本缓存" in human
    assert not (tmp_path / "state" / "cache.db").exists()
    assert not (tmp_path / "state" / "manifest.db").exists()

    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "--mount-point",
            str(card),
            "--json",
        ]
    )
    payload = read_json(capsys)
    assert code == 0
    assert set(payload) == PREVIEW_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "success"
    assert payload["exit_code"] == 0
    assert payload["offline"] is True
    assert payload["layout"] == "monthly"
    assert payload["mount_point"] == str(card)
    assert payload["counts"]["total"] == 1
    assert payload["counts"]["candidate"] == 1
    assert payload["classification"] == {"reasons": {"manifest_unavailable": 1}}
    assert payload["local_state"] == {
        "cache_available": False,
        "processed_hashes": 0,
        "manifest_available": False,
        "manifest_initialized": False,
    }
    assert payload["candidates"][0]["source"].endswith("DSC_0001.JPG")
    assert (
        payload["candidates"][0]["target"]
        == "/photos/2026-12/20261201_171230_000_DSC_0001.JPG"
    )
    assert "local_cache_missing" in payload["warnings"]
    assert "manifest_missing" in payload["warnings"]
    assert payload["detail"] == ""


def test_preview_device_and_mount_conflict_human_and_json(tmp_path, capsys):
    """设备与显式挂载点互斥，返回 2 并支持 JSON"""
    config = make_config(tmp_path)
    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "sda1",
            "--mount-point",
            str(tmp_path),
        ]
    )
    assert code == 2
    assert "cannot be used together" in capsys.readouterr().out

    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "sda1",
            "--mount-point",
            str(tmp_path),
            "--json",
        ]
    )
    payload = read_json(capsys)
    assert code == 2
    assert set(payload) == PREVIEW_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert payload["classification"] == {"reasons": {}}
    assert "cannot be used together" in payload["detail"]


def test_preview_command_exception_becomes_json_error(tmp_path, capsys):
    """预览服务异常转为结构化 error 结果"""
    config = make_config(tmp_path)
    with patch(
        "nas_photosync.cli.commands.preview.preview_card",
        side_effect=RuntimeError("boom"),
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "preview",
                "--mount-point",
                str(tmp_path),
                "--json",
            ]
        )
    payload = read_json(capsys)
    assert code == 1
    assert set(payload) == PREVIEW_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "error"
    assert payload["classification"] == {"reasons": {}}
    assert "preview failed: boom" in payload["detail"]


def test_preview_json_no_photos_has_empty_classification(tmp_path, capsys):
    """空卡等早返回的 JSON 始终包含空的 classification.reasons"""
    config = make_config(tmp_path)
    with patch(
        "nas_photosync.cli.commands.preview.preview_card",
        return_value=PreviewResult(
            status=PreviewStatus.NO_PHOTOS,
            mount_point=tmp_path / "card",
            layout="flat",
            detail="No photos on the SD card",
        ),
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "preview",
                "--mount-point",
                str(tmp_path),
                "--json",
            ]
        )
    payload = read_json(capsys)
    assert code == 0
    assert set(payload) == PREVIEW_KEYS
    assert payload["schema_version"] == 1
    assert payload["status"] == "no_photos"
    assert payload["classification"] == {"reasons": {}}


def test_preview_uses_blocking_operation_lock(tmp_path):
    """preview 使用阻塞操作锁，与写状态的同步/维护任务串行化"""
    config = make_config(tmp_path)
    card = make_card(tmp_path)
    seen: dict[str, bool] = {}

    @contextmanager
    def spy_lock(path, *, blocking=True):
        """记录阻塞参数后委托真实操作锁"""
        seen["blocking"] = blocking
        with operation_lock(path, blocking=blocking):
            yield

    with patch("nas_photosync.cli.decorators.operation_lock", spy_lock):
        code = main(
            [
                "--config",
                str(config.config_path),
                "preview",
                "--mount-point",
                str(card),
            ]
        )
    assert code == 0
    assert seen["blocking"] is True


def test_preview_lock_error_returns_one(tmp_path, capsys):
    """锁获取异常返回 1；--json 模式错误走 stderr，保持 stdout 纯净"""
    config = make_config(tmp_path)
    lock = MagicMock()
    lock.__enter__.side_effect = LockBusyError("another operation holds the lock")
    with patch("nas_photosync.cli.decorators.operation_lock", return_value=lock):
        code = main(["--config", str(config.config_path), "preview", "--json"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "another operation holds the lock" in captured.err


def test_preview_command_non_camera_exit_one(tmp_path, capsys):
    """非相机目录返回 1 并输出人类可读错误"""
    config = make_config(tmp_path)
    plain = tmp_path / "plain"
    plain.mkdir()
    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "--mount-point",
            str(plain),
        ]
    )
    output = capsys.readouterr().out
    assert code == 1
    assert "not a camera" in output.lower() or "No camera" in output


def test_preview_device_policy_with_auto_discovery(tmp_path, capsys):
    """无参数 preview 使用 strict 策略自动枚举候选卷"""
    config = make_config(tmp_path)
    with (
        patch(
            "nas_photosync.cli.commands.preview.preview_card",
            return_value=PreviewResult(
                status=PreviewStatus.NO_PHOTOS,
                mount_point=tmp_path / "card",
                layout="flat",
                detail="No photos on the SD card",
            ),
        ) as preview_mock,
    ):
        assert main(["--config", str(config.config_path), "preview"]) == 0
    kwargs = preview_mock.call_args.kwargs
    assert kwargs["policy"] == "strict"
    assert kwargs["mount_point"] is None
    assert kwargs["full_hash"] is False


def test_preview_device_balanced_policy(tmp_path):
    """显式设备名使用 balanced 策略"""
    config = make_config(tmp_path)
    with patch(
        "nas_photosync.cli.commands.preview.preview_card",
        return_value=PreviewResult(status=PreviewStatus.NO_PHOTOS),
    ) as preview_mock:
        main(["--config", str(config.config_path), "preview", "sda1"])
    kwargs = preview_mock.call_args.kwargs
    assert kwargs["policy"] == "balanced"
    assert kwargs["device_name"] == "sda1"
    assert kwargs["mount_point"] is None


def test_preview_command_direct_call_no_fast_path(tmp_path):
    """--no-fast-path 映射为 full_hash，且命令函数可独立调用"""
    config = make_config(tmp_path)
    args = build_parser().parse_args(
        [
            "--config",
            str(config.config_path),
            "preview",
            "--mount-point",
            str(tmp_path),
            "--no-fast-path",
        ]
    )
    with patch(
        "nas_photosync.cli.commands.preview.preview_card",
        return_value=PreviewResult(status=PreviewStatus.NO_PHOTOS),
    ) as preview_mock:
        assert cmd_preview(args) == 0
    assert preview_mock.call_args.kwargs["full_hash"] is True


def test_preview_human_error_no_photos_and_empty_candidates(capsys):
    """人类输出覆盖错误、空卡、无候选、未知 warning 与截断"""
    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.ERROR,
            layout="flat",
            detail="boom",
        )
    )
    assert "boom" in capsys.readouterr().out

    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.ERROR,
            mount_point=Path("/card"),
            layout="flat",
        )
    )
    assert "error" in capsys.readouterr().out

    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.NO_PHOTOS,
            mount_point=Path("/card"),
            card_id="card-1",
            layout="flat",
        )
    )
    out = capsys.readouterr().out
    # Windows 下 Path("/card") 渲染为反斜杠，按平台实际字符串断言
    assert str(Path("/card")) in out
    assert "card-1" in out
    assert "没有照片" in out or "No photos" in out

    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.SUCCESS,
            mount_point=Path("/card"),
            card_id="card-1",
            layout="flat",
            manifest_available=False,
            cache_available=False,
            warnings=("unknown_code", PREVIEW_WARNING_ITEM_FAILED),
        )
    )
    out = capsys.readouterr().out
    assert "unknown_code" in out
    assert "没有需要预览的新照片" in out
    assert "不可用" in out

    candidates = tuple(
        PreviewItem(
            source=Path(f"/card/DCIM/100TEST/IMG_{index:04d}.JPG"),
            target=f"/photos/2026-12/IMG_{index:04d}.JPG",
            size=1,
            relative_path=f"2026-12/IMG_{index:04d}.JPG",
        )
        for index in range(101)
    )
    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.SUCCESS,
            mount_point=Path("/card"),
            layout="monthly",
            total=101,
            trusted=0,
            candidate_count=101,
            l0=0,
            l1=0,
            candidates=candidates,
            manifest_available=True,
        )
    )
    out = capsys.readouterr().out
    assert "另有 1 个候选未显示" in out
    assert "目标目录: 2026-12: 101" in out


@pytest.mark.parametrize(
    ("limit", "expected_lines", "remaining"),
    [(0, 0, 6), (1, 1, 5), (5, 5, 1)],
)
def test_preview_human_limit_controls_candidate_lines(
    capsys, limit, expected_lines, remaining
):
    """--limit 控制人类输出逐条条数；0 只显示剩余数量和汇总"""
    candidates = tuple(
        PreviewItem(
            source=Path(f"/card/DCIM/100TEST/IMG_{index:04d}.JPG"),
            target=f"/photos/2026-12/IMG_{index:04d}.JPG",
            size=1,
            relative_path=f"2026-12/IMG_{index:04d}.JPG",
        )
        for index in range(6)
    )
    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.SUCCESS,
            layout="monthly",
            total=6,
            candidate_count=6,
            candidates=candidates,
            manifest_available=True,
        ),
        limit=limit,
    )
    out = capsys.readouterr().out
    assert sum(" -> " in line for line in out.splitlines()) == expected_lines
    assert f"另有 {remaining} 个候选未显示" in out
    assert "目标目录: 2026-12: 6" in out


def test_preview_human_verbose_prints_sorted_reasons(capsys):
    """--verbose 按 key 排序打印分类原因统计，空统计显示占位符并支持英文"""
    result = PreviewResult(
        status=PreviewStatus.SUCCESS,
        layout="monthly",
        total=6,
        classification_reasons=(("zeta", 2), ("alpha", 1)),
        manifest_available=True,
    )
    _print_preview_human(result, verbose=True)
    out = capsys.readouterr().out
    assert "分类原因统计：alpha=1, zeta=2" in out
    assert out.index("alpha=1") < out.index("zeta=2")

    _print_preview_human(
        PreviewResult(
            status=PreviewStatus.SUCCESS,
            layout="monthly",
            manifest_available=True,
        ),
        verbose=True,
    )
    assert "分类原因统计：-" in capsys.readouterr().out

    core_i18n.set_catalog("en", {})
    _print_preview_human(result, verbose=True)
    assert "Classification reasons: alpha=1, zeta=2" in capsys.readouterr().out


def test_preview_payload_and_warning_labels():
    """JSON payload 支持覆盖退出码、排序稳定且包含分类原因；所有 warning 有中文标签"""
    result = PreviewResult(
        status=PreviewStatus.SUCCESS,
        layout="flat",
        classification_reasons=(("zeta", 2), ("alpha", 1)),
        candidates=(
            PreviewItem(source=Path("/a.JPG"), target="/photos/a.JPG", size=3),
        ),
    )
    payload = _preview_payload(result, exit_code=2)
    assert payload["exit_code"] == 2
    assert payload["schema_version"] == 1
    assert list(payload["classification"]["reasons"].items()) == [
        ("alpha", 1),
        ("zeta", 2),
    ]
    assert payload["candidates"][0]["size"] == 3
    assert PreviewResult(status=PreviewStatus.SUCCESS).classification_reasons == ()
    assert _preview_payload(PreviewResult(status=PreviewStatus.ERROR))[
        "classification"
    ] == {"reasons": {}}

    for code in (
        "local_cache_missing",
        "local_cache_unreadable",
        "manifest_missing",
        "manifest_unreadable",
        "manifest_uninitialized",
        "preview_item_failed",
    ):
        assert _preview_warning_label(code)
    assert _preview_warning_label("custom") == "custom"


def test_preview_does_not_use_feedback_or_hooks(tmp_path, capsys):
    """preview 无副作用，且支持 --limit/--verbose"""
    config = make_config(tmp_path)
    card = make_card(tmp_path)
    with (
        patch("nas_photosync.app.runner.run") as run_mock,
        patch("nas_photosync.app.hooks.emit_sync_result_hooks") as hooks_mock,
        patch("nas_photosync.platforms.feedback.Feedback") as feedback_mock,
        patch("nas_photosync.platforms.feedback.Feedback.notify_result") as notify_mock,
    ):
        code = main(
            [
                "--config",
                str(config.config_path),
                "preview",
                "--mount-point",
                str(card),
                "--limit",
                "0",
                "--verbose",
            ]
        )
    out = capsys.readouterr().out
    assert code == 0
    assert "分类原因统计：" in out
    assert " -> " not in out
    assert not (tmp_path / "state" / "cache.db").exists()
    assert not (tmp_path / "state" / "manifest.db").exists()
    run_mock.assert_not_called()
    hooks_mock.assert_not_called()
    feedback_mock.assert_not_called()
    notify_mock.assert_not_called()


def test_preview_json_ignores_limit_and_verbose(tmp_path, capsys):
    """--json 下 --limit/--verbose 不截断 candidates、不改变 payload"""
    config = make_config(tmp_path)
    result = PreviewResult(
        status=PreviewStatus.SUCCESS,
        layout="monthly",
        total=2,
        candidate_count=2,
        classification_reasons=(("l0", 2),),
        candidates=(
            PreviewItem(
                source=Path("/card/a.JPG"),
                target="/photos/2026-12/a.JPG",
                size=1,
            ),
            PreviewItem(
                source=Path("/card/b.JPG"),
                target="/photos/2026-12/b.JPG",
                size=1,
            ),
        ),
    )
    base = [
        "--config",
        str(config.config_path),
        "preview",
        "--mount-point",
        str(tmp_path),
        "--json",
    ]
    with patch(
        "nas_photosync.cli.commands.preview.preview_card",
        return_value=result,
    ):
        assert main(base) == 0
        plain = read_json(capsys)
        assert main([*base, "--limit", "1", "--verbose"]) == 0
        limited = read_json(capsys)
    assert limited == plain
    assert len(limited["candidates"]) == 2
    assert limited["classification"] == {"reasons": {"l0": 2}}


def test_preview_output_uses_photo_time_for_monthly(tmp_path, capsys):
    """月度布局目标目录按本地拍摄时间/回退 mtime 生成"""
    config = make_config(tmp_path)
    card = make_card(tmp_path)
    photo_path = card / "DCIM" / "100TEST" / "DSC_0001.JPG"
    # 写入可解析 EXIF 的简单 JPG 并不现实，这里验证固定 mtime 的命名回退路径
    assert datetime.fromtimestamp(photo_path.stat().st_mtime, tz=UTC) == datetime(
        2026, 12, 1, 9, 12, 30, tzinfo=UTC
    )
    code = main(
        [
            "--config",
            str(config.config_path),
            "preview",
            "--mount-point",
            str(card),
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "-> /photos/2026-12/20261201_171230_000_DSC_0001.JPG" in out
    assert "目标目录: 2026-12: 1" in out
