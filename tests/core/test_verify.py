"""卡片备份核验结果模型测试"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.core.verify import (
    MAX_VERIFIED_TTL_DAYS,
    CardVerifyResult,
    FileState,
    FileVerdict,
    VerifyCounts,
    VerifyMode,
    VerifyVerdict,
)


def test_verify_enums_and_ttl_bound() -> None:
    """核验模式、结论与文件状态使用稳定字符串值"""
    assert VerifyMode.FULL.value == "full"
    assert VerifyMode.QUICK.value == "quick"
    assert VerifyVerdict.SAFE.value == "safe"
    assert VerifyVerdict.NOT_SAFE.value == "not_safe"
    assert FileState.BACKED_UP.value == "backed_up"
    assert MAX_VERIFIED_TTL_DAYS == 36500


def test_counts_and_result_exit_code() -> None:
    """计数按状态累加，只有 safe 结论返回退出码 0"""
    counts = VerifyCounts()
    counts.add(FileState.BACKED_UP, 2)
    counts.add(FileState.NOT_UPLOADED)
    assert counts.total == 3
    assert counts.backed_up == 2
    assert counts.not_uploaded == 1

    verdict = FileVerdict(
        relpath="DCIM/100/DSC_0001.JPG",
        size=100,
        kind="photo",
        state=FileState.BACKED_UP,
    )
    result = CardVerifyResult(
        verdict=VerifyVerdict.SAFE,
        mode=VerifyMode.FULL,
        mount_point=Path("/media/card"),
        card_id="card-1",
        identity_source="linux_uuid",
        card_reliable=True,
        remote_checked=True,
        offline=False,
        strict_ignored=False,
        counts=counts,
        issues=(verdict,),
    )
    assert result.exit_code == 0
    result.verdict = VerifyVerdict.LIKELY_SAFE
    assert result.exit_code == 1
