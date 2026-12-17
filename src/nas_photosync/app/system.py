"""
系统集成安装

把随 wheel 分发的 udev/systemd 模板渲染到系统目录，并调用
``platforms.systemd`` 完成重载与启用。模块本身不判断命令行参数，方便
CLI 与测试复用。
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path

from nas_photosync.platforms import systemd

# 对 CLI 暴露统一异常类型，避免 cli 层直接依赖 platforms
SystemIntegrationError = systemd.SystemIntegrationError

# 包内模板路径
UDEV_RULE_TEMPLATE = "udev/99-nas-photosync.rules"
TRIGGER_UNIT_TEMPLATE = "systemd/nas-photosync-trigger@.service"
AUTOMOUNT_DROPIN_TEMPLATE = "systemd/nas-photosync-trigger@.service.d/50-automount.conf"
TIMER_TEMPLATES = (
    "systemd/nas-photosync-reconcile.service",
    "systemd/nas-photosync-reconcile.timer",
    "systemd/nas-photosync-audit.service",
    "systemd/nas-photosync-audit.timer",
)

# 已安装文件名
UDEV_RULE_NAME = "99-nas-photosync.rules"
TRIGGER_UNIT_NAME = "nas-photosync-trigger@.service"
AUTOMOUNT_DROPIN_DIR_NAME = "nas-photosync-trigger@.service.d"
AUTOMOUNT_DROPIN_NAME = "50-automount.conf"
TIMER_FILE_NAMES = (
    systemd.RECONCILE_SERVICE,
    systemd.RECONCILE_TIMER,
    systemd.AUDIT_SERVICE,
    systemd.AUDIT_TIMER,
)

# 模板占位符；渲染后不得残留
TOKEN_RE = re.compile(r"@[A-Z][A-Z0-9_]*@")

# 文件动作标签
ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_UNCHANGED = "unchanged"
ACTION_REMOVE = "remove"
ACTION_MISSING = "missing"


@dataclass(frozen=True)
class SystemContext:
    """
    渲染 systemd 单元所需的运行环境

    Attributes:
        executable: 已安装的 ``nasphotosync`` 绝对路径
        user: systemd 服务运行用户
        group: 运行用户主组
        home: 运行用户主目录
    """

    executable: Path
    user: str
    group: str
    home: Path

    @property
    def executable_dir(self) -> Path:
        """返回可执行文件所在目录，用于渲染 PATH"""
        return self.executable.parent


@dataclass(frozen=True)
class FileAction:
    """
    单个受管文件的处理结果

    Attributes:
        path: 目标路径
        action: ``create`` / ``update`` / ``unchanged`` / ``remove`` / ``missing``
        backup: 覆盖前生成的备份路径；没有备份时为 ``None``
    """

    path: Path
    action: str
    backup: Path | None = None


@dataclass(frozen=True)
class InstallReport:
    """
    安装或卸载结果

    Attributes:
        actions: 受管文件动作
        commands: 已执行或将被执行的系统命令
        dry_run: 是否为预览模式
    """

    actions: list[FileAction] = field(default_factory=list)
    commands: list[list[str]] = field(default_factory=list)
    dry_run: bool = False


def is_linux() -> bool:
    """
    判断当前平台是否支持系统集成

    Returns:
        Linux 返回 ``True``
    """
    return systemd.is_linux()


def is_root() -> bool:
    """
    判断当前进程是否有 root 权限

    Returns:
        euid 为 0 时返回 ``True``
    """
    return systemd.is_root()


def resolve_executable(explicit: str | None) -> Path:
    """
    解析已安装的 ``nasphotosync`` 可执行文件

    优先级为 ``--executable`` > ``PATH`` 中的 ``nasphotosync`` > ``sys.argv[0]``。

    Args:
        explicit: 命令行显式指定的路径

    Returns:
        绝对路径

    Raises:
        SystemIntegrationError: 找不到文件或路径不是普通文件
    """
    if explicit:
        candidate = Path(explicit).expanduser()
    else:
        found = shutil.which("nasphotosync")
        candidate = Path(found) if found else Path(sys.argv[0])
    resolved = candidate.resolve()
    if not resolved.is_file():
        raise systemd.SystemIntegrationError(
            f"nasphotosync executable not found: {resolved}; pass --executable"
        )
    return resolved


def build_context(
    user: str | None,
    executable: str | None,
    *,
    environ: Mapping[str, str] | None = None,
) -> SystemContext:
    """
    构建渲染上下文

    Args:
        user: 命令行 ``--user`` 的取值
        executable: 命令行 ``--executable`` 的取值
        environ: 环境变量映射，默认使用 ``os.environ``

    Returns:
        渲染上下文

    Raises:
        SystemIntegrationError: 用户或可执行文件无法确定
    """
    env = os.environ if environ is None else environ
    run_user, run_group, home = systemd.resolve_run_user(user, env)
    return SystemContext(
        executable=resolve_executable(executable),
        user=run_user,
        group=run_group,
        home=home,
    )


def read_template(name: str) -> str:
    """
    读取包内模板

    Args:
        name: 相对包根目录的路径，例如 ``systemd/xxx.service``

    Returns:
        模板文本

    Raises:
        SystemIntegrationError: 模板缺失或不可读
    """
    try:
        resource = resources.files("nas_photosync")
        for part in name.split("/"):
            resource = resource.joinpath(part)
        return resource.read_text(encoding="utf-8")
    except OSError as exc:
        raise systemd.SystemIntegrationError(f"template not found: {name}") from exc


def render_template(template: str, context: SystemContext) -> str:
    """
    替换模板中的运行环境占位符

    Args:
        template: 模板文本
        context: 渲染上下文

    Returns:
        渲染后的文本

    Raises:
        SystemIntegrationError: 渲染后仍有未知占位符
    """
    rendered = (
        template.replace("@EXECUTABLE@", str(context.executable))
        .replace("@EXECUTABLE_DIR@", str(context.executable_dir))
        .replace("@RUN_USER@", context.user)
        .replace("@RUN_GROUP@", context.group)
        .replace("@RUN_HOME@", str(context.home))
    )
    leftover = TOKEN_RE.search(rendered)
    if leftover is not None:
        raise systemd.SystemIntegrationError(
            f"unknown template placeholder: {leftover.group(0)}"
        )
    return rendered


def _timestamp() -> str:
    """返回备份文件使用的时间戳"""
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _atomic_write(path: Path, content: str) -> None:
    """
    以临时文件 + 原子替换写入文本

    Args:
        path: 目标路径
        content: 文件内容
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.chmod(0o644)
    temporary.replace(path)


def write_file(path: Path, content: str, *, dry_run: bool) -> FileAction:
    """
    创建或更新受管文件

    已存在且内容不同时会先保存 ``.bak.<时间戳>`` 备份；内容相同时不改动，
    保证重复安装幂等。

    Args:
        path: 目标路径
        content: 期望内容
        dry_run: 为 ``True`` 时只报告动作，不写磁盘

    Returns:
        文件动作
    """
    if not path.exists():
        if not dry_run:
            _atomic_write(path, content)
        return FileAction(path=path, action=ACTION_CREATE)

    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        current = ""
    if current == content:
        return FileAction(path=path, action=ACTION_UNCHANGED)

    backup = path.with_name(f"{path.name}.bak.{_timestamp()}")
    if not dry_run:
        backup.write_text(current, encoding="utf-8")
        _atomic_write(path, content)
    return FileAction(path=path, action=ACTION_UPDATE, backup=backup)


def remove_file(path: Path, *, dry_run: bool) -> FileAction:
    """
    删除受管文件

    Args:
        path: 目标路径
        dry_run: 为 ``True`` 时只报告动作，不删除

    Returns:
        文件动作
    """
    if not path.exists():
        return FileAction(path=path, action=ACTION_MISSING)
    if not dry_run:
        path.unlink()
    return FileAction(path=path, action=ACTION_REMOVE)


def automount_dropin_path(unit_dir: Path) -> Path:
    """
    返回 automount drop-in 的目标路径

    Args:
        unit_dir: systemd 单元目录

    Returns:
        ``<unit_dir>/nas-photosync-trigger@.service.d/50-automount.conf``
    """
    return unit_dir / AUTOMOUNT_DROPIN_DIR_NAME / AUTOMOUNT_DROPIN_NAME


def _remove_empty_dir(path: Path, *, dry_run: bool) -> None:
    """
    删除卸载后遗留的空目录

    Args:
        path: 待清理目录
        dry_run: 为 ``True`` 时不修改文件系统
    """
    if dry_run or not path.is_dir():
        return
    try:
        path.rmdir()
    except OSError:
        # 目录非空或权限变化时保留原状，不影响卸载结果
        return


def install_udev(
    context: SystemContext,
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
    dry_run: bool = False,
    automount: bool = False,
) -> InstallReport:
    """
    安装 udev 规则与触发服务

    Args:
        context: 渲染上下文
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录
        dry_run: 只预览，不写文件、不执行命令
        automount: 为 ``True`` 时同时写入自动挂载/卸载 drop-in

    Returns:
        安装报告
    """
    actions = [
        write_file(
            rules_dir / UDEV_RULE_NAME,
            render_template(read_template(UDEV_RULE_TEMPLATE), context),
            dry_run=dry_run,
        ),
        write_file(
            unit_dir / TRIGGER_UNIT_NAME,
            render_template(read_template(TRIGGER_UNIT_TEMPLATE), context),
            dry_run=dry_run,
        ),
    ]
    if automount:
        actions.append(
            write_file(
                automount_dropin_path(unit_dir),
                render_template(read_template(AUTOMOUNT_DROPIN_TEMPLATE), context),
                dry_run=dry_run,
            )
        )
    commands = [
        ["udevadm", "control", "--reload-rules"],
        ["systemctl", "daemon-reload"],
    ]
    if not dry_run:
        systemd.reload_udev()
        systemd.reload_systemd()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def uninstall_udev(
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
    dry_run: bool = False,
) -> InstallReport:
    """
    移除 udev 规则、触发服务与自动挂载 drop-in

    Args:
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录
        dry_run: 只预览，不删除文件、不执行命令

    Returns:
        卸载报告；没有任何受管文件时不执行重载命令
    """
    dropin = automount_dropin_path(unit_dir)
    actions = [
        remove_file(rules_dir / UDEV_RULE_NAME, dry_run=dry_run),
        remove_file(unit_dir / TRIGGER_UNIT_NAME, dry_run=dry_run),
        remove_file(dropin, dry_run=dry_run),
    ]
    if all(action.action == ACTION_MISSING for action in actions):
        return InstallReport(actions=actions, dry_run=dry_run)

    _remove_empty_dir(dropin.parent, dry_run=dry_run)
    commands = [
        ["udevadm", "control", "--reload-rules"],
        ["systemctl", "daemon-reload"],
    ]
    if not dry_run:
        systemd.reload_udev()
        systemd.reload_systemd()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def _timer_files(unit_dir: Path) -> list[tuple[Path, str]]:
    """
    返回定时任务模板与目标路径

    Args:
        unit_dir: systemd 单元目录

    Returns:
        ``(目标路径, 模板文本)`` 列表
    """
    return [
        (unit_dir / name, read_template(template))
        for template, name in zip(TIMER_TEMPLATES, TIMER_FILE_NAMES, strict=True)
    ]


def install_timers(
    context: SystemContext,
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    dry_run: bool = False,
) -> InstallReport:
    """
    安装并启用每日对账、每周审计定时器

    Args:
        context: 渲染上下文
        unit_dir: systemd 单元目录
        dry_run: 只预览，不写文件、不执行命令

    Returns:
        安装报告
    """
    actions = [
        write_file(path, render_template(template, context), dry_run=dry_run)
        for path, template in _timer_files(unit_dir)
    ]
    commands = [
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "--now", *systemd.TIMER_UNITS],
    ]
    if not dry_run:
        systemd.reload_systemd()
        systemd.enable_timers()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def uninstall_timers(
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    dry_run: bool = False,
) -> InstallReport:
    """
    停止、禁用并移除定时维护单元

    Args:
        unit_dir: systemd 单元目录
        dry_run: 只预览，不删除文件、不执行命令

    Returns:
        卸载报告；没有任何受管文件时不执行 systemctl 命令
    """
    actions = [
        remove_file(unit_dir / name, dry_run=dry_run) for name in TIMER_FILE_NAMES
    ]
    if all(action.action == ACTION_MISSING for action in actions):
        return InstallReport(actions=actions, dry_run=dry_run)

    # 只有 timer 文件存在时才需要 disable；如果只剩 service 文件，
    # 直接删除即可，避免对不存在的单元执行 systemctl 失败。
    has_timer = any(
        action.action == ACTION_REMOVE and action.path.name in systemd.TIMER_UNITS
        for action in actions
    )
    commands: list[list[str]] = []
    if has_timer:
        commands.append(["systemctl", "disable", "--now", *systemd.TIMER_UNITS])
    commands.append(["systemctl", "daemon-reload"])
    if not dry_run:
        if has_timer:
            systemd.disable_timers()
        systemd.reload_systemd()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def managed_paths(
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
) -> list[Path]:
    """
    列出所有受管文件路径

    Args:
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录

    Returns:
        规则、触发服务、自动挂载 drop-in 与定时任务单元路径
    """
    return [
        rules_dir / UDEV_RULE_NAME,
        unit_dir / TRIGGER_UNIT_NAME,
        automount_dropin_path(unit_dir),
        *(unit_dir / name for name in TIMER_FILE_NAMES),
    ]


def command_text(command: Sequence[str]) -> str:
    """
    把命令列表格式化为可读文本

    Args:
        command: 命令与参数

    Returns:
        以空格连接的字符串
    """
    return " ".join(command)
