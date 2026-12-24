"""
账本客户端测试
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

import nas_photosync.ledger.client as ledger_module
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    LedgerPushError,
    load_or_create_host_id,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.local import LocalBackend


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(
    value: str,
    *,
    rev: int = 1,
    name: str | None = None,
) -> LedgerEvent:
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=h(value),
        rev=rev,
        host="host-1",
        ts=utc_now_iso(),
        name=name or f"{value}.JPG",
        size=100,
        src=f"{value}.JPG",
        exif_time="2026-12-01T17:12:30",
        tz="Asia/Shanghai",
        taken_at="2026-12-01T09:12:30Z",
        time_source="exif",
    )


def build_client(tmp_path: Path, *, max_events: int = 500):
    backend_root = tmp_path / "nas"
    backend = LocalBackend(backend_root)
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local-ledger",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
        verify_segments=True,
        segment_max_events=max_events,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)
    return backend, paths, store, client


class FailingBackend(LocalBackend):
    """前 N 次写入失败的后端"""

    def __init__(self, root: str | Path, failures: int) -> None:
        super().__init__(root)
        self.failures = failures

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError("simulated push failure")
        super().write_text_atomic(remote_path, content)


class TestLedgerClient:
    """LedgerClient 测试"""

    def test_append_and_pull(self, tmp_path):
        """追加事件后，新客户端能从远端拉取"""
        _, paths, store, client = build_client(tmp_path)
        event = make_event("a")
        pushed = client.append([event])

        assert pushed
        assert event.hash in store.processed_hashes()
        assert any(paths.local_root.rglob("*.jsonl"))

        # 新缓存 + 新本地镜像，从远端拉取
        store2 = LedgerStore(tmp_path / "cache2.db")
        paths2 = LedgerPaths(
            remote_root=paths.remote_root,
            local_root=tmp_path / "local2",
            outbox_dir=tmp_path / "outbox2",
            host_id="host-2",
            verify_segments=True,
            segment_max_events=500,
        )
        client2 = LedgerClient(LocalBackend(tmp_path / "nas"), paths2, store2)
        fetched = client2.pull()
        assert fetched >= 1
        assert event.hash in store2.processed_hashes()
        store.close()
        store2.close()

    def test_known_host_ids_lists_mirror_directories(self, tmp_path):
        """已知主机来自本地镜像目录，忽略隐藏目录"""
        _, paths, _, client = build_client(tmp_path)
        (paths.local_root / "host-2").mkdir(parents=True)
        (paths.local_root / ".cache").mkdir()
        assert client.known_host_ids() == {"host-2"}

    def test_known_host_ids_returns_empty_when_unreadable(self, tmp_path):
        """本地镜像不可读时返回空集合"""
        _, _, _, client = build_client(tmp_path)
        client._local_root = tmp_path / "missing"
        assert client.known_host_ids() == set()

    def test_append_splits_segments(self, tmp_path):
        """超过 segment_max_events 时拆段"""
        backend, _, store, client = build_client(tmp_path, max_events=2)
        events = [make_event(f"v{i}") for i in range(5)]
        pushed = client.append(events)

        assert len(pushed) == 3
        remote_segments = backend.list_files("/ledger", suffix=".jsonl")
        assert len(remote_segments) == 3
        assert len(store.processed_hashes()) == 5
        store.close()

    def test_push_failure_keeps_outbox(self, tmp_path):
        """推送失败时保留 outbox，重试后成功"""
        backend = FailingBackend(tmp_path / "nas", failures=1)
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local-ledger",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=True,
            segment_max_events=500,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)
        event = make_event("a")

        with pytest.raises(LedgerPushError):
            client.append([event])

        outbox_files = list((tmp_path / "outbox" / "host-1").glob("*.jsonl"))
        assert len(outbox_files) == 1
        # 本地状态已经应用
        assert event.hash in store.processed_hashes()

        pushed = client.flush_outbox()
        assert pushed == 1
        assert not list((tmp_path / "outbox" / "host-1").glob("*.jsonl"))
        remote_segments = backend.list_files("/ledger", suffix=".jsonl")
        assert len(remote_segments) == 1
        store.close()

    def test_pull_applies_local_mirror(self, tmp_path):
        """远端不可用时，本地镜像仍可回放"""
        _, paths, store, client = build_client(tmp_path)
        event = make_event("a")
        mirror_dir = paths.local_root / "host-1"
        mirror_dir.mkdir(parents=True)
        (mirror_dir / "segment.jsonl").write_text(
            event.to_json() + "\n", encoding="utf-8"
        )

        applied = client.pull()
        assert applied >= 1
        assert event.hash in store.processed_hashes()
        store.close()

    def test_pull_skips_bad_checksum(self, tmp_path):
        """校验失败的段不会被应用"""
        backend_root = tmp_path / "nas"
        backend = LocalBackend(backend_root)
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=True,
            segment_max_events=500,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)

        event = make_event("a")
        backend.ensure_dir("/ledger/host-1")
        backend.write_text_atomic(
            "/ledger/host-1/segment.jsonl", event.to_json() + "\n"
        )
        backend.write_text_atomic("/ledger/host-1/segment.jsonl.sha256", "wrong\n")

        assert client.pull() == 0
        assert store.count() == 0
        store.close()

    def test_force_pull_repairs_corrupt_mirror(self, tmp_path):
        """强制拉取可以修复损坏的本地镜像"""
        backend, paths, store1, client1 = build_client(tmp_path)
        event = make_event("a")
        client1.append([event])

        local_segment = next(paths.local_root.rglob("*.jsonl"))
        local_segment.write_text("not-json\n", encoding="utf-8")

        store2 = LedgerStore(tmp_path / "cache2.db")
        client2 = LedgerClient(backend, paths, store2)
        assert client2.pull(force=True) >= 1
        assert event.hash in store2.processed_hashes()
        store1.close()
        store2.close()

    def test_multiple_locations_same_hash(self, tmp_path):
        """同一哈希的多个文件名都会保留"""
        _, _, store, client = build_client(tmp_path)
        first = make_event("a", name="a.JPG")
        second = make_event("a", name="b.JPG")
        client.append([first])
        client.append([second])

        names = {item["name"] for item in store.all_locations()}
        assert names == {"a.JPG", "b.JPG"}
        store.close()


class TestHostId:
    """host_id 测试"""

    def test_load_or_create_is_stable(self, tmp_path):
        ledger_root = tmp_path / "ledger"
        first = load_or_create_host_id(ledger_root)
        second = load_or_create_host_id(ledger_root)
        assert first == second
        assert first
        assert (tmp_path / "host_id").exists()

    def test_configured_host_id_wins(self, tmp_path):
        assert load_or_create_host_id(tmp_path / "ledger", "my-host") == "my-host"

    def test_fallback_to_socket_hostname(self, tmp_path, monkeypatch):
        """platform.node 为空时回退到 socket.gethostname"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: "")
        monkeypatch.setattr(
            ledger_module.socket,
            "gethostname",
            lambda: "fallback-host",
        )
        value = load_or_create_host_id(tmp_path / "ledger")
        assert value.startswith("fallback-host-")
        # 写入磁盘后再次读取应保持稳定
        assert load_or_create_host_id(tmp_path / "ledger") == value

    def test_unknown_when_all_hostnames_empty(self, tmp_path, monkeypatch):
        """主机名完全不可用时使用 unknown 兜底"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: "")
        monkeypatch.setattr(ledger_module.socket, "gethostname", lambda: "")
        value = load_or_create_host_id(tmp_path / "ledger")
        assert value.startswith("unknown-")

    def test_socket_failure_falls_back_to_unknown(self, tmp_path, monkeypatch):
        """socket.gethostname 抛错时仍能生成主机 ID"""

        def broken_gethostname() -> str:
            raise OSError("主机名不可用")

        monkeypatch.setattr(ledger_module.platform, "node", lambda: "")
        monkeypatch.setattr(
            ledger_module.socket,
            "gethostname",
            broken_gethostname,
        )
        value = load_or_create_host_id(tmp_path / "ledger")
        assert value.startswith("unknown-")


class TestTimezoneData:
    """IANA 时区数据可用性测试

    Windows 不带系统 tz 数据库，依赖 ``tzdata`` 包；Linux 使用系统数据。
    这里同时验证 ``Asia/Shanghai`` 可加载且偏移正确。
    """

    def test_asia_shanghai_available(self):
        """ZoneInfo 能加载 Asia/Shanghai"""
        assert ZoneInfo("Asia/Shanghai") is not None

    def test_asia_shanghai_offset(self):
        """Asia/Shanghai 在 2026 年冬季偏移应为 +08:00"""
        tz = ZoneInfo("Asia/Shanghai")
        moment = datetime(2026, 12, 5, 12, 0, tzinfo=tz)
        assert moment.utcoffset() == timedelta(hours=8)


def test_pull_read_only_skips_ensure_dir(tmp_path):
    """read_only=True 时只读列目录，不调用 ensure_dir"""
    backend = MagicMock()
    backend.list_files.return_value = []
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)
    try:
        assert client.pull(read_only=True) == 0
        backend.ensure_dir.assert_not_called()

        assert client.pull(read_only=False) == 0
        backend.ensure_dir.assert_called_once_with("/ledger")
    finally:
        store.close()
