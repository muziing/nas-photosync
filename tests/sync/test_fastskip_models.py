"""
快速跳过模型与路径工具测试
"""

from __future__ import annotations

import sys

from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.fastskip_models import normalize_relpath, photo_mtime_ns


def relkey(relpath: str) -> str:
    """返回当前平台的清单相对路径键"""
    return relpath.lower() if sys.platform == "win32" else relpath


def test_normalize_relpath(tmp_path):
    """相对路径使用 POSIX 风格"""
    mount = tmp_path / "sd"
    photo = PhotoFile(
        path=mount / "DCIM" / "100NZ502" / "DSC_0001.JPG",
        filename="DSC_0001.JPG",
        size=100,
        modification_time=1.0,
    )

    assert normalize_relpath(photo.path, mount) == relkey("DCIM/100NZ502/DSC_0001.JPG")


def test_photo_mtime_ns_fallback(tmp_path):
    """缺少纳秒字段时从浮点时间回退"""
    photo = PhotoFile(
        path=tmp_path / "a.JPG",
        filename="a.JPG",
        size=1,
        modification_time=1.5,
    )

    assert photo_mtime_ns(photo) == 1_500_000_000
