"""
SD 卡稳定标识

快速跳过需要区分不同的 SD 卡，避免不同卡上的同名照片互相命中。
本模块只负责读取平台提供的稳定标识，不修改卡片内容。

平台差异：

- Linux：优先读取挂载文件系统的 UUID，失败时通过 ``blkid`` 查询块设备 UUID；
- Windows：通过 ``GetVolumeInformationW`` 读取卷序列号、卷标和总容量；
- 无法获得可靠标识时返回 ``reliable=False``，调用方应退回全量哈希。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


@dataclass(frozen=True)
class CardIdentity:
    """SD 卡稳定标识

    Attributes:
        card_id: 稳定标识；无法识别时为 ``None``
        source: 标识来源，``linux_uuid`` / ``windows_volume`` / ``unknown``
        reliable: 是否足够可靠，可用于快速跳过
        label: 文件系统卷标，可能为空
        total_bytes: 挂载点总容量，可能为空
    """

    card_id: str | None
    source: str
    reliable: bool
    label: str | None = None
    total_bytes: int | None = None


def _run_command(command: list[str], timeout: float = 5.0) -> str | None:
    """
    执行只读命令并返回标准输出

    Args:
        command: 命令及参数
        timeout: 超时秒数

    Returns:
        去除首尾空白的标准输出；失败时返回 ``None``
    """
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Command failed %s: %s", command, exc)
        return None

    if result.returncode != 0:
        logger.debug(
            "Command returned non-zero %s: %s",
            command,
            result.stderr.strip(),
        )
        return None
    return result.stdout.strip()


def _read_total_bytes(mount_point: Path) -> int | None:
    """读取挂载点总容量；失败时返回 ``None``"""
    try:
        return int(shutil.disk_usage(mount_point).total)
    except OSError as exc:
        logger.debug("Failed to read capacity %s: %s", mount_point, exc)
        return None


def _identify_linux(mount_point: Path) -> CardIdentity:
    """Linux 下读取挂载文件系统 UUID"""
    total_bytes = _read_total_bytes(mount_point)
    uuid = _run_command(["findmnt", "-n", "-o", "UUID", "-T", str(mount_point)])
    if uuid in {"", "-"}:
        uuid = None

    if uuid is None:
        source = _run_command(["findmnt", "-n", "-o", "SOURCE", "-T", str(mount_point)])
        if source and source.startswith("/dev/"):
            uuid = _run_command(["blkid", "-s", "UUID", "-o", "value", source])
            if uuid in {"", "-"}:
                uuid = None

    if uuid is None:
        logger.debug("Cannot read Linux file system UUID: %s", mount_point)
        return CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            total_bytes=total_bytes,
        )

    label = _run_command(["findmnt", "-n", "-o", "LABEL", "-T", str(mount_point)])
    if label in {"", "-"}:
        label = None

    logger.debug("Linux card identity: uuid=%s label=%s", uuid, label)
    return CardIdentity(
        card_id=f"linux-uuid:{uuid}",
        source="linux_uuid",
        reliable=True,
        label=label,
        total_bytes=total_bytes,
    )


def _identify_windows(mount_point: Path) -> CardIdentity:
    """Windows 下读取卷序列号"""
    total_bytes = _read_total_bytes(mount_point)
    try:
        import ctypes

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            raise OSError("ctypes.windll is unavailable")

        volume_root = str(mount_point)
        if not volume_root.endswith("\\"):
            volume_root = f"{volume_root}\\"

        volume_name = ctypes.create_unicode_buffer(261)
        filesystem_name = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint()
        max_component_length = ctypes.c_uint()
        filesystem_flags = ctypes.c_uint()

        success = windll.kernel32.GetVolumeInformationW(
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
            raise OSError("GetVolumeInformationW failed")

        label = volume_name.value or None
        card_id = f"win-volume:{serial.value:08x}:{total_bytes or 0}"
        logger.debug("Windows card identity: %s label=%s", card_id, label)
        return CardIdentity(
            card_id=card_id,
            source="windows_volume",
            reliable=True,
            label=label,
            total_bytes=total_bytes,
        )
    except Exception as exc:  # noqa: BLE001 - Windows API 失败原因很多
        logger.debug("Cannot read Windows volume serial %s: %s", mount_point, exc)
        return CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
            total_bytes=total_bytes,
        )


def identify_card(mount_point: Path) -> CardIdentity:
    """
    识别 SD 卡稳定标识

    Args:
        mount_point: SD 卡挂载点

    Returns:
        :class:`CardIdentity`；无法识别时 ``reliable=False``，
        调用方应退回全量哈希。
    """
    if not mount_point.exists():
        logger.debug(
            "Mount point does not exist; cannot identify the card: %s", mount_point
        )
        return CardIdentity(
            card_id=None,
            source="unknown",
            reliable=False,
        )

    if IS_WINDOWS:
        return _identify_windows(mount_point)
    return _identify_linux(mount_point)
