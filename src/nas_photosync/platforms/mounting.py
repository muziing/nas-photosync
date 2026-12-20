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

import errno
import json
import os
import re
import stat
import subprocess
import sys
import time
import unicodedata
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

# 自动挂载根目录保持 root/helper 所有且仅可遍历，防止运行用户替换挂载点；
# 挂载点目录归 helper 所有 0700，卡内文件权限由 uid/gid/umask=077 授权运行用户
MOUNT_ROOT_MODE = 0o711
MOUNT_POINT_MODE = 0o700

# 挂载后按运行用户隔离权限使用的 umask
MOUNT_UMASK = "077"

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

# 运行用户名/组名（或数字 ID）的保守字符集合
_ACCOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

# udev 事件刚结束时短暂等待设备节点与 sysfs 就绪
_READY_RETRIES = 5
_READY_DELAY_SECONDS = 0.2


class MountHelperError(RuntimeError):
    """自动挂载/卸载校验失败或外部命令执行失败"""


def _escape_output(text: str) -> str:
    """
    转义 helper 输出文本中的控制字符

    本模块会作为独立可执行文件安装到 ``/usr/libexec/nas-photosync/``，
    仅能依赖标准库、不能导入包内 ``core.filenames``；这里保留一份最小
    转义实现，避免设备信息或外部命令错误文本伪造 journal 行或污染终端。

    Args:
        text: 待输出文本

    Returns:
        控制字符、行分隔符与代理项已转义的文本
    """
    pieces: list[str] = []
    for char in text:
        if char == "\n":
            pieces.append("\\n")
            continue
        if char == "\r":
            pieces.append("\\r")
            continue
        if char == "\t":
            pieces.append("\\t")
            continue
        code = ord(char)
        if (
            code < 0x20
            or 0x7F <= code <= 0x9F
            or 0xD800 <= code <= 0xDFFF
            or code in (0x2028, 0x2029)
            or unicodedata.category(char) == "Cf"
        ):
            if code <= 0xFF:
                pieces.append(f"\\x{code:02x}")
            elif code <= 0xFFFF:
                pieces.append(f"\\u{code:04x}")
            else:
                pieces.append(f"\\U{code:08x}")
            continue
        pieces.append(char)
    return "".join(pieces)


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


def _validate_account_id(value: object, label: str) -> int:
    """
    校验数值形式的用户/组 ID

    Args:
        value: 待校验值
        label: 字段名称，用于错误信息

    Returns:
        合法的非负整数 ID

    Raises:
        MountHelperError: 不是合法的非布尔整数或超出合理范围
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise MountHelperError(f"invalid {label}: {value!r}")
    if value < 0 or value > 0xFFFFFFFE:
        raise MountHelperError(f"invalid {label}: {value!r}")
    return value


def build_mount_options(uid: int, gid: int) -> str:
    """
    构造自动挂载选项并按运行用户隔离权限

    在只读与 ``nosuid,nodev,noexec`` 基础上追加 ``uid``、``gid`` 与
    ``umask=077``，确保卡内文件只对运行用户可读，其他本地用户无法遍历
    0700 的挂载根目录或读取文件。

    Args:
        uid: 运行用户数字 UID
        gid: 运行用户主组数字 GID

    Returns:
        完整的 ``mount -o`` 选项字符串
    """
    safe_uid = _validate_account_id(uid, "uid")
    safe_gid = _validate_account_id(gid, "gid")
    return f"{MOUNT_OPTIONS},uid={safe_uid},gid={safe_gid},umask={MOUNT_UMASK}"


def _resolve_mount_owner(
    run_uid: int | None,
    run_gid: int | None,
) -> tuple[int, int]:
    """
    解析挂载文件系统归属的运行用户 UID/GID

    优先使用调用方显式传入的 UID/GID（systemd drop-in 传入运行用户名，
    由 :func:`_resolve_account_ids` 解析）；手工 ``sudo system udev-mount``
    兼容入口在未提供时使用 ``SUDO_UID``/``SUDO_GID``，最后回退到当前进程
    有效 UID/GID。

    Args:
        run_uid: 显式 UID 或 ``None``
        run_gid: 显式 GID 或 ``None``

    Returns:
        ``(uid, gid)`` 元组

    Raises:
        MountHelperError: 只提供其中一个 ID 或 ID 非法
    """
    if run_uid is None and run_gid is None:
        sudo_uid = os.environ.get("SUDO_UID", "").strip()
        sudo_gid = os.environ.get("SUDO_GID", "").strip()
        if sudo_uid.isdigit() and sudo_gid.isdigit():
            return (
                _validate_account_id(int(sudo_uid), "uid"),
                _validate_account_id(int(sudo_gid), "gid"),
            )
        get_uid = getattr(os, "geteuid", None)
        get_gid = getattr(os, "getegid", None)
        effective_uid = int(get_uid()) if callable(get_uid) else 0
        effective_gid = int(get_gid()) if callable(get_gid) else 0
        return (
            _validate_account_id(effective_uid, "uid"),
            _validate_account_id(effective_gid, "gid"),
        )
    if run_uid is None or run_gid is None:
        raise MountHelperError("both uid and gid must be provided together")
    return (
        _validate_account_id(run_uid, "uid"),
        _validate_account_id(run_gid, "gid"),
    )


def _resolve_account_ids(run_user: str, run_group: str) -> tuple[int, int]:
    """
    把运行用户名/组名（或数字 ID）解析为 UID/GID

    Args:
        run_user: 运行用户名或数字 UID
        run_group: 运行主组名或数字 GID

    Returns:
        ``(uid, gid)`` 元组

    Raises:
        MountHelperError: 名称含非法字符、无法解析或平台不支持查询
    """
    if _ACCOUNT_NAME_RE.fullmatch(run_user) is None or (
        _ACCOUNT_NAME_RE.fullmatch(run_group) is None
    ):
        raise MountHelperError(
            f"invalid run user or group name: {run_user!r}/{run_group!r}"
        )
    try:
        if run_user.isdigit():
            uid = int(run_user)
        else:
            import pwd

            uid = int(pwd.getpwnam(run_user).pw_uid)
        if run_group.isdigit():
            gid = int(run_group)
        else:
            import grp

            gid = int(grp.getgrnam(run_group).gr_gid)
    except (ImportError, KeyError, OSError, ValueError) as exc:
        raise MountHelperError(
            f"cannot resolve run user/group: {run_user!r}/{run_group!r}"
        ) from exc
    return (
        _validate_account_id(uid, "uid"),
        _validate_account_id(gid, "gid"),
    )


def _effective_owner() -> tuple[int, int]:
    """
    返回 helper 进程有效 UID/GID

    root 前缀下 helper 以 root 运行，挂载根与挂载点应归 root 所有；测试或
    非 root 直接调用时使用当前进程有效 ID，缺少 POSIX getter 时回退 0/0。

    Returns:
        ``(uid, gid)`` 元组
    """
    get_uid = getattr(os, "geteuid", None)
    get_gid = getattr(os, "getegid", None)
    uid = int(get_uid()) if callable(get_uid) else 0
    gid = int(get_gid()) if callable(get_gid) else 0
    return _validate_account_id(uid, "uid"), _validate_account_id(gid, "gid")


def _open_directory_flags() -> int:
    """返回 POSIX 不跟随符号链接的目录打开标志"""
    return (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _dir_open_error_reason(exc: OSError) -> str:
    """把目录打开错误转换为不泄露路径细节的稳定描述"""
    if exc.errno in {errno.ELOOP, errno.ENOTDIR, errno.EEXIST}:
        return "not a real directory"
    return str(exc)


def _open_private_mount_dir(
    path: Path,
    uid: int,
    gid: int,
    label: str,
    *,
    mode: int,
    parent: tuple[int, str] | None = None,
) -> tuple[int, os.stat_result]:
    """
    以目录 fd 创建/打开并收紧私有挂载目录

    POSIX 下使用 ``O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC`` 打开目录，再通过
    ``fstat``/``fchown``/``fchmod`` 在同一个 fd 上校验类型与属主并设置权限，
    消除 ``lstat`` 与路径 ``chown``/``chmod`` 之间的符号链接替换窗口。
    ``parent=(parent_fd, name)`` 时在已打开且已校验的父目录 fd 下创建/打开
    子目录（挂载点），避免父目录被运行用户替换。Windows 无 POSIX 权限
    语义，仅校验非符号链接目录并返回占位 fd ``-1``。

    Args:
        path: 目标目录路径
        uid: 期望目录属主 UID
        gid: 期望目录属组 GID
        label: 目录用途描述（挂载根目录/挂载点）
        mode: 目录权限位
        parent: 可选的已校验父目录 fd 与子目录名

    Returns:
        ``(fd, fstat/lstat 结果)``；Windows 下 fd 为 ``-1``

    Raises:
        MountHelperError: 非绝对路径、符号链接/非目录或创建/收紧失败
    """
    if not path.is_absolute():
        raise MountHelperError(f"{label} must be an absolute path: {path}")
    target = path / parent[1] if parent is not None else path
    if os.name == "nt":
        try:
            target.mkdir(parents=True, exist_ok=True, mode=mode)
        except FileExistsError as exc:
            raise MountHelperError(
                f"cannot prepare {label} {path}: not a real directory"
            ) from exc
        except OSError as exc:
            raise MountHelperError(f"cannot prepare {label} {path}: {exc}") from exc
        try:
            info = target.lstat()
        except OSError as exc:
            raise MountHelperError(f"cannot prepare {label} {path}: {exc}") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise MountHelperError(
                f"cannot prepare {label} {path}: not a real directory"
            )
        return -1, info

    if parent is None:
        try:
            path.mkdir(parents=True, exist_ok=True, mode=mode)
        except FileExistsError as exc:
            raise MountHelperError(
                f"cannot prepare {label} {path}: not a real directory"
            ) from exc
        except OSError as exc:
            raise MountHelperError(f"cannot prepare {label} {path}: {exc}") from exc
        try:
            fd = os.open(path, _open_directory_flags())
        except OSError as exc:
            raise MountHelperError(
                f"cannot prepare {label} {path}: {_dir_open_error_reason(exc)}"
            ) from exc
    else:
        parent_fd, name = parent
        try:
            os.mkdir(name, mode, dir_fd=parent_fd)
        except FileExistsError:
            pass
        except OSError as exc:
            raise MountHelperError(f"cannot prepare {label} {path}: {exc}") from exc
        try:
            fd = os.open(name, _open_directory_flags(), dir_fd=parent_fd)
        except OSError as exc:
            raise MountHelperError(
                f"cannot prepare {label} {path}: {_dir_open_error_reason(exc)}"
            ) from exc

    try:
        try:
            info = os.fstat(fd)
        except OSError as exc:
            raise MountHelperError(f"cannot access {label} {path}: {exc}") from exc
        if not stat.S_ISDIR(info.st_mode):
            raise MountHelperError(
                f"cannot prepare {label} {path}: not a real directory"
            )
        try:
            if (info.st_uid, info.st_gid) != (uid, gid):
                os.fchown(fd, uid, gid)
            os.fchmod(fd, mode)
            return fd, os.fstat(fd)
        except OSError as exc:
            raise MountHelperError(f"cannot secure {label} {path}: {exc}") from exc
    except BaseException:
        os.close(fd)
        raise


def _prepare_private_mount_dir(
    path: Path,
    uid: int,
    gid: int,
    label: str,
    *,
    mode: int = MOUNT_POINT_MODE,
) -> None:
    """
    创建并收紧私有挂载目录（fd 基础实现的便捷封装）

    Args:
        path: 待准备的目录路径
        uid: 期望目录属主 UID
        gid: 期望目录属组 GID
        label: 目录用途描述
        mode: 目录权限位，默认 ``0700``

    Raises:
        MountHelperError: 路径非法、符号链接/非目录或无法创建/收紧
    """
    fd, _info = _open_private_mount_dir(path, uid, gid, label, mode=mode)
    if fd >= 0:
        os.close(fd)


def _verify_mount_paths(
    mount_root: Path,
    root_fd: int,
    root_info: os.stat_result,
    mount_point: Path,
    device: str,
    mount_fd: int,
    mount_info: os.stat_result,
) -> None:
    """
    在启动 ``mount`` 前复核目录 fd 与路径 inode 未被替换

    POSIX 下同时校验挂载根路径仍指向已打开的 root fd，以及挂载点目录项
    （按已打开的 root fd + ``follow_symlinks=False`` 查询）仍与挂载点 fd
    具有相同 inode/device 且不是符号链接；任一处发生变化即安全失败。

    Args:
        mount_root: 挂载根目录路径
        root_fd: 已打开的挂载根目录 fd（Windows 为 ``-1``）
        root_info: 准备阶段记录的挂载根 fstat/lstat 结果
        mount_point: 挂载点路径
        device: 挂载点子目录名（设备名）
        mount_fd: 已打开的挂载点目录 fd（Windows 为 ``-1``）
        mount_info: 准备阶段记录的挂载点 fstat/lstat 结果

    Raises:
        MountHelperError: 目录在挂载前被替换为符号链接或其他 inode
    """
    if os.name != "nt" and root_fd >= 0 and mount_fd >= 0:
        try:
            root_path_info = os.lstat(mount_root)
            entry_info = os.stat(device, dir_fd=root_fd, follow_symlinks=False)
            held_info = os.fstat(mount_fd)
        except OSError as exc:
            raise MountHelperError(
                f"mount directories changed before mount: {exc}"
            ) from exc
        root_identity = (root_info.st_dev, root_info.st_ino)
        mount_identity = (mount_info.st_dev, mount_info.st_ino)
        if (
            stat.S_ISLNK(root_path_info.st_mode)
            or not stat.S_ISDIR(root_path_info.st_mode)
            or (root_path_info.st_dev, root_path_info.st_ino) != root_identity
            or stat.S_ISLNK(entry_info.st_mode)
            or not stat.S_ISDIR(entry_info.st_mode)
            or (entry_info.st_dev, entry_info.st_ino) != mount_identity
            or (held_info.st_dev, held_info.st_ino) != mount_identity
        ):
            raise MountHelperError(f"mount point changed before mount: {mount_point}")
        return
    for path, info, label in (
        (mount_root, root_info, "mount root"),
        (mount_point, mount_info, "mount point"),
    ):
        try:
            current = os.lstat(path)
        except OSError as exc:
            raise MountHelperError(
                f"{label} changed before mount: {path}: {exc}"
            ) from exc
        if (
            stat.S_ISLNK(current.st_mode)
            or not stat.S_ISDIR(current.st_mode)
            or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino)
        ):
            raise MountHelperError(f"{label} changed before mount: {path}")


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
    run_uid: int | None = None,
    run_gid: int | None = None,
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
        run_uid: 挂载文件系统归属的运行用户 UID；``None`` 时按兼容规则解析
        run_gid: 运行用户主组 GID；``None`` 时按兼容规则解析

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
    owner_uid, owner_gid = _resolve_mount_owner(run_uid, run_gid)
    options = build_mount_options(owner_uid, owner_gid)
    dir_uid, dir_gid = _effective_owner()
    root_fd = -1
    mount_fd = -1
    try:
        root_fd, root_info = _open_private_mount_dir(
            mount_root,
            dir_uid,
            dir_gid,
            "mount root",
            mode=MOUNT_ROOT_MODE,
        )
        try:
            if root_fd >= 0:
                mount_fd, mount_info = _open_private_mount_dir(
                    mount_point,
                    dir_uid,
                    dir_gid,
                    "mount point",
                    mode=MOUNT_POINT_MODE,
                    parent=(root_fd, device),
                )
            else:
                mount_fd, mount_info = _open_private_mount_dir(
                    mount_point,
                    dir_uid,
                    dir_gid,
                    "mount point",
                    mode=MOUNT_POINT_MODE,
                )
        except MountHelperError as exc:
            raise MountHelperError(
                f"cannot prepare mount point {mount_point}: {exc}"
            ) from exc

        _verify_mount_paths(
            mount_root,
            root_fd,
            root_info,
            mount_point,
            device,
            mount_fd,
            mount_info,
        )
        result = _run(
            [
                MOUNT_EXECUTABLE,
                "-o",
                options,
                "--",
                str(device_path),
                str(mount_point),
            ]
        )
    finally:
        for fd in (mount_fd, root_fd):
            if fd >= 0:
                os.close(fd)
    if result.returncode != 0:
        detail = _command_detail(result)
        _remove_empty_dir(mount_point)
        raise MountHelperError(
            f"mount failed for {device_path} ({info.fstype}): {detail}"
        )
    return (
        f"Mounted {device_path} ({info.fstype}) at {mount_point} with options {options}"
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

    result = _run([UMOUNT_EXECUTABLE, "--", str(mount_point)])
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
    usage = (
        "usage: nas-photosync-udev-helper {mount|unmount} <device>"
        " [<run_user> <run_group>]"
    )
    action = args[0] if args else ""
    valid_args = (action == "unmount" and len(args) == 2) or (
        action == "mount" and len(args) in {2, 4}
    )
    if not valid_args:
        print(usage, file=sys.stderr)
        return 2
    device = args[1]
    prefix = "udev-mount" if action == "mount" else "udev-unmount"
    try:
        if action == "mount" and len(args) == 4:
            uid, gid = _resolve_account_ids(args[2], args[3])
            message = mount_udev_device(device, run_uid=uid, run_gid=gid)
        elif action == "mount":
            message = mount_udev_device(device)
        else:
            message = unmount_udev_device(device)
    except MountHelperError as exc:
        print(
            f"{prefix}: {_escape_output(str(exc))}",
            file=sys.stderr,
        )
        return 1
    print(_escape_output(message))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
