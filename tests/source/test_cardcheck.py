"""
相机卡内容识别边缘情况测试

覆盖文件系统异常、无效媒体头和缓存上限等防御性分支。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import nas_photosync.source.cardcheck as cardcheck
from nas_photosync.source.cardcheck import (
    _CACHE_MAX_ENTRIES,
    _VERDICT_CACHE,
    CardVerdict,
    _cache_key,
    _collect_media,
    _dcf_dirs,
    _has_unknown_files,
    _is_directory,
    _is_regular_file,
    _store_cache,
    _valid_media_header,
    clear_cache,
    inspect_card,
    is_camera_card,
)


@pytest.fixture(autouse=True)
def clean_cache():
    clear_cache()
    yield
    clear_cache()


class FakeScandir:
    """模拟 os.scandir 的上下文管理器"""

    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc_info):
        return False


class FakeEntry:
    """模拟 os.DirEntry"""

    def __init__(
        self,
        name: str,
        *,
        is_dir: bool = True,
        is_file: bool = True,
        is_dir_error: Exception | None = None,
        is_file_error: Exception | None = None,
    ):
        self.name = name
        self.path = f"/fake/{name}"
        self._is_dir = is_dir
        self._is_file = is_file
        self._is_dir_error = is_dir_error
        self._is_file_error = is_file_error

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        if self._is_dir_error is not None:
            raise self._is_dir_error
        return self._is_dir

    def is_file(self, follow_symlinks: bool = False) -> bool:
        if self._is_file_error is not None:
            raise self._is_file_error
        return self._is_file


class BrokenPath:
    """is_dir/is_file 抛出 OSError 的路径替身"""

    def is_dir(self) -> bool:
        raise OSError("stat failed")

    def is_file(self) -> bool:
        raise OSError("stat failed")

    def is_symlink(self) -> bool:
        return False


class TestPathHelpers:
    """目录与普通文件判断的异常分支"""

    def test_is_directory_returns_false_on_error(self):
        assert _is_directory(BrokenPath()) is False  # type: ignore[arg-type]

    def test_is_regular_file_returns_false_on_error(self):
        assert _is_regular_file(BrokenPath()) is False  # type: ignore[arg-type]


class TestDcfDirs:
    """DCF 目录枚举异常分支"""

    def test_entry_error_is_skipped(self, tmp_path, monkeypatch):
        bad = FakeEntry("100NZ502", is_dir_error=OSError("denied"))
        not_a_dir = FakeEntry("100NZ503", is_dir=False)
        good = FakeEntry("101NZ502")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([bad, not_a_dir, good]),
        )

        assert _dcf_dirs(tmp_path) == [Path("/fake/101NZ502")]

    def test_scan_error_returns_empty(self, tmp_path, monkeypatch):
        def broken(_path):
            raise OSError("denied")

        monkeypatch.setattr(cardcheck.os, "scandir", broken)
        assert _dcf_dirs(tmp_path) == []


class TestCollectMedia:
    """媒体收集异常分支"""

    def test_entry_error_is_skipped(self, tmp_path, monkeypatch):
        bad = FakeEntry("bad.JPG", is_file_error=OSError("denied"))
        not_a_file = FakeEntry("not-file.JPG", is_file=False)
        jpg = FakeEntry("DSC_0001.JPG")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([bad, not_a_file, jpg]),
        )

        raw, jpgs, jpg_count, raw_count = _collect_media([tmp_path])

        assert raw == []
        assert jpgs == [Path("/fake/DSC_0001.JPG")]
        assert jpg_count == 1
        assert raw_count == 0

    def test_sample_limit_is_applied(self, tmp_path, monkeypatch):
        """样本数量达到上限后仍继续计数"""
        entries = [FakeEntry(f"DSC_{index:04d}.JPG") for index in range(5)]
        entries += [FakeEntry(f"DSC_{index:04d}.NEF") for index in range(5)]
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir(entries),
        )

        raw, jpgs, jpg_count, raw_count = _collect_media([tmp_path], sample_limit=3)

        assert len(raw) == 3
        assert len(jpgs) == 3
        assert jpg_count == 5
        assert raw_count == 5

    def test_scan_error_returns_zeros(self, tmp_path, monkeypatch):
        def broken(_path):
            raise OSError("denied")

        monkeypatch.setattr(cardcheck.os, "scandir", broken)
        assert _collect_media([tmp_path]) == ([], [], 0, 0)


class TestUnsafeEntryNames:
    """识别阶段跳过同步扫描会拒绝的危险文件名"""

    def test_collect_media_skips_unsafe_names(self, tmp_path, monkeypatch):
        entries = [
            FakeEntry("DSC_0001.JPG"),
            FakeEntry("evil\nname.JPG"),
            FakeEntry("bad\\slash.NEF"),
            FakeEntry("raw\udcff.JPG"),
        ]
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir(entries),
        )
        raw, jpgs, jpg_count, raw_count = _collect_media([tmp_path])
        assert raw == []
        assert jpgs == [Path("/fake/DSC_0001.JPG")]
        assert jpg_count == 1
        assert raw_count == 0

    def test_collect_extra_media_skips_unsafe_names(self, tmp_path, monkeypatch):
        from nas_photosync.source.cardcheck import _collect_extra_media

        entries = [
            FakeEntry("A.HIF"),
            FakeEntry("evil\n.B.HIF"),
            FakeEntry("clip.MP4"),
            FakeEntry("bad\x1b.MP4"),
        ]
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir(entries),
        )
        heif, video, heif_count, video_count = _collect_extra_media([tmp_path])
        assert heif == [Path("/fake/A.HIF")]
        assert video == [Path("/fake/clip.MP4")]
        assert heif_count == 1
        assert video_count == 1

    def test_sidecars_and_unknown_files_skip_unsafe_names(self, tmp_path, monkeypatch):
        from nas_photosync.source.cardcheck import _count_sidecars

        entries = [
            FakeEntry("DSC_0001.XMP"),
            FakeEntry("bad\n.XMP"),
        ]
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir(entries),
        )
        assert _count_sidecars([tmp_path]) == 1

        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([FakeEntry("bad\ntext.txt")]),
        )
        assert _has_unknown_files([tmp_path]) is False


class TestHasUnknownFiles:
    """未知文件检测异常分支"""

    def test_entry_error_is_skipped(self, tmp_path, monkeypatch):
        bad = FakeEntry("bad.txt", is_file_error=OSError("denied"))
        not_a_file = FakeEntry("not-file.txt", is_file=False)
        media = FakeEntry("DSC_0001.JPG")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([bad, not_a_file, media]),
        )

        assert _has_unknown_files([tmp_path]) is False

    def test_scan_error_is_ignored(self, tmp_path, monkeypatch):
        def broken(_path):
            raise OSError("denied")

        monkeypatch.setattr(cardcheck.os, "scandir", broken)
        assert _has_unknown_files([tmp_path]) is False

    def test_unknown_extension_is_detected(self, tmp_path, monkeypatch):
        entry = FakeEntry("notes.txt")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([entry]),
        )

        assert _has_unknown_files([tmp_path]) is True


class TestValidMediaHeader:
    """媒体文件头校验分支"""

    def test_unreadable_file_returns_false(self, tmp_path):
        """目录无法按文件读取时返回 False"""
        assert _valid_media_header(tmp_path, ".jpg") is False

    def test_invalid_jpg_header(self, tmp_path):
        path = tmp_path / "bad.JPG"
        path.write_bytes(b"not-a-jpeg")
        assert _valid_media_header(path, ".jpg") is False

    def test_unknown_extension(self, tmp_path):
        path = tmp_path / "a.bin"
        path.write_bytes(b"data")
        assert _valid_media_header(path, ".bin") is False


class TestCacheHelpers:
    """识别缓存辅助函数测试"""

    def test_cache_key_none_when_stat_fails(self, tmp_path):
        missing = tmp_path / "missing"
        assert _cache_key(missing, "balanced", None) is None

    def test_store_cache_ignores_none_key(self):
        verdict = CardVerdict(
            is_camera=False,
            policy="balanced",
            reason="no_dcim",
            mount_point=Path("/missing"),
        )
        _store_cache(None, verdict)
        assert _VERDICT_CACHE == {}

    def test_store_cache_clears_when_full(self):
        key = ("card", "balanced", 1, 2)
        verdict = CardVerdict(
            is_camera=False,
            policy="balanced",
            reason="no_dcim",
            mount_point=Path("/card"),
        )
        for index in range(_CACHE_MAX_ENTRIES):
            _VERDICT_CACHE[(f"card-{index}", "balanced", 1, 2)] = (0.0, verdict)

        _store_cache(key, verdict)

        assert list(_VERDICT_CACHE) == [key]


class TestInspectEdges:
    """inspect_card 入口校验测试"""

    def test_rejects_unknown_policy(self, tmp_path):
        with pytest.raises(ValueError, match="Unknown detection policy"):
            inspect_card(tmp_path, policy="unknown")

    def test_is_camera_card_delegates(self, tmp_path):
        (tmp_path / "DCIM" / "100NZ502").mkdir(parents=True)
        assert is_camera_card(tmp_path) is True

    def test_expired_cache_is_recomputed(self, tmp_path):
        """缓存超过 TTL 后重新识别并刷新时间戳"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")

        first = inspect_card(tmp_path)
        key = next(iter(_VERDICT_CACHE))
        _VERDICT_CACHE[key] = (0.0, first)

        second = inspect_card(tmp_path)

        assert second.is_camera is True
        assert _VERDICT_CACHE[key][0] > 0


class TestExtraMediaCollection:
    """HEIF/视频收集与侧车统计异常分支"""

    def test_extra_media_entry_errors_are_skipped(self, tmp_path, monkeypatch):
        """is_file 抛错或不是文件时跳过"""
        bad = FakeEntry("bad.HEIC", is_file_error=OSError("denied"))
        not_file = FakeEntry("not.HEIC", is_file=False)
        heif_entry = FakeEntry("a.HEIC")
        video_entry = FakeEntry("b.MP4")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([bad, not_file, heif_entry, video_entry]),
        )
        heifs, videos, heif_count, video_count = cardcheck._collect_extra_media(
            [tmp_path]
        )
        assert heifs == [Path("/fake/a.HEIC")]
        assert videos == [Path("/fake/b.MP4")]
        assert heif_count == 1
        assert video_count == 1

    def test_extra_media_scan_error(self, tmp_path, monkeypatch):
        """目录读取失败时返回零"""

        def broken(_path):
            raise OSError("denied")

        monkeypatch.setattr(cardcheck.os, "scandir", broken)
        assert cardcheck._collect_extra_media([tmp_path]) == ([], [], 0, 0)

    def test_sidecar_count_errors_are_skipped(self, tmp_path, monkeypatch):
        """侧车统计跳过异常条目与不可读目录"""
        bad = FakeEntry("bad.LRV", is_file_error=OSError("denied"))
        not_file = FakeEntry("not.LRV", is_file=False)
        sidecar = FakeEntry("a.LRV")
        monkeypatch.setattr(
            cardcheck.os,
            "scandir",
            lambda _path: FakeScandir([bad, not_file, sidecar]),
        )
        assert cardcheck._count_sidecars([tmp_path]) == 1

        def broken(_path):
            raise OSError("denied")

        monkeypatch.setattr(cardcheck.os, "scandir", broken)
        assert cardcheck._count_sidecars([tmp_path]) == 0

    def test_valid_media_header_for_heif_and_video(
        self,
        tmp_path,
        make_heif,
        make_mp4,
    ):
        """HEIF/视频文件头校验委托给容器解析"""
        from datetime import UTC, datetime

        heif_path = make_heif(tmp_path / "a.heic")
        video_path = make_mp4(
            tmp_path / "a.mp4",
            datetime(2026, 12, 1, tzinfo=UTC),
        )
        assert cardcheck._valid_media_header(heif_path, ".heic") is True
        assert cardcheck._valid_media_header(video_path, ".mp4") is True


def test_extra_media_sample_limit(tmp_path, monkeypatch):
    """HEIF/视频样本超过上限后继续计数但不追加样本"""
    entries = [
        FakeEntry("a.HEIC"),
        FakeEntry("b.HEIC"),
        FakeEntry("c.MP4"),
        FakeEntry("d.MP4"),
    ]
    monkeypatch.setattr(
        cardcheck.os,
        "scandir",
        lambda _path: FakeScandir(entries),
    )
    heifs, videos, heif_count, video_count = cardcheck._collect_extra_media(
        [tmp_path],
        sample_limit=1,
    )
    assert len(heifs) == 1
    assert len(videos) == 1
    assert heif_count == 2
    assert video_count == 2
