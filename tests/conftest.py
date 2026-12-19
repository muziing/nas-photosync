"""
pytest 公共配置与共享 fixture

测试目录与源码包结构保持一致；公共测试数据和辅助函数统一放在本文件，
避免在各测试模块中重复定义。
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

import nas_photosync.app.watch as watch_module
from nas_photosync.app import i18n as app_i18n
from nas_photosync.core import i18n


@pytest.fixture(autouse=True)
def silence_watch_notifications(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    禁止测试真的发送桌面通知

    ``watch`` / ``watch --loop`` 在未注入 ``notify_func`` 时会构建真实通知器，
    超时或预检失败的分支因此会调用 ``notify-send``，在开发机上弹出系统通知、
    淹没真正的提示。这里统一替换为无副作用的桩；需要断言通知内容的测试仍然
    通过 ``notify_func`` 或 ``build_notifier`` 自行注入实现。

    Args:
        monkeypatch: pytest 提供的属性替换工具
    """
    stub = MagicMock()
    monkeypatch.setattr(watch_module, "build_notifier", lambda config: stub)


@pytest.fixture(autouse=True)
def reset_root_logging_handlers() -> None:
    """
    每个测试结束后清理根 logger 的 handler

    ``setup_logging`` 会把 handler 绑定到当前测试捕获的 stderr 流；若不在
    测试结束后关闭并移除，后续测试在调用 ``setup_logging`` 之前记录日志时
    可能写入已关闭的流并输出 ``--- Logging error ---``。
    """
    yield
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001 - 测试清理不能掩盖原始失败
            pass
    root.setLevel(logging.WARNING)


@pytest.fixture(autouse=True)
def reset_i18n(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    每个测试前后重置 i18n 全局状态并固定语言

    语言是进程级全局状态，不隔离会让测试结果依赖执行顺序；固定为
    ``zh-Hans`` 则避免开发机与 CI 的 ``LANG`` 差异导致断言漂移。

    Args:
        monkeypatch: pytest 提供的环境变量与属性替换工具
    """
    i18n.reset()
    monkeypatch.setenv("NASPHOTOSYNC_LANG", "zh-Hans")
    app_i18n.activate("zh-Hans")
    yield
    i18n.reset()


# ----------------------------------------------------------------------
# 媒体容器测试夹具
# ----------------------------------------------------------------------


def _bmff_box(box_type: bytes, payload: bytes) -> bytes:
    """构造一个最小 ISO BMFF 盒子"""
    return (8 + len(payload)).to_bytes(4, "big") + box_type + payload


def _heif_exif_item(text: str = "2026:12:01 17:12:30") -> bytes:
    """构造只含 DateTimeOriginal 的最小 TIFF/Exif item 负载"""
    import struct

    value = text.encode() + b"\x00"
    # TIFF 头 8 字节；IFD0 含 ExifIFD 指针；Exif IFD 含 DateTimeOriginal
    ifd0 = (
        struct.pack("<H", 1)
        + struct.pack("<HHI", 0x8769, 4, 1)
        + struct.pack("<I", 26)
        + struct.pack("<I", 0)
    )
    exif_ifd = (
        struct.pack("<H", 1)
        + struct.pack("<HHI", 0x9003, 2, len(value))
        + struct.pack("<I", 44)
        + struct.pack("<I", 0)
    )
    tiff = b"II*\x00" + struct.pack("<I", 8) + ifd0 + exif_ifd + value
    return struct.pack(">I", 0) + tiff


def _heif_bytes(brand: bytes = b"heic") -> bytes:
    """构造一个带 Exif item 的最小 HEIF 文件"""
    import struct

    exif_item = _heif_exif_item()
    ftyp = _bmff_box(b"ftyp", brand + struct.pack(">I", 0) + b"mif1")
    infe = _bmff_box(
        b"infe",
        b"\x02\x00\x00\x00"
        + struct.pack(">H", 1)
        + struct.pack(">H", 0)
        + b"Exif"
        + b"\x00",
    )
    iinf = _bmff_box(
        b"iinf",
        b"\x00\x00\x00\x00" + struct.pack(">H", 1) + infe,
    )

    def iloc(offset: int, length: int) -> bytes:
        """构造 iloc：offset_size=4、length_size=4、construction=0"""
        return _bmff_box(
            b"iloc",
            b"\x00\x00\x00\x00"
            + bytes([0x44, 0x00])
            + struct.pack(">H", 1)
            + struct.pack(">H", 1)
            + struct.pack(">H", 0)
            + struct.pack(">H", 1)
            + struct.pack(">I", offset)
            + struct.pack(">I", length),
        )

    meta_placeholder = _bmff_box(
        b"meta",
        b"\x00\x00\x00\x00" + iinf + iloc(0, len(exif_item)),
    )
    exif_offset = len(ftyp) + len(meta_placeholder)
    meta = _bmff_box(
        b"meta",
        b"\x00\x00\x00\x00" + iinf + iloc(exif_offset, len(exif_item)),
    )
    return ftyp + meta + exif_item


def _mp4_bytes(seconds: int, *, version: int = 0) -> bytes:
    """构造一个带 mvhd 的最小 MP4 文件"""
    import struct

    if version == 1:
        mvhd_payload = (
            b"\x01\x00\x00\x00"
            + struct.pack(">Q", seconds)
            + struct.pack(">Q", 0)
            + b"\x00" * 100
        )
    else:
        mvhd_payload = b"\x00\x00\x00\x00" + struct.pack(">I", seconds) + b"\x00" * 108
    ftyp = _bmff_box(b"ftyp", b"isom" + b"\x00\x00\x00\x00" + b"isom")
    moov = _bmff_box(b"moov", _bmff_box(b"mvhd", mvhd_payload))
    return ftyp + moov


def _ts_bytes(*, m2ts: bool = False) -> bytes:
    """构造两个 MPEG-TS/M2TS 包的同步字节"""
    packet = b"\x47" + b"\x00" * 187
    if m2ts:
        return (b"\x00\x00\x00\x00" + packet) * 2
    return packet * 2


@pytest.fixture
def make_heif():
    """返回写入最小 HEIF 文件的辅助函数"""

    def _make(path, *, brand: bytes = b"heic"):
        path.write_bytes(_heif_bytes(brand))
        return path

    return _make


@pytest.fixture
def make_mp4():
    """返回写入最小 MP4 文件的辅助函数"""

    def _make(path, created, *, version: int = 0):
        from datetime import UTC, datetime

        epoch = datetime(1904, 1, 1, tzinfo=UTC)
        seconds = int((created - epoch).total_seconds())
        path.write_bytes(_mp4_bytes(seconds, version=version))
        return path

    return _make


@pytest.fixture
def make_ts():
    """返回写入最小 MTS/M2TS 文件的辅助函数"""

    def _make(path, *, m2ts: bool = False):
        path.write_bytes(_ts_bytes(m2ts=m2ts))
        return path

    return _make
