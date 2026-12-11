"""
账本客户端边缘分支测试
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from snapsync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_UPLOADED,
    LedgerEvent,
    utc_now_iso,
)
from snapsync.ledger.client import (
    LedgerClient,
    LedgerPaths,
    load_or_create_host_id,
)
from snapsync.remote import LocalBackend
from snapsync.storage.ledger_store import LedgerStore
from snapsync.sync.import_nas import (
    _parse_exif_datetime,
    _parse_file_modify_date,
    import_from_nas,
)


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(value: str, *, rev: int = 1) -> LedgerEvent:
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=h(value),
        rev=rev,
        host="host-1",
        ts=utc_now_iso(),
        name=f"{value}.JPG",
        size=100,
        src=f"{value}.JPG",
        exif_time="2026-12-01T17:12:30",
        tz="Asia/Shanghai",
        taken_at="2026-12-01T09:12:30Z",
        time_source="exif",
    )


def build_client(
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
        _, _, store, client = build_client(tmp_path)
        assert client.append([]) == []
        store.close()

    def test_append_without_checksum_sidecar(self, tmp_path):
        """verify_segments=False 时不写 .sha256"""
        backend, _, store, client = build_client(tmp_path, verify_segments=False)
        client.append([make_event("a")])

        files = backend.list_files("/ledger", suffix=".jsonl")
        assert len(files) == 1
        assert backend.list_files("/ledger", suffix=".sha256") == []
        store.close()

    def test_append_then_pull_skips_seen_segment(self, tmp_path):
        """已处理的远端段不会重复应用"""
        _, _, store, client = build_client(tmp_path)
        client.append([make_event("a")])

        assert client.pull() == 0
        store.close()

    def test_local_mirror_seen_segment_is_skipped(self, tmp_path):
        """本地镜像中已记录的段不会重复回放"""
        _, paths, store, client = build_client(tmp_path)
        mirror = paths.local_root / "host-1" / "segment.jsonl"
        mirror.parent.mkdir(parents=True)
        mirror.write_text(make_event("a").to_json() + "\n", encoding="utf-8")
        store.record_segment("host-1/segment.jsonl", mirror.stat().st_size)

        assert client._apply_local_mirror() == 0
        store.close()

    def test_pull_uses_existing_local_file(self, tmp_path, monkeypatch):
        """远端段已存在于本地时直接应用本地文件"""
        backend, paths, store, client = build_client(tmp_path)
        event = make_event("a")
        backend.ensure_dir("/ledger/host-1")
        backend.write_text_atomic(
            "/ledger/host-1/segment.jsonl", event.to_json() + "\n"
        )
        local = paths.local_root / "host-1" / "segment.jsonl"
        local.parent.mkdir(parents=True)
        local.write_text(event.to_json() + "\n", encoding="utf-8")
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
        (tmp_path / "nas" / "ledger" / "host-1" / "segment.jsonl").write_text(
            "x\n", encoding="utf-8"
        )

        assert client.pull() == 0
        store.close()

    def test_verify_segment_disabled(self, tmp_path):
        """关闭校验时直接信任远端内容"""
        _, paths, store, client = build_client(tmp_path, verify_segments=False)
        assert client._verify_remote_segment("/ledger/x.jsonl", "content") is True
        store.close()

    def test_verify_segment_missing_sidecar(self, tmp_path):
        """缺少校验文件时返回 False"""
        _, _, store, client = build_client(tmp_path)
        assert (
            client._verify_remote_segment("/ledger/missing.jsonl", "content") is False
        )
        store.close()

    def test_flush_outbox_without_host_dir(self, tmp_path):
        """outbox 主机目录不存在时返回 0"""
        _, _, store, client = build_client(tmp_path)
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
        outbox.write_text(make_event("a").to_json() + "\n", encoding="utf-8")

        assert client.flush_outbox() == 0
        assert outbox.exists()
        store.close()


class TestParseHelpers:
    """迁移时间解析边界"""

    def test_parse_exif_datetime_invalid(self):
        assert _parse_exif_datetime("not-a-date") is None

    def test_parse_file_modify_date_invalid(self):
        assert _parse_file_modify_date("not-a-date") is None


class TestHostIdEdge:
    """主机 ID 文件边界"""

    def test_empty_host_id_file_is_regenerated(self, tmp_path):
        """host_id 文件为空时生成新值"""
        host_file = tmp_path / "host_id"
        host_file.write_text("\n", encoding="utf-8")

        value = load_or_create_host_id(tmp_path / "ledger")

        assert value
        assert host_file.read_text(encoding="utf-8").strip() == value


class TestImportEdges:
    """NAS 迁移边界测试"""

    def test_import_handles_missing_dates_and_existing_states(self, tmp_path):
        """缺失日期回退 mtime，已有状态按规则递增 rev"""
        hashes = {"a.JPG": h("a"), "b.JPG": h("b"), "c.JPG": h("c")}
        exif = [
            {"SourceFile": "", "DateTimeOriginal": "2026:12:01 17:12:30"},
            {
                "SourceFile": "/photos/a.JPG",
                "FileModifyDate": "2026:12:01 17:12:30+08:00",
                "FileSize": 100,
            },
            {"SourceFile": "/photos/b.JPG", "FileSize": 200},
        ]
        backend = LocalBackend(tmp_path / "nas")
        backend.hash_files = lambda _root: dict(hashes)  # type: ignore[method-assign]
        backend.run_shell = lambda _cmd, timeout=60: json.dumps(exif)  # type: ignore[method-assign]

        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)

        # 预置 processed（同 rev 回放）与 forgotten（rev + 1）
        store.apply_events(
            [
                make_event("a", rev=2),
                LedgerEvent(
                    event=EVENT_FORGOTTEN,
                    hash=h("c"),
                    rev=1,
                    host="host-1",
                    ts=utc_now_iso(),
                ),
            ]
        )

        stats = import_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
        )

        assert stats["hashes"] == 3
        assert stats["events"] == 3
        assert store.get_photo(h("a"))["rev"] == 2  # type: ignore[index]
        assert store.get_photo(h("c"))["rev"] == 2  # type: ignore[index]
        # 没有 EXIF 时间的事件 exif_time 为空
        assert store.get_photo(h("b"))["exif_time"] is None  # type: ignore[index]
        store.close()
