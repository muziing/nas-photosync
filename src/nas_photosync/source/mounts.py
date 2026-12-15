"""
候选挂载点发现模块

为 ``watch`` 模式枚举当前系统上可能挂载了 SD 卡的卷：

- Linux：优先通过 ``lsblk --json`` 枚举真实块设备，接受 mmc/USB/可移动卷；
  命令不可用时回退到 ``/media/<user>``、``/run/media/<user>``、``/mnt``
  的直接子目录；
- Windows：通过 ``ctypes`` 调用 ``GetLogicalDrives`` 与 ``GetDriveTypeW``
  枚举盘符，默认只接受可移动磁盘。

平台分支通过模块级 :data:`IS_WINDOWS` 判断，Windows 相关调用只在运行时
通过 ``ctypes`` 获取，避免在 Linux 上导入 Windows 专属模块。
"""

from __future__ import annotations

import ctypes
import getpass
import json
import logging
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# Windows GetDriveTypeW 返回的驱动器类型
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3

# STORAGE_BUS_TYPE 中与相机卡相关的值
BUS_TYPE_USB = 5
BUS_TYPE_SD = 11
BUS_TYPE_MMC = 12


def _current_username() -> str:
    """
    获取当前用户名

    优先使用 :func:`getpass.getuser`，失败时回退到环境变量。

    Returns:
        用户名；无法确定时返回空字符串
    """
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return os.environ.get("USER") or os.environ.get("USERNAME") or ""


def _default_linux_roots() -> list[Path]:
    """
    计算 Linux 默认挂载根目录

    Returns:
        当前用户的 ``/media/<user>``、``/run/media/<user>`` 与 ``/mnt``；
        用户名无法确定时只返回 ``/mnt``
    """
    roots: list[Path] = []
    username = _current_username()
    if username:
        roots.append(Path("/media") / username)
        roots.append(Path("/run/media") / username)
    roots.append(Path("/mnt"))
    return roots


def _list_child_dirs(root: Path) -> list[Path]:
    """
    列出根目录下的直接子目录

    只扫描一层，不递归；根目录不存在、不是目录或权限不足时返回空列表。

    Args:
        root: 挂载根目录

    Returns:
        直接子目录列表
    """
    children: list[Path] = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        children.append(Path(entry.path))
                except OSError:
                    # 单个目录项读取失败时跳过，不影响其他候选卷
                    continue
    except OSError as exc:
        logger.debug("Skipping unreadable mount root %s: %s", root, exc)
        return []
    return children


def _windows_kernel32() -> Any | None:
    """
    获取 Windows ``kernel32`` 句柄

    通过 :func:`getattr` 访问 ``ctypes.windll``，避免在非 Windows 平台
    触发属性错误，也便于测试替换 ``ctypes``。

    Returns:
        ``kernel32`` 对象；不可用时返回 ``None``
    """
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        logger.warning(
            "ctypes does not provide windll; cannot enumerate Windows drive letters"
        )
        return None
    return windll.kernel32


class _StoragePropertyQuery(ctypes.Structure):
    """Windows STORAGE_PROPERTY_QUERY 结构"""

    _fields_ = [
        ("property_id", ctypes.c_uint32),
        ("query_type", ctypes.c_uint32),
        ("additional_parameters", ctypes.c_ubyte * 1),
    ]


class _StorageDeviceDescriptor(ctypes.Structure):
    """Windows STORAGE_DEVICE_DESCRIPTOR 的公共前缀"""

    _fields_ = [
        ("version", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("device_type", ctypes.c_ubyte),
        ("device_type_modifier", ctypes.c_ubyte),
        ("removable_media", ctypes.c_ubyte),
        ("command_queueing", ctypes.c_ubyte),
        ("vendor_id_offset", ctypes.c_uint32),
        ("product_id_offset", ctypes.c_uint32),
        ("product_revision_offset", ctypes.c_uint32),
        ("serial_number_offset", ctypes.c_uint32),
        ("bus_type", ctypes.c_uint32),
        ("raw_properties_length", ctypes.c_uint32),
        ("raw_properties", ctypes.c_ubyte * 1),
    ]


def _windows_bus_type(root: str) -> int | None:
    """
    读取 Windows 盘符的 BusType

    通过 ``DeviceIoControl(IOCTL_STORAGE_QUERY_PROPERTY)`` 获取
    ``STORAGE_DEVICE_DESCRIPTOR.BusType``。调用失败、API 不可用或测试环境
    缺少相关函数时返回 ``None``。

    Args:
        root: 盘符根路径，如 ``E:\\``

    Returns:
        BusType 数值；无法读取时返回 ``None``
    """
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return None

    create_file = getattr(kernel32, "CreateFileW", None)
    device_io = getattr(kernel32, "DeviceIoControl", None)
    close_handle = getattr(kernel32, "CloseHandle", None)
    if create_file is None or device_io is None:
        return None

    volume = "\\\\.\\" + root.rstrip("\\")
    handle = None
    try:
        create_file.restype = ctypes.c_void_p
        handle = create_file(
            ctypes.c_wchar_p(volume),
            0,
            0x00000001 | 0x00000002,
            None,
            3,
            0,
            None,
        )
        if handle in (None, ctypes.c_void_p(-1).value):
            return None

        query = _StoragePropertyQuery(0, 0)
        # 512 字节足够容纳常见 STORAGE_DEVICE_DESCRIPTOR
        output = ctypes.create_string_buffer(512)
        returned = ctypes.c_uint32(0)
        ok = device_io(
            ctypes.c_void_p(handle),
            0x002D1400,
            ctypes.byref(query),
            ctypes.sizeof(query),
            output,
            ctypes.sizeof(output),
            ctypes.byref(returned),
            None,
        )
        if not ok:
            return None
        descriptor = ctypes.cast(
            output,
            ctypes.POINTER(_StorageDeviceDescriptor),
        ).contents
        return int(descriptor.bus_type)
    except (AttributeError, OSError, TypeError, ValueError):
        return None
    finally:
        if handle not in (None, ctypes.c_void_p(-1).value) and close_handle:
            try:
                close_handle(ctypes.c_void_p(handle))
            except (OSError, TypeError):
                pass


def _list_windows_drives() -> list[Path]:
    """
    枚举 Windows 盘符

    使用 ``GetLogicalDrives()`` 获取盘符位掩码，再用 ``GetDriveTypeW()``
    过滤类型：

    - 可移动盘直接接受；
    - 固定盘通过 BusType 判断：SD/MMC/USB 接受，SATA/NVMe 等拒绝；
    - 系统盘永远排除；
    - 无媒体或无法读取卷信息的盘符跳过。

    Returns:
        形如 ``Path("E:\\")`` 的盘符根路径列表
    """
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return []

    try:
        bitmask = int(kernel32.GetLogicalDrives())
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        logger.warning("Cannot enumerate Windows drive letters: %s", exc)
        return []

    system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\")
    drives: list[Path] = []
    for index in range(26):
        if not bitmask & (1 << index):
            continue
        root = f"{chr(ord('A') + index)}:\\"
        drive_letter = root.rstrip("\\").upper()
        if drive_letter == system_drive:
            continue
        try:
            drive_type = int(kernel32.GetDriveTypeW(root))
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            logger.debug("Cannot read the type of drive %s: %s", root, exc)
            continue

        if drive_type == DRIVE_REMOVABLE:
            drives.append(Path(root))
            continue
        if drive_type == DRIVE_FIXED:
            bus_type = _windows_bus_type(root)
            if bus_type in {BUS_TYPE_SD, BUS_TYPE_MMC, BUS_TYPE_USB}:
                drives.append(Path(root))
            continue
        # 网络盘、光驱、RAM disk、无效盘符等直接跳过
    return drives


def _list_linux_volumes() -> list[Path]:
    """
    通过 ``lsblk --json`` 枚举 Linux 上适合作为相机卡候选的卷

    只接受已挂载、文件系统为 exFAT/vfat/NTFS 且传输类型为 mmc/usb 或
    可移动/热插拔的卷。命令不可用、JSON 解析失败或没有匹配卷时返回空列表。

    Returns:
        候选挂载点列表
    """
    command = [
        "lsblk",
        "-J",
        "-o",
        "NAME,PATH,FSTYPE,MOUNTPOINT,TRAN,HOTPLUG,RM,TYPE,LABEL,UUID",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=True,
        )
        payload = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        logger.debug("lsblk volume enumeration failed: %s", exc)
        return []

    allowed_fs = {"exfat", "vfat", "fat", "ntfs", "ntfs3"}
    system_mounts = {"/", "/boot", "/boot/efi", "/home"}

    def walk(node: dict[str, Any]) -> None:
        """递归遍历 lsblk 节点，收集符合条件的挂载点"""
        mountpoint = node.get("mountpoint")
        fstype = str(node.get("fstype") or "").lower()
        tran = str(node.get("tran") or "").lower()
        removable = bool(node.get("rm"))
        hotplug = bool(node.get("hotplug"))
        if (
            isinstance(mountpoint, str)
            and mountpoint
            and mountpoint not in system_mounts
            and fstype in allowed_fs
            and (tran in {"mmc", "usb"} or removable or hotplug)
        ):
            candidates.append(Path(mountpoint))
        for child in node.get("children", []) or []:
            if isinstance(child, dict):
                walk(child)

    candidates: list[Path] = []
    for device in payload.get("blockdevices", []) or []:
        if isinstance(device, dict):
            walk(device)
    return _dedupe_sorted(candidates)


def _dedupe_sorted(paths: list[Path]) -> list[Path]:
    """
    去重并按字符串排序

    Args:
        paths: 候选路径列表

    Returns:
        去重、排序后的新列表
    """
    unique = {str(path): path for path in paths}
    return [unique[key] for key in sorted(unique)]


def list_candidate_mounts(
    scan_roots: Sequence[str | Path] | None = None,
    discovery: str = "auto",
) -> list[Path]:
    """
    返回当前平台的候选挂载点

    Args:
        scan_roots: 额外扫描根目录；``None`` 或空表示使用平台默认目录
        discovery: ``auto`` / ``lsblk`` / ``fs``

    Returns:
        已排序、去重的候选挂载点列表
    """
    roots = [
        Path(str(root)).expanduser() for root in (scan_roots or []) if str(root).strip()
    ]

    if IS_WINDOWS:
        if discovery == "fs":
            return _scan_roots(
                roots or _default_linux_roots(), include_roots=bool(roots)
            )
        return _dedupe_sorted(_list_windows_drives())

    if discovery == "lsblk":
        return _dedupe_sorted(_list_linux_volumes())

    if discovery == "fs":
        return _scan_roots(roots or _default_linux_roots(), include_roots=bool(roots))

    volumes = _list_linux_volumes()
    if roots:
        # 显式扫描根优先，同时保留块设备枚举结果
        return _dedupe_sorted([*volumes, *_scan_roots(roots, include_roots=True)])
    if volumes:
        # 真实块设备优先，避免把 /media 下的普通目录误当候选卷。
        return _dedupe_sorted(volumes)

    return _scan_roots(_default_linux_roots())


def _scan_roots(roots: Sequence[Path], *, include_roots: bool = False) -> list[Path]:
    """
    扫描给定根目录本身及其直接子目录

    根目录本身也作为候选，支持用户把 ``scan_roots`` 直接指向挂载点；内容
    识别会过滤掉不是相机卡的路径。

    Args:
        roots: 扫描根目录
        include_roots: 是否把根目录自身也加入候选

    Returns:
        候选路径列表
    """
    candidates: list[Path] = []
    for root in roots:
        if include_roots and root.exists():
            candidates.append(root)
        candidates.extend(_list_child_dirs(root))
    return _dedupe_sorted(candidates)
