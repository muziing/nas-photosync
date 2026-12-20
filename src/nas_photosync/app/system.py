"""
系统集成安装

把随 wheel 分发的 udev/systemd 模板渲染到系统目录，并调用
``platforms.systemd`` 完成重载与启用。模块本身不判断命令行参数，方便
CLI 与测试复用。
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from importlib import resources
from pathlib import Path

from nas_photosync.core.fsutil import atomic_writer
from nas_photosync.platforms import systemd

logger = logging.getLogger(__name__)

# 对 CLI 暴露统一异常类型，避免 cli 层直接依赖 platforms
SystemIntegrationError = systemd.SystemIntegrationError

# 包内模板路径
UDEV_RULE_TEMPLATE = "udev/99-nas-photosync.rules"
TRIGGER_UNIT_TEMPLATE = "systemd/nas-photosync-trigger@.service"
AUTOMOUNT_DROPIN_TEMPLATE = "systemd/nas-photosync-trigger@.service.d/50-automount.conf"
UDEV_HELPER_SOURCE = "platforms/mounting.py"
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
        udev_helper: root 所有的受保护自动挂载 helper 路径
    """

    executable: Path
    user: str
    group: str
    home: Path
    udev_helper: Path = systemd.UDEV_HELPER_PATH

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


def _escape_systemd_value(field: str, value: str) -> str:
    """
    校验并转义写入 systemd 单元的占位符取值

    拒绝换行、NUL 与其他 ASCII/C1 控制字符，避免向单元注入额外指令；
    字面量 ``%`` 转义为 ``%%``，防止被 systemd 当作说明符展开。

    Args:
        field: 占位符名称，用于错误信息
        value: 待写入的原始文本

    Returns:
        可安全替换进模板的文本

    Raises:
        SystemIntegrationError: 取值包含控制字符
    """
    if any(ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F for char in value):
        raise systemd.SystemIntegrationError(
            f"invalid control character in template value for {field}"
        )
    return value.replace("%", "%%")


def render_template(template: str, context: SystemContext) -> str:
    """
    替换模板中的运行环境占位符

    Args:
        template: 模板文本
        context: 渲染上下文

    Returns:
        渲染后的文本

    Raises:
        SystemIntegrationError: 占位符取值含控制字符或渲染后仍有未知占位符
    """
    rendered = (
        template.replace(
            "@CLI_COMMAND@",
            _escape_systemd_value("@CLI_COMMAND@", str(context.executable)),
        )
        .replace(
            "@CLI_BIN_DIR@",
            _escape_systemd_value("@CLI_BIN_DIR@", str(context.executable_dir)),
        )
        .replace("@RUN_USER@", _escape_systemd_value("@RUN_USER@", context.user))
        .replace("@RUN_GROUP@", _escape_systemd_value("@RUN_GROUP@", context.group))
        .replace("@RUN_HOME@", _escape_systemd_value("@RUN_HOME@", str(context.home)))
        .replace(
            "@UDEV_HELPER@",
            _escape_systemd_value("@UDEV_HELPER@", str(context.udev_helper)),
        )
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


def _atomic_write(path: Path, content: str, *, mode: int = 0o644) -> None:
    """
    以随机临时文件 + 原子替换写入文本

    复用 ``core.fsutil.atomic_writer``：在同目录独占创建随机临时文件，
    写入并 fsync 后对 fd 设置权限再原子替换目标，失败时只清理确认是普通
    文件的临时路径（``remove_regular_file``），避免可预测路径或预置符号
    链接被利用。

    Args:
        path: 目标路径
        content: 文件内容
        mode: 目标文件权限，默认 0644
    """
    with atomic_writer(path, mode=mode) as stream:
        stream.write(content.encode("utf-8"))


def write_file(
    path: Path,
    content: str,
    *,
    dry_run: bool,
    mode: int = 0o644,
) -> FileAction:
    """
    创建或更新受管文件

    已存在且内容不同时会先保存 ``.bak.<时间戳>`` 备份；内容相同时不改动，
    保证重复安装幂等。

    Args:
        path: 目标路径
        content: 期望内容
        dry_run: 为 ``True`` 时只报告动作，不写磁盘
        mode: 写入新文件时使用的权限，默认 0644

    Returns:
        文件动作
    """
    if not path.exists():
        if not dry_run:
            _atomic_write(path, content, mode=mode)
        return FileAction(path=path, action=ACTION_CREATE)

    try:
        current = path.read_text(encoding="utf-8")
    except OSError:
        current = ""
    if current == content:
        return FileAction(path=path, action=ACTION_UNCHANGED)

    backup = path.with_name(f"{path.name}.bak.{_timestamp()}")
    if not dry_run:
        _atomic_write(backup, current, mode=mode)
        _atomic_write(path, content, mode=mode)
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


def _install_uid() -> int:
    """
    返回当前安装进程的预期文件所有者 uid

    POSIX 上使用 effective uid（正式 root 安装时为 0）；Windows 没有
    对应概念，返回 0 以便单元测试仍能走同一路径。

    Returns:
        预期的文件所有者 uid
    """
    geteuid = getattr(os, "geteuid", None)
    return int(geteuid()) if callable(geteuid) else 0


def _ensure_helper_dir(path: Path) -> None:
    """
    创建并校验 root 所有的 helper 安装目录

    目录不得是符号链接，必须归当前安装用户（正式安装时为 root）所有；
    若已有目录组或其他用户可写则收紧为 0755，防止 helper 被替换。

    Args:
        path: helper 安装目录

    Raises:
        SystemIntegrationError: 路径类型错误、所有者不可信或无法创建/收紧
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        try:
            path.mkdir(parents=True, mode=0o755)
            info = path.lstat()
        except OSError as exc:
            raise systemd.SystemIntegrationError(
                f"cannot create udev helper directory {path}: {exc}"
            ) from exc
    except OSError as exc:
        raise systemd.SystemIntegrationError(
            f"cannot create udev helper directory {path}: {exc}"
        ) from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise systemd.SystemIntegrationError(
            f"udev helper path is not a real directory: {path}"
        )
    if info.st_uid != _install_uid():
        raise systemd.SystemIntegrationError(
            f"udev helper directory has an untrusted owner: {path}"
        )
    if info.st_mode & 0o022:
        try:
            os.chmod(path, 0o755)
        except OSError as exc:
            raise systemd.SystemIntegrationError(
                f"cannot restrict udev helper directory {path}: {exc}"
            ) from exc


def _validate_helper_target(path: Path) -> None:
    """
    校验已存在的 helper 目标不是符号链接或异常文件

    Args:
        path: helper 目标路径

    Raises:
        SystemIntegrationError: 目标存在但不是当前安装用户所有的普通文件
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise systemd.SystemIntegrationError(
            f"udev helper target is not a regular file: {path}"
        )
    if info.st_uid != _install_uid():
        raise systemd.SystemIntegrationError(
            f"udev helper target has an untrusted owner: {path}"
        )


def _install_udev_helper(helper_dir: Path, *, dry_run: bool) -> FileAction:
    """
    安装 root 所有的独立 udev 挂载 helper

    helper 是包内 ``platforms/mounting.py`` 的自包含副本，带
    ``#!/usr/bin/python3 -I`` shebang，只依赖标准库与绝对路径系统工具，
    不导入用户可写的 venv 或项目目录中的任何 Python 代码。

    Args:
        helper_dir: helper 安装目录
        dry_run: 为 ``True`` 时只报告动作，不写磁盘

    Returns:
        文件动作
    """
    path = helper_dir / systemd.UDEV_HELPER_NAME
    content = read_template(UDEV_HELPER_SOURCE)
    if not dry_run:
        _ensure_helper_dir(helper_dir)
        _validate_helper_target(path)
    action = write_file(path, content, dry_run=dry_run, mode=0o755)
    if not dry_run and action.action == ACTION_UNCHANGED:
        try:
            os.chmod(path, 0o755)
        except OSError as exc:
            raise systemd.SystemIntegrationError(
                f"cannot secure udev helper {path}: {exc}"
            ) from exc
    return action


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


_EXEC_DIRECTIVE_RE = re.compile(r"^Exec[A-Za-z]*=")
_UNSAFE_ROOT_PATH_MARKERS = ("/.venv/", "/home/", "/root/", "/tmp/", "/var/tmp/")


def _dropin_needs_migration(content: str, context: SystemContext) -> bool:
    """
    判断已有 automount drop-in 是否仍包含旧的 root 执行路径

    旧版 drop-in 以 ``+<CLI> system udev-mount/udev-unmount`` 调用用户可写
    venv 中的 Python；此外 root 前缀首命令 token 精确等于当前 CLI 路径，或
    引用典型用户可写目录时也视为需要迁移。非 ``+`` 前缀与安全的
    ``/usr/bin/*`` 自定义指令不会被误判。

    Args:
        content: 现有 drop-in 内容
        context: 当前渲染上下文

    Returns:
        需要自动迁移重写时返回 ``True``
    """
    # drop-in 使用 systemd/POSIX 路径语法；Windows 上测试传入 Path 时也应按
    # POSIX 分隔符比较，避免反斜杠被 shlex 当作转义符。
    executable = context.executable.as_posix()
    secure_helper = context.udev_helper.as_posix()
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if _EXEC_DIRECTIVE_RE.match(line) is None:
            continue
        _directive, _separator, value = line.partition("=")
        value = value.strip()
        if not value.startswith("+"):
            continue
        # 已使用当前受保护 helper 的行不因测试/临时 helper 路径前缀而误判
        inspected = value.replace(secure_helper, "")
        if "system udev-mount" in inspected or "system udev-unmount" in inspected:
            return True
        command = inspected[1:].strip()
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        if tokens and tokens[0] == executable:
            return True
        if any(marker in inspected for marker in _UNSAFE_ROOT_PATH_MARKERS):
            return True
        if secure_helper in value:
            try:
                original_tokens = shlex.split(value[1:].strip())
            except ValueError:
                original_tokens = value[1:].strip().split()
            # SEC-03 版本的 helper drop-in 未传入运行用户/组，升级后需重写为
            # 带 uid/gid/umask=077 权限隔离的新调用格式。
            if (
                "mount" in original_tokens
                and original_tokens
                and original_tokens[-1] == "%i"
            ):
                return True
    return False


def _existing_dropin_needs_migration(
    path: Path,
    context: SystemContext,
) -> bool:
    """
    读取并检查已有受管 drop-in 是否需要迁移

    Args:
        path: 受管 automount drop-in 路径
        context: 当前渲染上下文

    Returns:
        文件不存在或为安全的自定义内容时返回 ``False``

    Raises:
        SystemIntegrationError: 受管 drop-in 存在但无法读取
    """
    if not path.exists() and not path.is_symlink():
        return False
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise systemd.SystemIntegrationError(
            f"cannot inspect existing automount drop-in {path}: {exc}"
        ) from exc
    return _dropin_needs_migration(content, context)


def install_udev(
    context: SystemContext,
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
    helper_dir: Path = systemd.UDEV_HELPER_DIR,
    dry_run: bool = False,
    automount: bool = False,
) -> InstallReport:
    """
    安装 udev 规则与触发服务

    Args:
        context: 渲染上下文
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录
        helper_dir: root 所有自动挂载 helper 的安装目录
        dry_run: 只预览，不写文件、不执行命令
        automount: 为 ``True`` 时同时安装受保护 helper 与自动挂载/卸载 drop-in

    Returns:
        安装报告
    """
    helper_path = helper_dir / systemd.UDEV_HELPER_NAME
    render_context = replace(context, udev_helper=helper_path)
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
    dropin = automount_dropin_path(unit_dir)
    migrate_dropin = False
    if automount:
        migrate_dropin = True
    else:
        migrate_dropin = _existing_dropin_needs_migration(dropin, render_context)
        if migrate_dropin:
            logger.warning(
                "Replacing legacy automount drop-in with protected udev helper: %s",
                dropin,
            )
    if migrate_dropin:
        actions.append(_install_udev_helper(helper_dir, dry_run=dry_run))
        actions.append(
            write_file(
                dropin,
                render_template(
                    read_template(AUTOMOUNT_DROPIN_TEMPLATE), render_context
                ),
                dry_run=dry_run,
            )
        )
    commands = [
        [systemd.UDEVADM_EXECUTABLE, "control", "--reload-rules"],
        [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"],
    ]
    if not dry_run:
        systemd.reload_udev()
        systemd.reload_systemd()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def uninstall_udev(
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
    helper_dir: Path = systemd.UDEV_HELPER_DIR,
    dry_run: bool = False,
) -> InstallReport:
    """
    移除 udev 规则、触发服务、自动挂载 drop-in 与受保护 helper

    Args:
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录
        helper_dir: root 所有自动挂载 helper 的安装目录
        dry_run: 只预览，不删除文件、不执行命令

    Returns:
        卸载报告；没有任何受管文件时不执行重载命令
    """
    dropin = automount_dropin_path(unit_dir)
    actions = [
        remove_file(rules_dir / UDEV_RULE_NAME, dry_run=dry_run),
        remove_file(unit_dir / TRIGGER_UNIT_NAME, dry_run=dry_run),
        remove_file(dropin, dry_run=dry_run),
        remove_file(helper_dir / systemd.UDEV_HELPER_NAME, dry_run=dry_run),
    ]
    if all(action.action == ACTION_MISSING for action in actions):
        return InstallReport(actions=actions, dry_run=dry_run)

    _remove_empty_dir(dropin.parent, dry_run=dry_run)
    _remove_empty_dir(helper_dir, dry_run=dry_run)
    commands = [
        [systemd.UDEVADM_EXECUTABLE, "control", "--reload-rules"],
        [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"],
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
        [systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"],
        [systemd.SYSTEMCTL_EXECUTABLE, "enable", "--now", *systemd.TIMER_UNITS],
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
        commands.append(
            [
                systemd.SYSTEMCTL_EXECUTABLE,
                "disable",
                "--now",
                *systemd.TIMER_UNITS,
            ]
        )
    commands.append([systemd.SYSTEMCTL_EXECUTABLE, "daemon-reload"])
    if not dry_run:
        if has_timer:
            systemd.disable_timers()
        systemd.reload_systemd()
    return InstallReport(actions=actions, commands=commands, dry_run=dry_run)


def managed_paths(
    *,
    unit_dir: Path = systemd.UNIT_DIR,
    rules_dir: Path = systemd.UDEV_RULES_DIR,
    helper_dir: Path = systemd.UDEV_HELPER_DIR,
) -> list[Path]:
    """
    列出所有受管文件路径

    Args:
        unit_dir: systemd 单元目录
        rules_dir: udev 规则目录
        helper_dir: root 所有自动挂载 helper 的安装目录

    Returns:
        规则、触发服务、自动挂载 drop-in、受保护 helper 与定时任务单元路径
    """
    return [
        rules_dir / UDEV_RULE_NAME,
        unit_dir / TRIGGER_UNIT_NAME,
        automount_dropin_path(unit_dir),
        helper_dir / systemd.UDEV_HELPER_NAME,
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
