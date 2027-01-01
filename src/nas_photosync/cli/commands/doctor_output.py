"""
doctor 输出格式化

负责把 ``app.doctor`` 的稳定检查结果转换为 JSON 负载与本地化的人类可读
文本；稳定字段名、状态值和 JSON ``detail`` 不在本模块翻译。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from nas_photosync.app.doctor import DOCTOR_ERROR, DOCTOR_OK, DOCTOR_WARNING
from nas_photosync.core.filenames import escape_control_characters
from nas_photosync.core.i18n import tr


def _status_label(status: str) -> str:
    """
    返回人类可读状态标签

    Args:
        status: 稳定英文状态值

    Returns:
        当前语言下的状态标签；未知状态原样返回
    """
    if status == DOCTOR_OK:
        return tr("ok")
    if status == DOCTOR_WARNING:
        return tr("warning")
    if status == DOCTOR_ERROR:
        return tr("error")
    return status


def doctor_json_payload(report: Mapping[str, Any]) -> dict[str, Any]:
    """
    构造保持稳定 schema 的 doctor JSON 负载

    只保留既有字段，过滤仅供人类输出使用的 ``human_detail``。

    Args:
        report: ``run_doctor`` 返回的结果映射

    Returns:
        可直接序列化为 JSON 的字典
    """
    payload = {key: value for key, value in report.items() if key != "checks"}
    checks = report.get("checks", [])
    payload["checks"] = [
        {
            "name": check.get("name", ""),
            "status": check.get("status", ""),
            "detail": check.get("detail", ""),
        }
        for check in checks
        if isinstance(check, Mapping)
    ]
    return payload


def format_doctor_human(report: Mapping[str, Any]) -> list[str]:
    """
    格式化 doctor 人类可读输出行

    Args:
        report: ``run_doctor`` 返回的结果映射

    Returns:
        已本地化并转义控制字符的输出行列表
    """
    lines = [
        tr(
            "Doctor: %(status)s",
            status=escape_control_characters(
                _status_label(str(report.get("status", "")))
            ),
        ),
        tr(
            "Config: %(path)s",
            path=escape_control_characters(str(report.get("config", ""))),
        ),
        tr(
            "Backend: %(backend)s",
            backend=escape_control_characters(str(report.get("backend", ""))),
        ),
    ]
    checks = report.get("checks", [])
    for check in checks:
        if not isinstance(check, Mapping):
            continue
        name = escape_control_characters(str(check.get("name", "")))
        status = escape_control_characters(_status_label(str(check.get("status", ""))))
        human_detail = check.get("human_detail")
        if isinstance(human_detail, str) and human_detail:
            detail_text = human_detail
        else:
            detail_text = str(check.get("detail", ""))
        detail = escape_control_characters(detail_text)
        lines.append(f"  [{status}] {name}: {detail}")
    return lines
