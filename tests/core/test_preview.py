"""本地预览模型测试"""

from __future__ import annotations

from pathlib import Path

import pytest

from nas_photosync.core.preview import (
    PREVIEW_DEFAULT_LIMIT,
    PREVIEW_WARNING_CACHE_MISSING,
    PreviewItem,
    PreviewResult,
    PreviewStatus,
)


def test_preview_status_and_defaults() -> None:
    """成功后默认退出码为 0，其他状态为 1"""
    assert PREVIEW_DEFAULT_LIMIT == 100
    assert PREVIEW_WARNING_CACHE_MISSING == "local_cache_missing"
    assert PreviewResult(status=PreviewStatus.SUCCESS).exit_code == 0
    assert PreviewResult(status=PreviewStatus.NO_PHOTOS).exit_code == 0
    assert PreviewResult(status=PreviewStatus.NOT_CAMERA_CARD).exit_code == 1
    assert PreviewResult(status=PreviewStatus.MOUNT_NOT_FOUND).exit_code == 1
    assert PreviewResult(status=PreviewStatus.ERROR).exit_code == 1


def test_preview_items_and_result_are_immutable() -> None:
    """预览候选与结果保持不可变"""
    item = PreviewItem(
        source=Path("/card/DCIM/DSC_0001.JPG"),
        target="/photos/2026-12/DSC_0001.JPG",
        size=1024,
        relative_path="2026-12/DSC_0001.JPG",
    )
    result = PreviewResult(
        status=PreviewStatus.SUCCESS,
        candidates=(item,),
        classification_reasons=(("l0", 1),),
        warnings=(PREVIEW_WARNING_CACHE_MISSING,),
    )
    assert result.candidates == (item,)
    assert result.classification_reasons == (("l0", 1),)
    with pytest.raises(AttributeError):
        result.status = PreviewStatus.ERROR  # type: ignore[misc]
