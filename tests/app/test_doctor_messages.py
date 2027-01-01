"""
doctor 人类可读诊断文案测试
"""

from __future__ import annotations

import pytest

from nas_photosync.app import doctor_messages
from nas_photosync.app import i18n as app_i18n


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (
            doctor_messages.permission_check_not_applicable,
            "Windows 不适用权限检查",
        ),
        (lambda: doctor_messages.path_does_not_exist_yet("/tmp/x"), "/tmp/x 尚不存在"),
        (doctor_messages.path_is_symlink, "路径是符号链接"),
        (doctor_messages.path_is_not_directory, "路径不是目录"),
        (doctor_messages.path_is_not_regular_file, "路径不是普通文件"),
        (
            lambda: doctor_messages.permissions_too_broad("0644", "0600"),
            "权限 0644 比要求的 0600 更宽松",
        ),
        (
            lambda: doctor_messages.owner_mismatch("1000", "1001"),
            "属主 uid 1000 与当前用户 uid 1001 不一致",
        ),
        (
            lambda: doctor_messages.private_path_problems("p", ["a", "b"]),
            "p: a; b",
        ),
        (lambda: doctor_messages.path_does_not_exist("/tmp/x"), "路径不存在: /tmp/x"),
        (
            lambda: doctor_messages.directory_not_writable("/tmp/x"),
            "目录不可写: /tmp/x",
        ),
        (doctor_messages.hooks_must_be_list, "hooks.commands 必须是列表"),
        (doctor_messages.hooks_all_invalid, "所有 hook 命令均无效或已禁用"),
        (doctor_messages.hooks_none_configured, "未配置 hook 命令"),
        (
            lambda: doctor_messages.hooks_command_not_found("a, b"),
            "找不到命令: a, b",
        ),
        (
            lambda: doctor_messages.hooks_invalid_disabled(2),
            "2 个 hook 命令无效且已禁用",
        ),
        (lambda: doctor_messages.hooks_configured(3), "已配置 3 个 hook 命令"),
        (
            doctor_messages.sftp_config_valid,
            "主机、用户名与 SSH 安全设置有效",
        ),
        (
            doctor_messages.webdav_config_valid,
            "URL、用户名、密码文件与 TLS 设置有效",
        ),
        (doctor_messages.webdav_httpx_available, "httpx 可用"),
        (
            lambda: doctor_messages.webdav_httpx_missing("pip install x"),
            "WebDAV 后端需要可选依赖 httpx；可通过以下命令安装: pip install x",
        ),
        (
            doctor_messages.webdav_tls_not_verified,
            "verify_tls 为 false；未校验服务器证书",
        ),
        (
            doctor_messages.webdav_insecure_http,
            "allow_insecure_http 已启用；凭据通过明文 HTTP 发送",
        ),
        (doctor_messages.webdav_tls_enabled, "已启用 TLS 校验"),
        (
            doctor_messages.timezone_extra_available,
            "timezonefinder 可用于基于 GPS 的偏移查询",
        ),
        (
            lambda: doctor_messages.timezone_extra_missing("pip install tz"),
            "未安装 timezonefinder；将使用 EXIF 偏移、GPS 时钟、会话和默认时区作为后备"
            "（可通过以下命令安装: pip install tz）",
        ),
        (
            doctor_messages.cwd_config_not_checked,
            "使用当前目录作为 --config 时未检查工作目录",
        ),
        (
            lambda: doctor_messages.backend_unsupported("smb"),
            "smb 不受支持；请使用 webdav，或配合操作系统挂载使用 local",
        ),
        (
            lambda: doctor_messages.required_fields_missing("a; b"),
            "a; b；请运行 `nasphotosync config init --interactive`",
        ),
        (
            lambda: doctor_messages.missing_required_configuration("a, b"),
            "缺少必需配置: a, b",
        ),
        (
            doctor_messages.source_no_scan_roots,
            "未显式配置挂载点或扫描根目录；将使用平台默认值",
        ),
        (
            doctor_messages.host_id_auto,
            "自动（持久化在 state.dir 下）",
        ),
        (doctor_messages.destination_reachable, "可达"),
        (
            lambda: doctor_messages.destination_unreachable("timeout"),
            "不可达: timeout",
        ),
        (doctor_messages.destination_unreachable_generic, "不可达"),
    ],
)
def test_chinese_doctor_messages(call, expected) -> None:
    """各固定诊断文案在中文模式下返回中文"""
    app_i18n.activate("zh-Hans")
    assert call() == expected


def test_english_doctor_messages() -> None:
    """英文模式下返回稳定英文原文"""
    app_i18n.activate("en")
    assert doctor_messages.permission_check_not_applicable() == (
        "permission check not applicable on Windows"
    )
    assert doctor_messages.destination_reachable() == "reachable"
