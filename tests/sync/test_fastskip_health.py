"""
快速跳过健康检查测试
"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.storage.ledger_store import ProcessedMetadata
from nas_photosync.sync.fastskip_health import _check_exif_health, _check_mtime_health

HASH_A = "a" * 64
EXIF = "2026-12-01T17:12:30"


def make_photo(mount: Path, name: str, *, mtime_ns: int = 1000) -> PhotoFile:
    """构造照片对象"""
    return PhotoFile(
        path=mount / "DCIM" / "100NZ502" / name,
        filename=name,
        size=100,
        modification_time=mtime_ns / 1_000_000_000,
        modification_time_ns=mtime_ns,
    )


def metadata(
    *,
    content_hash: str = HASH_A,
    exif_time: str | None = EXIF,
) -> ProcessedMetadata:
    """构造账本元数据"""
    return ProcessedMetadata(
        content_hash=content_hash,
        src_name="DSC_0001.JPG",
        size=100,
        exif_time=exif_time,
    )


class TestHealthHelpers:
    """健康检查辅助函数正常路径"""

    def test_mtime_healthy(self, tmp_path):
        """mtime 分布合理时健康检查通过"""
        photos = [
            make_photo(tmp_path / "sd", f"DSC_{index:04d}.JPG", mtime_ns=1000 + index)
            for index in range(4)
        ]

        ok, reason = _check_mtime_health(photos)

        assert ok is True
        assert reason == "ok"

    def test_exif_top_ratio_at_threshold_is_healthy(self):
        """EXIF 最高占比未超过阈值时健康检查通过"""
        values = [f"2026-12-{day:02d}T17:12:30" for day in range(1, 11)]
        metadata_items = [
            metadata(content_hash=HASH_A, exif_time=value)
            for value in values
            for _ in range(5)
        ]

        ok, reason = _check_exif_health({HASH_A}, metadata_items)

        assert ok is True
        assert reason == "ok"
