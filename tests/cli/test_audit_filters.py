"""audit 媒体/时间/大小过滤测试"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from nas_photosync.cli.commands.maintenance import (
    _filter_known_locations,
    _known_location_timestamp,
    _parse_since,
    _parse_size,
)
from nas_photosync.cli.parser import build_parser
from nas_photosync.media.formats import PHOTO_EXTENSIONS


class TestParseSize:
    """--max-size 解析"""

    def test_plain_and_suffixes(self) -> None:
        """字节、K/M/G/T 后缀"""
        assert _parse_size("1024") == 1024
        assert _parse_size("2K") == 2048
        assert _parse_size("3M") == 3 * 1024**2
        assert _parse_size("4G") == 4 * 1024**3
        assert _parse_size("1T") == 1024**4

    def test_invalid(self) -> None:
        """非法或非正大小抛 ValueError"""
        with pytest.raises(ValueError):
            _parse_size("abc")
        with pytest.raises(ValueError):
            _parse_size("0")


class TestParseSince:
    """--since 解析"""

    def test_date_and_aware_datetime(self) -> None:
        """日期按 UTC 解释，带时区的时间保持原语义"""
        assert (
            _parse_since("2026-12-01") == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
        )
        assert (
            _parse_since("2026-12-01T08:00:00+08:00")
            == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
        )

    def test_invalid(self) -> None:
        """非法日期抛 ValueError"""
        with pytest.raises(ValueError):
            _parse_since("not-a-date")


class TestKnownLocationTimestamp:
    """账本位置时间戳回退顺序"""

    def test_taken_at_wins(self) -> None:
        """优先使用 taken_at"""
        item = {
            "taken_at": "2026-12-01T09:12:30Z",
            "name": "2020-01/a.jpg",
            "event_ts": "2026-12-02T00:00:00Z",
        }
        assert (
            _known_location_timestamp(item)
            == datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC).timestamp()
        )

    def test_name_timestamp_fallback(self) -> None:
        """缺少 taken_at 时从重命名文件名解析"""
        item = {"name": "2026-12/20261201_171230_000_DSC_0001.JPG"}
        assert (
            _known_location_timestamp(item)
            == datetime(2026, 12, 1, 17, 12, 30, tzinfo=UTC).timestamp()
        )

    def test_event_ts_and_unparseable(self) -> None:
        """最后回退 event_ts；全部失败返回 None"""
        assert (
            _known_location_timestamp(
                {"name": "x.jpg", "event_ts": "2026-12-02T00:00:00Z"}
            )
            == datetime(2026, 12, 2, tzinfo=UTC).timestamp()
        )
        assert _known_location_timestamp({"name": "x.jpg", "event_ts": "bad"}) is None
        assert _known_location_timestamp({}) is None


class TestFilterKnownLocations:
    """已知位置过滤"""

    def test_filters_by_extension_since_and_size(self) -> None:
        """三类过滤条件可组合"""
        locations = [
            {
                "hash": "a",
                "name": "2026-12/a.JPG",
                "taken_at": "2026-12-01T00:00:00Z",
                "size": 100,
            },
            {
                "hash": "b",
                "name": "2026-12/b.MP4",
                "taken_at": "2026-12-01T00:00:00Z",
                "size": 100,
            },
            {
                "hash": "c",
                "name": "2020-01/c.JPG",
                "taken_at": "2020-01-01T00:00:00Z",
                "size": 100,
            },
        ]
        since = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
        known, filtered = _filter_known_locations(
            locations,
            extensions=PHOTO_EXTENSIONS,
            since=since,
            max_size=None,
        )
        assert known == {"2026-12/a.JPG": "a"}
        assert filtered == 2

        known, filtered = _filter_known_locations(
            locations,
            extensions=None,
            since=None,
            max_size=50,
        )
        assert known == {}
        assert filtered == 3

    def test_skips_missing_name_or_hash(self) -> None:
        """缺少 name/hash 的记录被过滤"""
        known, filtered = _filter_known_locations(
            [{"hash": "", "name": "a.JPG"}],
            extensions=None,
            since=None,
            max_size=None,
        )
        assert known == {}
        assert filtered == 1


def test_parser_exposes_audit_filters() -> None:
    """CLI 参数注册完整"""
    args = build_parser().parse_args(
        [
            "audit",
            "--hash",
            "--media",
            "videos",
            "--since",
            "2026-12-01",
            "--max-size",
            "4G",
        ]
    )
    assert args.media == "videos"
    assert args.since == "2026-12-01"
    assert args.max_size == "4G"


def test_naive_timestamps_and_invalid_name_fallback() -> None:
    """无时区时间按 UTC；非法文件名时间继续回退"""
    assert (
        _known_location_timestamp({"taken_at": "2026-12-01T00:00:00"})
        == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    )
    assert (
        _known_location_timestamp(
            {"name": "99999999_999999_x.JPG", "event_ts": "2026-12-02T00:00:00"}
        )
        == datetime(2026, 12, 2, tzinfo=UTC).timestamp()
    )
    assert _known_location_timestamp({"taken_at": "bad"}) is None
