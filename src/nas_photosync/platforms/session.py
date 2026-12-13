"""
桌面会话探测

``watch`` 在用户终端中运行时天然拥有桌面会话环境，但 udev 触发的
systemd 服务即使以桌面用户身份运行，也不会继承 ``XDG_RUNTIME_DIR`` 和
``DBUS_SESSION_BUS_ADDRESS``。本模块负责发现当前用户可用的会话总线，
供桌面音频与系统通知后端使用。

探测失败不是错误：无头服务器、用户未登录或纯 SSH 场景都会返回 ``None``，
调用方应静默降级到蜂鸣器或仅记录日志。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# 系统级用户运行时目录的默认位置
DEFAULT_RUN_USER_ROOT = Path("/run/user")


@dataclass(frozen=True)
class DesktopSession:
    """一个可用的桌面会话环境"""

    runtime_dir: Path
    bus_address: str
    env: dict[str, str]


def _current_uid() -> int | None:
    """获取当前进程 UID；Windows 等平台没有 ``getuid`` 时返回 ``None``"""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    try:
        return int(getuid())
    except OSError:
        return None


def _first_bus_path(address: str) -> Path | None:
    """
    从 D-Bus 地址中提取第一个文件系统套接字路径

    D-Bus 地址可能包含多个候选项和 ``guid`` 等参数，例如
    ``unix:path=/run/user/1000/bus,guid=abc``。

    Args:
        address: ``DBUS_SESSION_BUS_ADDRESS`` 的值

    Returns:
        ``unix:path=...`` 形式的路径；其他形式（如 abstract）返回 ``None``
    """
    prefix = "unix:path="
    for entry in address.split(";"):
        entry = entry.strip()
        if not entry.startswith(prefix):
            continue
        raw_path = entry[len(prefix) :].split(",", 1)[0].strip()
        if raw_path:
            return Path(raw_path)
    return None


def _bus_address_available(address: str) -> bool:
    """
    判断 D-Bus 地址是否仍可使用

    对 ``unix:path=`` 检查套接字文件是否存在；``unix:abstract=`` 与其他
    传输方式无法用文件系统判断，按可用处理。多地址候选中任意一个可用即可。

    Args:
        address: ``DBUS_SESSION_BUS_ADDRESS`` 的值

    Returns:
        ``True`` 表示至少有一个可用地址
    """
    if not address.strip():
        return False

    entries = [entry.strip() for entry in address.split(";") if entry.strip()]
    if not entries:
        return False

    saw_unix_path = False
    for entry in entries:
        if entry.startswith("unix:path="):
            saw_unix_path = True
            path = _first_bus_path(entry)
            if path is not None and path.exists():
                return True
            continue
        # abstract 或非 unix 传输无法通过文件系统校验，直接视为可用
        return True
    return not saw_unix_path


def detect_desktop_session(
    *,
    environ: Mapping[str, str] | None = None,
    uid: int | None = None,
    run_user_root: Path | None = None,
) -> DesktopSession | None:
    """
    探测当前用户可用的桌面会话

    优先信任进程环境中的会话变量；缺失时检查 ``/run/user/<uid>/bus``，
    该路径在桌面用户登录后由 systemd-logind 创建。

    Args:
        environ: 待检查的环境变量映射，默认使用 ``os.environ``；便于测试
        uid: 目标用户 UID，默认使用当前进程 UID
        run_user_root: 用户运行时目录根路径，默认 ``/run/user``；便于测试

    Returns:
        可用的 :class:`DesktopSession`；没有会话总线时返回 ``None``
    """
    source = os.environ if environ is None else environ

    bus_address = str(source.get("DBUS_SESSION_BUS_ADDRESS", "")).strip()
    runtime_raw = str(source.get("XDG_RUNTIME_DIR", "")).strip()
    runtime_dir = Path(runtime_raw) if runtime_raw else None

    # udev 服务会固定注入会话变量；用户注销后路径可能已失效，不能盲信
    if bus_address and not _bus_address_available(bus_address):
        logger.debug("Ignoring stale session bus: %s", bus_address)
        bus_address = ""

    # 环境变量完整且总线存在时直接使用；这是 watch 模式最常见的情况
    if bus_address and runtime_dir is not None:
        return DesktopSession(
            runtime_dir=runtime_dir,
            bus_address=bus_address,
            env={
                "XDG_RUNTIME_DIR": str(runtime_dir),
                "DBUS_SESSION_BUS_ADDRESS": bus_address,
            },
        )

    # 只有总线地址时，尝试从 unix:path=... 推导运行时目录
    if bus_address and runtime_dir is None:
        bus_path = _first_bus_path(bus_address)
        if bus_path is not None:
            runtime_dir = bus_path.parent

    # 只有运行时目录时，检查标准的总线套接字
    if bus_address == "" and runtime_dir is not None:
        candidate = runtime_dir / "bus"
        if candidate.exists():
            bus_address = f"unix:path={candidate}"

    if bus_address and runtime_dir is not None:
        return DesktopSession(
            runtime_dir=runtime_dir,
            bus_address=bus_address,
            env={
                "XDG_RUNTIME_DIR": str(runtime_dir),
                "DBUS_SESSION_BUS_ADDRESS": bus_address,
            },
        )

    # 关键补救：systemd 服务没有会话变量，但用户已登录时总线仍然存在
    target_uid = _current_uid() if uid is None else uid
    if target_uid is None:
        return None

    root = DEFAULT_RUN_USER_ROOT if run_user_root is None else run_user_root
    bus_path = root / str(target_uid) / "bus"
    if not bus_path.exists():
        return None

    runtime_dir = bus_path.parent
    bus_address = f"unix:path={bus_path}"
    return DesktopSession(
        runtime_dir=runtime_dir,
        bus_address=bus_address,
        env={
            "XDG_RUNTIME_DIR": str(runtime_dir),
            "DBUS_SESSION_BUS_ADDRESS": bus_address,
        },
    )


def session_environment(session: DesktopSession | None) -> dict[str, str]:
    """
    构建子进程环境变量

    Args:
        session: 会话信息；为 ``None`` 时只返回当前进程环境

    Returns:
        可直接传给 ``subprocess`` 的环境变量字典
    """
    env = dict(os.environ)
    if session is not None:
        env.update(session.env)
    return env
