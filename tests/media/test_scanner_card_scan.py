"""
整卡范围扫描测试

覆盖 ``PhotoScanner.scan_card`` 对同步范围、DCIM 外媒体、侧车、未知扩展名
和 0 字节文件的区分。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from nas_photosync.media.scanner import PhotoScanner


def _make_card(root: Path) -> Path:
    """构造包含多种边界文件的卡片目录"""
    dcim = root / "DCIM" / "100TEST"
    dcim.mkdir(parents=True)
    (dcim / "IMG_0001.JPG").write_bytes(b"jpg-one")
    (dcim / "CLIP_0001.MP4").write_bytes(b"mp4-one")
    (dcim / "IMG_0001.XML").write_bytes(b"<xml/>")
    (dcim / "EMPTY.JPG").write_bytes(b"")

    private = root / "PRIVATE" / "M4ROOT" / "CLIP"
    private.mkdir(parents=True)
    (private / "CLIP_0002.MP4").write_bytes(b"mp4-two")

    system = root / "System Volume Information"
    system.mkdir()
    (system / "INDEX.JPG").write_bytes(b"system")

    (root / "NOTES.TXT").write_text("notes", encoding="utf-8")
    return root


def test_scan_card_splits_scope_and_sidecars(tmp_path: Path) -> None:
    """同步范围、超范围、侧车、未知扩展名和空文件分别统计"""
    card = _make_card(tmp_path / "card")
    scanner = PhotoScanner(include_videos=True)

    result = scanner.scan_card(card)

    assert {item.filename for item in result.photos} == {
        "IMG_0001.JPG",
        "CLIP_0001.MP4",
    }
    assert [item.filename for item in result.out_of_scope] == ["CLIP_0002.MP4"]
    assert result.sidecars[".xml"] == 1
    assert result.unknown_extensions[".txt"] == 1
    assert [item.filename for item in result.empty_media] == ["EMPTY.JPG"]
    assert result.skipped_videos == 0


def test_scan_card_respects_include_videos(tmp_path: Path) -> None:
    """关闭视频时同步范围和超范围都不包含视频，但统计跳过数量"""
    card = _make_card(tmp_path / "card")
    scanner = PhotoScanner(include_videos=False)

    result = scanner.scan_card(card)

    assert {item.filename for item in result.photos} == {"IMG_0001.JPG"}
    assert result.out_of_scope == []
    assert result.skipped_videos == 2


def test_scan_card_skips_symlinked_media(tmp_path: Path) -> None:
    """符号链接媒体不参与扫描"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    real = dcf / "REAL.JPG"
    real.write_bytes(b"jpg")
    try:
        (dcf / "LINK.JPG").symlink_to(real)
    except OSError as exc:
        # 未开启开发者模式且非管理员时，Windows 普通会话没有创建符号链接的
        # 特权（WinError 1314），此时无法构造符号链接样本，跳过而不是判失败。
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("当前 Windows 会话没有创建符号链接的权限")
        raise

    result = PhotoScanner(include_videos=True).scan_card(card)

    assert {item.filename for item in result.photos} == {"REAL.JPG"}


def test_scan_card_ignores_zero_byte_sidecar_and_unknown(tmp_path: Path) -> None:
    """0 字节侧车/未知文件和 0 字节视频不计数"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100TEST"
    dcf.mkdir(parents=True)
    (dcf / "IMG.JPG").write_bytes(b"jpg")
    (dcf / "ZERO.MP4").write_bytes(b"")
    (dcf / "ZERO.XML").write_bytes(b"")
    (card / "ZERO.TXT").write_bytes(b"")

    result = PhotoScanner(include_videos=False).scan_card(card)

    assert result.sidecars == {}
    assert result.unknown_extensions == {}
    assert result.skipped_videos == 0
