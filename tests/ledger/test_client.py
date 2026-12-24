"""账本客户端测试"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

import nas_photosync.ledger.client as ledger_module
from nas_photosync.core.events import (
    EVENT_IGNORED,
    EVENT_UPLOADED,
    LedgerEvent,
    utc_now_iso,
)
from nas_photosync.core.filenames import InvalidHostIdError, validate_host_id
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPathError,
    LedgerPaths,
    LedgerPullError,
    LedgerPushError,
    load_or_create_host_id,
    validate_ledger_relative_path,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.contracts import RemoteFile
from nas_photosync.target.local import LocalBackend
from nas_photosync.target.webdav import WebDAVBackend, WebDAVConfig
from tests.target.webdav_fake import (
    PASSWORD,
    USERNAME,
    FakeWebDAVServer,
    FakeWebDAVState,
)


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
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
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


def _write_exact(path: Path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


def _test_ledger_edge__h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _test_ledger_edge__make_event(value: str, *, rev: int = 1) -> LedgerEvent:
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=_test_ledger_edge__h(value),
        rev=rev,
        host="host-1",
        ts=utc_now_iso(),
        name=f"{value}.JPG",
        size=100,
        src=f"{value}.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )


def _test_ledger_edge__build_client(
    tmp_path: Path,
    *,
    verify_segments: bool = True,
) -> tuple[LocalBackend, LedgerPaths, LedgerStore, LedgerClient]:
    backend = LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local-ledger",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
        verify_segments=verify_segments,
        segment_max_events=500,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)
    return backend, paths, store, client


class FailingReadBackend(LocalBackend):
    """read_text 始终失败的后端"""

    def read_text(self, remote_path: str) -> str:
        raise RuntimeError("read failed")


class FailingWriteBackend(LocalBackend):
    """write_text_atomic 始终失败的后端"""

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        raise RuntimeError("write failed")


class TestPushPullEdges:
    """推送与拉取边界测试"""

    def test_append_empty_events(self, tmp_path):
        """空事件列表不创建段"""
        _, _, store, client = _test_ledger_edge__build_client(tmp_path)
        assert client.append([]) == []
        store.close()

    def test_append_without_checksum_sidecar(self, tmp_path):
        """verify_segments=False 时不写 .sha256"""
        backend, _, store, client = _test_ledger_edge__build_client(
            tmp_path, verify_segments=False
        )
        client.append([_test_ledger_edge__make_event("a")])

        files = backend.list_files("/ledger", suffix=".jsonl")
        assert len(files) == 1
        assert backend.list_files("/ledger", suffix=".sha256") == []
        store.close()

    def test_append_then_pull_skips_seen_segment(self, tmp_path):
        """已处理的远端段不会重复应用"""
        _, _, store, client = _test_ledger_edge__build_client(tmp_path)
        client.append([_test_ledger_edge__make_event("a")])

        assert client.pull() == 0
        store.close()

    def test_local_mirror_seen_segment_is_skipped(self, tmp_path):
        """本地镜像中已记录的段不会重复回放"""
        _, paths, store, client = _test_ledger_edge__build_client(tmp_path)
        mirror = paths.local_root / "host-1" / "segment.jsonl"
        mirror.parent.mkdir(parents=True)
        _write_exact(mirror, _test_ledger_edge__make_event("a").to_json() + "\n")
        store.record_segment("host-1/segment.jsonl", mirror.stat().st_size)

        assert client._apply_local_mirror() == 0
        store.close()

    def test_pull_uses_existing_local_file(self, tmp_path, monkeypatch):
        """远端段已存在于本地时直接应用本地文件"""
        backend, paths, store, client = _test_ledger_edge__build_client(tmp_path)
        event = _test_ledger_edge__make_event("a")
        backend.ensure_dir("/ledger/host-1")
        content = event.to_json() + "\n"
        backend.write_text_atomic("/ledger/host-1/segment.jsonl", content)
        backend.write_text_atomic(
            "/ledger/host-1/segment.jsonl.sha256",
            hashlib.sha256(content.encode("utf-8")).hexdigest() + "\n",
        )
        local = paths.local_root / "host-1" / "segment.jsonl"
        local.parent.mkdir(parents=True)
        _write_exact(local, event.to_json() + "\n")
        monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)

        assert client.pull() == 1
        assert event.hash in store.processed_hashes()
        store.close()

    def test_pull_skips_unreadable_remote_segment(self, tmp_path):
        """远端读取失败时跳过该段"""
        backend = FailingReadBackend(tmp_path / "nas")
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=True,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)
        backend.ensure_dir("/ledger/host-1")
        _write_exact(tmp_path / "nas" / "ledger" / "host-1" / "segment.jsonl", "x\n")

        assert client.pull() == 0
        store.close()

    def test_verify_segment_disabled(self, tmp_path):
        """关闭校验时直接信任远端内容"""
        _, paths, store, client = _test_ledger_edge__build_client(
            tmp_path, verify_segments=False
        )
        assert client._verify_remote_segment("/ledger/x.jsonl", "content") is True
        store.close()

    def test_verify_segment_missing_sidecar(self, tmp_path):
        """缺少校验文件时返回 False"""
        _, _, store, client = _test_ledger_edge__build_client(tmp_path)
        assert (
            client._verify_remote_segment("/ledger/missing.jsonl", "content") is False
        )
        store.close()

    def test_flush_outbox_without_host_dir(self, tmp_path):
        """outbox 主机目录不存在时返回 0"""
        _, _, store, client = _test_ledger_edge__build_client(tmp_path)
        assert client.flush_outbox() == 0
        store.close()

    def test_flush_outbox_keeps_failed_segment(self, tmp_path):
        """推送失败的 outbox 段保留待重试"""
        backend = FailingWriteBackend(tmp_path / "nas")
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=True,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)
        outbox = tmp_path / "outbox" / "host-1" / "segment.jsonl"
        outbox.parent.mkdir(parents=True)
        _write_exact(outbox, _test_ledger_edge__make_event("a").to_json() + "\n")

        assert client.flush_outbox() == 0
        assert outbox.exists()
        store.close()


class TestHostIdEdge:
    """主机 ID 文件边界"""

    def test_empty_host_id_file_is_regenerated(self, tmp_path):
        """host_id 文件为空时生成新值"""
        host_file = tmp_path / "host_id"
        _write_exact(host_file, "\n")

        value = load_or_create_host_id(tmp_path / "ledger")

        assert value
        assert host_file.read_text(encoding="utf-8").strip() == value


def _hash(value: str) -> str:
    """生成测试内容哈希"""
    return hashlib.sha256(value.encode()).hexdigest()


def _sha256_text(text: str) -> str:
    """计算文本 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _event(value: str = "a", *, name: str | None = None) -> LedgerEvent:
    """构造合法上传事件"""
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=_hash(value),
        rev=1,
        host="host-1",
        ts=utc_now_iso(),
        name=name or f"{value}.JPG",
        size=100,
        src=f"{value}.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )


def _content(value: str = "a") -> str:
    """返回合法单事件 JSONL 文本"""
    return _event(value).to_json() + "\n"


def _test_ledger_integrity___write_exact(path: Path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


def _make_client(
    tmp_path: Path,
    *,
    host_id: str = "host-1",
    verify_segments: bool = True,
) -> tuple[LocalBackend, LedgerPaths, LedgerStore, LedgerClient]:
    """构造隔离的账本客户端"""
    backend = LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local-ledger",
        outbox_dir=tmp_path / "outbox",
        host_id=host_id,
        verify_segments=verify_segments,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)
    return backend, paths, store, client


def _write_remote(
    tmp_path: Path,
    content: str,
    *,
    relative: str = "host-1/seg.jsonl",
    checksum: str | None = None,
) -> None:
    """写入远端段与可选边车（字节精确，不做换行转换）"""
    path = tmp_path / "nas" / "ledger" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8"))
    if checksum is not None:
        path.with_name(path.name + ".sha256").write_bytes(
            (checksum + "\n").encode("utf-8")
        )


class LockedLocalBackend(LocalBackend):
    """在并发测试中串行化远端原子写入的本地后端"""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self._lock = threading.Lock()

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        with self._lock:
            super().write_text_atomic(remote_path, content)


class TestOutboxAtomicity:
    """outbox 同目录临时文件 + fsync + os.replace"""

    def test_outbox_write_fsyncs_before_replace(self, tmp_path, monkeypatch) -> None:
        _, _, store, client = _make_client(tmp_path)
        try:
            outbox = tmp_path / "outbox" / "host-1" / "seg.jsonl"
            outbox.parent.mkdir(parents=True)
            order: list[str] = []
            real_fsync = os.fsync
            real_replace = os.replace

            def fake_fsync(fd: int) -> None:
                order.append("fsync")
                real_fsync(fd)

            def fake_replace(src, dst) -> None:
                order.append("replace")
                real_replace(src, dst)

            monkeypatch.setattr(ledger_module.os, "fsync", fake_fsync)
            monkeypatch.setattr(ledger_module.os, "replace", fake_replace)
            content = _content()
            client._write_outbox_segment(outbox, content)

            assert outbox.read_text(encoding="utf-8") == content
            assert order[:2] == ["fsync", "replace"]
            assert not [
                path for path in outbox.parent.iterdir() if path.name != "seg.jsonl"
            ]
        finally:
            store.close()

    def test_append_writes_verified_outbox_and_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        try:
            event = _event("a")
            content = event.to_json() + "\n"
            pushed = client.append([event])
            assert len(pushed) == 1
            assert store.processed_hashes() == {event.hash}
            mirror = paths.local_root / "host-1" / Path(pushed[0]).name
            assert mirror.is_file()
            assert mirror.with_name(mirror.name + ".sha256").read_text(
                encoding="utf-8"
            ).strip() == _sha256_text(content)
            assert not list((paths.local_root / "host-1").glob("*.tmp.*"))
        finally:
            store.close()

    def test_crash_during_replace_leaves_no_partial_outbox(
        self, tmp_path, monkeypatch
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "replace",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(
                    OSError("crash during replace")
                ),
            )
            with pytest.raises(OSError, match="crash during replace"):
                client.append([_event("a")])
            assert not list(paths.outbox_dir.rglob("*.jsonl"))
            assert not list(paths.outbox_dir.rglob("*.tmp.*"))
            assert store.count() == 0
            assert not list((tmp_path / "nas").rglob("*.jsonl"))
        finally:
            store.close()

    def test_crash_during_fsync_cleans_temp_file(self, tmp_path, monkeypatch) -> None:
        _, paths, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "fsync",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            with pytest.raises(OSError, match="disk full"):
                client.append([_event("a")])
            assert not list(paths.outbox_dir.rglob("*.jsonl"))
            assert not list(paths.outbox_dir.rglob("*.tmp.*"))
            assert store.count() == 0
        finally:
            store.close()

    def test_directory_fsync_failures_are_non_fatal(
        self, tmp_path, monkeypatch
    ) -> None:
        _, _, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "open",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("no dir")),
            )
            client._fsync_directory(tmp_path)

            monkeypatch.undo()
            monkeypatch.setattr(
                ledger_module.os,
                "fsync",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("io")),
            )
            client._fsync_directory(tmp_path)
        finally:
            store.close()


class TestFlushOutboxValidation:
    """flush_outbox 推送前严格整段校验与保留语义"""

    @staticmethod
    def _outbox_file(paths: LedgerPaths, name: str, content: str) -> Path:
        path = paths.outbox_dir / "host-1" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _test_ledger_integrity___write_exact(path, content)
        return path

    def test_truncated_segment_is_kept_and_not_pushed(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        truncated = content[: len(content) // 2]
        outbox = self._outbox_file(paths, "seg.jsonl", truncated)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert outbox.read_text(encoding="utf-8") == truncated
            assert store.count() == 0
            assert backend.list_files("/ledger", suffix=".jsonl") == []
            assert "invalid or truncated outbox segment" in caplog.text
        finally:
            store.close()

    def test_invalid_event_segment_is_kept_and_not_pushed(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        invalid = (
            '{"event":"uploaded","hash":"'
            + "a" * 64
            + '","rev":1,"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"../evil.JPG","captured_local":"2026-12-01T00:00:00",'
            '"captured_at_utc":"2026-12-01T00:00:00Z",'
            '"utc_offset_minutes":0,"time_source":"exif",'
            '"offset_source":"default"}\n'
        )
        outbox = self._outbox_file(paths, "seg.jsonl", invalid)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert outbox.exists()
            assert store.count() == 0
            assert backend.list_files("/ledger", suffix=".jsonl") == []
            assert "name" in caplog.text
        finally:
            store.close()

    def test_empty_or_blank_outbox_segment_is_kept(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        empty = self._outbox_file(paths, "empty.jsonl", "")
        blank = self._outbox_file(paths, "blank.jsonl", "\n\n")
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert empty.exists()
            assert blank.exists()
            assert "outbox segment is empty" in caplog.text
            assert "contains no events" in caplog.text
        finally:
            store.close()

    def test_missing_trailing_newline_is_treated_as_truncated(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        outbox = self._outbox_file(paths, "seg.jsonl", _event("a").to_json())
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert outbox.exists()
            assert store.count() == 0
            assert backend.list_files("/ledger", suffix=".jsonl") == []
            assert "missing trailing newline" in caplog.text
        finally:
            store.close()

    def test_truncated_outbox_does_not_overwrite_existing_remote_segment(
        self, tmp_path
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        existing = _content("existing")
        _write_remote(
            tmp_path,
            existing,
            relative="host-1/seg.jsonl",
            checksum=_sha256_text(existing),
        )
        outbox = self._outbox_file(paths, "seg.jsonl", existing[:20])
        try:
            assert client.flush_outbox() == 0
            remote = tmp_path / "nas" / "ledger" / "host-1" / "seg.jsonl"
            assert remote.read_text(encoding="utf-8") == existing
            assert outbox.exists()
            assert store.count() == 0
            assert backend.list_files("/ledger", suffix=".jsonl")[0].size == len(
                existing.encode("utf-8")
            )
        finally:
            store.close()

    def test_valid_and_invalid_outbox_segments_are_handled_independently(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        bad = self._outbox_file(paths, "a-bad.jsonl", "{broken\n")
        good = self._outbox_file(paths, "b-good.jsonl", _content("b"))
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 1
            assert bad.exists()
            assert not good.exists()
            assert store.processed_hashes() == {_event("b").hash}
            remote = backend.list_files("/ledger", suffix=".jsonl")
            assert [item.path for item in remote] == ["host-1/b-good.jsonl"]
            assert "invalid or truncated outbox segment" in caplog.text
        finally:
            store.close()

    def test_non_regular_outbox_segment_is_kept(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        directory = paths.outbox_dir / "host-1" / "broken.jsonl"
        directory.mkdir(parents=True)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert directory.is_dir()
            assert "not a regular file" in caplog.text
        finally:
            store.close()

    def test_unreadable_outbox_segment_is_kept(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        segment = paths.outbox_dir / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, _content("a"))
        try:
            monkeypatch.setattr(
                ledger_module,
                "_read_text_exact",
                lambda *_args: (_ for _ in ()).throw(OSError("denied")),
            )
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert segment.exists()
            assert "Failed to read outbox segment" in caplog.text
        finally:
            store.close()

    def test_flush_outbox_rejects_symlink_segment_and_non_directory_host(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _, paths, store, client = _make_client(tmp_path)
        outside = tmp_path / "outside.jsonl"
        _test_ledger_integrity___write_exact(outside, _content("outside"))
        host_outbox = paths.outbox_dir / "host-1"
        host_outbox.mkdir(parents=True)
        (host_outbox / "seg.jsonl").symlink_to(outside)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert outside.exists()
            assert store.count() == 0
            assert client.backend.list_files("/ledger", suffix=".jsonl") == []
            assert "not a regular file" in caplog.text
        finally:
            store.close()

    def test_flush_outbox_rejects_non_directory_host_path(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        host_outbox = paths.outbox_dir / "host-1"
        host_outbox.parent.mkdir(parents=True, exist_ok=True)
        _test_ledger_integrity___write_exact(host_outbox, "not a dir")
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert "not a directory" in caplog.text
        finally:
            store.close()

    def test_flush_outbox_rejects_host_containment_failure(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        host_outbox = paths.outbox_dir / "host-1"
        host_outbox.mkdir(parents=True)

        def broken_ensure(root: Path, path: Path, label: str) -> Path:
            raise LedgerPathError("escape")

        try:
            monkeypatch.setattr(client, "_ensure_contained", broken_ensure)
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert "Refusing to flush outbox" in caplog.text
        finally:
            store.close()

    def test_flush_outbox_rejects_containment_failure_for_segment(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        host_outbox = paths.outbox_dir / "host-1"
        host_outbox.mkdir(parents=True)
        segment = host_outbox / "seg.jsonl"
        _test_ledger_integrity___write_exact(segment, _content("a"))
        real_ensure = client._ensure_contained

        def broken_ensure(root: Path, path: Path, label: str) -> Path:
            if path == segment:
                raise LedgerPathError("escape")
            return real_ensure(root, path, label)

        try:
            monkeypatch.setattr(client, "_ensure_contained", broken_ensure)
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert segment.exists()
            assert "Refusing to flush outbox segment" in caplog.text
        finally:
            store.close()

    def test_flush_outbox_rejects_symlink_host_directory(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _, paths, store, client = _make_client(tmp_path)
        outside = tmp_path / "outside-outbox"
        outside.mkdir()
        (paths.outbox_dir / "host-1").symlink_to(outside)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert list(outside.iterdir()) == []
            assert "host directory is a symlink" in caplog.text
        finally:
            store.close()

    def test_append_revalidates_serialized_segment(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module,
                "_parse_outbox_events",
                lambda *_args: (_ for _ in ()).throw(ValueError("bad json")),
            )
            with caplog.at_level("ERROR"):
                with pytest.raises(LedgerPushError, match="序列化校验失败"):
                    client.append([_event("a")])
            assert store.count() == 0
            assert not list(paths.outbox_dir.rglob("*.jsonl"))
            assert client.backend.list_files("/ledger", suffix=".jsonl") == []
            assert "bad json" in caplog.text
        finally:
            store.close()


class TestPullVerification:
    """普通/严格拉取的边车与本地镜像校验"""

    def test_normal_pull_missing_sidecar_logs_error_and_summary(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        _write_remote(tmp_path, _content("a"), checksum=None)
        try:
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert store.count() == 0
            assert not list(paths.local_root.rglob("*.jsonl"))
            assert "missing its checksum file" in caplog.text
            assert "integrity or checksum verification failed" in caplog.text
        finally:
            store.close()

    def test_normal_pull_invalid_sidecar_is_rejected(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        _write_remote(tmp_path, _content("a"), checksum="not-a-digest")
        try:
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert store.count() == 0
            assert not list(paths.local_root.rglob("*.jsonl"))
            assert "checksum file is invalid" in caplog.text
        finally:
            store.close()

    def test_normal_pull_bad_checksum_logs_summary(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, _, store, client = _make_client(tmp_path)
        _write_remote(tmp_path, _content("a"), checksum="b" * 64)
        try:
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert "Segment verification failed" in caplog.text
            assert "integrity or checksum verification failed" in caplog.text
        finally:
            store.close()

    def test_pull_writes_local_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=_sha256_text(content))
        try:
            assert client.pull() == 1
            local = paths.local_root / "host-1" / "seg.jsonl"
            assert local.is_file()
            assert local.with_name(local.name + ".sha256").read_text(
                encoding="utf-8"
            ).strip() == _sha256_text(content)
        finally:
            store.close()

    def test_apply_local_mirror_verifies_recorded_digest(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        segment = paths.local_root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, content)
        try:
            store.record_segment("host-1/seg.jsonl", len(content), "b" * 64)
            # 直接验证本地段摘要检查逻辑（seen 段在 _apply_local_mirror 中跳过）
            ok, _digest, _candidates, had_evidence = client._verify_local_segment(
                segment, "host-1/seg.jsonl"
            )
            with caplog.at_level("ERROR"):
                assert (
                    client._verify_local_segment(segment, "host-1/seg.jsonl")[0]
                    is False
                )
            assert ok is False
            assert had_evidence is True
            assert "Local ledger segment verification failed" in caplog.text
        finally:
            store.close()

    def test_apply_local_mirror_verifies_sidecar(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        segment = paths.local_root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, content)
        sidecar = segment.with_name(segment.name + ".sha256")
        try:
            _test_ledger_integrity___write_exact(sidecar, "b" * 64 + "\n")
            with caplog.at_level("ERROR"):
                assert client._apply_local_mirror() == 0
            assert store.count() == 0
            assert "sidecar expected" in caplog.text

            _test_ledger_integrity___write_exact(sidecar, "invalid\n")
            with caplog.at_level("ERROR"):
                assert client._apply_local_mirror() == 0
            assert "Invalid local ledger checksum sidecar" in caplog.text

            sidecar.unlink()
            sidecar.mkdir()
            with caplog.at_level("ERROR"):
                assert client._apply_local_mirror() == 0
            assert "Failed to read local ledger checksum sidecar" in caplog.text
        finally:
            store.close()

    def test_apply_local_mirror_accepts_matching_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        segment = paths.local_root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, content)
        _test_ledger_integrity___write_exact(
            segment.with_name(segment.name + ".sha256"), _sha256_text(content) + "\n"
        )
        try:
            assert client._apply_local_mirror() == 1
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_apply_local_mirror_unverified_legacy_segment_warns(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        segment = paths.local_root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, content)
        try:
            with caplog.at_level("WARNING"):
                assert client._apply_local_mirror() == 1
            assert "without a recorded digest or sidecar" in caplog.text
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == _sha256_text(content)
        finally:
            store.close()

    def test_apply_local_mirror_skips_unreadable_and_escaping_sidecar(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        segment = paths.local_root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, content)
        outside = tmp_path / "outside.sha256"
        _test_ledger_integrity___write_exact(outside, _sha256_text(content) + "\n")
        segment.with_name(segment.name + ".sha256").symlink_to(outside)
        try:
            with caplog.at_level("ERROR"):
                assert client._apply_local_mirror() == 0
            assert store.count() == 0
            assert "Rejected local ledger checksum sidecar" in caplog.text
        finally:
            store.close()

    def test_apply_local_mirror_handles_unreadable_segment(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        directory = paths.local_root / "host-1" / "seg.jsonl"
        directory.mkdir(parents=True)
        try:
            assert client._apply_local_mirror() == 0
            assert store.count() == 0
            assert directory.is_dir()
        finally:
            store.close()

    def test_pull_reuses_local_mirror_verified_by_remote_sidecar(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=_sha256_text(content))
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, content)
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            with caplog.at_level("WARNING"):
                assert client.pull() == 1
            assert "verified against the remote checksum sidecar" in caplog.text
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_pull_reuses_crlf_local_mirror_with_lf_remote_sidecar(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        lf_content = _content("a")
        crlf_content = lf_content.replace("\n", "\r\n")
        _write_remote(tmp_path, lf_content, checksum=_sha256_text(lf_content))
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, crlf_content)
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            with caplog.at_level("WARNING"):
                assert client.pull() == 1
            assert "verified against the remote checksum sidecar" in caplog.text
            assert local.read_bytes() == crlf_content.encode("utf-8")
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_pull_reuses_local_mirror_with_matching_local_sidecar(
        self, tmp_path, monkeypatch
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=_sha256_text(content))
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, content)
        _test_ledger_integrity___write_exact(
            local.with_name(local.name + ".sha256"), _sha256_text(content) + "\n"
        )
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            assert client.pull() == 1
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_pull_skips_unverified_local_when_remote_sidecar_missing(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=None)
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, content)
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert store.count() == 0
            assert "missing its checksum file" in caplog.text
            assert "integrity or checksum verification failed" in caplog.text
        finally:
            store.close()

    def test_pull_redownloads_when_local_mismatches_remote_sidecar(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        remote_content = _content("remote")
        _write_remote(
            tmp_path,
            remote_content,
            checksum=_sha256_text(remote_content),
        )
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, _content("old"))
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            with caplog.at_level("ERROR"):
                assert client.pull() == 1
            assert "does not match the remote checksum sidecar" in caplog.text
            assert local.read_text(encoding="utf-8") == remote_content
            assert store.processed_hashes() == {_event("remote").hash}
        finally:
            store.close()

    def test_pull_redownloads_when_local_sidecar_fails(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        remote_content = _content("remote")
        _write_remote(
            tmp_path,
            remote_content,
            checksum=_sha256_text(remote_content),
        )
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, _content("old"))
        _test_ledger_integrity___write_exact(
            local.with_name(local.name + ".sha256"), "c" * 64 + "\n"
        )
        try:
            with caplog.at_level("ERROR"):
                assert client.pull() == 1
            assert "failed verification; re-downloading" in caplog.text
            assert local.read_text(encoding="utf-8") == remote_content
            assert store.processed_hashes() == {_event("remote").hash}
        finally:
            store.close()

    def test_pull_handles_unreadable_local_segment(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        remote_content = _content("remote")
        _write_remote(
            tmp_path,
            remote_content,
            checksum=_sha256_text(remote_content),
        )
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, remote_content)
        try:
            monkeypatch.setattr(
                client,
                "_verify_local_segment",
                lambda *_args: (_ for _ in ()).throw(OSError("broken mirror")),
            )
            with caplog.at_level("ERROR"):
                assert client.pull() == 1
            assert "Cannot read local mirror segment" in caplog.text
        finally:
            store.close()

    def test_pull_with_verification_disabled_reuses_unverified_local(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path, verify_segments=False)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=None)
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(local, content)
        try:
            monkeypatch.setattr(client, "_apply_local_mirror", lambda: 0)
            with caplog.at_level("WARNING"):
                assert client.pull() == 1
            assert "checksum verification is disabled" in caplog.text
            assert "Applying unverified local mirror segment" in caplog.text
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_sidecar_write_failure_is_non_fatal(
        self, tmp_path, monkeypatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _, paths, store, client = _make_client(tmp_path)
        real_replace = os.replace

        def fail_local_sidecar(src, dst, *args, **kwargs):
            target = Path(dst)
            if target.name.endswith(".sha256") and "local-ledger" in target.parts:
                raise OSError("cannot write sidecar")
            return real_replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(ledger_module.os, "replace", fail_local_sidecar)
        try:
            event = _event("a")
            content = event.to_json() + "\n"
            with caplog.at_level("WARNING"):
                pushed = client.append([event])
            assert len(pushed) == 1
            assert "Failed to write local ledger checksum sidecar" in caplog.text
            stored = store.get_segment(pushed[0])
            assert stored is not None
            assert stored["sha256"] == _sha256_text(content)
            assert not list(paths.local_root.rglob("*.tmp.*"))
        finally:
            store.close()


class TestHostWriteIsolation:
    """客户端只能写入本机 host_id 目录"""

    def test_push_file_rejects_other_host_relative(self, tmp_path) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        outbox = paths.outbox_dir / "host-1" / "seg.jsonl"
        outbox.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(outbox, _content("a"))
        try:
            with pytest.raises(LedgerPathError, match="another host"):
                client._push_file(outbox, "host-2/seg.jsonl")
            assert outbox.exists()
            assert backend.list_files("/ledger", suffix=".jsonl") == []
        finally:
            store.close()

    def test_strict_pull_writes_local_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(tmp_path, content, checksum=_sha256_text(content))
        try:
            assert client.pull(strict=True, read_only=True) == 1
            local = paths.local_root / "host-1" / "seg.jsonl"
            assert local.with_name(local.name + ".sha256").read_text(
                encoding="utf-8"
            ).strip() == _sha256_text(content)
        finally:
            store.close()


class TestCrlfIntegrity:
    """CRLF 场景下本地镜像、远端边车与摘要保持一致"""

    def test_pull_crlf_remote_preserves_bytes_and_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        lf_content = _content("a")
        crlf_content = lf_content.replace("\n", "\r\n")
        raw_digest = hashlib.sha256(crlf_content.encode("utf-8")).hexdigest()
        try:
            _write_remote(
                tmp_path,
                crlf_content,
                checksum=raw_digest,
            )
            assert client.pull() == 1
            local = paths.local_root / "host-1" / "seg.jsonl"
            assert local.read_bytes() == crlf_content.encode("utf-8")
            sidecar = local.with_name(local.name + ".sha256")
            assert sidecar.read_bytes() == (raw_digest + "\n").encode("utf-8")
            ok, digest, _candidates, had_evidence = client._verify_local_segment(
                local, "host-1/seg.jsonl"
            )
            assert ok is True
            assert digest == raw_digest
            assert had_evidence is True
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_pull_crlf_remote_accepts_lf_normalized_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        lf_content = _content("a")
        crlf_content = lf_content.replace("\n", "\r\n")
        lf_digest = hashlib.sha256(lf_content.encode("utf-8")).hexdigest()
        try:
            _write_remote(tmp_path, crlf_content, checksum=lf_digest)
            assert client.pull() == 1
            local = paths.local_root / "host-1" / "seg.jsonl"
            assert local.read_bytes() == crlf_content.encode("utf-8")
            ok, _digest, _candidates, had_evidence = client._verify_local_segment(
                local, "host-1/seg.jsonl"
            )
            assert ok is True
            assert had_evidence is True
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_strict_pull_and_rebuild_accept_crlf_mirror(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        lf_content = _content("a")
        crlf_content = lf_content.replace("\n", "\r\n")
        lf_digest = hashlib.sha256(lf_content.encode("utf-8")).hexdigest()
        try:
            _write_remote(tmp_path, crlf_content, checksum=lf_digest)
            assert client.pull(strict=True, read_only=True) == 1
            local = paths.local_root / "host-1" / "seg.jsonl"
            assert local.read_bytes() == crlf_content.encode("utf-8")
            assert store.rebuild_from_mirror(paths.local_root) == 1
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_apply_local_mirror_accepts_crlf_with_lf_sidecar(self, tmp_path) -> None:
        _, paths, store, client = _make_client(tmp_path)
        lf_content = _content("a")
        crlf_content = lf_content.replace("\n", "\r\n")
        lf_digest = hashlib.sha256(lf_content.encode("utf-8")).hexdigest()
        local = paths.local_root / "host-1" / "seg.jsonl"
        local.parent.mkdir(parents=True)
        local.write_bytes(crlf_content.encode("utf-8"))
        local.with_name(local.name + ".sha256").write_bytes(
            (lf_digest + "\n").encode("utf-8")
        )
        try:
            assert client._apply_local_mirror() == 1
            assert store.processed_hashes() == {_event("a").hash}
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert (
                recorded["sha256"]
                == hashlib.sha256(crlf_content.encode("utf-8")).hexdigest()
            )
        finally:
            store.close()

    def test_local_text_helpers_disable_newline_translation(self, tmp_path) -> None:
        _, _, store, _client = _make_client(tmp_path)
        path = tmp_path / "sample.txt"
        try:
            ledger_module.atomic_write_text(path, "a\r\nb\n")
            assert ledger_module._read_text_exact(path) == "a\r\nb\n"
            assert path.read_bytes() == b"a\r\nb\n"
        finally:
            store.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX 并发文件系统语义")
class TestConcurrentLedgerOperations:
    """并发写入与并发 flush 场景"""

    def test_concurrent_append_writes_distinct_segments(self, tmp_path) -> None:
        shared_root = tmp_path / "nas"
        outbox_dir = tmp_path / "outbox"
        local_root = tmp_path / "local-ledger"
        barrier = threading.Barrier(2)

        def run(cache_name: str, value: str) -> list[str]:
            backend = LockedLocalBackend(shared_root)
            paths = LedgerPaths(
                remote_root="/ledger",
                local_root=local_root,
                outbox_dir=outbox_dir,
                host_id="host-1",
                verify_segments=True,
            )
            store = LedgerStore(tmp_path / cache_name)
            client = LedgerClient(backend, paths, store)
            try:
                barrier.wait()
                return client.append([_event(value)])
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future1 = executor.submit(run, "cache1.db", "a")
            future2 = executor.submit(run, "cache2.db", "b")
            pushed1 = future1.result()
            pushed2 = future2.result()
        assert len(pushed1) == 1
        assert len(pushed2) == 1
        assert pushed1 != pushed2
        remote = LockedLocalBackend(shared_root).list_files("/ledger", suffix=".jsonl")
        assert len(remote) == 2
        assert len(list(local_root.rglob("*.jsonl"))) == 2
        assert not list(outbox_dir.rglob("*.jsonl"))
        assert not list(outbox_dir.rglob("*.tmp.*"))
        assert not list(local_root.rglob("*.tmp.*"))

    def test_concurrent_flush_keeps_single_remote_segment(self, tmp_path) -> None:
        """并发 flush 最终只保留一个远端段，且不会残留 outbox"""
        shared_root = tmp_path / "nas"
        outbox_dir = tmp_path / "outbox"
        local_root = tmp_path / "local-ledger"
        segment = outbox_dir / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, _content("a"))
        barrier = threading.Barrier(2)

        def run(cache_name: str) -> int:
            backend = LockedLocalBackend(shared_root)
            paths = LedgerPaths(
                remote_root="/ledger",
                local_root=local_root,
                outbox_dir=outbox_dir,
                host_id="host-1",
                verify_segments=True,
            )
            store = LedgerStore(tmp_path / cache_name)
            client = LedgerClient(backend, paths, store)
            try:
                barrier.wait()
                return client.flush_outbox()
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            future1 = executor.submit(run, "cache1.db")
            future2 = executor.submit(run, "cache2.db")
            pushed = [future1.result(), future2.result()]
        # flush_outbox 本身不做跨客户端互斥（CLI 由操作锁串行化）；并发直调时
        # 可能两个调用都完成同名内容推送，但最终状态必须是幂等且不丢段。
        assert all(count in (0, 1) for count in pushed)
        assert sum(pushed) >= 1
        assert not segment.exists()
        remote = LockedLocalBackend(shared_root).list_files("/ledger", suffix=".jsonl")
        assert [item.path for item in remote] == ["host-1/seg.jsonl"]
        assert len(list(local_root.rglob("*.jsonl"))) == 1


class TestLedgerResourceLimits:
    """本地账本段/outbox 大小、行数上限"""

    def test_local_segment_read_and_hash_size_limit(
        self, tmp_path, monkeypatch
    ) -> None:
        path = tmp_path / "seg.jsonl"
        _test_ledger_integrity___write_exact(path, _content("a"))
        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        with pytest.raises(OSError, match="exceeds size limit"):
            ledger_module._read_text_exact(path)
        with pytest.raises(OSError, match="exceeds size limit"):
            ledger_module._sha256_file_candidates(path)

    def test_parse_outbox_events_size_line_and_line_byte_limits(
        self, tmp_path, monkeypatch
    ) -> None:
        valid = _content("a")
        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        with pytest.raises(ValueError, match="size limit"):
            ledger_module._parse_outbox_events(valid, "host-1/seg.jsonl")

        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_BYTES", 10**6)
        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_LINES", 1)
        with pytest.raises(ValueError, match="line limit"):
            ledger_module._parse_outbox_events(valid * 2, "host-1/seg.jsonl")

        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_LINES", 100)
        monkeypatch.setattr(ledger_module, "MAX_LEDGER_LINE_BYTES", 5)
        with pytest.raises(ValueError, match="exceeds 5 bytes"):
            ledger_module._parse_outbox_events(valid, "host-1/seg.jsonl")

    def test_flush_outbox_keeps_oversized_segment(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        backend, paths, store, client = _make_client(tmp_path)
        segment = paths.outbox_dir / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _test_ledger_integrity___write_exact(segment, _content("a"))
        monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        try:
            with caplog.at_level("ERROR"):
                assert client.flush_outbox() == 0
            assert segment.exists()
            assert "Failed to read outbox segment" in caplog.text
            assert not (tmp_path / "nas" / "ledger" / "host-1" / "seg.jsonl").exists()
        finally:
            store.close()


class TestLedgerRemoteReadLimits:
    """远端账本段/边车读取上限与各后端对齐"""

    def test_read_text_caps_aligned_across_backends(self) -> None:
        """WebDAV/SFTP/Local read_text 与账本段上限统一为 16 MiB"""
        import nas_photosync.target.local as local_module
        import nas_photosync.target.sftp as sftp_module
        import nas_photosync.target.webdav as webdav_module

        assert local_module.MAX_TEXT_RESPONSE_BYTES == (
            ledger_module.MAX_LEDGER_SEGMENT_BYTES
        )
        assert sftp_module.MAX_TEXT_RESPONSE_BYTES == (
            ledger_module.MAX_LEDGER_SEGMENT_BYTES
        )
        assert webdav_module.MAX_TEXT_RESPONSE_BYTES == (
            ledger_module.MAX_LEDGER_SEGMENT_BYTES
        )
        assert (
            local_module.MAX_SIDECAR_RESPONSE_BYTES
            == sftp_module.MAX_SIDECAR_RESPONSE_BYTES
            == webdav_module.MAX_SIDECAR_RESPONSE_BYTES
            == ledger_module.MAX_LEDGER_SIDECAR_BYTES
        )

    def test_pull_rejects_oversized_remote_segment(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        """普通拉取跳过超限远端段并告警，严格拉取抛出 LedgerPullError"""
        _, _, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(
            tmp_path,
            content,
            checksum=_sha256_text(content),
        )
        try:
            monkeypatch.setattr(ledger_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert "Rejected oversized ledger segment" in caplog.text
            with pytest.raises(
                ledger_module.LedgerPullError, match="exceeds size limit"
            ):
                client.pull(strict=True)
        finally:
            store.close()

    def test_remote_sidecar_smaller_limit_and_local_read_max_bytes(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        """远端边车使用更小上限；_read_text_exact 支持显式 max_bytes"""
        _, _, store, client = _make_client(tmp_path)
        content = _content("a")
        _write_remote(
            tmp_path,
            content,
            checksum=_sha256_text(content),
        )
        try:
            monkeypatch.setattr(ledger_module, "MAX_LEDGER_SIDECAR_BYTES", 10)
            with caplog.at_level("ERROR"):
                assert client.pull() == 0
            assert "checksum file exceeds size limit" in caplog.text
            with pytest.raises(
                ledger_module.LedgerPullError, match="checksum verification failed"
            ):
                client.pull(strict=True)

            path = tmp_path / "sidecar.txt"
            _test_ledger_integrity___write_exact(path, "0123456789")
            with pytest.raises(OSError, match="exceeds size limit"):
                ledger_module._read_text_exact(path, max_bytes=4)
        finally:
            store.close()

    def test_oversized_host_id_file_is_regenerated(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        """host_id 文件超过小上限时告警并重新生成合法值"""
        host_file = tmp_path / "host_id"
        host_file.write_bytes(b"x" * 2048)
        monkeypatch.setattr(ledger_module, "MAX_HOST_ID_FILE_BYTES", 16)
        with caplog.at_level("WARNING"):
            value = ledger_module.load_or_create_host_id(tmp_path / "ledger")
        assert "Failed to read host_id file" in caplog.text
        assert ledger_module.validate_host_id(value)


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


@contextmanager
def _umask(value: int):
    """临时设置进程 umask 并在退出时恢复"""
    previous = os.umask(value)
    try:
        yield
    finally:
        os.umask(previous)


def _test_ledger_permissions___event() -> LedgerEvent:
    """构造合法上传事件"""
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=hashlib.sha256(b"a").hexdigest(),
        rev=1,
        host="host-1",
        ts=utc_now_iso(),
        name="2026-12/a.JPG",
        size=10,
        src="a.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        offset_source="exif_offset",
        time_source="exif",
    )


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_ledger_paths_permissions(tmp_path: Path, mask: int) -> None:
    """状态/镜像/outbox 目录 0700，host_id/段/边车/outbox 文件 0600"""
    state = tmp_path / f"state-{mask:o}"
    backend = LocalBackend(tmp_path / f"nas-{mask:o}")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=state / "ledger",
        outbox_dir=state / "outbox",
        host_id="host-1",
        verify_segments=False,
    )
    with _umask(mask):
        host_id = load_or_create_host_id(paths.local_root)
        store = LedgerStore(state / "cache.db")
        client = LedgerClient(backend, paths, store)
        try:
            pushed = client.append([_test_ledger_permissions___event()])
            assert len(pushed) == 1
        finally:
            store.close()

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.local_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.outbox_dir.stat().st_mode) == 0o700
    mirror = paths.local_root / "host-1" / Path(pushed[0]).name
    assert stat.S_IMODE(mirror.stat().st_mode) == 0o600
    sidecar = mirror.with_name(mirror.name + ".sha256")
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    host_file = state / "host_id"
    assert host_file.read_text(encoding="utf-8").strip() == host_id
    assert stat.S_IMODE(host_file.stat().st_mode) == 0o600


@posix_only
def test_host_id_symlink_is_not_followed(tmp_path: Path) -> None:
    """host_id 文件为符号链接时不读取/写穿目标，改为原子替换链接本身"""
    state = tmp_path / "state"
    state.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("../evil\n", encoding="utf-8")
    link = state / "host_id"
    link.symlink_to(outside)

    value = load_or_create_host_id(state / "ledger")

    assert link.read_text(encoding="utf-8").strip() == value
    assert not link.is_symlink()
    assert outside.read_text(encoding="utf-8") == "../evil\n"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600


@posix_only
def test_outbox_target_symlink_replace_and_escape(tmp_path: Path) -> None:
    """outbox 目标为根内符号链接时替换链接；越界链接直接拒绝"""
    backend = LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "state" / "ledger",
        outbox_dir=tmp_path / "state" / "outbox",
        host_id="host-1",
    )
    store = LedgerStore(tmp_path / "state" / "cache.db")
    client = LedgerClient(backend, paths, store)
    try:
        host_dir = paths.outbox_dir / "host-1"
        host_dir.mkdir(parents=True)
        inside_target = host_dir / "target.jsonl"
        inside_target.write_text("keep\n", encoding="utf-8")
        link = host_dir / "seg.jsonl"
        link.symlink_to(inside_target)

        client._write_outbox_segment(link, '{"a":1}\n')

        assert inside_target.read_text(encoding="utf-8") == "keep\n"
        assert not link.is_symlink()
        assert link.read_text(encoding="utf-8") == '{"a":1}\n'

        outside = tmp_path / "outside.jsonl"
        outside.write_text("keep\n", encoding="utf-8")
        escape = host_dir / "escape.jsonl"
        escape.symlink_to(outside)
        with pytest.raises(ledger_module.LedgerPathError):
            client._write_outbox_segment(escape, "new\n")
        assert outside.read_text(encoding="utf-8") == "keep\n"
    finally:
        store.close()


@posix_only
def test_remove_temp_file_logs_when_non_regular(tmp_path: Path, caplog) -> None:
    """清理路径为非普通文件时只记录 debug，不删除目录"""
    directory = tmp_path / "dir.tmp"
    directory.mkdir()
    with caplog.at_level("DEBUG"):
        LedgerClient._remove_temp_file(directory)
    assert "Refusing or failing to remove ledger temp file" in caplog.text
    assert directory.is_dir()


@posix_only
def test_host_id_read_fdopen_failure_closes_fd_and_regenerates(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """读取 host_id 时 fdopen 失败会关闭 fd、告警并重新生成"""
    state = tmp_path / "state"
    state.mkdir()
    host_file = state / "host_id"
    host_file.write_text("old-host\n", encoding="utf-8")
    real_fdopen = os.fdopen
    calls = 0

    def fail_first_fdopen(fd: int, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("fdopen failed")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(ledger_module.os, "fdopen", fail_first_fdopen)
    with caplog.at_level("WARNING"):
        value = load_or_create_host_id(state / "ledger")

    assert value != "old-host"
    assert host_file.read_text(encoding="utf-8").strip() == value
    assert "Failed to read host_id file" in caplog.text


@posix_only
def test_local_ledger_reads_reject_symlinks(tmp_path: Path) -> None:
    """本地镜像段/边车/文本读取统一使用 O_NOFOLLOW 拒绝符号链接"""
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(outside)

    with pytest.raises(OSError):
        ledger_module._read_text_exact(link)
    with pytest.raises(OSError):
        ledger_module._sha256_file_candidates(link)
    assert outside.read_text(encoding="utf-8") == "keep\n"


@posix_only
def test_local_ledger_fdopen_failure_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """本地账本 fdopen 失败时关闭已打开 fd 并抛出错误"""
    path = tmp_path / "seg.jsonl"
    path.write_text("{}\n", encoding="utf-8")

    def fail_fdopen(*args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(ledger_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        ledger_module._sha256_file_candidates(path)
    with pytest.raises(OSError, match="fdopen failed"):
        ledger_module._read_text_exact(path)
    assert path.read_text(encoding="utf-8") == "{}\n"


def _test_ledger_security___write_exact(path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


HASH = "a" * 64


def _test_ledger_security___event() -> LedgerEvent:
    """构造一个最小的合法账本事件"""
    return LedgerEvent(
        event=EVENT_IGNORED,
        hash=HASH,
        rev=1,
        host="host-1",
        ts="2026-12-01T00:00:00Z",
        size=1,
        src="ignored.jpg",
    )


def _test_ledger_security___content() -> str:
    """返回合法事件 JSONL 文本"""
    return _test_ledger_security___event().to_json() + "\n"


def _sha256(text: str) -> str:
    """计算文本 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _ListBackend(LocalBackend):
    """返回可伪造列表条目的本地后端"""

    def __init__(self, root: Path, entries: list[RemoteFile]) -> None:
        """保存伪造的远端列表"""
        super().__init__(root)
        self._entries = entries

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """忽略真实目录内容，直接返回注入条目"""
        del remote_dir, suffix
        return list(self._entries)


def _test_ledger_security___make_client(
    tmp_path: Path,
    *,
    host_id: str = "host-1",
    backend: LocalBackend | None = None,
    verify_segments: bool = False,
) -> tuple[LocalBackend, LedgerPaths, LedgerStore, LedgerClient]:
    """构造隔离的账本客户端"""
    actual_backend = backend or LocalBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "mirror",
        outbox_dir=tmp_path / "outbox",
        host_id=host_id,
        verify_segments=verify_segments,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(actual_backend, paths, store)
    return actual_backend, paths, store, client


def _write_remote_segment(
    tmp_path: Path, relative: str = "host-1/seg.jsonl", content: str | None = None
) -> str:
    """在本地模拟 NAS 的账本目录写入段并返回内容"""
    text = content if content is not None else _test_ledger_security___content()
    path = tmp_path / "nas" / "ledger" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    _test_ledger_security___write_exact(path, text)
    _test_ledger_security___write_exact(
        path.with_name(path.name + ".sha256"), _sha256(text) + "\n"
    )
    return text


class TestLedgerPathValidation:
    """集中路径校验测试"""

    @pytest.mark.parametrize(
        "relative",
        [
            "",
            "host-1/seg\x00.jsonl",
            "host-1/bad\nname.jsonl",
            "host-1/bad\tname.jsonl",
            "host-1/\ud800.jsonl",
            "/host-1/seg.jsonl",
            "host-1\\seg.jsonl",
            "host-1",
            "host-1/sub/seg.jsonl",
            "host 1/seg.jsonl",
            "host-1/",
            "host-1/..",
            "host-1/seg.txt",
            "host-1/.jsonl",
            "../seg.jsonl",
            "host-1/" + "a" * 300 + ".jsonl",
            "host-1/bad:name.jsonl",
            "host-1/bad*name.jsonl",
            "host-1/bad?name.jsonl",
            "host-1/photo[1].jsonl",
            "host-1/trailing.space.jsonl ",
            "host-1/trailing.dot.jsonl.",
            "host-1/CON.jsonl",
            "host-1/...",
        ],
    )
    def test_rejects_unsafe_or_non_canonical_paths(self, relative: str) -> None:
        """拒绝绝对路径、穿越、控制字符、反斜杠与不符合结构的结果"""
        with pytest.raises(LedgerPathError):
            validate_ledger_relative_path(relative)

    def test_accepts_segment_at_255_utf8_bytes(self) -> None:
        """段名恰好 255 UTF-8 字节时仍允许"""
        segment = "a" * 249 + ".jsonl"
        assert len(segment.encode("utf-8")) == 255
        relative = f"host-1/{segment}"
        assert validate_ledger_relative_path(relative) == relative

    @pytest.mark.parametrize(
        "relative", ["host-1/seg.jsonl", "host-a/20261201T000000Z-abcd.jsonl"]
    )
    def test_accepts_canonical_segment_paths(self, relative: str) -> None:
        """合法主机目录与 .jsonl 段通过校验"""
        assert validate_ledger_relative_path(relative) == relative

    def test_remote_and_local_path_reject_traversal(self, tmp_path: Path) -> None:
        """remote_path/local_path/outbox_path 拒绝非法相对路径与文件名"""
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            with pytest.raises(LedgerPathError):
                client.remote_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.local_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.outbox_path("../evil.jsonl")
            with pytest.raises(LedgerPathError):
                client.outbox_path("seg.txt")
            valid_outbox = client.outbox_path("seg.jsonl")
            assert valid_outbox == tmp_path / "outbox" / "host-1" / "seg.jsonl"
        finally:
            store.close()

    def test_ledger_paths_rejects_invalid_host_id(self, tmp_path: Path) -> None:
        """LedgerPaths 构造时校验 host_id，拒绝路径穿越"""
        with pytest.raises(InvalidHostIdError):
            LedgerPaths(
                remote_root="/ledger",
                local_root=tmp_path / "mirror",
                outbox_dir=tmp_path / "outbox",
                host_id="../evil",
            )


class TestRemoteListRejection:
    """远端列表越界与伪造输入测试"""

    def test_normal_pull_rejects_malicious_remote_items(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """普通 pull 拒绝越界/非 jsonl 项，仍可应用合法段且不写越界文件"""
        content = _write_remote_segment(tmp_path)
        entries = [
            RemoteFile(path="../escaped.jsonl", size=1),
            RemoteFile(path="/abs/escaped.jsonl", size=1),
            RemoteFile(path="host-1/../../escaped.jsonl", size=1),
            RemoteFile(path="host-1/bad\nname.jsonl", size=1),
            RemoteFile(path="host-1/bad.txt", size=1),
            RemoteFile(path="host-1/seg.jsonl", size=len(content)),
        ]
        backend = _ListBackend(tmp_path / "nas", entries)
        _, paths, store, client = _test_ledger_security___make_client(
            tmp_path, backend=backend
        )
        try:
            with caplog.at_level("ERROR"):
                applied = client.pull()
            assert applied == 1
            assert HASH in store.processed_hashes()
            assert (paths.local_root / "host-1" / "seg.jsonl").is_file()
            assert not (tmp_path / "escaped.jsonl").exists()
            assert not (paths.local_root.parent / "escaped.jsonl").exists()
            assert "Rejected unsafe remote ledger path" in caplog.text
        finally:
            store.close()

    def test_strict_pull_rejects_malicious_remote_item_read_only(
        self, tmp_path: Path
    ) -> None:
        """严格只读拉取遇到越界条目立即失败，且不创建远端/本地越界文件"""
        backend = _ListBackend(
            tmp_path / "nas", [RemoteFile(path="../evil.jsonl", size=1)]
        )
        (tmp_path / "nas" / "ledger").mkdir(parents=True)
        _, paths, store, client = _test_ledger_security___make_client(
            tmp_path, backend=backend
        )
        ensure_calls: list[str] = []
        original_ensure = backend.ensure_dir
        backend.ensure_dir = lambda path: ensure_calls.append(path)  # type: ignore[method-assign]
        try:
            with pytest.raises(LedgerPullError, match="invalid remote ledger path"):
                client.pull(strict=True, read_only=True)
            assert ensure_calls == []
            assert not (tmp_path / "evil.jsonl").exists()
            assert not any(paths.local_root.rglob("*.jsonl"))
        finally:
            backend.ensure_dir = original_ensure  # type: ignore[method-assign]
            store.close()

    def test_strict_pull_rejects_newline_webdav_path(self, tmp_path: Path) -> None:
        """WebDAV 返回含换行文件名时严格拉取拒绝且不写本地镜像"""
        state = FakeWebDAVState()
        with FakeWebDAVServer(state) as server:
            state.add_file(
                "/Ledger/host-a/bad\nname.jsonl",
                _test_ledger_security___content().encode(),
            )
            backend = WebDAVBackend(
                WebDAVConfig(
                    url=server.url,
                    username=USERNAME,
                    password=PASSWORD,
                    allow_insecure_http=True,
                )
            )
            paths = LedgerPaths(
                remote_root="/Ledger",
                local_root=tmp_path / "mirror",
                outbox_dir=tmp_path / "outbox",
                host_id="host-a",
                verify_segments=False,
            )
            store = LedgerStore(tmp_path / "cache.db")
            client = LedgerClient(backend, paths, store)
            try:
                with pytest.raises(LedgerPullError, match="invalid remote ledger path"):
                    client.pull(strict=True, read_only=True)
                assert not any(paths.local_root.rglob("*.jsonl"))
            finally:
                store.close()
                backend.close()

    def test_local_backend_rejects_out_of_root_path(self, tmp_path: Path) -> None:
        """LocalBackend 拒绝解析后越出 root 的路径"""
        backend = LocalBackend(tmp_path / "nas")
        outside = tmp_path / "outside.txt"
        _test_ledger_security___write_exact(outside, "keep")
        with pytest.raises(ValueError, match="escapes"):
            backend.read_text("/../outside.txt")
        with pytest.raises(ValueError, match="escapes"):
            backend.write_text_atomic("/../outside.txt", "overwritten")
        assert outside.read_text(encoding="utf-8") == "keep"


class TestLocalMirrorAndOutboxContainment:
    """本地镜像、临时文件与 outbox 包含性测试"""

    def test_pull_skips_local_mirror_symlink_escape(self, tmp_path: Path) -> None:
        """本地镜像中指向外部的符号链接被拒绝且外部文件不被修改"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.jsonl"
        _test_ledger_security___write_exact(outside, "keep")
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            (mirror_dir / "seg.jsonl").symlink_to(outside)
            assert client.pull(force=True) == 0
            assert outside.read_text(encoding="utf-8") == "keep"
        finally:
            store.close()

    def test_pull_ignores_preset_temp_symlink(self, tmp_path: Path) -> None:
        """旧式可预测临时路径被预置符号链接时不影响随机临时文件写入"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.tmp"
        _test_ledger_security___write_exact(outside, "keep")
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            tmp_link = mirror_dir / f"seg.jsonl.tmp.{os.getpid()}"
            tmp_link.symlink_to(outside)
            assert client.pull() == 1
            assert outside.read_text(encoding="utf-8") == "keep"
            assert (mirror_dir / "seg.jsonl").is_file()
        finally:
            store.close()

    def test_pull_handles_local_write_oserror(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """普通拉取遇到本地写入/替换 OSError 时告警并跳过，不抛出异常"""
        _write_remote_segment(tmp_path)
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "replace",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            assert client.pull() == 0
            assert not list(paths.local_root.rglob("*.jsonl"))
            assert not list(paths.local_root.rglob("*.tmp.*"))
        finally:
            store.close()

    def test_strict_pull_wraps_local_write_oserror(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """严格拉取遇到本地写入/替换 OSError 时转换为 LedgerPullError"""
        _write_remote_segment(tmp_path)
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            monkeypatch.setattr(
                ledger_module.os,
                "replace",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            with pytest.raises(
                LedgerPullError, match="cannot write local ledger segment"
            ):
                client.pull(strict=True, read_only=True)
            assert not list(paths.local_root.rglob("*.jsonl"))
        finally:
            store.close()

    def test_remove_temp_file_ignores_unlink_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """清理失败写入的临时文件失败时只记录日志，不抛出异常"""
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            monkeypatch.setattr(
                Path,
                "unlink",
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("locked")),
            )
            self._call_remove(client, tmp_path / "stuck.tmp")
        finally:
            store.close()

    @staticmethod
    def _call_remove(client: LedgerClient, path: Path) -> None:
        """调用静态临时文件清理辅助方法"""
        client._remove_temp_file(path)

    def test_strict_pull_ignores_preset_temp_symlink(self, tmp_path: Path) -> None:
        """严格拉取的随机临时文件不会写穿预置的旧式临时文件符号链接"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        _write_remote_segment(tmp_path)
        outside = tmp_path / "outside.tmp"
        _test_ledger_security___write_exact(outside, "keep")
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            mirror_dir = paths.local_root / "host-1"
            mirror_dir.mkdir(parents=True)
            tmp_link = mirror_dir / f"seg.jsonl.tmp.{os.getpid()}"
            tmp_link.symlink_to(outside)
            assert client.pull(strict=True, read_only=True) == 1
            assert outside.read_text(encoding="utf-8") == "keep"
            assert (mirror_dir / "seg.jsonl").is_file()
        finally:
            store.close()

    def test_strict_pull_rejects_unsafe_local_mirror_segment(
        self, tmp_path: Path
    ) -> None:
        """严格拉取前校验本地镜像段，拒绝嵌套或越界段"""
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            nested = paths.local_root / "host-1" / "sub" / "seg.jsonl"
            nested.parent.mkdir(parents=True)
            _test_ledger_security___write_exact(
                nested, _test_ledger_security___content()
            )
            with pytest.raises(LedgerPullError, match="invalid local mirror segment"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_strict_pull_rejects_local_path_containment_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """严格拉取中本地路径包含性失败转换为 LedgerPullError"""
        _write_remote_segment(tmp_path)
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:

            def broken_local_path(_relative: str) -> Path:
                """模拟本地路径解析越界"""
                raise LedgerPathError("escape")

            monkeypatch.setattr(client, "local_path", broken_local_path)
            with pytest.raises(LedgerPullError, match="invalid local mirror path"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_strict_pull_exists_error_is_wrapped(self, tmp_path: Path) -> None:
        """检查远端根失败时转换为 LedgerPullError"""

        class _ExistsFailBackend(LocalBackend):
            """exists 始终失败的本地后端"""

            def exists(self, remote_path: str) -> bool:
                """模拟远端根探测失败"""
                del remote_path
                raise OSError("down")

        backend = _ExistsFailBackend(tmp_path / "nas")
        _, _, store, client = _test_ledger_security___make_client(
            tmp_path, backend=backend
        )
        try:
            with pytest.raises(LedgerPullError, match="cannot inspect ledger root"):
                client.pull(strict=True, read_only=True)
        finally:
            store.close()

    def test_apply_local_mirror_skips_unsafe_segment(self, tmp_path: Path) -> None:
        """本地镜像回放跳过非规范路径段"""
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            nested = paths.local_root / "host-1" / "sub" / "seg.jsonl"
            nested.parent.mkdir(parents=True)
            _test_ledger_security___write_exact(
                nested, _test_ledger_security___content()
            )
            assert client._apply_local_mirror() == 0
            assert store.count() == 0
        finally:
            store.close()

    def test_flush_outbox_rejects_symlinked_host_directory(
        self, tmp_path: Path
    ) -> None:
        """outbox 主机目录指向外部时拒绝 flush，且不移动外部文件"""
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        outside = tmp_path / "outside-outbox"
        outside.mkdir()
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            (tmp_path / "outbox" / "host-1").symlink_to(outside)
            assert client.flush_outbox() == 0
            assert list(outside.iterdir()) == []
        finally:
            store.close()

    @pytest.mark.skipif(
        os.name != "posix",
        reason="POSIX filesystem is required for control-character file names",
    )
    def test_flush_outbox_ignores_invalid_segment_name(self, tmp_path: Path) -> None:
        """outbox 中包含控制字符的段名被忽略"""
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            host_outbox = tmp_path / "outbox" / "host-1"
            host_outbox.mkdir(parents=True)
            _test_ledger_security___write_exact(
                host_outbox / "bad\nname.jsonl", _test_ledger_security___content()
            )
            assert client.flush_outbox() == 0
        finally:
            store.close()

    def test_push_file_rejects_path_outside_outbox(self, tmp_path: Path) -> None:
        """_push_file 拒绝 outbox 之外的本地源文件"""
        _, _, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            outside = tmp_path / "outside.jsonl"
            _test_ledger_security___write_exact(
                outside, _test_ledger_security___content()
            )
            with pytest.raises(LedgerPathError):
                client._push_file(outside, "host-1/seg.jsonl")
            assert outside.exists()
            assert not (tmp_path / "nas" / "ledger").exists()
        finally:
            store.close()

    def test_known_host_ids_ignores_invalid_directory_names(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地镜像目录名不合法时忽略并记录告警"""
        _, paths, store, client = _test_ledger_security___make_client(tmp_path)
        try:
            (paths.local_root / "bad name").mkdir(parents=True)
            (paths.local_root / "good-host").mkdir()
            (paths.local_root / ".hidden").mkdir()
            with caplog.at_level("WARNING"):
                assert client.known_host_ids() == {"good-host"}
            assert "invalid host_id" in caplog.text
        finally:
            store.close()


class TestHostIdValidation:
    """host_id 校验测试"""

    def test_configured_invalid_host_id_raises(self, tmp_path: Path) -> None:
        """配置中显式指定的非法 host_id 直接报错"""
        with pytest.raises(InvalidHostIdError, match="host_id"):
            load_or_create_host_id(tmp_path / "ledger", "../evil")

    def test_invalid_host_id_file_is_regenerated_with_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地 host_id 文件内容非法时重新生成并告警"""
        host_file = tmp_path / "host_id"
        _test_ledger_security___write_exact(host_file, "../evil\n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert host_file.read_text(encoding="utf-8").strip() == value
        assert "Invalid host_id in" in caplog.text
        assert "not migrated automatically" in caplog.text

    def test_empty_host_id_file_logs_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """本地 host_id 文件存在但为空时也记录告警并重新生成"""
        host_file = tmp_path / "host_id"
        _test_ledger_security___write_exact(host_file, "  \n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert host_file.read_text(encoding="utf-8").strip() == value
        assert "Empty host_id file" in caplog.text

    def test_unreadable_host_id_file_is_regenerated(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """host_id 文件不是合法 UTF-8 时重新生成并告警"""
        host_file = tmp_path / "host_id"
        host_file.write_bytes(b"\xff\xfe\n")
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert "Failed to read host_id file" in caplog.text

    def test_generated_host_id_sanitizes_hostname(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """主机名包含非法字符或超长时收敛为合法 host_id 前缀"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: " bad host! " * 10)
        with caplog.at_level("WARNING"):
            value = load_or_create_host_id(tmp_path / "ledger")
        assert validate_host_id(value) == value
        assert len(value) <= 64
        assert value.startswith("bad-host-")
        assert "not a safe host_id prefix" in caplog.text

    def test_generated_host_id_falls_back_to_unknown(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """主机名规范化后为空时使用 unknown 前缀"""
        monkeypatch.setattr(ledger_module.platform, "node", lambda: "!!!")
        value = load_or_create_host_id(tmp_path / "ledger")
        assert value.startswith("unknown-")
        assert validate_host_id(value) == value


def _test_ledger_strict___write_exact(path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


_test_ledger_strict__hash = "a" * 64


def _test_ledger_strict___event() -> LedgerEvent:
    """构造一个最小的合法账本事件"""
    return LedgerEvent(
        event=EVENT_IGNORED,
        hash=_test_ledger_strict__hash,
        rev=1,
        host="host",
        ts="2026-12-01T00:00:00Z",
        size=1,
        src="ignored.jpg",
    )


def _test_ledger_strict___sha256(text: str) -> str:
    """计算文本 SHA-256"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def ledger_paths(tmp_path: Path) -> LedgerPaths:
    """构造隔离的账本路径"""
    return LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "mirror",
        outbox_dir=tmp_path / "outbox",
        host_id="host",
        verify_segments=True,
    )


@pytest.fixture
def backend(tmp_path: Path) -> LocalBackend:
    """构造本地目标后端"""
    return LocalBackend(tmp_path / "nas")


@pytest.fixture
def store(tmp_path: Path) -> LedgerStore:
    """构造临时账本缓存"""
    return LedgerStore(tmp_path / "cache.db")


def _write_segment(
    backend: LocalBackend,
    content: str,
    *,
    checksum: str | None = None,
    relative: str = "host/seg.jsonl",
) -> None:
    """写入远端段和可选的校验边车"""
    path = backend.root / "ledger" / relative  # type: ignore[operator]
    path.parent.mkdir(parents=True, exist_ok=True)
    _test_ledger_strict___write_exact(path, content)
    if checksum is not None:
        _test_ledger_strict___write_exact(
            path.with_name(path.name + ".sha256"), checksum + "\n"
        )


def test_strict_pull_applies_verified_segment(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """校验通过后应用远端段"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    applied = client.pull(strict=True, read_only=True)

    assert applied == 1
    assert store.get_photo(_test_ledger_strict__hash) is not None
    assert (ledger_paths.local_root / "host" / "seg.jsonl").is_file()


def test_strict_pull_missing_remote_root_is_empty(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端根和本地镜像都为空时按空账本处理，且不创建远端目录"""
    client = LedgerClient(backend, ledger_paths, store)

    assert client.pull(strict=True, read_only=True) == 0
    assert not (backend.root / "ledger").exists()  # type: ignore[operator]


def test_strict_pull_missing_remote_root_with_local_mirror(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端根缺失但本地有段时拒绝给出结论"""
    local_segment = ledger_paths.local_root / "host" / "seg.jsonl"
    local_segment.parent.mkdir(parents=True)
    _test_ledger_strict___write_exact(
        local_segment, _test_ledger_strict___event().to_json() + "\n"
    )
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="missing"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_empty_remote_with_local_mirror(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """远端账本为空但本地有段时拒绝给出结论"""
    (backend.root / "ledger").mkdir(parents=True)  # type: ignore[operator]
    local_segment = ledger_paths.local_root / "host" / "seg.jsonl"
    local_segment.parent.mkdir(parents=True)
    _test_ledger_strict___write_exact(
        local_segment, _test_ledger_strict___event().to_json() + "\n"
    )
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="empty"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_rejects_bad_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """校验边车不一致时失败"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum="b" * 64)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="checksum"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_rejects_missing_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """启用段校验但缺少边车时失败"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="checksum"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_ignores_disabled_segment_checksum(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """严格模式忽略 verify_segments=false：缺少边车仍然失败并告警"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content)
    paths = LedgerPaths(
        remote_root=ledger_paths.remote_root,
        local_root=ledger_paths.local_root,
        outbox_dir=ledger_paths.outbox_dir,
        host_id=ledger_paths.host_id,
        verify_segments=False,
    )
    client = LedgerClient(backend, paths, store)

    with caplog.at_level("WARNING"):
        with pytest.raises(LedgerPullError, match="checksum"):
            client.pull(strict=True, read_only=True)
    assert "ignored in strict mode" in caplog.text
    assert store.count() == 0


def test_strict_pull_checksum_succeeds_when_config_disabled(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """严格模式在 verify_segments=false 时仍按有效边车校验通过"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    paths = LedgerPaths(
        remote_root=ledger_paths.remote_root,
        local_root=ledger_paths.local_root,
        outbox_dir=ledger_paths.outbox_dir,
        host_id=ledger_paths.host_id,
        verify_segments=False,
    )
    client = LedgerClient(backend, paths, store)

    assert client.pull(strict=True, read_only=True) == 1
    assert store.get_photo(_test_ledger_strict__hash) is not None


def test_strict_pull_rejects_invalid_json(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """严格模式遇到无效 JSON 行时失败"""
    content = "not-json\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="invalid"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_read_error(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读取远端段失败时抛出 LedgerPullError"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    client = LedgerClient(backend, ledger_paths, store)
    monkeypatch.setattr(
        backend,
        "read_text",
        lambda _path: (_ for _ in ()).throw(OSError("down")),
    )

    with pytest.raises(LedgerPullError, match="read"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_list_error(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """列举远端段失败时抛出 LedgerPullError"""
    (backend.root / "ledger").mkdir(parents=True)  # type: ignore[operator]
    client = LedgerClient(backend, ledger_paths, store)
    monkeypatch.setattr(
        backend,
        "list_files",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("down")),
    )

    with pytest.raises(LedgerPullError, match="list"):
        client.pull(strict=True, read_only=True)


def test_strict_pull_can_create_remote_root(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """非只读严格拉取允许确保远端根存在"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    client = LedgerClient(backend, ledger_paths, store)

    assert client.pull(strict=True, read_only=False) == 1


def test_strict_pull_rejects_local_extra_segment(
    ledger_paths: LedgerPaths,
    backend: LocalBackend,
    store: LedgerStore,
) -> None:
    """本地镜像存在远端没有的段时拒绝给出结论"""
    content = _test_ledger_strict___event().to_json() + "\n"
    _write_segment(backend, content, checksum=_test_ledger_strict___sha256(content))
    extra = ledger_paths.local_root / "host" / "extra.jsonl"
    extra.parent.mkdir(parents=True)
    _test_ledger_strict___write_exact(extra, content)
    client = LedgerClient(backend, ledger_paths, store)

    with pytest.raises(LedgerPullError, match="not present"):
        client.pull(strict=True, read_only=True)
