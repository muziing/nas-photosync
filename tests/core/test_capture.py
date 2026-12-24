"""拍摄时间核心模型测试"""

from __future__ import annotations

from datetime import UTC, datetime

from nas_photosync.core.capture import (
    CaptureCandidate,
    candidate_from_photo,
    format_utc_offset,
    local_to_utc,
    utc_to_local,
)
from nas_photosync.core.photo import PhotoFile


def test_format_utc_offset_positive_negative_and_fractional() -> None:
    """偏移格式化覆盖正负、半时区和零偏移"""
    assert format_utc_offset(480) == "+08:00"
    assert format_utc_offset(-330) == "-05:30"
    assert format_utc_offset(0) == "+00:00"


def test_local_utc_roundtrip_with_fixed_offset() -> None:
    """本地时间与 UTC 按固定偏移互转"""
    local = datetime(2026, 7, 1, 12, 0)
    utc = local_to_utc(local, 120)
    assert utc == datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    assert utc_to_local(utc, 120) == local


def test_candidate_from_photo_copies_time_fields(tmp_path) -> None:
    """照片领域对象转换为候选时保留全部时间与偏移来源信息"""
    local = datetime(2026, 7, 1, 12, 0)
    utc = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    gps_time = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    photo = PhotoFile(
        path=tmp_path / "a.JPG",
        filename="a.JPG",
        size=1,
        modification_time=1.0,
        capture_local=local,
        capture_utc=utc,
        gps_latitude=1.0,
        gps_longitude=2.0,
        gps_datetime=gps_time,
        explicit_offset_minutes=120,
        camera_key="cam",
        time_source="exif",
    )
    assert candidate_from_photo(photo) == CaptureCandidate(
        local=local,
        utc=utc,
        modification_time=1.0,
        time_source="exif",
        gps_latitude=1.0,
        gps_longitude=2.0,
        gps_datetime=gps_time,
        explicit_offset_minutes=120,
        camera_key="cam",
    )
