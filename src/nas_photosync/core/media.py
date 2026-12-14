"""
媒体文件格式常量

集中定义相机照片与视频相关扩展名，供扫描、卡片识别和审计共用，避免
``media`` 与 ``source`` / ``target`` 互相依赖。

扩展名统一使用小写比较；调用方应先用 ``str.lower()`` 规范化。
"""

from __future__ import annotations

import os

# JPG 与 RAW 扩展名，全部使用小写比较
JPG_EXTENSIONS = frozenset({".jpg", ".jpeg", ".jpe"})
RAW_EXTENSIONS = frozenset(
    {
        ".nef",
        ".nrw",
        ".cr2",
        ".cr3",
        ".crw",
        ".arw",
        ".srf",
        ".sr2",
        ".orf",
        ".rw2",
        ".raw",
        ".raf",
        ".pef",
        ".dng",
        ".srw",
        ".x3f",
        ".3fr",
        ".fff",
        ".iiq",
        ".mrw",
        ".rwl",
        ".erf",
        ".mef",
        ".mos",
        ".kdc",
        ".dcr",
        ".bay",
    }
)

# HEIF 容器扩展名；HIF 是部分相机厂商对 HEIF 静帧使用的扩展名
HEIF_EXTENSIONS = frozenset({".hif", ".heic", ".heif"})

# 默认支持的消费级视频格式；不包含 MXF/BRAW/R3D 等专业格式
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mts", ".m2ts"})

# 照片与视频的统一集合
PHOTO_EXTENSIONS = JPG_EXTENSIONS | RAW_EXTENSIONS | HEIF_EXTENSIONS
MEDIA_EXTENSIONS = PHOTO_EXTENSIONS | VIDEO_EXTENSIONS

# 媒体类型常量；账本与 PhotoFile 使用相同字符串
MEDIA_KIND_PHOTO = "photo"
MEDIA_KIND_VIDEO = "video"
MEDIA_KINDS = frozenset({MEDIA_KIND_PHOTO, MEDIA_KIND_VIDEO})

# 相机或视频生成的侧车文件：默认不复制，但必须统计并告警。
# 这些扩展名同时视为“辅助文件”，避免只有侧车文件的 DCF 目录被误判为
# 普通 U 盘。
SIDECAR_EXTENSIONS = frozenset(
    {
        ".lrv",  # Sony 低码率代理视频
        ".xml",  # 厂商元数据
        ".thm",  # Canon 缩略图
        ".srt",  # 字幕
        ".cpi",  # AVCHD 剪辑信息
        ".mpl",  # AVCHD 播放列表
        ".xmp",  # 侧车元数据
        ".smi",  # 字幕/元数据
        ".prv",  # 部分相机代理
        ".trv",  # 部分相机代理
        ".mpf",  # 多图格式附属文件
    }
)

# 相机在 DCF 目录中可能生成的辅助文件；空卡识别时允许这些文件存在，
# 避免把只有 notes.txt 等任意文件的普通 U 盘当成空相机卡。
AUXILIARY_EXTENSIONS = frozenset(
    {".dat", ".bin", ".log", ".mrk", ".idx", ".db"} | SIDECAR_EXTENSIONS
)


def extension_of(name: str) -> str:
    """
    提取小写扩展名

    Args:
        name: 文件名或路径

    Returns:
        包含点号的小写扩展名；没有扩展名时返回空字符串
    """
    return os.path.splitext(name)[1].lower()


def media_kind(extension: str) -> str | None:
    """
    根据扩展名判断媒体类型

    Args:
        extension: 小写或大小写混合的扩展名（可带点号）

    Returns:
        ``photo`` / ``video``；不是受支持媒体时返回 ``None``
    """
    ext = extension.lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext in PHOTO_EXTENSIONS:
        return MEDIA_KIND_PHOTO
    if ext in VIDEO_EXTENSIONS:
        return MEDIA_KIND_VIDEO
    return None


def is_video_extension(extension: str) -> bool:
    """
    判断扩展名是否属于视频

    Args:
        extension: 小写或大小写混合的扩展名（可带点号）

    Returns:
        是否为视频扩展名
    """
    return media_kind(extension) == MEDIA_KIND_VIDEO


def extensions_for_media(media: str) -> frozenset[str]:
    """
    返回审计过滤使用的扩展名集合

    Args:
        media: ``photos`` / ``videos`` / ``all``

    Returns:
        对应扩展名集合；``all`` 返回全部媒体扩展名
    """
    if media == "photos":
        return PHOTO_EXTENSIONS
    if media == "videos":
        return VIDEO_EXTENSIONS
    return MEDIA_EXTENSIONS
