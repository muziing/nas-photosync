"""verify-card 输出模块测试"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.cli.commands.verify_output import (
    _verify_card_error_payload,
    _verify_card_payload,
)
from nas_photosync.core.verify import CardVerifyResult, VerifyMode, VerifyVerdict


def test_verify_card_error_payload_keeps_schema() -> None:
    """无法开始核验时的 JSON 与正常结果字段一致"""
    payload = _verify_card_error_payload(
        exit_code=2,
        detail="not a camera card",
        mount_point=Path("/media/card"),
        offline=True,
        strict_ignored=True,
    )
    assert payload["schema_version"] == 1
    assert payload["status"] == VerifyVerdict.ERROR.value
    assert payload["exit_code"] == 2
    assert payload["offline"] is True
    assert payload["strict_ignored"] is True


def test_verify_card_payload_includes_issue_details() -> None:
    """正常结果 JSON 包含计数、媒体统计与问题列表"""
    result = CardVerifyResult(
        verdict=VerifyVerdict.SAFE,
        mode=VerifyMode.FULL,
        mount_point=Path("/media/card"),
        card_id="card-1",
        identity_source="exif",
        card_reliable=True,
        remote_checked=True,
        offline=False,
        strict_ignored=False,
    )
    payload = _verify_card_payload(result)
    assert payload["status"] == "safe"
    assert payload["card_id"] == "card-1"
    assert payload["sidecars"] == {"total": 0, "extensions": {}}
    assert payload["issues"] == []
