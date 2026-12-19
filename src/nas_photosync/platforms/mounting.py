#!/usr/bin/python3 -I
"""
Linux udev 自动挂载与卸载的底层操作

本模块只处理 Linux 块设备的只读挂载和卸载：校验设备名、文件系统类型与
可移动设备属性，通过绝对路径的 ``/usr/bin/mount`` / ``/usr/bin/umount`` /
``/usr/bin/findmnt`` / ``/usr/bin/lsblk`` / ``/usr/bin/udevadm`` 完成实际
操作。文件同时作为 root 所有的独立 helper 安装源（带
``#!/usr/bin/python3 -I`` shebang），只依赖标准库并使用最小干净子进程环境，
不读取用户配置，也不直接向终端输出文本；错误统一转换为
:class:`MountHelperError`，由上层命令入口决定退出码并写入 systemd journal。
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# systemd/udev 运行时使用的默认根目录；测试可传入临时路径替换
DEVICE_ROOT = Path("/dev")
SYS_BLOCK_ROOT = Path("/sys/class/block")
MOUNT_ROOT = Path("/run/nas-photosync/mnt")

# 与 udev 规则和卷枚举保持一致的候选文件系统
ALLOWED_FILESYSTEMS = frozenset({"exfat", "vfat", "ntfs"})

# 只读挂载选项：源卡永远只读消费，避免误写并降低自动挂载风险
MOUNT_OPTIONS = "ro,nosuid,nodev,noexec"

# 特权 helper 只调用固定的绝对路径系统工具，避免 PATH 劫持
LSBLK_EXECUTABLE = "/usr/bin/lsblk"
UDEVADM_EXECUTABLE = "/usr/bin/udevadm"
FINDMNT_EXECUTABLE = "/usr/bin/findmnt"
MOUNT_EXECUTABLE = "/usr/bin/mount"
UMOUNT_EXECUTABLE = "/usr/bin/umount"

# helper 外部命令使用的最小环境：不继承调用方的 PATH 或动态链接器变量
CLEAN_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
_CLEAN_SUBPROCESS_ENV = {
    "PATH": CLEAN_PATH,
    "LC_ALL": "C",
    "LANG": "C",
}

# 设备名必须是单个内核块设备名，禁止路径分隔符和路径穿越
_DEVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# udev 事件刚结束时短暂等待设备节点与 sysfs 就绪
_READY_RETRIES = 5
_READY_DELAY_SECONDS = 0.2


class MountHelperError(RuntimeError):
    """自动挂载/卸载校验失败或外部命令执行失败"""


@dataclass(frozen=True)
class BlockDeviceInfo:
    """
    ``lsblk`` 返回的候选块设备信息

    Attributes:
        fstype: 规范化后的文件系统类型（小写）
        tran: 规范化后的传输类型（小写），可能为空
        removable: 是否标记为可移动设备
        hotplug: 是否标记为热插拔设备
    """

    fstype: str
    tran: str
    removable: bool
    hotplug: bool


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """
    执行外部命令并捕获文本输出

    Args:
        command: 命令与参数列表，不经过 shell

    Returns:
        命令执行结果

    Raises:
        MountHelperError: 命令不存在或无法执行
    """
    if not command or not command[0].startswith("/"):
        executable = command[0] if command else ""
        raise MountHelperError(f"command must be an absolute path: {executable}")
    try:
        return subprocess.run(
            list(command),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(_CLEAN_SUBPROCESS_ENV),
        )
    except (FileNotFoundError, OSError) as exc:
        raise MountHelperError(f"command unavailable: {command[0]}: {exc}") from exc


def _command_detail(result: subprocess.CompletedProcess[str]) -> str:
    """
    提取失败命令的诊断文本

    Args:
        result: 命令执行结果

    Returns:
        stderr 优先、否则 stdout、否则兜底文本
    """
    detail = (result.stderr or result.stdout or "").strip()
    return detail or f"exit status {result.returncode}"


def validate_device_name(device: str) -> str:
    """
    校验内核块设备名

    Args:
        device: 设备名，例如 ``sdb1``、``mmcblk0p1``

    Returns:
        原样返回通过校验的设备名

    Raises:
        MountHelperError: 设备名格式非法
    """
    if not _DEVICE_NAME_RE.fullmatch(device):
        raise MountHelperError(f"invalid device name: {device!r}")
    return device


def _as_bool(value: object) -> bool:
    """
    将 ``lsblk --json`` 的布尔值字段转换为布尔类型

    不同 util-linux 版本可能输出 JSON 布尔值、整数或字符串，这里全部兼容。

    Args:
        value: JSON 字段值

    Returns:
        对应的布尔值
    """
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true"}
    return value is True or value == 1


def _wait_for_device_paths(sys_path: Path, device_path: Path) -> bool:
    """
    短暂等待 udev 事件后的 sysfs 路径与设备节点出现

    Args:
        sys_path: ``/sys/class/block/<设备>`` 路径
        device_path: ``/dev/<设备>`` 路径

    Returns:
        两者都已出现时返回 ``True``，重试耗尽返回 ``False``
    """
    for attempt in range(_READY_RETRIES):
        if sys_path.exists() and device_path.exists():
            return True
        if attempt + 1 < _READY_RETRIES:
            time.sleep(_READY_DELAY_SECONDS)
    return False


def _is_block_device(path: Path) -> bool:
    """
    判断路径是否为块设备节点

    Args:
        path: 待检查路径

    Returns:
        是块设备返回 ``True``；路径不存在、不可访问或不是块设备返回 ``False``
    """
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISBLK(mode)


def _read_lsblk_info(device_path: Path) -> BlockDeviceInfo:
    """
    读取块设备的文件系统与可移动属性

    Args:
        device_path: 设备路径，例如 ``/dev/sdb1``

    Returns:
        解析后的设备信息

    Raises:
        MountHelperError: ``lsblk`` 失败或输出结构异常
    """
    result = _run(
        [
            LSBLK_EXECUTABLE,
            "--json",
            "--nodeps",
            "--output",
            "FSTYPE,TRAN,RM,HOTPLUG",
            str(device_path),
        ]
    )
    if result.returncode != 0:
        raise MountHelperError(
            f"lsblk failed for {device_path}: {_command_detail(result)}"
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise MountHelperError(
            f"lsblk returned invalid JSON for {device_path}"
        ) from exc
    rows = payload.get("blockdevices") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise MountHelperError(f"lsblk returned no device info for {device_path}")
    row = rows[0]
    return BlockDeviceInfo(
        fstype=str(row.get("fstype") or "").strip().lower(),
        tran=str(row.get("tran") or "").strip().lower(),
        removable=_as_bool(row.get("rm")),
        hotplug=_as_bool(row.get("hotplug")),
    )


def _read_udev_properties(device_path: Path) -> dict[str, str]:
    """
    读取设备的 udev 属性

    ``udevadm`` 不可用或执行失败时返回空字典，调用方会按“缺少额外属性”
    处理，而不是直接判为错误。

    Args:
        device_path: 设备路径

    Returns:
        udev 属性键值对
    """
    try:
        result = _run(
            [
                UDEVADM_EXECUTABLE,
                "info",
                "--query=property",
                f"--name={device_path}",
            ]
        )
    except MountHelperError:
        return {}
    if result.returncode != 0:
        return {}
    properties: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        properties[key.strip()] = value.strip()
    return properties


def _validate_candidate_device(device_path: Path) -> BlockDeviceInfo:
    """
    校验设备是否为允许自动挂载的相机卡候选卷

    同时覆盖 udev 规则中的 USB/mmc、可移动/热插拔与
    ``ID_DRIVE_FLASH_SD=1`` 三类设备；文件系统只接受 exFAT/vfat/NTFS。

    Args:
        device_path: 设备路径

    Returns:
        设备信息

    Raises:
        MountHelperError: 文件系统或设备类型不允许
    """
    info = _read_lsblk_info(device_path)
    if info.fstype not in ALLOWED_FILESYSTEMS:
        raise MountHelperError(
            f"unsupported filesystem type for {device_path}: {info.fstype or 'unknown'}"
        )
    if info.tran in {"usb", "mmc"} or info.removable or info.hotplug:
        return info
    properties = _read_udev_properties(device_path)
    if properties.get("ID_DRIVE_FLASH_SD") == "1":
        return info
    raise MountHelperError(
        f"device is not a removable USB/mmc/Flash-SD volume: {device_path}"
    )


def _find_mount_targets(source: Path) -> list[str]:
    """
    查询挂载来源对应的所有挂载点

    Args:
        source: 设备路径

    Returns:
        挂载点字符串列表；未挂载时返回空列表

    Raises:
        MountHelperError: ``findmnt`` 执行失败
    """
    result = _run(
        [
            FINDMNT_EXECUTABLE,
            "--raw",
            "--noheadings",
            "--output",
            "TARGET",
            "--source",
            str(source),
        ]
    )
    if result.returncode == 1:
        return []
    if result.returncode != 0:
        raise MountHelperError(
            f"findmnt failed for {source}: {_command_detail(result)}"
        )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _remove_empty_dir(path: Path) -> None:
    """
    删除空的挂载点目录，非空或不存在时静默忽略

    Args:
        path: 待删除目录
    """
    try:
        path.rmdir()
    except OSError:
        return


def mount_udev_device(
    device: str,
    *,
    mount_root: Path = MOUNT_ROOT,
    device_root: Path = DEVICE_ROOT,
    sys_block_root: Path = SYS_BLOCK_ROOT,
) -> str:
    """
    以只读方式挂载 udev 触发设备

    已经挂载在其他路径（例如旧 fstab 或桌面 udisks2）时不重复挂载，返回
    提示文本让同步流程继续使用既有挂载点；只有 helper 自己在
    ``mount_root/device`` 创建的挂载会在后续清理阶段卸载。

    Args:
        device: 内核块设备名，例如 ``sdb1``
        mount_root: helper 挂载根目录
        device_root: 设备节点根目录
        sys_block_root: sysfs 块设备根目录

    Returns:
        写入 journal 的英文结果说明

    Raises:
        MountHelperError: 设备校验、挂载点准备或挂载命令失败
    """
    validate_device_name(device)
    device_path = device_root / device
    sys_path = sys_block_root / device
    if not _wait_for_device_paths(sys_path, device_path):
        raise MountHelperError(f"block device not ready: {device_path}")
    if not _is_block_device(device_path):
        raise MountHelperError(f"not a block device: {device_path}")
    info = _validate_candidate_device(device_path)

    existing = _find_mount_targets(device_path)
    if existing:
        return (
            f"Device {device} is already mounted at {existing[0]}; "
            "skipping helper mount"
        )

    mount_point = mount_root / device
    if mount_point.exists() and os.path.ismount(mount_point):
        raise MountHelperError(
            f"mount point already used by another mount: {mount_point}"
        )
    try:
        mount_root.mkdir(parents=True, exist_ok=True)
        mount_point.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MountHelperError(
            f"cannot prepare mount point {mount_point}: {exc}"
        ) from exc

    result = _run(
        [
            MOUNT_EXECUTABLE,
            "-o",
            MOUNT_OPTIONS,
            str(device_path),
            str(mount_point),
        ]
    )
    if result.returncode != 0:
        detail = _command_detail(result)
        _remove_empty_dir(mount_point)
        raise MountHelperError(
            f"mount failed for {device_path} ({info.fstype}): {detail}"
        )
    return (
        f"Mounted {device_path} ({info.fstype}) at {mount_point} "
        f"with options {MOUNT_OPTIONS}"
    )


def unmount_udev_device(
    device: str,
    *,
    mount_root: Path = MOUNT_ROOT,
    device_root: Path = DEVICE_ROOT,
) -> str:
    """
    卸载由 helper 创建的设备挂载

    只卸载 ``mount_root/device`` 这一路径；设备已移除、未挂载或挂载在
    其他位置时视为良性跳过，避免误卸载用户或系统管理的挂载。

    Args:
        device: 内核块设备名
        mount_root: helper 挂载根目录
        device_root: 设备节点根目录

    Returns:
        写入 journal 的英文结果说明

    Raises:
        MountHelperError: 设备名非法、``findmnt`` 失败或实际 ``umount`` 失败
    """
    validate_device_name(device)
    mount_point = mount_root / device
    device_path = device_root / device
    targets = _find_mount_targets(device_path)
    if str(mount_point) not in targets:
        _remove_empty_dir(mount_point)
        return f"Device {device} is not mounted by the udev helper; nothing to unmount"

    result = _run([UMOUNT_EXECUTABLE, str(mount_point)])
    if result.returncode != 0:
        raise MountHelperError(
            f"unmount failed for {mount_point}: {_command_detail(result)}"
        )
    _remove_empty_dir(mount_point)
    return f"Unmounted {mount_point} (via udev helper)"


def main(argv: Sequence[str] | None = None) -> int:
    """
    受保护 udev helper 的命令行入口

    安装后的独立 helper 只接受 ``mount`` / ``unmount`` 与单个设备名参数，
    成功时向 stdout 输出英文结果，失败时向 stderr 输出错误并返回 1；参数
    错误返回 2，便于 systemd journal 诊断。

    Args:
        argv: 参数列表；默认使用 ``sys.argv[1:]``

    Returns:
        进程退出码：0 成功、1 操作失败、2 参数错误
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] not in {"mount", "unmount"}:
        print(
            "usage: nas-photosync-udev-helper {mount|unmount} <device>",
            file=sys.stderr,
        )
        return 2
    action, device = args
    prefix = "udev-mount" if action == "mount" else "udev-unmount"
    try:
        if action == "mount":
            message = mount_udev_device(device)
        else:
            message = unmount_udev_device(device)
    except MountHelperError as exc:
        print(f"{prefix}: {exc}", file=sys.stderr)
        return 1
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
