"""
Linux systemd / udev 平台操作

把 root 检查、运行用户解析和 systemctl/udevadm 调用集中在这里，避免业务层
直接依赖 POSIX 模块。所有函数只在 Linux 上使用；其他平台的入口由调用方拦截。
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

# 系统级安装目录；测试通过参数注入临时目录，不会写这两个真实路径
UNIT_DIR = Path("/etc/systemd/system")
UDEV_RULES_DIR = Path("/etc/udev/rules.d")

# root 安装/卸载只调用固定绝对路径的系统工具，不通过继承 PATH 查找
SYSTEMCTL_EXECUTABLE = "/usr/bin/systemctl"
UDEVADM_EXECUTABLE = "/usr/bin/udevadm"
CLEAN_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
_CLEAN_SUBPROCESS_ENV = {
    "PATH": CLEAN_PATH,
    "LC_ALL": "C",
    "LANG": "C",
}

# root 所有的自动挂载 helper 安装目录与文件名；不得位于用户可写路径
UDEV_HELPER_DIR = Path("/usr/libexec/nas-photosync")
UDEV_HELPER_NAME = "nas-photosync-udev-helper"
UDEV_HELPER_PATH = UDEV_HELPER_DIR / UDEV_HELPER_NAME

# 定时任务单元名称
RECONCILE_SERVICE = "nas-photosync-reconcile.service"
RECONCILE_TIMER = "nas-photosync-reconcile.timer"
AUDIT_SERVICE = "nas-photosync-audit.service"
AUDIT_TIMER = "nas-photosync-audit.timer"

TIMER_UNITS = (RECONCILE_TIMER, AUDIT_TIMER)


class SystemIntegrationError(RuntimeError):
    """系统集成前置条件不满足或命令执行失败"""


def is_linux() -> bool:
    """
    判断当前平台是否为 Linux

    Returns:
        Linux 返回 ``True``；其他平台返回 ``False``
    """
    return sys.platform.startswith("linux")


def is_root() -> bool:
    """
    判断当前进程是否以 root 运行

    Returns:
        euid 为 0 时返回 ``True``；无 ``geteuid`` 的平台返回 ``False``
    """
    geteuid = getattr(os, "geteuid", None)
    return callable(geteuid) and geteuid() == 0


def resolve_run_user(
    explicit: str | None,
    environ: Mapping[str, str],
) -> tuple[str, str, Path]:
    """
    解析 systemd 单元的运行用户

    优先级为 ``--user`` > ``SUDO_USER``。直接以 root 登录运行且没有显式指定
    用户时拒绝继续，避免把服务安装到 root 或错误用户下。

    Args:
        explicit: 命令行 ``--user`` 的取值
        environ: 环境变量映射，通常为 ``os.environ``

    Returns:
        ``(用户名, 主组名, 主目录)``

    Raises:
        SystemIntegrationError: 用户为空、为 root、不存在或无法读取主目录
    """
    import grp
    import pwd

    name = (explicit or environ.get("SUDO_USER", "")).strip()
    if not name or name == "root":
        raise SystemIntegrationError(
            "cannot determine the run user; use sudo from a normal account "
            "or pass --user"
        )
    # Windows 的 typeshed 把 pwd/grp 视为空模块；本函数只在 Linux 上调用。
    # 用 getattr 取函数，避免在 Linux mypy 上留下无用的 type: ignore。
    getpwnam = getattr(pwd, "getpwnam")  # noqa: B009 - Windows typeshed 未暴露
    getgrgid = getattr(grp, "getgrgid")  # noqa: B009 - Windows typeshed 未暴露
    try:
        entry = getpwnam(name)
    except KeyError as exc:
        raise SystemIntegrationError(f"user not found: {name}") from exc

    home = Path(entry.pw_dir)
    if not home.is_dir():
        raise SystemIntegrationError(f"home directory not found: {home}")
    try:
        group = getgrgid(entry.pw_gid).gr_name
    except KeyError as exc:
        raise SystemIntegrationError(f"primary group not found for: {name}") from exc
    return name, group, home


def run_command(command: Sequence[str]) -> None:
    """
    以固定绝对路径和最小干净环境执行系统命令

    拒绝相对命令名，避免 root 执行安装/卸载时被继承 PATH 中的同名程序劫持；
    子进程只接收最小 ``PATH`` 与 C locale，不继承动态链接器或用户环境变量。

    Args:
        command: 命令与参数列表，不经过 shell；``command[0]`` 必须是绝对路径

    Raises:
        SystemIntegrationError: 命令不是绝对路径、不存在或返回非零
    """
    if not command or not command[0].startswith("/"):
        executable = command[0] if command else ""
        raise SystemIntegrationError(f"command must be an absolute path: {executable}")
    try:
        subprocess.run(
            list(command),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(_CLEAN_SUBPROCESS_ENV),
        )
    except FileNotFoundError as exc:
        raise SystemIntegrationError(f"command not found: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        message = f"command failed: {' '.join(command)}"
        if detail:
            message = f"{message}: {detail}"
        raise SystemIntegrationError(message) from exc
    except OSError as exc:
        raise SystemIntegrationError(
            f"cannot run command: {' '.join(command)}: {exc}"
        ) from exc


def reload_systemd() -> None:
    """重新加载 systemd 单元"""
    run_command([SYSTEMCTL_EXECUTABLE, "daemon-reload"])


def reload_udev() -> None:
    """重新加载 udev 规则"""
    run_command([UDEVADM_EXECUTABLE, "control", "--reload-rules"])


def enable_timers(units: Sequence[str] = TIMER_UNITS) -> None:
    """
    启用并立即启动定时器

    Args:
        units: timer 单元名称
    """
    run_command([SYSTEMCTL_EXECUTABLE, "enable", "--now", *units])


def disable_timers(units: Sequence[str] = TIMER_UNITS) -> None:
    """
    停止并禁用定时器

    Args:
        units: timer 单元名称
    """
    run_command([SYSTEMCTL_EXECUTABLE, "disable", "--now", *units])
