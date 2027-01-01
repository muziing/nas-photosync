"""preview 命令输出模块测试"""

from __future__ import annotations

from nas_photosync.cli.commands.preview_output import (
    _preview_payload,
    _preview_warning_label,
)
from nas_photosync.core.preview import (
    PREVIEW_WARNING_CACHE_MISSING,
    PreviewResult,
    PreviewStatus,
)


def test_preview_warning_label_localizes_known_codes() -> None:
    """已知 warning code 映射为本地化说明"""
    assert _preview_warning_label(PREVIEW_WARNING_CACHE_MISSING)
    assert _preview_warning_label("custom-code") == "custom-code"


def test_preview_payload_keeps_offline_schema() -> None:
    """preview JSON 负载保持离线标记与稳定字段"""
    result = PreviewResult(status=PreviewStatus.NO_PHOTOS)
    payload = _preview_payload(result)
    assert payload["offline"] is True
    assert payload["status"] == "no_photos"
    assert payload["exit_code"] == result.exit_code
    assert "counts" in payload
