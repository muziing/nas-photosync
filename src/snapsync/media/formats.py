"""
媒体文件格式常量

集中定义相机照片相关扩展名，供扫描与卡片识别共用，避免 ``media`` 与
``device`` 互相依赖。
"""

from __future__ import annotations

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
MEDIA_EXTENSIONS = JPG_EXTENSIONS | RAW_EXTENSIONS

# 相机在 DCF 目录中可能生成的辅助文件；空卡识别时允许这些文件存在，
# 避免把只有 notes.txt 等任意文件的普通 U 盘当成空相机卡。
AUXILIARY_EXTENSIONS = frozenset(
    {".dat", ".bin", ".log", ".mrk", ".idx", ".db", ".xml", ".thm"}
)
