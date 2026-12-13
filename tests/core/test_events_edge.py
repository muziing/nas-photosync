"""
账本事件校验边缘情况测试
"""

from __future__ import annotations

import hashlib

import pytest

from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso


def h(value: str = "a") -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(**overrides):
    """构造可覆盖字段的上传事件"""
    data = {
        "event": EVENT_UPLOADED,
        "hash": h(),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": "a.JPG",
        "size": 100,
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    data.update(overrides)
    return LedgerEvent(**data)


class TestLedgerEventValidation:
    """字段校验分支测试"""

    def test_rejects_unknown_schema_version(self):
        with pytest.raises(ValueError, match="Unsupported ledger version"):
            make_event(v=2)

    def test_rejects_unknown_hash_algorithm(self):
        with pytest.raises(ValueError, match="Unsupported hash algorithm"):
            make_event(algo="md5")

    def test_rejects_rev_below_one(self):
        with pytest.raises(ValueError, match="rev must be >= 1"):
            make_event(rev=0)

    def test_rejects_empty_host(self):
        with pytest.raises(ValueError, match="host must not be empty"):
            make_event(host="")

    def test_rejects_empty_ts(self):
        with pytest.raises(ValueError, match="ts must not be empty"):
            make_event(ts="")

    def test_rejects_invalid_ts_format(self):
        with pytest.raises(ValueError, match="is not a valid ISO8601"):
            make_event(ts="not-a-time")

    def test_rejects_invalid_taken_at_format(self):
        with pytest.raises(ValueError, match="taken_at"):
            make_event(taken_at="not-a-time")

    def test_rejects_non_object_json(self):
        with pytest.raises(ValueError, match="JSON object"):
            LedgerEvent.from_json('["not", "an", "object"]')
