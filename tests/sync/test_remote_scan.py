"""
无远端 shell 客户端扫描测试

覆盖过滤、单次下载哈希、媒体元数据解析、404 跳过、错误中止与临时文件清理。
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nas_photosync.media.exif import PhotoExif
from nas_photosync.sync import remote_scan
from nas_photosync.sync.remote_scan import (
    _create_temp_path,
    _hash_local_file,
    filter_candidates,
    scan_remote_media,
)
from nas_photosync.target import (
    RemoteFile,
    TargetCapabilities,
    TargetNotFoundError,
    TargetUnavailableError,
)
from nas_photosync.target.local import LocalBackend


class NoShellLocalBackend(LocalBackend):
    """声明无远端 shell 的本地后端，用于覆盖客户端扫描流程"""

    def __init__(self, root: str | Path) -> None:
        """初始化并记录下载调用"""
        super().__init__(root)
        self.download_calls: list[str] = []

    @property
    def capabilities(self) -> TargetCapabilities:
        """声明无远端 shell 能力"""
        return TargetCapabilities(remote_shell=False)

    def download_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        max_bytes: int | None = None,
    ) -> int:
        """记录下载路径后委托本地复制"""
        self.download_calls.append(remote_path)
        return super().download_file(remote_path, local_path, max_bytes=max_bytes)


def _sha256(data: bytes) -> str:
    """计算测试内容 SHA-256"""
    return hashlib.sha256(data).hexdigest()


class TestFilterCandidates:
    """候选过滤规则测试"""

    def test_filters_extensions_since_and_size(self) -> None:
        """扩展名、mtime 与大小过滤与 hash_files 语义一致"""
        files = [
            RemoteFile("a.JPG", 100, 200.0),
            RemoteFile("b.mp4", 2000, 100.0),
            RemoteFile("c.jpg", 300, None),
            RemoteFile("d.txt", 1, 50.0),
            RemoteFile("e.jpg", 100, 100.0),
            RemoteFile("f.jpg", 900, 200.0),
        ]
        filtered = filter_candidates(
            files,
            extensions={".jpg"},
            since=150.0,
            max_size=500,
        )
        assert [item.path for item in filtered] == ["a.JPG", "c.jpg"]

    def test_no_filters_sorts_paths(self) -> None:
        """无过滤时按路径排序"""
        files = [RemoteFile("z.jpg", 1), RemoteFile("a.jpg", 2)]
        assert [item.path for item in filter_candidates(files)] == ["a.jpg", "z.jpg"]


class TestHelpers:
    """扫描辅助函数测试"""

    def test_create_temp_path_preserves_suffix(self, tmp_path, monkeypatch) -> None:
        """临时文件保留原扩展名且创建成功"""
        import tempfile

        original = tempfile.mkstemp
        monkeypatch.setattr(
            remote_scan.tempfile,
            "mkstemp",
            lambda **kwargs: original(dir=tmp_path, **kwargs),
        )
        path = _create_temp_path("2026-12/a.JPG")
        assert path.suffix == ".JPG"
        assert path.exists()
        path.unlink()

    def test_hash_local_file(self, tmp_path) -> None:
        """流式哈希返回摘要与字节数"""
        path = tmp_path / "a.bin"
        path.write_bytes(b"hello")
        assert _hash_local_file(path) == (_sha256(b"hello"), 5)


class TestScanMedia:
    """客户端扫描元数据与错误处理"""

    def test_scan_metadata_dispatch_with_fixtures(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        make_heif,
        make_mp4,
        make_ts,
    ) -> None:
        """JPG/HEIF/MP4/MTS 分别解析元数据并回退 mtime"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        jpg = photos / "a.jpg"
        jpg.write_bytes(b"jpeg-bytes")
        make_heif(photos / "b.heic")
        created = datetime(2026, 12, 1, 9, 12, 30, tzinfo=UTC)
        make_mp4(photos / "c.mp4", created)
        mts = make_ts(photos / "d.mts")
        timestamp = 1764540000.0
        import os

        os.utime(mts, (timestamp, timestamp))

        monkeypatch.setattr(
            remote_scan.exif,
            "read_photo_exif",
            lambda path: (
                PhotoExif(
                    datetime_original=datetime(2026, 12, 1, 17, 12, 30),
                    gps_latitude=39.9,
                    gps_longitude=116.4,
                )
                if path.suffix.lower() == ".jpg"
                else PhotoExif()
            ),
        )

        backend = NoShellLocalBackend(tmp_path / "nas")
        result = scan_remote_media(
            backend,
            "/photos",
            "Asia/Shanghai",
            metadata_predicate=lambda _path: True,
        )

        assert set(result.hashes) == {"a.jpg", "b.heic", "c.mp4", "d.mts"}
        assert result.hashes["a.jpg"] == _sha256(jpg.read_bytes())
        by_path = {item.relative: item for item in result.metadata}
        assert by_path["a.jpg"].capture_local == datetime(2026, 12, 1, 17, 12, 30)
        assert by_path["a.jpg"].time_source == "exif"
        assert by_path["a.jpg"].latitude == 39.9
        assert by_path["a.jpg"].longitude == 116.4
        assert by_path["a.jpg"].kind == "photo"

        assert by_path["b.heic"].capture_local == datetime(2026, 12, 1, 17, 12, 30)
        assert by_path["b.heic"].time_source == "exif"

        assert by_path["c.mp4"].capture_utc == created
        assert by_path["c.mp4"].time_source == "container"
        assert by_path["c.mp4"].kind == "video"

        assert by_path["d.mts"].capture_local is None
        assert by_path["d.mts"].capture_utc is None
        assert by_path["d.mts"].modification_time == timestamp
        assert by_path["d.mts"].time_source == "mtime"
        assert len(backend.download_calls) == 4

    def test_predicate_limits_metadata_but_hashes_all(self, tmp_path: Path) -> None:
        """predicate 只解析选定文件，但所有候选都计算哈希"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")
        (photos / "b.jpg").write_bytes(b"b")
        backend = NoShellLocalBackend(tmp_path / "nas")
        result = scan_remote_media(
            backend,
            "/photos",
            "Asia/Shanghai",
            metadata_predicate=lambda path: path == "b.jpg",
        )
        assert set(result.hashes) == {"a.jpg", "b.jpg"}
        assert [item.relative for item in result.metadata] == ["b.jpg"]

    def test_no_metadata_predicate_only_hashes(self, tmp_path: Path) -> None:
        """未提供 metadata_predicate 时只计算哈希"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")
        backend = NoShellLocalBackend(tmp_path / "nas")
        result = scan_remote_media(backend, "/photos", "Asia/Shanghai")
        assert result.hashes == {"a.jpg": _sha256(b"a")}
        assert result.metadata == []

    def test_filters_skip_downloads(self, tmp_path: Path) -> None:
        """被过滤条件排除的文件完全不会下载"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")
        (photos / "b.mp4").write_bytes(b"b")
        backend = NoShellLocalBackend(tmp_path / "nas")
        result = scan_remote_media(
            backend,
            "/photos",
            "Asia/Shanghai",
            extensions={".jpg"},
            max_size=10,
        )
        assert result.hashes == {"a.jpg": _sha256(b"a")}
        assert backend.download_calls == ["/photos/a.jpg"]

    def test_404_skips_file_and_removes_temp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """列举后消失的文件跳过，临时文件仍被删除"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")
        (photos / "b.jpg").write_bytes(b"b")
        created: list[Path] = []
        original_create = remote_scan._create_temp_path

        def tracked_create(relative: str) -> Path:
            """记录创建的临时路径"""
            path = original_create(relative)
            created.append(path)
            return path

        monkeypatch.setattr(remote_scan, "_create_temp_path", tracked_create)

        class MissingBackend(NoShellLocalBackend):
            """对 b.jpg 抛出 404 的后端"""

            def download_file(self, remote_path: str, local_path: Path) -> int:
                """模拟 b.jpg 在列举后消失"""
                if remote_path.endswith("b.jpg"):
                    raise TargetNotFoundError("gone")
                return super().download_file(remote_path, local_path)

        backend = MissingBackend(tmp_path / "nas")
        result = scan_remote_media(
            backend,
            "/photos",
            "Asia/Shanghai",
            metadata_predicate=lambda _path: True,
        )
        assert set(result.hashes) == {"a.jpg"}
        assert len(created) == 2
        assert all(not path.exists() for path in created)

    def test_error_aborts_and_cleans_temp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """下载错误立即中止并清理临时文件"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")
        created: list[Path] = []
        original_create = remote_scan._create_temp_path

        def tracked_create(relative: str) -> Path:
            """记录创建的临时路径"""
            path = original_create(relative)
            created.append(path)
            return path

        monkeypatch.setattr(remote_scan, "_create_temp_path", tracked_create)

        class FailingBackend(NoShellLocalBackend):
            """下载时抛出不可用错误的后端"""

            def download_file(self, remote_path: str, local_path: Path) -> int:
                """写入部分内容后抛出网络错误"""
                Path(local_path).write_bytes(b"partial")
                raise TargetUnavailableError("network down")

        backend = FailingBackend(tmp_path / "nas")
        with pytest.raises(TargetUnavailableError, match="network down"):
            scan_remote_media(backend, "/photos", "Asia/Shanghai")
        assert len(created) == 1
        assert not created[0].exists()

    def test_metadata_exception_falls_back_to_mtime(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """解析器抛出异常时记录 warning 并回退 mtime"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")

        def fail_parse(_path: Path):
            """模拟解析器意外异常"""
            raise RuntimeError("bad exif")

        monkeypatch.setattr(remote_scan.exif, "read_photo_exif", fail_parse)
        backend = NoShellLocalBackend(tmp_path / "nas")
        result = scan_remote_media(
            backend,
            "/photos",
            "Asia/Shanghai",
            metadata_predicate=lambda _path: True,
        )
        record = result.metadata[0]
        assert record.capture_local is None
        assert record.time_source == "mtime"

    def test_size_mismatch_logs_and_temp_cleanup_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """远端大小与下载统计不一致时告警，清理失败不掩盖成功"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"hello")

        class SizeMismatchBackend(NoShellLocalBackend):
            """返回错误远端大小与写入计数的后端"""

            def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
                """把远端大小改成与内容不同的值"""
                return [RemoteFile("a.jpg", 999, 100.0)]

            def download_file(self, remote_path: str, local_path: Path) -> int:
                """写入正确内容但返回错误计数"""
                super().download_file(remote_path, local_path)
                return 1

        original_unlink = Path.unlink

        def fail_temp_unlink(self: Path, missing_ok: bool = False) -> None:
            """仅让扫描临时文件删除失败"""
            if self.name.startswith("nas-photosync-remote-"):
                raise OSError("cannot unlink")
            original_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(Path, "unlink", fail_temp_unlink)
        backend = SizeMismatchBackend(tmp_path / "nas")
        with caplog.at_level(logging.WARNING):
            result = scan_remote_media(backend, "/photos", "Asia/Shanghai")
        assert result.hashes["a.jpg"] == _sha256(b"hello")
        assert "byte count mismatch" in caplog.text
        assert "Remote size mismatch" in caplog.text


class TestRemoteScanDownloadLimits:
    """远端扫描下载大小硬上限"""

    def test_listed_size_over_limit_fails_before_download(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"a")

        class ListedLargeBackend(NoShellLocalBackend):
            """服务端自报大小超过上限的后端"""

            def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
                """返回超过硬上限的列表大小"""
                return [RemoteFile("a.jpg", 10, 100.0)]

        backend = ListedLargeBackend(tmp_path / "nas")
        with caplog.at_level(logging.ERROR):
            with pytest.raises(TargetUnavailableError, match="download size limit"):
                scan_remote_media(
                    backend,
                    "/photos",
                    "Asia/Shanghai",
                    max_download_bytes=4,
                )
        assert backend.download_calls == []
        assert "listed size" in caplog.text

    def test_actual_bytes_limit_without_backend_support(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """伪造小自报大小且后端不支持 max_bytes 时按实际文件字节拒绝"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"0123456789")

        class LyingBackend(NoShellLocalBackend):
            """自报 1 字节但实际写入 10 字节的旧契约后端"""

            def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
                """自报大小远小于实际内容"""
                return [RemoteFile("a.jpg", 1, 100.0)]

            def download_file(self, remote_path: str, local_path: Path) -> int:
                """不支持 max_bytes 参数并写入超限内容"""
                Path(local_path).write_bytes(b"0123456789")
                return 1

        backend = LyingBackend(tmp_path / "nas")
        with caplog.at_level(logging.ERROR):
            with pytest.raises(TargetUnavailableError, match="size limit"):
                scan_remote_media(
                    backend,
                    "/photos",
                    "Asia/Shanghai",
                    max_download_bytes=4,
                )
        assert "exceeded download size limit" in caplog.text
        assert not list(Path(tmp_path).glob("nas-photosync-remote-*"))

    def test_backend_honors_limit_and_hash_limit_guard(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """支持 max_bytes 的后端提前失败；哈希辅助函数也独立检查预算"""
        photos = tmp_path / "nas" / "photos"
        photos.mkdir(parents=True)
        (photos / "a.jpg").write_bytes(b"0123456789")

        class SmallListedBackend(NoShellLocalBackend):
            """列表大小很小但实际内容超过上限的后端"""

            def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
                """上报 1 字节，让实际下载触发后端硬上限"""
                return [RemoteFile("a.jpg", 1, 100.0)]

        backend = SmallListedBackend(tmp_path / "nas")
        with caplog.at_level(logging.ERROR):
            with pytest.raises(TargetUnavailableError, match="size limit"):
                scan_remote_media(
                    backend,
                    "/photos",
                    "Asia/Shanghai",
                    max_download_bytes=4,
                )
        assert "Failed to download remote file" in caplog.text

        small = tmp_path / "small.bin"
        small.write_bytes(b"0123456789")
        with pytest.raises(TargetUnavailableError, match="exceeded size limit"):
            _hash_local_file(small, max_bytes=4)

        def broken_signature(*args, **kwargs):
            """模拟无法自省签名"""
            raise ValueError("no signature")

        monkeypatch.setattr(remote_scan.inspect, "signature", broken_signature)
        assert remote_scan._accepts_max_bytes(backend) is False


def test_local_download_midstream_limit_after_fstat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地源 fstat 报告偏小但实际读取超限时在流式复制阶段拒绝"""
    import types

    import nas_photosync.target.local as local_module

    source_root = tmp_path / "nas"
    (source_root / "photos").mkdir(parents=True)
    (source_root / "photos" / "a.jpg").write_bytes(b"0123456789")
    destination = tmp_path / "out.bin"
    real_fstat = local_module.os.fstat

    def fake_fstat(fd: int):
        """让 st_size 看起来很小，触发复制循环内的上限检查"""
        info = real_fstat(fd)
        return types.SimpleNamespace(
            st_mode=info.st_mode,
            st_ino=info.st_ino,
            st_dev=info.st_dev,
            st_uid=getattr(info, "st_uid", 0),
            st_size=1,
        )

    monkeypatch.setattr(local_module.os, "fstat", fake_fstat)
    backend = LocalBackend(source_root)
    with pytest.raises(TargetUnavailableError, match="exceeded size limit"):
        backend.download_file("/photos/a.jpg", destination, max_bytes=4)


def test_heif_without_metadata_falls_back_to_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_heif
) -> None:
    """HEIF 无可用内嵌 EXIF 时记录 mtime 来源"""
    photos = tmp_path / "nas" / "photos"
    photos.mkdir(parents=True)
    make_heif(photos / "a.heic")
    monkeypatch.setattr(remote_scan.metadata, "read_media_info", lambda _path: None)
    backend = NoShellLocalBackend(tmp_path / "nas")
    result = scan_remote_media(
        backend,
        "/photos",
        "Asia/Shanghai",
        metadata_predicate=lambda _path: True,
    )
    record = result.metadata[0]
    assert record.capture_local is None
    assert record.time_source == "mtime"
