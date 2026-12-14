"""媒体扩展名与类型判断测试"""

from __future__ import annotations

from nas_photosync.media.formats import (
    MEDIA_EXTENSIONS,
    MEDIA_KIND_PHOTO,
    MEDIA_KIND_VIDEO,
    PHOTO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    extension_of,
    extensions_for_media,
    is_video_extension,
    media_kind,
)


def test_extension_of_handles_paths_and_missing_extensions() -> None:
    """路径中的点号不影响扩展名提取"""
    assert extension_of("DCIM/100NZ502/DSC_0001.JPG") == ".jpg"
    assert extension_of("a.b/c") == ""
    assert extension_of(".hidden") == ""
    assert extension_of("noext") == ""


def test_media_kind_classifies_photo_video_and_unknown() -> None:
    """照片、视频与未知扩展名分别返回正确类型"""
    assert media_kind(".jpg") == MEDIA_KIND_PHOTO
    assert media_kind("heic") == MEDIA_KIND_PHOTO
    assert media_kind(".mp4") == MEDIA_KIND_VIDEO
    assert media_kind(".txt") is None


def test_extension_sets_are_consistent() -> None:
    """照片/视频集合互斥且组成全部媒体集合"""
    assert not PHOTO_EXTENSIONS & VIDEO_EXTENSIONS
    assert MEDIA_EXTENSIONS == PHOTO_EXTENSIONS | VIDEO_EXTENSIONS
    assert is_video_extension(".mov") is True
    assert is_video_extension(".nef") is False


def test_extensions_for_media_returns_expected_sets() -> None:
    """审计过滤的三种 media 取值"""
    assert extensions_for_media("photos") == PHOTO_EXTENSIONS
    assert extensions_for_media("videos") == VIDEO_EXTENSIONS
    assert extensions_for_media("all") == MEDIA_EXTENSIONS
    assert extensions_for_media("unknown") == MEDIA_EXTENSIONS
