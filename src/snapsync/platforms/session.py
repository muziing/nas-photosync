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

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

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

    # 环境变量完整时直接信任；这是 watch 模式最常见的情况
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
    if bus_address and runtime_dir is None and bus_address.startswith("unix:path="):
        bus_path = Path(bus_address[len("unix:path=") :])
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
