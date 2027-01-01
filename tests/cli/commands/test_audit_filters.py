"""audit 输入解析与账本位置过滤测试"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from nas_photosync.cli.commands.audit_filters import (
    _filter_known_locations,
    _known_location_timestamp,
    _parse_since,
    _parse_size,
)


def test_parse_size_and_since_errors() -> None:
    """非法大小与日期抛出 ValueError"""
    with pytest.raises(ValueError):
        _parse_size("bad")
    with pytest.raises(ValueError):
        _parse_since("not-a-date")
    assert _parse_size("2K") == 2048
    assert _parse_since("2026-12-01") == datetime(2026, 12, 1, tzinfo=UTC).timestamp()


def test_known_location_timestamp_fallbacks() -> None:
    """时间戳依次尝试拍摄时间、文件名与事件时间"""
    assert (
        _known_location_timestamp({"captured_at_utc": "2026-12-01T00:00:00Z"})
        == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    )
    assert (
        _known_location_timestamp({"name": "20261201_000000_photo.jpg"})
        == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    )
    assert (
        _known_location_timestamp({"event_ts": "2026-12-01T00:00:00"})
        == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    )
    assert _known_location_timestamp({"event_ts": "bad"}) is None
    assert _known_location_timestamp({"name": "20261399_000000_photo.jpg"}) is None
    assert _known_location_timestamp({}) is None


def test_filter_known_locations_applies_all_filters() -> None:
    """按扩展名、时间和大小过滤并统计数量"""
    locations = [
        {
            "name": "keep.jpg",
            "hash": "a",
            "size": 10,
            "captured_at_utc": "2026-12-02T00:00:00Z",
        },
        {"name": "skip.mp4", "hash": "b", "size": 10},
        {"name": "old.jpg", "hash": "c", "size": 10},
        {"name": "big.jpg", "hash": "d", "size": 999},
        {"name": "", "hash": "e"},
    ]
    known, filtered = _filter_known_locations(
        locations,
        extensions=frozenset({".jpg"}),
        since=datetime(2026, 12, 1, tzinfo=UTC).timestamp(),
        max_size=100,
    )
    assert known == {"keep.jpg": "a"}
    assert filtered == 4


def test_filter_known_locations_without_time_or_size_filters() -> None:
    """未设置时间和大小过滤时保留全部合法记录"""
    known, filtered = _filter_known_locations(
        [{"name": "a.jpg", "hash": "h", "size": 999}],
        extensions=None,
        since=None,
        max_size=None,
    )
    assert known == {"a.jpg": "h"}
    assert filtered == 0
