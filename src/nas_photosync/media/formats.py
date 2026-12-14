"""
媒体文件格式常量（兼容导出）

扩展名集合与媒体类型判断集中在 :mod:`nas_photosync.core.media`，这样
``cli`` 只依赖 ``core`` 也能使用审计过滤，而 ``media`` 继续保留原来的
导入路径，避免调用方大范围改动。
"""

from __future__ import annotations

from nas_photosync.core.media import (
    AUXILIARY_EXTENSIONS,
    HEIF_EXTENSIONS,
    JPG_EXTENSIONS,
    MEDIA_EXTENSIONS,
    MEDIA_KIND_PHOTO,
    MEDIA_KIND_VIDEO,
    MEDIA_KINDS,
    PHOTO_EXTENSIONS,
    RAW_EXTENSIONS,
    SIDECAR_EXTENSIONS,
    VIDEO_EXTENSIONS,
    extension_of,
    extensions_for_media,
    is_video_extension,
    media_kind,
)

__all__ = [
    "AUXILIARY_EXTENSIONS",
    "HEIF_EXTENSIONS",
    "JPG_EXTENSIONS",
    "MEDIA_EXTENSIONS",
    "MEDIA_KINDS",
    "MEDIA_KIND_PHOTO",
    "MEDIA_KIND_VIDEO",
    "PHOTO_EXTENSIONS",
    "RAW_EXTENSIONS",
    "SIDECAR_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "extension_of",
    "extensions_for_media",
    "is_video_extension",
    "media_kind",
]
