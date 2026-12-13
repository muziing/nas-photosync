"""
源卡只读契约测试

验证扫描、EXIF 读取、卡片识别和本地缓存复制都不会写入源卡目录。
"""

from __future__ import annotations

import builtins
import io
import os
from pathlib import Path
from typing import Any

import pytest

from nas_photosync.device.cardcheck import inspect_card
from nas_photosync.media.scanner import PhotoScanner
from nas_photosync.platforms.cardid import identify_card
from nas_photosync.sync.cache import LocalCache


def _is_under(path: Path, root: Path) -> bool:
    """判断路径是否位于指定目录下"""
    try:
        path.resolve().relative_to(root.resolve())
    except OSError, ValueError:
        return False
    return True


def _snapshot(root: Path) -> dict[str, tuple[int, int, int]]:
    """记录目录下所有文件和目录的 size/mtime/inode"""
    result: dict[str, tuple[int, int, int]] = {}
    for entry in sorted(root.rglob("*")):
        stat = entry.stat()
        result[str(entry.relative_to(root))] = (
            stat.st_size,
            stat.st_mtime_ns,
            stat.st_ino,
        )
    return result


@pytest.fixture
def guarded_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    创建只读守卫的临时相机卡

    任何对卡内文件的写模式 open 都会直接失败，而不是静默写入。
    """
    card_root = tmp_path / "card"
    dcim = card_root / "DCIM" / "100CANON"
    dcim.mkdir(parents=True)
    (dcim / "IMG_0001.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"fake-jpeg-body" * 10)
    (dcim / "IMG_0002.CR2").write_bytes(b"fake-raw-body" * 10)

    real_builtin_open = builtins.open
    real_io_open = io.open

    def guarded_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any):
        """拦截对源卡路径的写模式打开"""
        if isinstance(file, (str, bytes, os.PathLike)):
            path = Path(file)
            if _is_under(path, card_root) and any(
                flag in mode for flag in ("w", "a", "x", "+")
            ):
                raise AssertionError(f"source card opened for writing: {path} ({mode})")
        return real_builtin_open(file, mode, *args, **kwargs)

    def guarded_io_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any):
        """拦截 ``Path.open`` 使用的 io.open 写模式"""
        if isinstance(file, (str, bytes, os.PathLike)):
            path = Path(file)
            if _is_under(path, card_root) and any(
                flag in mode for flag in ("w", "a", "x", "+")
            ):
                raise AssertionError(f"source card opened for writing: {path} ({mode})")
        return real_io_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_io_open)
    return card_root


class TestReadOnlyCardContract:
    """源卡只读契约测试"""

    def test_scan_and_identify_do_not_write_card(self, guarded_card: Path, tmp_path):
        """扫描、识别和 EXIF 读取不修改源卡"""
        before = _snapshot(guarded_card)

        photos = PhotoScanner().scan_directory(guarded_card)
        PhotoScanner().read_exif_from_photos(photos)
        identify_card(guarded_card)
        inspect_card(guarded_card, policy="balanced")

        assert _snapshot(guarded_card) == before

    def test_cache_copy_does_not_write_card(self, guarded_card: Path, tmp_path):
        """复制到本地缓存只读取源卡，不修改源文件"""
        before = _snapshot(guarded_card)
        photos = PhotoScanner().scan_directory(guarded_card)
        cache = LocalCache(str(tmp_path / "cache"), check_ssd=False)
        cache.create_session("session")

        result = cache.cache_photos(photos)

        assert len(result) == len(photos)
        assert result.source_changed == 0
        assert result.failed == 0
        assert _snapshot(guarded_card) == before
