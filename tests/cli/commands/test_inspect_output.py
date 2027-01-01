"""inspect 人类可读输出测试"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nas_photosync.cli.commands.inspect_output import (
    _metadata_text,
    _tri_state_text,
    _volume_id_text,
    print_inspect_volume,
)
from nas_photosync.source.mounts import VolumeInfo


def _volume() -> VolumeInfo:
    """构造最小卷信息"""
    return VolumeInfo(
        mount_point=Path("/media/card"),
        device="sdb1",
        transport="usb",
        filesystem="vfat",
        label="CARD",
        volume_id="1234-ABCD",
        volume_id_kind="vfat",
        read_only=False,
        system_disk=False,
        discovery="udev",
    )


def _verdicts() -> dict[str, dict[str, Any]]:
    """构造三种策略的判定结果"""
    base = {
        "is_camera": True,
        "reason": "dcim",
        "has_dcim": True,
        "dcf_dirs": ["100NZ502"],
        "media_total": 1,
        "jpg_count": 1,
        "raw_count": 0,
        "heif_count": 0,
        "video_count": 0,
        "sidecar_count": 1,
        "exif": {"make": "NIKON", "model": "Z5", "datetime_original": None},
        "card_id": "card-1",
    }
    return {"strict": base, "balanced": base, "manual": {**base, "is_camera": False}}


def test_inspect_output_helpers() -> None:
    """元数据与三态/卷标识格式化处理缺失值"""
    assert _metadata_text(None) == "-"
    assert _metadata_text("value") == "value"
    assert _tri_state_text(None) == "-"
    assert _tri_state_text(True) == "是"
    assert _tri_state_text(False) == "否"
    assert _volume_id_text(_volume()) == "1234-ABCD (vfat)"


def test_print_inspect_volume_verbose(capsys) -> None:
    """详细模式输出卷标、只读状态与卡片标识"""
    info = _volume()
    print_inspect_volume(
        info,
        _verdicts(),
        include_videos=False,
        verbose=True,
    )
    text = capsys.readouterr().out
    assert f"卷: {info.mount_point}" in text
    assert "卷标: CARD" in text
    assert "卡片标识: card-1" in text
    assert "strict=接受 balanced=接受 manual=拒绝" in text


def test_print_inspect_volume_compact_hides_optional_fields(capsys) -> None:
    """非详细模式不输出卷标与卡片标识"""
    bare = SimpleNamespace(
        mount_point=Path("/media/card"),
        device=None,
        transport=None,
        filesystem=None,
        label=None,
        volume_id=None,
        volume_id_kind=None,
        read_only=None,
        system_disk=None,
        discovery=None,
    )
    verdicts = _verdicts()
    verdicts["balanced"] = {
        **verdicts["balanced"],
        "has_dcim": False,
        "dcf_dirs": [],
        "video_count": 2,
    }
    print_inspect_volume(
        bare,  # type: ignore[arg-type]
        verdicts,
        include_videos=False,
        verbose=False,
    )
    text = capsys.readouterr().out
    assert "卷标:" not in text
    assert "卡片标识:" not in text
    assert "视频: 已被 media.include_videos 关闭" in text
