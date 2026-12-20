"""
快速跳过模型与路径工具测试
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

from nas_photosync.core.photo import PhotoFile
from nas_photosync.sync.fastskip_models import (
    normalize_relpath,
    photo_mtime_ns,
    verified_ts_problem,
)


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


def test_verified_ts_problem_handles_naive_and_ttl() -> None:
    """verified_ts 解析支持 Z/朴素时间，并按 TTL 判断是否过期"""
    now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    recent = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    stale = (now - timedelta(days=31)).isoformat().replace("+00:00", "Z")
    naive = (now - timedelta(days=1)).replace(tzinfo=None).isoformat()

    assert verified_ts_problem(None, ttl_days=30, now=now) == "missing"
    assert verified_ts_problem("", ttl_days=30, now=now) == "missing"
    assert verified_ts_problem("bad", ttl_days=30, now=now) == "invalid"
    assert verified_ts_problem(recent, ttl_days=0, now=now) is None
    assert verified_ts_problem(recent, ttl_days=30, now=now) is None
    assert verified_ts_problem(stale, ttl_days=30, now=now) == "stale"
    # 朴素时间按 UTC 解释；朴素 now 也被接受
    assert verified_ts_problem(naive, ttl_days=30, now=now.replace(tzinfo=None)) is None

    # 明显超前当前时间视为非法；少量时钟偏差可容忍
    far_future = (now + timedelta(days=365)).isoformat().replace("+00:00", "Z")
    slight_future = (now + timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    assert verified_ts_problem(far_future, ttl_days=0, now=now) == "invalid"
    assert verified_ts_problem(far_future, ttl_days=30, now=now) == "invalid"
    assert verified_ts_problem(slight_future, ttl_days=30, now=now) is None

    # 超大 TTL 不应触发 timedelta 溢出
    assert verified_ts_problem(recent, ttl_days=10**9, now=now) is None
