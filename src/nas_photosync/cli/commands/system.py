"""
``system`` 命令组

在没有仓库目录的 PyPI 安装环境中安装/卸载 udev 规则与 systemd 单元。
所有写操作都要求 root；``--dry-run`` 允许普通用户预览。
"""

from __future__ import annotations

import argparse
import logging

from nas_photosync.app import system as system_app
from nas_photosync.app.system import (
    ACTION_CREATE,
    ACTION_MISSING,
    ACTION_REMOVE,
    ACTION_UPDATE,
    InstallReport,
    build_context,
    command_text,
    install_timers,
    install_udev,
    managed_paths,
    resolve_executable,
    uninstall_timers,
    uninstall_udev,
)
from nas_photosync.app.udev_mount import (
    mount_udev_device,
    unmount_udev_device,
)
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr

logger = logging.getLogger(__name__)


def _print_report(report: InstallReport) -> None:
    """
    输出安装或卸载结果

    Args:
        report: 文件动作与命令列表
    """
    for action in report.actions:
        path = escape_control_characters(str(action.path))
        if action.action == ACTION_CREATE:
            print(tr("create: %(path)s", path=path))
        elif action.action == ACTION_UPDATE:
            print(tr("update: %(path)s", path=path))
        elif action.action == ACTION_REMOVE:
            print(tr("remove: %(path)s", path=path))
        elif action.action == ACTION_MISSING:
            print(tr("already absent: %(path)s", path=path))
        else:
            print(tr("unchanged: %(path)s", path=path))
        if action.backup is not None:
            print(
                tr(
                    "backup: %(path)s",
                    path=escape_control_characters(str(action.backup)),
                )
            )

    if report.dry_run:
        for command in report.commands:
            print(
                tr(
                    "would run: %(command)s",
                    command=escape_control_characters(command_text(command)),
                )
            )
        print(tr("Dry run: no changes were written."))
    else:
        for command in report.commands:
            print(
                tr(
                    "ran: %(command)s",
                    command=escape_control_characters(command_text(command)),
                )
            )


def _status(args: argparse.Namespace) -> int:
    """
    显示系统集成安装状态

    Args:
        args: 命令行参数

    Returns:
        0 表示查询成功
    """
    print(tr("Platform: Linux"))
    try:
        executable = resolve_executable(args.executable)
    except system_app.SystemIntegrationError:
        print(tr("Executable: not found"))
    else:
        print(
            tr(
                "Executable: %(path)s",
                path=escape_control_characters(str(executable)),
            )
        )

    print(tr("Managed files:"))
    for path in managed_paths():
        label = tr("installed") if path.exists() else tr("missing")
        print(f"  [{label}] {escape_control_characters(str(path))}")
    return 0


def _require_privileges(dry_run: bool) -> bool:
    """
    检查 root 权限

    Args:
        dry_run: 预览模式不需要 root

    Returns:
        有权限返回 ``True``；否则已输出提示并返回 ``False``
    """
    if dry_run or system_app.is_root():
        return True
    print(tr("Root privileges are required; rerun with sudo."))
    return False


def cmd_system(args: argparse.Namespace) -> int:
    """执行系统集成安装、卸载或状态查询"""
    if not system_app.is_linux():
        print(tr("System integration is only supported on Linux."))
        return 2

    action = getattr(args, "system_command", None)
    if action == "status":
        return _status(args)

    dry_run = bool(getattr(args, "dry_run", False))
    if not _require_privileges(dry_run):
        return 2

    if action in {"udev-mount", "udev-unmount"}:
        device = str(getattr(args, "device", ""))
        if action == "udev-mount":
            return mount_udev_device(device)
        return unmount_udev_device(device)

    try:
        if action == "install-udev":
            context = build_context(args.user, args.executable)
            report = install_udev(
                context,
                dry_run=dry_run,
                automount=bool(getattr(args, "automount", False)),
            )
            message = tr("udev rules and trigger service installed.")
        elif action == "uninstall-udev":
            report = uninstall_udev(dry_run=dry_run)
            message = tr("udev rules and trigger service removed.")
        elif action == "install-timers":
            context = build_context(args.user, args.executable)
            report = install_timers(context, dry_run=dry_run)
            message = tr("Timers installed and enabled.")
        elif action == "uninstall-timers":
            report = uninstall_timers(dry_run=dry_run)
            message = tr("Timers disabled and removed.")
        else:
            print(tr("Unknown system action."))
            return 2
    except system_app.SystemIntegrationError as exc:
        logger.error("system integration failed: %s", exc)
        print(
            tr(
                "Error: %(error)s",
                error=escape_control_characters(str(exc)),
            )
        )
        return 1

    _print_report(report)
    if not dry_run:
        print(message)
    return 0
