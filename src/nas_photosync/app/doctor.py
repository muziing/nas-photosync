"""
配置与目标端预检

为 ``nasphotosync doctor`` 提供不依赖真实 NAS 的基础检查；默认只检查本地
配置、路径和权限，``online=True`` 时再尝试连接目标端。
"""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nas_photosync.app import doctor_messages
from nas_photosync.app.config import Config
from nas_photosync.app.config_models import HookCommandSettings
from nas_photosync.app.config_validation import missing_required_fields
from nas_photosync.core.filenames import InvalidHostIdError, validate_host_id

if TYPE_CHECKING:
    from nas_photosync.target import TargetBackend
    from nas_photosync.target.sftp import SSHConfig
    from nas_photosync.target.webdav import WebDAVConfig

# 检查状态
DOCTOR_OK = "ok"
DOCTOR_WARNING = "warning"
DOCTOR_ERROR = "error"


@dataclass(frozen=True)
class DoctorCheck:
    """单条预检结果"""

    name: str
    status: str
    detail: str
    human_detail: str | None = None


def _check_private_path(
    path: Path,
    name: str,
    *,
    directory: bool,
) -> DoctorCheck:
    """
    检查本地敏感文件/目录的权限与所有者

    配置、状态、缓存等本地敏感路径要求仅当前用户可访问（文件 ``0600``、
    目录 ``0700``），且属主为当前用户、不得是符号链接。Windows 不适用
    POSIX 权限位语义，直接跳过。

    Args:
        path: 待检查路径
        name: 检查项名称
        directory: ``True`` 表示期望目录，``False`` 表示期望普通文件

    Returns:
        单条预检结果；权限过宽、属主不匹配或符号链接均记为告警
    """
    if os.name == "nt":
        return DoctorCheck(
            name,
            DOCTOR_OK,
            "permission check not applicable on Windows",
            doctor_messages.permission_check_not_applicable(),
        )
    try:
        info = path.lstat()
    except FileNotFoundError:
        return DoctorCheck(
            name,
            DOCTOR_OK,
            f"{path} does not exist yet",
            doctor_messages.path_does_not_exist_yet(str(path)),
        )
    except OSError as exc:
        return DoctorCheck(name, DOCTOR_ERROR, str(exc))

    problems: list[str] = []
    human_problems: list[str] = []
    if stat.S_ISLNK(info.st_mode):
        problems.append("path is a symlink")
        human_problems.append(doctor_messages.path_is_symlink())
    elif directory and not stat.S_ISDIR(info.st_mode):
        problems.append("path is not a directory")
        human_problems.append(doctor_messages.path_is_not_directory())
    elif not directory and not stat.S_ISREG(info.st_mode):
        problems.append("path is not a regular file")
        human_problems.append(doctor_messages.path_is_not_regular_file())
    if not stat.S_ISLNK(info.st_mode):
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o077:
            limit = "0700" if directory else "0600"
            problems.append(f"permissions {mode:04o} are broader than {limit}")
            human_problems.append(
                doctor_messages.permissions_too_broad(f"{mode:04o}", limit)
            )
    expected_uid = int(os.geteuid())
    if int(info.st_uid) != expected_uid:
        problems.append(
            f"owner uid {info.st_uid} does not match current user uid {expected_uid}"
        )
        human_problems.append(
            doctor_messages.owner_mismatch(str(info.st_uid), str(expected_uid))
        )
    if problems:
        return DoctorCheck(
            name,
            DOCTOR_WARNING,
            f"{path}: " + "; ".join(problems),
            doctor_messages.private_path_problems(str(path), human_problems),
        )
    return DoctorCheck(name, DOCTOR_OK, str(path))


def _check_writable_directory(path: Path, name: str) -> DoctorCheck:
    """检查目录可写；目录不存在时检查最近的已存在祖先"""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not probe.exists():
        return DoctorCheck(
            name,
            DOCTOR_ERROR,
            f"path does not exist: {probe}",
            doctor_messages.path_does_not_exist(str(probe)),
        )
    try:
        writable = os.access(probe, os.W_OK)
    except OSError as exc:
        return DoctorCheck(name, DOCTOR_ERROR, str(exc))
    if not writable:
        return DoctorCheck(
            name,
            DOCTOR_ERROR,
            f"directory is not writable: {probe}",
            doctor_messages.directory_not_writable(str(probe)),
        )
    return DoctorCheck(name, DOCTOR_OK, str(path))


def _check_hook_commands(
    raw_commands: object,
    settings: tuple[HookCommandSettings, ...],
) -> DoctorCheck:
    """
    检查外部命令钩子配置与可执行文件

    Args:
        raw_commands: 配置中的原始 ``hooks.commands`` 值
        settings: 已通过校验的钩子配置

    Returns:
        单条预检结果；非法条目与缺失命令均为告警
    """
    if not isinstance(raw_commands, list):
        return DoctorCheck(
            "hooks",
            DOCTOR_WARNING,
            "hooks.commands must be a list",
            doctor_messages.hooks_must_be_list(),
        )
    if not settings:
        if raw_commands:
            return DoctorCheck(
                "hooks",
                DOCTOR_WARNING,
                "all hook commands are invalid or disabled",
                doctor_messages.hooks_all_invalid(),
            )
        return DoctorCheck(
            "hooks",
            DOCTOR_OK,
            "no hook commands configured",
            doctor_messages.hooks_none_configured(),
        )
    missing = [
        hook.command[0] for hook in settings if shutil.which(hook.command[0]) is None
    ]
    if missing:
        return DoctorCheck(
            "hooks",
            DOCTOR_WARNING,
            "command not found: " + ", ".join(missing),
            doctor_messages.hooks_command_not_found(", ".join(missing)),
        )
    if len(settings) != len(raw_commands):
        invalid = len(raw_commands) - len(settings)
        return DoctorCheck(
            "hooks",
            DOCTOR_WARNING,
            f"{invalid} hook command(s) invalid and disabled",
            doctor_messages.hooks_invalid_disabled(invalid),
        )
    return DoctorCheck(
        "hooks",
        DOCTOR_OK,
        f"{len(settings)} hook command(s) configured",
        doctor_messages.hooks_configured(len(settings)),
    )


def _check_sftp_config(config: Config) -> tuple[DoctorCheck, SSHConfig | None]:
    """
    检查 SFTP 后端的主机、用户名与 SSH 安全开关

    通过 :func:`build_ssh_config` 复用与同步相同的校验逻辑：显式关闭主机
    密钥校验或批量模式、主机/用户名以 ``-`` 开头或含空白/控制字符时报告
    错误；非法/空布尔值回退安全默认并记录告警。返回已校验配置供在线连接
    检查复用，避免重复校验与重复告警。

    Args:
        config: 配置对象

    Returns:
        ``(预检结果, 已校验 SSH 配置或 None)``
    """
    from nas_photosync.app.runtime import build_ssh_config

    try:
        ssh_config = build_ssh_config(config)
    except (OSError, ValueError) as exc:
        return DoctorCheck("sftp_config", DOCTOR_ERROR, str(exc)), None
    return (
        DoctorCheck(
            "sftp_config",
            DOCTOR_OK,
            "host, username and SSH security settings are valid",
            doctor_messages.sftp_config_valid(),
        ),
        ssh_config,
    )


def _check_webdav_config(
    config: Config,
) -> tuple[list[DoctorCheck], WebDAVConfig | None]:
    """
    检查 WebDAV 后端配置、可选依赖与安全开关

    Args:
        config: 配置对象

    Returns:
        ``(预检结果列表, 已校验 WebDAV 配置或 None)``；配置对象供在线连接
        检查复用，避免重复校验与重复告警
    """
    from nas_photosync.app.runtime import build_webdav_config
    from nas_photosync.target.webdav import WEBDAV_EXTRA_INSTALL_HINT, httpx_available

    checks: list[DoctorCheck] = []
    webdav_config: WebDAVConfig | None = None
    try:
        webdav_config = build_webdav_config(config)
    except (OSError, ValueError) as exc:
        checks.append(DoctorCheck("webdav_config", DOCTOR_ERROR, str(exc)))
    else:
        checks.append(
            DoctorCheck(
                "webdav_config",
                DOCTOR_OK,
                "url, username, password_file and TLS settings are valid",
                doctor_messages.webdav_config_valid(),
            )
        )
    if httpx_available():
        checks.append(
            DoctorCheck(
                "webdav_extra",
                DOCTOR_OK,
                "httpx available",
                doctor_messages.webdav_httpx_available(),
            )
        )
    else:
        checks.append(
            DoctorCheck(
                "webdav_extra",
                DOCTOR_ERROR,
                "WebDAV backend requires the optional dependency httpx; "
                f"install with: {WEBDAV_EXTRA_INSTALL_HINT}",
                doctor_messages.webdav_httpx_missing(WEBDAV_EXTRA_INSTALL_HINT),
            )
        )
    url = (
        webdav_config.url if webdav_config is not None else config.webdav_url
    ).lower()
    verify_tls = (
        webdav_config.verify_tls
        if webdav_config is not None
        else config.webdav_verify_tls
    )
    allow_insecure_http = (
        webdav_config.allow_insecure_http
        if webdav_config is not None
        else config.webdav_allow_insecure_http
    )
    if not verify_tls:
        checks.append(
            DoctorCheck(
                "webdav_tls",
                DOCTOR_WARNING,
                "verify_tls is false; server certificate is not verified",
                doctor_messages.webdav_tls_not_verified(),
            )
        )
    elif url.startswith("http://") and allow_insecure_http:
        checks.append(
            DoctorCheck(
                "webdav_tls",
                DOCTOR_WARNING,
                "allow_insecure_http is enabled; credentials are sent over "
                "plaintext HTTP",
                doctor_messages.webdav_insecure_http(),
            )
        )
    else:
        checks.append(
            DoctorCheck(
                "webdav_tls",
                DOCTOR_OK,
                "TLS verification enabled",
                doctor_messages.webdav_tls_enabled(),
            )
        )
    return checks, webdav_config


def _check_timezone_extra() -> DoctorCheck:
    """
    检查可选时区推断扩展的可用性

    Returns:
        扩展可用时返回 ``ok``；未安装时明确说明将使用基础偏移来源
    """
    from nas_photosync.media.timezone import (
        TIMEZONE_EXTRA_INSTALL_HINT,
        timezonefinder_available,
    )

    if timezonefinder_available():
        return DoctorCheck(
            "timezone_extra",
            DOCTOR_OK,
            "timezonefinder available for GPS-based offset lookup",
            doctor_messages.timezone_extra_available(),
        )
    return DoctorCheck(
        "timezone_extra",
        DOCTOR_OK,
        "timezonefinder not installed; using EXIF offset, GPS clock, "
        f"session and default timezone fallbacks (install with: "
        f"{TIMEZONE_EXTRA_INSTALL_HINT})",
        doctor_messages.timezone_extra_missing(TIMEZONE_EXTRA_INSTALL_HINT),
    )


def run_doctor(config: Config, *, online: bool = False) -> dict[str, Any]:
    """
    执行配置与目标端预检

    Args:
        config: 配置对象
        online: 是否尝试连接目标端

    Returns:
        包含 ``status``、``checks`` 和配置摘要的字典
    """
    checks: list[DoctorCheck] = []
    config_dir_raw = config.config_path.parent
    config_path = (
        config.config_path
        if config.config_path.is_absolute()
        else config.config_path.absolute()
    )

    checks.append(
        DoctorCheck(
            "config_file",
            DOCTOR_OK if config_path.exists() else DOCTOR_WARNING,
            str(config.config_path),
        )
    )
    checks.append(
        _check_private_path(config_path, "config_permissions", directory=False)
    )
    if config_dir_raw == Path("."):
        checks.append(
            DoctorCheck(
                "config_dir_permissions",
                DOCTOR_OK,
                "current working directory not checked for --config in cwd",
                doctor_messages.cwd_config_not_checked(),
            )
        )
    else:
        checks.append(
            _check_private_path(
                config_path.parent, "config_dir_permissions", directory=True
            )
        )
    checks.append(
        DoctorCheck(
            "config_version",
            DOCTOR_OK if config.config_version == 2 else DOCTOR_WARNING,
            str(config.config_version),
        )
    )

    backend = config.destination_backend
    if backend in {"sftp", "local", "webdav"}:
        checks.append(DoctorCheck("destination_backend", DOCTOR_OK, backend))
    else:
        checks.append(
            DoctorCheck(
                "destination_backend",
                DOCTOR_ERROR,
                f"{backend} is not supported; use webdav or local with an "
                "operating-system mount",
                doctor_messages.backend_unsupported(backend),
            )
        )

    missing_fields = missing_required_fields(config)
    if missing_fields:
        missing_keys = "; ".join(item.key for item in missing_fields)
        checks.append(
            DoctorCheck(
                "required_fields",
                DOCTOR_ERROR,
                missing_keys + "; run `nasphotosync config init --interactive`",
                doctor_messages.required_fields_missing(missing_keys),
            )
        )

    sftp_config: SSHConfig | None = None
    webdav_config: WebDAVConfig | None = None
    backend_config_error: str | None = None
    backend_config_human_error: str | None = None
    if missing_fields:
        missing_field_keys = ", ".join(item.key for item in missing_fields)
        backend_config_error = "missing required configuration: " + missing_field_keys
        backend_config_human_error = doctor_messages.missing_required_configuration(
            missing_field_keys
        )
    elif backend == "sftp":
        sftp_check, sftp_config = _check_sftp_config(config)
        checks.append(sftp_check)
        if sftp_check.status == DOCTOR_ERROR:
            backend_config_error = sftp_check.detail
            backend_config_human_error = sftp_check.human_detail

    if not missing_fields and backend == "webdav":
        webdav_checks, webdav_config = _check_webdav_config(config)
        checks.extend(webdav_checks)
        for check in webdav_checks:
            if check.name == "webdav_config" and check.status == DOCTOR_ERROR:
                backend_config_error = check.detail
                backend_config_human_error = check.human_detail
                break

    checks.append(_check_timezone_extra())

    if not missing_fields and backend == "local":
        checks.append(
            _check_writable_directory(Path(config.photo_root), "local_photos_dir")
        )
        checks.append(
            _check_writable_directory(Path(config.ledger_root), "local_ledger_dir")
        )

    state_dir = Path(
        config.state.get("dir", "~/.local/share/nas-photosync")
    ).expanduser()
    cache_dir = Path(config.cache.get("dir", "~/.cache/nas-photosync")).expanduser()
    checks.append(_check_writable_directory(state_dir, "state_dir"))
    checks.append(_check_writable_directory(cache_dir, "cache_dir"))
    checks.append(
        _check_private_path(state_dir, "state_dir_permissions", directory=True)
    )
    checks.append(
        _check_private_path(cache_dir, "cache_dir_permissions", directory=True)
    )
    checks.append(
        _check_private_path(
            config.database_path, "database_permissions", directory=False
        )
    )
    checks.append(
        _check_private_path(
            config.manifest_path, "manifest_permissions", directory=False
        )
    )

    mount_point = str(config.source.get("mount_point", "") or "").strip()
    if mount_point:
        path = Path(mount_point).expanduser()
        checks.append(
            DoctorCheck(
                "source_mount_point",
                DOCTOR_OK if path.exists() else DOCTOR_ERROR,
                str(path),
            )
        )
    else:
        roots = config.source.get("scan_roots", [])
        if isinstance(roots, list) and roots:
            for root in roots:
                path = Path(str(root)).expanduser()
                checks.append(
                    DoctorCheck(
                        "source_scan_root",
                        DOCTOR_OK if path.exists() else DOCTOR_WARNING,
                        str(path),
                    )
                )
        else:
            checks.append(
                DoctorCheck(
                    "source_scan_root",
                    DOCTOR_WARNING,
                    "no explicit mount point or scan roots; using platform defaults",
                    doctor_messages.source_no_scan_roots(),
                )
            )

    try:
        host_id = config.ledger_host_id
        if host_id:
            validate_host_id(host_id)
    except InvalidHostIdError as exc:
        checks.append(DoctorCheck("host_id", DOCTOR_ERROR, str(exc)))
    else:
        checks.append(
            DoctorCheck(
                "host_id",
                DOCTOR_OK,
                host_id or "auto (persisted under state.dir)",
                None if host_id else doctor_messages.host_id_auto(),
            )
        )

    hook_settings = config.hook_command_settings()
    checks.append(_check_hook_commands(config.hooks.get("commands", []), hook_settings))

    if online:
        backend_obj: TargetBackend | None = None
        try:
            if backend_config_error is not None:
                # 配置校验失败时不再重复构建后端（避免重复告警）；连接检查
                # 直接复用同一条可读错误。
                checks.append(
                    DoctorCheck(
                        "destination_connection",
                        DOCTOR_ERROR,
                        backend_config_error,
                        backend_config_human_error,
                    )
                )
            else:
                from nas_photosync.app.runtime import build_backend

                # 复用预检阶段已校验的配置，避免二次解析与重复告警。
                if backend == "sftp" and sftp_config is not None:
                    backend_obj = build_backend(config, ssh_config=sftp_config)
                elif backend == "webdav" and webdav_config is not None:
                    backend_obj = build_backend(config, webdav_config=webdav_config)
                else:
                    backend_obj = build_backend(config)
                reachable = backend_obj.test_connection()
                if reachable:
                    detail = "reachable"
                    human_detail = doctor_messages.destination_reachable()
                else:
                    reason = getattr(backend_obj, "last_connection_error", None)
                    if isinstance(reason, str) and reason:
                        detail = f"unreachable: {reason}"
                        human_detail = doctor_messages.destination_unreachable(reason)
                    else:
                        detail = "unreachable"
                        human_detail = doctor_messages.destination_unreachable_generic()
                checks.append(
                    DoctorCheck(
                        "destination_connection",
                        DOCTOR_OK if reachable else DOCTOR_ERROR,
                        detail,
                        human_detail,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - 预检不能抛出
            checks.append(DoctorCheck("destination_connection", DOCTOR_ERROR, str(exc)))
        finally:
            close_backend = getattr(backend_obj, "close", None)
            if callable(close_backend):
                try:
                    close_backend()
                except Exception as exc:  # noqa: BLE001 - 清理失败不影响预检结果
                    import logging

                    logging.getLogger(__name__).debug(
                        "Failed to close target backend after doctor check: %s", exc
                    )

    statuses = {check.status for check in checks}
    if DOCTOR_ERROR in statuses:
        overall = DOCTOR_ERROR
    elif DOCTOR_WARNING in statuses:
        overall = DOCTOR_WARNING
    else:
        overall = DOCTOR_OK

    return {
        "status": overall,
        "config": str(config.config_path),
        "backend": backend,
        "photos_root": config.photo_root,
        "ledger_root": config.ledger_root,
        "checks": [
            {
                "name": check.name,
                "status": check.status,
                "detail": check.detail,
                "human_detail": check.human_detail,
            }
            for check in checks
        ],
    }
