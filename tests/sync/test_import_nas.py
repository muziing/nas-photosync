"""
NAS 已有照片导入测试

覆盖 adopted 事件生成、EXIF/文件时间解析、缺失日期回退和已有状态合并。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_UPLOADED,
    MAX_REV,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.ledger.client import LedgerClient, LedgerPaths
from nas_photosync.media.renamer import original_filename
from nas_photosync.storage.ledger_store import LedgerStore
from nas_photosync.sync.import_nas import (
    _parse_exif_datetime,
    _parse_file_modify_date,
    adopt_unknown_from_nas,
    import_from_nas,
    scan_and_adopt_unknown,
)
from nas_photosync.target import TargetCapabilities
from nas_photosync.target.local import LocalBackend


def h(value: str) -> str:
    """构造确定性的 SHA-256 测试值"""
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(value: str, *, rev: int = 1) -> LedgerEvent:
    """构造一条已上传事件"""
    return LedgerEvent(
        event=EVENT_UPLOADED,
        hash=h(value),
        rev=rev,
        host="host-1",
        ts=utc_now_iso(),
        name=f"{value}.JPG",
        size=100,
        src=f"{value}.JPG",
        captured_local="2026-12-01T17:12:30",
        captured_at_utc="2026-12-01T09:12:30Z",
        utc_offset_minutes=480,
        time_source="exif",
        offset_source="exif_offset",
    )


class FakeNASBackend(LocalBackend):
    """提供固定哈希和 exiftool 输出的测试后端"""

    def __init__(self, root: str | Path, hashes: dict[str, str], exif: list[dict]):
        super().__init__(root)
        self._hashes = hashes
        self._exif = exif

    def hash_files(self, remote_dir: str) -> dict[str, str]:
        return dict(self._hashes)

    def run_exiftool(self, photo_root: str, timeout: int = 60) -> str:
        del photo_root, timeout
        return json.dumps(self._exif)


class TestMigrationHelpers:
    """迁移辅助函数测试"""

    def test_original_filename(self):
        assert original_filename("20261121_152740_000_DSC_0100.JPG") == "DSC_0100.JPG"
        assert (
            original_filename("20261121_152740_000_001_DSC_0100.JPG") == "DSC_0100.JPG"
        )

    def test_parse_exif_datetime(self):
        assert _parse_exif_datetime("2026:12:01 17:12:30") is not None
        assert _parse_exif_datetime("2026-12-01 17:12:30") is not None
        assert _parse_exif_datetime(None) is None

    def test_parse_file_modify_date(self):
        assert _parse_file_modify_date("2026:12:01 17:12:30+08:00") is not None
        assert _parse_file_modify_date("2026:12:01 17:12:30") is not None


class TestParseHelpers:
    """迁移时间解析边界"""

    def test_parse_exif_datetime_invalid(self):
        assert _parse_exif_datetime("not-a-date") is None

    def test_parse_file_modify_date_invalid(self):
        assert _parse_file_modify_date("not-a-date") is None


class TestPhotoRootValidation:
    """导入入口照片根目录校验"""

    @staticmethod
    def _client_and_store(tmp_path: Path) -> tuple[LedgerStore, LedgerClient]:
        """构造最小账本客户端与缓存"""
        backend = LocalBackend(tmp_path / "nas")
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )
        store = LedgerStore(tmp_path / "cache.db")
        return store, LedgerClient(backend, paths, store)

    @pytest.mark.parametrize(
        "photo_root",
        [
            "",
            "-photos",
            "relative/photos",
            "/photos\nrm -rf /",
            "/photos\x00evil",
            "/photos\x1b",
            "/photos\udcff",
        ],
    )
    def test_import_rejects_unsafe_photo_root(self, tmp_path, photo_root):
        """相对、- 开头、控制字符/代理项路径在扫描前拒绝"""
        store, client = self._client_and_store(tmp_path)
        backend = client.backend
        with pytest.raises(ValueError):
            import_from_nas(
                backend,
                client,
                store,
                photo_root,
                "Asia/Shanghai",
                "host-1",
            )
        store.close()

    def test_scan_and_adopt_rejects_unsafe_photo_root(self, tmp_path):
        """streaming 采纳入口同样校验照片根目录"""
        store, client = self._client_and_store(tmp_path)
        with pytest.raises(ValueError):
            scan_and_adopt_unknown(
                client.backend,
                client,
                store,
                "-photos",
                "Asia/Shanghai",
                "host-1",
                known_names=set(),
            )
        store.close()

    def test_adopt_unknown_rejects_unsafe_photo_root(self, tmp_path):
        """远端 shell 未知路径采纳入口同样校验照片根目录"""
        store, client = self._client_and_store(tmp_path)
        with pytest.raises(ValueError):
            adopt_unknown_from_nas(
                client.backend,
                client,
                store,
                "-photos",
                "Asia/Shanghai",
                "host-1",
                unknown_hashes={"a.JPG": h("a")},
                scanned_hashes={"a.JPG": h("a")},
            )
        store.close()


class TestImportFromNas:
    """从 NAS 导入测试"""

    def test_import_creates_adopted_events(self, tmp_path):
        backend_root = tmp_path / "nas"
        hashes = {"a.JPG": h("a"), "b.JPG": h("b")}
        exif = [
            {
                "SourceFile": "/photos/a.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "GPSLatitude": 39.9,
                "GPSLongitude": 116.4,
                "FileSize": 100,
            },
            {
                "SourceFile": "/photos/b.JPG",
                "DateTimeOriginal": "2026:12:02 08:00:00",
                "FileSize": 200,
            },
        ]
        backend = FakeNASBackend(backend_root, hashes, exif)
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

        stats = import_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
        )

        assert stats["hashes"] == 2
        assert stats["events"] == 2
        assert len(store.processed_hashes()) == 2
        photo = store.get_photo(h("a"))
        assert photo is not None
        assert photo["utc_offset_minutes"] == 480
        assert photo["captured_at_utc"] == "2026-12-01T09:12:30Z"
        assert photo["present"] == 1
        store.close()

    def test_import_keeps_relative_paths_and_skips_temp_exif(self, tmp_path):
        """导入保留月份相对路径，并忽略 .temp 下的 EXIF 条目"""
        hashes = {"2026-12/a.JPG": h("a")}
        exif = [
            {
                "SourceFile": "/photos/2026-12/a.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            },
            {
                "SourceFile": "/photos/.temp/a.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            },
        ]
        backend = FakeNASBackend(tmp_path / "nas", hashes, exif)
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)

        stats = import_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
        )

        assert stats["hashes"] == 1
        locations = store.all_locations()
        assert [item["name"] for item in locations] == ["2026-12/a.JPG"]
        assert store.get_photo(h("a"))["src_name"] == "a.JPG"  # type: ignore[index]
        store.close()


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
        backend.run_exiftool = lambda _root, timeout=60: json.dumps(exif)  # type: ignore[method-assign]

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
        # 没有 EXIF 时间的事件保留 mtime 来源与推导出的本地时间
        no_time = store.get_photo(h("b"))
        assert no_time is not None and no_time["time_source"] == "mtime"
        assert no_time["captured_local"] is not None
        store.close()

    def test_import_rejects_rev_limit(self, tmp_path):
        """已有 forgotten 且 rev 达上限时明确失败而不是构造非法事件"""
        hashes = {"a.JPG": h("a")}
        exif = [
            {
                "SourceFile": "/photos/a.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            }
        ]
        backend = FakeNASBackend(tmp_path / "nas", hashes, exif)
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, paths, store)
        store.apply_events(
            [
                LedgerEvent(
                    event=EVENT_FORGOTTEN,
                    hash=h("a"),
                    rev=MAX_REV,
                    host="host-1",
                    ts=utc_now_iso(),
                )
            ]
        )
        try:
            with pytest.raises(RevisionLimitError, match="revision limit reached"):
                import_from_nas(
                    backend,
                    client,
                    store,
                    "/photos",
                    "Asia/Shanghai",
                    "host-1",
                )
        finally:
            store.close()


@pytest.mark.skipif(sys.platform == "win32", reason="依赖 POSIX 可执行脚本")
class TestExiftoolTolerance:
    """exiftool 返回码容错测试"""

    def _backend_with_fake_exiftool(
        self,
        tmp_path: Path,
        monkeypatch,
        *,
        exit_code: int,
    ) -> tuple[LocalBackend, LedgerPaths, LedgerStore]:
        nas = tmp_path / "nas"
        nas.mkdir()
        photo = nas / "a.JPG"
        photo.write_bytes(b"photo")
        payload = json.dumps(
            [
                {
                    "SourceFile": "/nas/a.JPG",
                    "DateTimeOriginal": "2026:12:01 17:12:30",
                    "FileSize": photo.stat().st_size,
                }
            ]
        )
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        script = bin_dir / "exiftool"
        script.write_text(
            "#!/bin/sh\ncat <<'EOF'\n"
            + payload
            + "\nEOF\nexit "
            + str(exit_code)
            + "\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

        backend = LocalBackend(tmp_path)
        paths = LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )
        store = LedgerStore(tmp_path / "cache.db")
        return backend, paths, store

    def test_exiftool_exit_one_is_tolerated(self, tmp_path, monkeypatch):
        """部分文件有轻微错误导致 exiftool 返回 1 时仍完成导入"""
        backend, paths, store = self._backend_with_fake_exiftool(
            tmp_path, monkeypatch, exit_code=1
        )
        client = LedgerClient(backend, paths, store)

        stats = import_from_nas(
            backend,
            client,
            store,
            "/nas",
            "Asia/Shanghai",
            "host-1",
        )

        assert stats["events"] == 1
        assert store.status_counts()["processed"] == 1
        store.close()

    def test_exiftool_exit_two_is_fatal(self, tmp_path, monkeypatch):
        """exiftool 致命错误仍抛出，由 CLI 统一转为友好失败"""
        backend, paths, store = self._backend_with_fake_exiftool(
            tmp_path, monkeypatch, exit_code=2
        )
        client = LedgerClient(backend, paths, store)

        with pytest.raises(RuntimeError):
            import_from_nas(
                backend,
                client,
                store,
                str(tmp_path / "nas"),
                "Asia/Shanghai",
                "host-1",
            )
        store.close()


def test_import_passes_audit_filters_to_hash_files():
    """带过滤条件导入时把参数传给后端"""
    from unittest.mock import MagicMock

    from nas_photosync.sync.import_nas import import_from_nas

    backend = MagicMock()
    backend.hash_files.return_value = {}
    backend.run_exiftool.return_value = "[]"
    client = MagicMock()
    client.paths.segment_max_events = 500
    store = MagicMock()

    stats = import_from_nas(
        backend,
        client,
        store,
        "/photos",
        "Asia/Shanghai",
        "host",
        extensions={".jpg"},
        since=100.0,
        max_size=1024,
    )

    backend.hash_files.assert_called_once_with(
        "/photos",
        extensions={".jpg"},
        since=100.0,
        max_size=1024,
    )
    assert stats["hashes"] == 0


class NoShellImportBackend(LocalBackend):
    """声明无远端 shell 的本地后端"""

    @property
    def capabilities(self) -> TargetCapabilities:
        """声明无远端 shell 能力"""
        return TargetCapabilities(remote_shell=False)


def test_import_without_remote_shell_uses_client_scan(tmp_path, make_heif):
    """无远端 shell 时通过客户端下载解析并生成 adopted 事件"""
    photos = tmp_path / "nas" / "photos"
    photos.mkdir(parents=True)
    make_heif(photos / "a.heic")
    backend = NoShellImportBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
        verify_segments=False,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)

    stats = import_from_nas(
        backend,
        client,
        store,
        "/photos",
        "Asia/Shanghai",
        "host-1",
    )

    assert stats == {"hashes": 1, "events": 1, "segments": 1}
    location = store.all_locations()[0]
    assert location["name"] == "a.heic"
    photo = store.get_photo(location["hash"])
    assert photo is not None
    assert photo["captured_local"] == "2026-12-01T17:12:30"
    assert photo["time_source"] == "exif"
    store.close()


def test_scan_and_adopt_unknown_only_adopts_unknown(tmp_path, make_heif):
    """单次扫描计算全部哈希但只为未知路径生成 adopted 事件"""
    photos = tmp_path / "nas" / "photos"
    photos.mkdir(parents=True)
    make_heif(photos / "known.heic")
    make_heif(photos / "unknown.heic")
    backend = NoShellImportBackend(tmp_path / "nas")
    paths = LedgerPaths(
        remote_root="/ledger",
        local_root=tmp_path / "local",
        outbox_dir=tmp_path / "outbox",
        host_id="host-1",
        verify_segments=False,
    )
    store = LedgerStore(tmp_path / "cache.db")
    client = LedgerClient(backend, paths, store)

    hashes, stats = scan_and_adopt_unknown(
        backend,
        client,
        store,
        "/photos",
        "Asia/Shanghai",
        "host-1",
        known_names={"known.heic"},
    )

    assert set(hashes) == {"known.heic", "unknown.heic"}
    assert stats == {"hashes": 2, "events": 1, "segments": 1}
    assert [item["name"] for item in store.all_locations()] == ["unknown.heic"]
    store.close()


class TestAdoptUnknownFromNas:
    """支持远端 shell 后端的 audit --adopt 未知路径采纳测试"""

    @staticmethod
    def _paths(tmp_path: Path) -> LedgerPaths:
        """构造最小账本路径配置"""
        return LedgerPaths(
            remote_root="/ledger",
            local_root=tmp_path / "local",
            outbox_dir=tmp_path / "outbox",
            host_id="host-1",
            verify_segments=False,
        )

    def test_adopt_unknown_only_emits_unknown_events(self, tmp_path):
        """只对未知路径生成 adopted 事件，已登记路径不重复写入"""
        known_hash = h("known")
        unknown_hash = h("unknown")
        exif = [
            {
                "SourceFile": "/photos/known.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            },
            {
                "SourceFile": "/photos/unknown.JPG",
                "DateTimeOriginal": "2026:12:02 08:00:00",
                "FileSize": 200,
            },
        ]
        backend = FakeNASBackend(tmp_path / "nas", {}, exif)
        backend.hash_files = MagicMock(  # type: ignore[method-assign]
            side_effect=AssertionError("audit adopt must not rehash")
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, self._paths(tmp_path), store)
        store.apply_events([make_event("known", rev=1)])

        stats = adopt_unknown_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
            unknown_hashes={"unknown.JPG": unknown_hash},
            scanned_hashes={
                "known.JPG": known_hash,
                "unknown.JPG": unknown_hash,
            },
        )

        assert stats == {"hashes": 2, "events": 1, "segments": 1}
        backend.hash_files.assert_not_called()
        assert store.status_counts()["total"] == 2
        assert {item["name"] for item in store.all_locations()} == {
            "known.JPG",
            "unknown.JPG",
        }
        assert store.get_photo(known_hash)["rev"] == 1  # type: ignore[index]
        photo = store.get_photo(unknown_hash)
        assert photo is not None
        assert photo["utc_offset_minutes"] == 480
        assert photo["captured_at_utc"] == "2026-12-02T00:00:00Z"
        ledger_files = list((tmp_path / "nas").rglob("*.jsonl"))
        assert len(ledger_files) == 1
        assert len(ledger_files[0].read_text(encoding="utf-8").splitlines()) == 1
        store.close()

    def test_adopt_unknown_empty_is_noop(self, tmp_path):
        """没有未知文件时不读取 exiftool、不写段，仅维持 present 更新"""
        backend = FakeNASBackend(tmp_path / "nas", {}, [])
        backend.run_exiftool = MagicMock(  # type: ignore[method-assign]
            side_effect=AssertionError("must not read exif when no unknown")
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, self._paths(tmp_path), store)
        store.apply_events([make_event("known", rev=1)])

        stats = adopt_unknown_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
            unknown_hashes={},
            scanned_hashes={"known.JPG": h("known")},
        )

        assert stats == {"hashes": 1, "events": 0, "segments": 0}
        backend.run_exiftool.assert_not_called()
        assert store.status_counts()["present"] == 1
        assert not list((tmp_path / "nas").rglob("*.jsonl"))
        store.close()

    def test_adopt_unknown_keeps_existing_hash_revision(self, tmp_path):
        """未知路径复用已存在内容哈希时按既有规则保留修订号并补位置"""
        duplicate_hash = h("dup")
        exif = [
            {
                "SourceFile": "/photos/moved.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            }
        ]
        backend = FakeNASBackend(tmp_path / "nas", {}, exif)
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, self._paths(tmp_path), store)
        store.apply_events([make_event("dup", rev=2)])

        stats = adopt_unknown_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
            unknown_hashes={"moved.JPG": duplicate_hash},
            scanned_hashes={"moved.JPG": duplicate_hash},
        )

        assert stats == {"hashes": 1, "events": 1, "segments": 1}
        assert store.get_photo(duplicate_hash)["rev"] == 2  # type: ignore[index]
        assert {item["name"] for item in store.all_locations()} == {
            "dup.JPG",
            "moved.JPG",
        }
        store.close()

    def test_adopt_unknown_metadata_failure_writes_nothing(self, tmp_path):
        """元数据 JSON 解析失败时在追加账本前抛出且不写事件"""
        backend = FakeNASBackend(tmp_path / "nas", {}, [])
        backend.run_exiftool = MagicMock(  # type: ignore[method-assign]
            return_value="not-json"
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, self._paths(tmp_path), store)

        with pytest.raises(json.JSONDecodeError):
            adopt_unknown_from_nas(
                backend,
                client,
                store,
                "/photos",
                "Asia/Shanghai",
                "host-1",
                unknown_hashes={"unknown.JPG": h("unknown")},
                scanned_hashes={"unknown.JPG": h("unknown")},
            )

        assert store.status_counts()["total"] == 0
        assert not list((tmp_path / "nas").rglob("*.jsonl"))
        store.close()

    def test_import_then_adopt_unknown_does_not_duplicate_events(self, tmp_path):
        """先全量导入再采纳新增未知文件只追加未知路径事件"""
        exif = [
            {
                "SourceFile": "/photos/a.JPG",
                "DateTimeOriginal": "2026:12:01 17:12:30",
                "FileSize": 100,
            },
            {
                "SourceFile": "/photos/b.JPG",
                "DateTimeOriginal": "2026:12:02 17:12:30",
                "FileSize": 100,
            },
            {
                "SourceFile": "/photos/c.JPG",
                "DateTimeOriginal": "2026:12:03 17:12:30",
                "FileSize": 100,
            },
        ]
        backend = FakeNASBackend(
            tmp_path / "nas",
            {"a.JPG": h("a"), "b.JPG": h("b")},
            exif,
        )
        store = LedgerStore(tmp_path / "cache.db")
        client = LedgerClient(backend, self._paths(tmp_path), store)

        import_stats = import_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
        )
        adopt_stats = adopt_unknown_from_nas(
            backend,
            client,
            store,
            "/photos",
            "Asia/Shanghai",
            "host-1",
            unknown_hashes={"c.JPG": h("c")},
            scanned_hashes={"a.JPG": h("a"), "b.JPG": h("b"), "c.JPG": h("c")},
        )

        assert import_stats == {"hashes": 2, "events": 2, "segments": 1}
        assert adopt_stats == {"hashes": 3, "events": 1, "segments": 1}
        assert store.status_counts()["total"] == 3
        ledger_files = list((tmp_path / "nas").rglob("*.jsonl"))
        lines = [
            line
            for path in ledger_files
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        assert len(lines) == 3
        events = [json.loads(line) for line in lines]
        assert sorted(event["name"] for event in events) == [
            "a.JPG",
            "b.JPG",
            "c.JPG",
        ]
        store.close()
