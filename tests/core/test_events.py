"""
账本事件模型测试
"""

from __future__ import annotations

import hashlib

import pytest

from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_UPLOADED,
    LedgerEvent,
    utc_now_iso,
)


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(**overrides):
    data = {
        "event": EVENT_UPLOADED,
        "hash": h("a"),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": "a.JPG",
        "size": 100,
        "src": "DSC_0001.JPG",
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    data.update(overrides)
    return LedgerEvent(**data)


class TestLedgerEvent:
    """事件校验与序列化"""

    def test_roundtrip(self):
        """JSON 往返"""
        event = make_event()
        parsed = LedgerEvent.from_json(event.to_json())
        assert parsed == event

    def test_uploaded_requires_name(self):
        """uploaded 必须有文件名"""
        with pytest.raises(ValueError):
            make_event(name=None)

    def test_uploaded_requires_timezone(self):
        """uploaded 必须有时区"""
        with pytest.raises(ValueError):
            make_event(tz=None)

    def test_uploaded_requires_taken_at(self):
        """uploaded 必须有拍摄时间"""
        with pytest.raises(ValueError):
            make_event(taken_at=None)

    def test_forgotten_does_not_require_name(self):
        """forgotten 不需要文件名/时区"""
        event = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h("a"),
            rev=2,
            host="host-1",
            ts=utc_now_iso(),
        )
        assert event.state == "forgotten"
        assert "name" not in event.to_dict()

    def test_invalid_hash(self):
        """哈希必须是 64 位 hex"""
        with pytest.raises(ValueError):
            make_event(hash="abc")

    def test_invalid_event(self):
        """未知事件类型"""
        with pytest.raises(ValueError):
            make_event(event="unknown")

    def test_invalid_time_source(self):
        """time_source 只允许 exif/mtime"""
        with pytest.raises(ValueError):
            make_event(time_source="gps")

    def test_optional_fields_omitted(self):
        """空字段不会出现在 JSON 中"""
        event = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h("a"),
            rev=1,
            host="host-1",
            ts=utc_now_iso(),
        )
        data = event.to_dict()
        assert "name" not in data
        assert "tz" not in data
        assert "taken_at" not in data
