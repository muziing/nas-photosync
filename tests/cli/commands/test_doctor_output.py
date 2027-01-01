"""
doctor 输出格式化测试
"""

from __future__ import annotations

from nas_photosync.app import i18n as app_i18n
from nas_photosync.cli.commands.doctor_output import (
    doctor_json_payload,
    format_doctor_human,
)


def test_doctor_json_payload_strips_human_detail() -> None:
    """JSON 负载只保留稳定字段，过滤人类输出详情与非映射检查项"""
    report = {
        "status": "warning",
        "config": "/tmp/config.yaml",
        "backend": "local",
        "checks": [
            {
                "name": "config_version",
                "status": "warning",
                "detail": "1",
                "human_detail": "旧版配置",
            },
            {},
            "not-a-mapping",
        ],
    }
    payload = doctor_json_payload(report)
    assert payload["status"] == "warning"
    assert payload["checks"] == [
        {"name": "config_version", "status": "warning", "detail": "1"},
        {"name": "", "status": "", "detail": ""},
    ]


def test_format_doctor_human_uses_localized_detail_with_fallback() -> None:
    """人类输出优先使用本地化详情，缺失时回退稳定 detail"""
    app_i18n.activate("zh-Hans")
    report = {
        "status": "warning",
        "config": "/tmp/config.yaml",
        "backend": "local",
        "checks": [
            {
                "name": "config_permissions",
                "status": "warning",
                "detail": "english detail",
                "human_detail": "中文详情",
            },
            {
                "name": "hooks",
                "status": "ok",
                "detail": "raw fallback",
                "human_detail": None,
            },
            {
                "name": "custom",
                "status": "custom-status",
                "detail": "raw custom",
                "human_detail": "",
            },
            "not-a-mapping",
        ],
    }
    lines = format_doctor_human(report)
    assert lines[0] == "诊断：警告"
    assert lines[1] == "配置：/tmp/config.yaml"
    assert lines[2] == "后端：local"
    assert lines[3] == "  [警告] config_permissions: 中文详情"
    assert lines[4] == "  [正常] hooks: raw fallback"
    assert lines[5] == "  [custom-status] custom: raw custom"
    assert len(lines) == 6
