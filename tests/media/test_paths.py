"""媒体路径辅助测试"""

from __future__ import annotations

from nas_photosync.media.paths import find_casefold_child


def test_find_casefold_child_matches_direct_child_ignoring_case(tmp_path) -> None:
    """能在 FAT/exFAT 风格目录中忽略大小写找到直接子项"""
    dcim = tmp_path / "DcIm"
    dcim.mkdir()
    (dcim / "DSC_0001.JPG").write_bytes(b"x")

    assert find_casefold_child(tmp_path, "DCIM") == dcim
    assert find_casefold_child(tmp_path, "dcim") == dcim
    assert find_casefold_child(dcim, "dsc_0001.jpg") == dcim / "DSC_0001.JPG"


def test_find_casefold_child_returns_none_when_missing_or_unreadable(tmp_path) -> None:
    """不存在或父路径不可扫描时安全返回 None"""
    assert find_casefold_child(tmp_path, "DCIM") is None
    missing = tmp_path / "missing"
    assert find_casefold_child(missing, "DCIM") is None
