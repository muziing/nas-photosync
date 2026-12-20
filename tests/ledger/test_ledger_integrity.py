"""
账本完整性与 outbox 原子性测试

覆盖 outbox 原子写与崩溃清理、flush_outbox 严格整段校验、普通/严格拉取的
边车与本地镜像摘要校验、侧车写入以及主机目录写入隔离。
"""

from __future__ import annotations

import hashlib
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import nas_photosync.ledger.client as ledger_module
from nas_photosync.core.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso
from nas_photosync.ledger.client import (
    LedgerClient,
    LedgerPathError,
    LedgerPaths,
    LedgerPushError,
)
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.target.local import LocalBackend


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
        exif_time="2026-12-01T17:12:30",
        tz="Asia/Shanghai",
        taken_at="2026-12-01T09:12:30Z",
        time_source="exif",
    )


def _content(value: str = "a") -> str:
    """返回合法单事件 JSONL 文本"""
    return _event(value).to_json() + "\n"


def _write_exact(path: Path, text: str) -> None:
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
        _write_exact(path, content)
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
            '"name":"../evil.JPG","tz":"UTC",'
            '"taken_at":"2026-12-01T00:00:00Z","time_source":"exif"}\n'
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
        _write_exact(segment, _content("a"))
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
        _write_exact(outside, _content("outside"))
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
        _write_exact(host_outbox, "not a dir")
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
        _write_exact(segment, _content("a"))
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
        _write_exact(segment, content)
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
        _write_exact(segment, content)
        sidecar = segment.with_name(segment.name + ".sha256")
        try:
            _write_exact(sidecar, "b" * 64 + "\n")
            with caplog.at_level("ERROR"):
                assert client._apply_local_mirror() == 0
            assert store.count() == 0
            assert "sidecar expected" in caplog.text

            _write_exact(sidecar, "invalid\n")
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
        _write_exact(segment, content)
        _write_exact(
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
        _write_exact(segment, content)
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
        _write_exact(segment, content)
        outside = tmp_path / "outside.sha256"
        _write_exact(outside, _sha256_text(content) + "\n")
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
        _write_exact(local, content)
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
        _write_exact(local, crlf_content)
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
        _write_exact(local, content)
        _write_exact(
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
        _write_exact(local, content)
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
        _write_exact(local, _content("old"))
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
        _write_exact(local, _content("old"))
        _write_exact(local.with_name(local.name + ".sha256"), "c" * 64 + "\n")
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
        _write_exact(local, remote_content)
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
        _write_exact(local, content)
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
        _write_exact(outbox, _content("a"))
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
        _write_exact(segment, _content("a"))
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
        _write_exact(path, _content("a"))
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
        _write_exact(segment, _content("a"))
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
            _write_exact(path, "0123456789")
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
