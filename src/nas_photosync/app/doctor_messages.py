"""
doctor 人类可读诊断文案

只负责把 ``app.doctor`` 生成的稳定检查结果转换为当前语言的人类可读文本；
检查逻辑、JSON 稳定 ``detail`` 与日志文案不在这里维护。
"""

from __future__ import annotations

from collections.abc import Sequence

from nas_photosync.core.i18n import tr


def permission_check_not_applicable() -> str:
    """返回 Windows 不检查 POSIX 权限的说明"""
    return tr("permission check not applicable on Windows")


def path_does_not_exist_yet(path: str) -> str:
    """返回私有路径尚不存在的说明"""
    return tr("%(path)s does not exist yet", path=path)


def path_is_symlink() -> str:
    """返回私有路径为符号链接的说明"""
    return tr("path is a symlink")


def path_is_not_directory() -> str:
    """返回路径不是目录的说明"""
    return tr("path is not a directory")


def path_is_not_regular_file() -> str:
    """返回路径不是普通文件的说明"""
    return tr("path is not a regular file")


def permissions_too_broad(mode: str, limit: str) -> str:
    """返回权限过宽的说明"""
    return tr(
        "permissions %(mode)s are broader than %(limit)s",
        mode=mode,
        limit=limit,
    )


def owner_mismatch(uid: str, expected_uid: str) -> str:
    """返回属主与当前用户不一致的说明"""
    return tr(
        "owner uid %(uid)s does not match current user uid %(expected_uid)s",
        uid=uid,
        expected_uid=expected_uid,
    )


def private_path_problems(path: str, problems: Sequence[str]) -> str:
    """拼接私有路径及其问题列表"""
    return f"{path}: {'; '.join(problems)}"


def path_does_not_exist(path: str) -> str:
    """返回目录检查路径不存在的说明"""
    return tr("path does not exist: %(path)s", path=path)


def directory_not_writable(path: str) -> str:
    """返回目录不可写的说明"""
    return tr("directory is not writable: %(path)s", path=path)


def hooks_must_be_list() -> str:
    """返回 hooks.commands 类型错误的说明"""
    return tr("hooks.commands must be a list")


def hooks_all_invalid() -> str:
    """返回所有 hook 命令均无效的说明"""
    return tr("all hook commands are invalid or disabled")


def hooks_none_configured() -> str:
    """返回未配置 hook 命令的说明"""
    return tr("no hook commands configured")


def hooks_command_not_found(commands: str) -> str:
    """返回 hook 命令不存在的说明"""
    return tr("command not found: %(commands)s", commands=commands)


def hooks_invalid_disabled(count: int) -> str:
    """返回部分 hook 命令无效的说明"""
    return tr(
        "%(count)s hook command(s) invalid and disabled",
        count=str(count),
    )


def hooks_configured(count: int) -> str:
    """返回已配置 hook 命令数量的说明"""
    return tr("%(count)s hook command(s) configured", count=str(count))


def sftp_config_valid() -> str:
    """返回 SFTP 配置有效的说明"""
    return tr("host, username and SSH security settings are valid")


def webdav_config_valid() -> str:
    """返回 WebDAV 配置有效的说明"""
    return tr("url, username, password_file and TLS settings are valid")


def webdav_httpx_available() -> str:
    """返回 httpx 可用的说明"""
    return tr("httpx available")


def webdav_httpx_missing(hint: str) -> str:
    """返回 WebDAV 可选依赖缺失的说明"""
    return tr(
        "WebDAV backend requires the optional dependency httpx; install with: %(hint)s",
        hint=hint,
    )


def webdav_tls_not_verified() -> str:
    """返回未校验服务器证书的说明"""
    return tr("verify_tls is false; server certificate is not verified")


def webdav_insecure_http() -> str:
    """返回明文 HTTP 传输凭据的说明"""
    return tr(
        "allow_insecure_http is enabled; credentials are sent over plaintext HTTP"
    )


def webdav_tls_enabled() -> str:
    """返回 TLS 校验已启用的说明"""
    return tr("TLS verification enabled")


def timezone_extra_available() -> str:
    """返回 timezonefinder 可用的说明"""
    return tr("timezonefinder available for GPS-based offset lookup")


def timezone_extra_missing(hint: str) -> str:
    """返回 timezonefinder 未安装的说明"""
    return tr(
        "timezonefinder not installed; using EXIF offset, GPS clock, "
        "session and default timezone fallbacks (install with: %(hint)s)",
        hint=hint,
    )


def cwd_config_not_checked() -> str:
    """返回当前目录配置未检查权限的说明"""
    return tr("current working directory not checked for --config in cwd")


def backend_unsupported(backend: str) -> str:
    """返回目标后端不支持的说明"""
    return tr(
        "%(backend)s is not supported; use webdav or local with an "
        "operating-system mount",
        backend=backend,
    )


def required_fields_missing(fields: str) -> str:
    """返回必填配置项缺失的说明"""
    return tr(
        "%(fields)s; run `nasphotosync config init --interactive`",
        fields=fields,
    )


def missing_required_configuration(fields: str) -> str:
    """返回在线连接检查复用的必填配置缺失说明"""
    return tr("missing required configuration: %(fields)s", fields=fields)


def source_no_scan_roots() -> str:
    """返回未配置源路径时使用平台默认值的说明"""
    return tr("no explicit mount point or scan roots; using platform defaults")


def host_id_auto() -> str:
    """返回自动生成 host_id 及保存位置的说明"""
    return tr("auto (persisted under state.dir)")


def destination_reachable() -> str:
    """返回目标端可达的说明"""
    return tr("reachable")


def destination_unreachable(reason: str) -> str:
    """返回目标端不可达及原因的说明"""
    return tr("unreachable: %(reason)s", reason=reason)


def destination_unreachable_generic() -> str:
    """返回目标端不可达但无原因的说明"""
    return tr("unreachable")
