"""
快速跳过模型与路径辅助

存放分类结果、运行参数、阈值和相对路径工具，供分类器与测试共用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.platforms.cardid import IS_WINDOWS, CardIdentity
from nas_photosync.storage.manifest import ManifestEntry

# 退化检测阈值：工程起点，后续可按真实数据调整
MTIME_DISTINCT_RATIO_MIN = 0.5
MTIME_TOP_RATIO_MAX = 0.25
EXIF_MISSING_RATIO_MAX = 0.10
EXIF_TOP_RATIO_MAX = 0.10
EXIF_MIN_SAMPLE = 50
SIZE_DISTINCT_RATIO_MIN = 0.5


@dataclass(frozen=True)
class FastSkipSettings:
    """快速跳过运行参数"""

    enabled: bool
    full_hash: bool
    verify_sample: int


@dataclass(frozen=True)
class TrustedMatch:
    """本次判定为已处理的照片"""

    photo: PhotoFile
    relpath: str
    content_hash: str
    source: str
    verified_ts: str | None


@dataclass(frozen=True)
class VerificationMatch:
    """需要滚动校验的照片"""

    photo: PhotoFile
    relpath: str
    expected_hash: str
    entry: ManifestEntry


@dataclass
class FastSkipPlan:
    """一次扫描的分类结果"""

    trusted: list[TrustedMatch] = field(default_factory=list)
    candidates: list[PhotoFile] = field(default_factory=list)
    verification: list[VerificationMatch] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    degraded: dict[str, str] = field(default_factory=dict)
    card_id: str | None = None
    card_reliable: bool = False
    manifest_initialized: bool = False

    @property
    def trusted_photos(self) -> list[PhotoFile]:
        """trusted 照片列表"""
        return [match.photo for match in self.trusted]

    def count_reason(self, reason: str) -> None:
        """增加一个原因计数"""
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    @classmethod
    def candidates_only(
        cls,
        photos: list[PhotoFile],
        *,
        reason: str,
        card: CardIdentity | None = None,
        manifest_initialized: bool = False,
    ) -> FastSkipPlan:
        """构造“全部走全量哈希”的结果"""
        plan = cls(
            candidates=list(photos),
            card_id=card.card_id if card is not None else None,
            card_reliable=card.reliable if card is not None else False,
            manifest_initialized=manifest_initialized,
        )
        plan.count_reason(reason)
        return plan


def normalize_relpath(path: Path, mount_point: Path) -> str:
    """
    把照片路径转换为相对卡根的 POSIX 路径

    Args:
        path: 照片绝对路径
        mount_point: SD 卡挂载点

    Returns:
        相对路径；Windows 下统一小写，避免大小写差异
    """
    try:
        relative = path.relative_to(mount_point)
    except ValueError:
        relative = Path(path.name)
    text = relative.as_posix()
    return text.lower() if IS_WINDOWS else text


def photo_mtime_ns(photo: PhotoFile) -> int:
    """获取照片纳秒级修改时间"""
    if photo.modification_time_ns is not None:
        return photo.modification_time_ns
    return int(photo.modification_time * 1_000_000_000)
