"""
候选挂载点发现与卷信息模块

为 ``watch`` / ``inspect`` 模式枚举当前系统上可能挂载了 SD 卡的卷，并
以只读方式收集用于诊断的卷与设备元数据：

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
from dataclasses import dataclass, replace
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

# STORAGE_BUS_TYPE 到稳定小写名称的映射
_WINDOWS_BUS_NAMES: dict[int, str] = {
    1: "scsi",
    2: "atapi",
    3: "ata",
    4: "ieee1394",
    BUS_TYPE_USB: "usb",
    6: "fibre",
    7: "raid",
    8: "iscsi",
    9: "sas",
    10: "sata",
    BUS_TYPE_SD: "sd",
    BUS_TYPE_MMC: "mmc",
    13: "virtual",
    14: "filebackedvirtual",
    15: "spaces",
    16: "nvme",
    17: "scm",
    18: "ufs",
}

# Windows FILE_READ_ONLY_VOLUME 标志
_WINDOWS_FILE_READ_ONLY_VOLUME = 0x00080000

# Linux 系统挂载排除目录
_LINUX_SYSTEM_MOUNTS = frozenset({"/", "/boot", "/boot/efi", "/home"})

# Linux 相机卡候选文件系统
_LINUX_ALLOWED_FILESYSTEMS = frozenset({"exfat", "vfat", "fat", "ntfs", "ntfs3"})


@dataclass(frozen=True)
class VolumeInfo:
    """
    卷与设备诊断信息

    Attributes:
        mount_point: 挂载点或盘符根路径
        discovery: 发现来源，``lsblk`` / ``fs`` / ``windows`` / ``manual``
        device: 设备路径或平台可用的设备标识
        transport: 传输类型，如 ``mmc`` / ``usb`` / ``sata`` / ``nvme``
        filesystem: 文件系统类型，如 ``exfat`` / ``vfat`` / ``ntfs``
        label: 文件系统卷标
        volume_id: Linux UUID 或 Windows 卷序列号
        volume_id_kind: 卷标识类型，``uuid`` / ``serial`` / ``None``
        read_only: 卷或块设备是否只读；无法判断时为 ``None``
        system_disk: 是否系统盘/系统挂载；无法判断时为 ``None``
    """

    mount_point: Path
    discovery: str
    device: str | None = None
    transport: str | None = None
    filesystem: str | None = None
    label: str | None = None
    volume_id: str | None = None
    volume_id_kind: str | None = None
    read_only: bool | None = None
    system_disk: bool | None = None


@dataclass(frozen=True)
class _WindowsVolumeMetadata:
    """Windows GetVolumeInformationW 返回的卷元数据"""

    label: str | None
    filesystem: str | None
    volume_id: str
    read_only: bool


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


def _windows_bus_name(bus_type: int | None) -> str | None:
    """
    把 Windows BusType 数值转换为稳定名称

    Args:
        bus_type: BusType 数值；不可用时为 ``None``

    Returns:
        小写传输类型名称；未知或缺失时返回 ``None``
    """
    if bus_type is None:
        return None
    return _WINDOWS_BUS_NAMES.get(bus_type)


def _windows_drive_letter(path: Path) -> str | None:
    """
    提取 Windows 盘符标识

    Args:
        path: 盘符或盘符内的路径

    Returns:
        形如 ``E:`` 的盘符标识；没有盘符时返回 ``None``
    """
    raw = str(path)
    if len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha():
        return f"{raw[0].upper()}:"
    return None


def _windows_system_drive() -> str:
    """
    返回当前 Windows 系统盘盘符

    Returns:
        形如 ``C:`` 的大写盘符标识
    """
    return os.environ.get("SystemDrive", "C:").upper().rstrip("\\")


def _windows_drive_type(kernel32: Any, root: str) -> int | None:
    """
    读取 Windows 盘符类型

    Args:
        kernel32: Windows kernel32 对象
        root: 盘符根路径，如 ``E:\\``

    Returns:
        GetDriveTypeW 返回值；API 调用失败时返回 ``None``
    """
    try:
        return int(kernel32.GetDriveTypeW(root))
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        logger.debug("Cannot read the type of drive %s: %s", root, exc)
        return None


def _windows_volume_metadata(
    root: str,
    kernel32: Any,
) -> _WindowsVolumeMetadata | None:
    """
    读取 Windows 卷标、文件系统、卷序列号与只读状态

    Args:
        root: 盘符根路径，如 ``E:\\``
        kernel32: Windows kernel32 对象

    Returns:
        卷元数据；API 缺失或调用失败时返回 ``None``
    """
    get_volume_information = getattr(kernel32, "GetVolumeInformationW", None)
    if get_volume_information is None:
        return None

    volume_root = root.rstrip("\\") + "\\"
    try:
        volume_name = ctypes.create_unicode_buffer(261)
        filesystem_name = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint()
        max_component_length = ctypes.c_uint()
        filesystem_flags = ctypes.c_uint()
        success = get_volume_information(
            ctypes.c_wchar_p(volume_root),
            volume_name,
            len(volume_name),
            ctypes.byref(serial),
            ctypes.byref(max_component_length),
            ctypes.byref(filesystem_flags),
            filesystem_name,
            len(filesystem_name),
        )
        if not success:
            return None
    except Exception as exc:  # noqa: BLE001 - Windows API 失败原因很多
        logger.debug("Cannot read Windows volume metadata %s: %s", root, exc)
        return None

    return _WindowsVolumeMetadata(
        label=volume_name.value or None,
        filesystem=(filesystem_name.value or "").lower() or None,
        volume_id=f"{int(serial.value):08X}",
        read_only=bool(int(filesystem_flags.value) & _WINDOWS_FILE_READ_ONLY_VOLUME),
    )


def _windows_volume_info(
    root: str,
    kernel32: Any,
    *,
    bus_type: int | None,
) -> VolumeInfo:
    """
    构造单个 Windows 盘符的卷信息

    Args:
        root: 盘符根路径，如 ``E:\\``
        kernel32: Windows kernel32 对象
        bus_type: 已读取的 BusType；不可用时为 ``None``

    Returns:
        :class:`VolumeInfo`；缺失字段为 ``None``
    """
    drive_letter = root.rstrip("\\").upper()
    metadata = _windows_volume_metadata(root, kernel32)
    if metadata is None:
        label = None
        filesystem = None
        volume_id = None
        volume_id_kind = None
        read_only = None
    else:
        label = metadata.label
        filesystem = metadata.filesystem
        volume_id = metadata.volume_id
        volume_id_kind = "serial"
        read_only = metadata.read_only
    return VolumeInfo(
        mount_point=Path(root),
        discovery="windows",
        device=drive_letter,
        transport=_windows_bus_name(bus_type),
        filesystem=filesystem,
        label=label,
        volume_id=volume_id,
        volume_id_kind=volume_id_kind,
        read_only=read_only,
        system_disk=drive_letter == _windows_system_drive(),
    )


def _list_windows_volume_infos() -> list[VolumeInfo]:
    """
    枚举 Windows 盘符并返回卷信息

    使用 ``GetLogicalDrives()`` 获取盘符位掩码，再用 ``GetDriveTypeW()``
    过滤类型：

    - 可移动盘直接接受；
    - 固定盘通过 BusType 判断：SD/MMC/USB 接受，SATA/NVMe 等拒绝；
    - 系统盘永远排除；
    - 无媒体或无法读取卷信息的盘符跳过。

    Returns:
        形如 ``Path("E:\\")`` 的候选卷信息列表
    """
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return []

    try:
        bitmask = int(kernel32.GetLogicalDrives())
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        logger.warning("Cannot enumerate Windows drive letters: %s", exc)
        return []

    system_drive = _windows_system_drive()
    volumes: list[VolumeInfo] = []
    for index in range(26):
        if not bitmask & (1 << index):
            continue
        root = f"{chr(ord('A') + index)}:\\"
        drive_letter = root.rstrip("\\").upper()
        if drive_letter == system_drive:
            continue
        drive_type = _windows_drive_type(kernel32, root)
        if drive_type is None:
            continue

        if drive_type == DRIVE_REMOVABLE:
            bus_type = _windows_bus_type(root)
            volumes.append(_windows_volume_info(root, kernel32, bus_type=bus_type))
            continue
        if drive_type == DRIVE_FIXED:
            bus_type = _windows_bus_type(root)
            if bus_type in {BUS_TYPE_SD, BUS_TYPE_MMC, BUS_TYPE_USB}:
                volumes.append(_windows_volume_info(root, kernel32, bus_type=bus_type))
            continue
        # 网络盘、光驱、RAM disk、无效盘符等直接跳过
    return volumes


def _first_text(node: dict[str, Any], key: str) -> str | None:
    """
    读取 lsblk 节点中的非空字符串字段

    Args:
        node: lsblk 节点字典
        key: 字段名

    Returns:
        去除首尾空白后的字符串；缺失或非字符串时返回 ``None``
    """
    value = node.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_lsblk_volume(node: dict[str, Any]) -> VolumeInfo | None:
    """
    把 lsblk 节点转换为卷信息

    Args:
        node: lsblk 节点字典

    Returns:
        :class:`VolumeInfo`；节点没有挂载点时返回 ``None``
    """
    mountpoint = _first_text(node, "mountpoint")
    if mountpoint is None:
        return None
    device = _first_text(node, "path") or _first_text(node, "name")
    fstype = _first_text(node, "fstype")
    transport = _first_text(node, "tran")
    label = _first_text(node, "label")
    uuid = _first_text(node, "uuid")
    if uuid == "-":
        uuid = None
    ro = node.get("ro")
    read_only = ro if isinstance(ro, bool) else None
    return VolumeInfo(
        mount_point=Path(mountpoint),
        discovery="lsblk",
        device=device,
        transport=transport.lower() if transport is not None else None,
        filesystem=fstype.lower() if fstype is not None else None,
        label=label,
        volume_id=uuid,
        volume_id_kind="uuid" if uuid is not None else None,
        read_only=read_only,
        system_disk=mountpoint in _LINUX_SYSTEM_MOUNTS,
    )


def _is_lsblk_candidate(info: VolumeInfo, node: dict[str, Any]) -> bool:
    """
    判断 lsblk 卷是否符合相机卡候选规则

    Args:
        info: 已解析的卷信息
        node: lsblk 原始节点字典

    Returns:
        符合候选规则时返回 ``True``
    """
    if info.system_disk:
        return False
    if info.filesystem not in _LINUX_ALLOWED_FILESYSTEMS:
        return False
    removable = bool(node.get("rm"))
    hotplug = bool(node.get("hotplug"))
    return info.transport in {"mmc", "usb"} or removable or hotplug


def _read_lsblk_entries() -> list[tuple[VolumeInfo, bool]]:
    """
    执行只读 lsblk 查询并解析所有挂载节点

    Returns:
        ``(卷信息, 是否为候选卷)`` 列表；命令失败或解析失败时返回空列表
    """
    command = [
        "lsblk",
        "-J",
        "-o",
        "NAME,PATH,FSTYPE,MOUNTPOINT,TRAN,HOTPLUG,RM,TYPE,LABEL,UUID,RO",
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

    if not isinstance(payload, dict):
        return []
    blockdevices = payload.get("blockdevices")
    if not isinstance(blockdevices, list):
        return []

    entries: list[tuple[VolumeInfo, bool]] = []

    def walk(node: Any) -> None:
        """递归遍历 lsblk 节点，收集卷信息与候选标记"""
        if not isinstance(node, dict):
            return
        info = _parse_lsblk_volume(node)
        if info is not None:
            entries.append((info, _is_lsblk_candidate(info, node)))
        children = node.get("children")
        if isinstance(children, list):
            for child in children:
                walk(child)

    for device in blockdevices:
        walk(device)
    return entries


def _linux_volume_infos() -> list[VolumeInfo]:
    """
    通过 ``lsblk --json`` 枚举 Linux 候选卷信息

    Returns:
        已去重、排序的候选卷信息列表
    """
    return _dedupe_volume_infos(
        [info for info, candidate in _read_lsblk_entries() if candidate]
    )


def _list_linux_volumes() -> list[Path]:
    """
    通过 ``lsblk --json`` 枚举 Linux 候选挂载点

    只接受已挂载、文件系统为 exFAT/vfat/NTFS 且传输类型为 mmc/usb 或
    可移动/热插拔的卷。命令不可用、JSON 解析失败或没有匹配卷时返回空列表。

    Returns:
        候选挂载点列表
    """
    return [info.mount_point for info in _linux_volume_infos()]


def _describe_linux_volume(path: Path, discovery: str) -> VolumeInfo:
    """
    在 lsblk 节点中匹配指定路径的卷信息

    Args:
        path: 要查询的路径
        discovery: 发现来源

    Returns:
        :class:`VolumeInfo`；未匹配时仅包含挂载点与发现来源
    """
    for info, _candidate in _read_lsblk_entries():
        if info.mount_point == path:
            return replace(info, mount_point=path, discovery=discovery)
    return VolumeInfo(mount_point=path, discovery=discovery)


def _describe_windows_volume(path: Path, discovery: str) -> VolumeInfo:
    """
    查询 Windows 盘符的卷与设备信息

    Args:
        path: 盘符或盘符内路径
        discovery: 发现来源

    Returns:
        :class:`VolumeInfo`；无法查询时仅包含挂载点与发现来源
    """
    drive_letter = _windows_drive_letter(path)
    if drive_letter is None:
        return VolumeInfo(mount_point=path, discovery=discovery)
    kernel32 = _windows_kernel32()
    if kernel32 is None:
        return VolumeInfo(mount_point=path, discovery=discovery)
    root = f"{drive_letter}\\"
    if _windows_drive_type(kernel32, root) is None:
        return VolumeInfo(mount_point=path, discovery=discovery)

    bus_type = _windows_bus_type(root)
    metadata = _windows_volume_metadata(root, kernel32)
    if metadata is None:
        label = None
        filesystem = None
        volume_id = None
        volume_id_kind = None
        read_only = None
    else:
        label = metadata.label
        filesystem = metadata.filesystem
        volume_id = metadata.volume_id
        volume_id_kind = "serial"
        read_only = metadata.read_only
    return VolumeInfo(
        mount_point=path,
        discovery=discovery,
        device=drive_letter,
        transport=_windows_bus_name(bus_type),
        filesystem=filesystem,
        label=label,
        volume_id=volume_id,
        volume_id_kind=volume_id_kind,
        read_only=read_only,
        system_disk=drive_letter == _windows_system_drive(),
    )


def describe_volume(path: Path, *, discovery: str = "manual") -> VolumeInfo:
    """
    以 best-effort 方式查询单个路径的卷与设备信息

    只执行只读查询命令或读取只读系统 API；命令缺失、超时、解析失败或
    权限错误只记录 debug 日志并返回 ``None`` 字段，不会让调用方失败。

    Args:
        path: 挂载点、盘符或盘符内路径
        discovery: 发现来源，``manual`` / ``lsblk`` / ``fs`` / ``windows``

    Returns:
        :class:`VolumeInfo`；无法获得的字段为 ``None``
    """
    try:
        if IS_WINDOWS:
            return _describe_windows_volume(path, discovery)
        return _describe_linux_volume(path, discovery)
    except Exception as exc:  # noqa: BLE001 - 诊断查询不得影响 inspect
        logger.debug("Volume metadata query failed for %s: %s", path, exc)
        return VolumeInfo(mount_point=path, discovery=discovery)


def _dedupe_volume_infos(volumes: list[VolumeInfo]) -> list[VolumeInfo]:
    """
    按挂载点去重并按字符串排序

    重复挂载点时保留先出现的卷信息，避免目录扫描覆盖更详细的块设备元数据。

    Args:
        volumes: 候选卷信息列表

    Returns:
        去重、排序后的新列表
    """
    unique: dict[str, VolumeInfo] = {}
    for volume in volumes:
        unique.setdefault(str(volume.mount_point), volume)
    return [unique[key] for key in sorted(unique)]


def _scan_root_volumes(
    roots: Sequence[Path],
    *,
    include_roots: bool = False,
) -> list[VolumeInfo]:
    """
    扫描给定根目录本身及其直接子目录，生成无元数据的卷信息

    Args:
        roots: 扫描根目录
        include_roots: 是否把根目录自身也加入候选

    Returns:
        已去重、排序的卷信息列表，发现来源为 ``fs``
    """
    candidates: list[VolumeInfo] = []
    for root in roots:
        if include_roots and root.exists():
            candidates.append(VolumeInfo(mount_point=root, discovery="fs"))
        candidates.extend(
            VolumeInfo(mount_point=child, discovery="fs")
            for child in _list_child_dirs(root)
        )
    return _dedupe_volume_infos(candidates)


def list_candidate_volumes(
    scan_roots: Sequence[str | Path] | None = None,
    discovery: str = "auto",
) -> list[VolumeInfo]:
    """
    返回当前平台的候选卷信息

    Args:
        scan_roots: 额外扫描根目录；``None`` 或空表示使用平台默认目录
        discovery: ``auto`` / ``lsblk`` / ``fs``

    Returns:
        已排序、去重的候选卷信息列表
    """
    roots = [
        Path(str(root)).expanduser() for root in (scan_roots or []) if str(root).strip()
    ]

    if IS_WINDOWS:
        if discovery == "fs":
            if not roots:
                logger.warning(
                    "source.discovery=fs on Windows requires source.scan_roots; "
                    "returning no candidate volumes"
                )
                return []
            return _scan_root_volumes(roots, include_roots=True)
        return _dedupe_volume_infos(_list_windows_volume_infos())

    if discovery == "lsblk":
        return _dedupe_volume_infos(_linux_volume_infos())

    if discovery == "fs":
        return _scan_root_volumes(
            roots or _default_linux_roots(), include_roots=bool(roots)
        )

    volumes = _linux_volume_infos()
    if roots:
        # 显式扫描根优先，同时保留块设备枚举结果
        return _dedupe_volume_infos(
            [*volumes, *_scan_root_volumes(roots, include_roots=True)]
        )
    if volumes:
        # 真实块设备优先，避免把 /media 下的普通目录误当候选卷。
        return _dedupe_volume_infos(volumes)

    return _scan_root_volumes(_default_linux_roots())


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
    return [
        info.mount_point
        for info in list_candidate_volumes(scan_roots, discovery=discovery)
    ]
