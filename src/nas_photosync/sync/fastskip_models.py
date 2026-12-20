"""
快速跳过模型与路径辅助

存放分类结果、运行参数、阈值和相对路径工具，供分类器与测试共用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nas_photosync.core.photo import PhotoFile
from nas_photosync.source.cardid import IS_WINDOWS, CardIdentity
from nas_photosync.storage.manifest import ManifestEntry

# 退化检测阈值：工程起点，后续可按真实数据调整
MTIME_DISTINCT_RATIO_MIN = 0.5
MTIME_TOP_RATIO_MAX = 0.25
EXIF_MISSING_RATIO_MAX = 0.10
EXIF_TOP_RATIO_MAX = 0.10
EXIF_MIN_SAMPLE = 50
SIZE_DISTINCT_RATIO_MIN = 0.5

# verified_ts 允许的时钟偏差与 TTL 上限（约 100 年），避免巨大配置导致
# timedelta 溢出或永久绕过时间窗口
VERIFIED_TS_FUTURE_TOLERANCE = timedelta(minutes=5)
MAX_VERIFIED_TTL_DAYS = 36500


@dataclass(frozen=True)
class FastSkipSettings:
    """快速跳过运行参数

    Attributes:
        enabled: 是否启用快速跳过
        full_hash: 是否强制全量哈希
        verify_sample: 本轮滚动校验的 trusted 照片数量
        verified_ttl_days: verified 条目最长有效天数；``0`` 表示不限制时间
    """

    enabled: bool
    full_hash: bool
    verify_sample: int
    verified_ttl_days: int = 0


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


def verified_ts_problem(
    value: str | None,
    *,
    ttl_days: int,
    now: datetime | None = None,
) -> str | None:
    """
    检查清单条目的完整哈希确认时间是否可用

    L0 与 ``verify-card --quick`` 只信任曾完整计算 SHA-256 的条目。
    ``verified_ts`` 缺失、无法解析、明显超前当前时间或超过 TTL 时返回对应
    问题代码，由调用方回退到 L1/L2 或标记未验证；任何歧义都按不可信处理。

    Args:
        value: 清单中的 ``verified_ts`` 字符串
        ttl_days: 最长有效天数；``0`` 表示不检查时间窗口
        now: 当前 UTC 时间；``None`` 时使用系统时钟

    Returns:
        ``"missing"`` / ``"invalid"`` / ``"stale"``；有效时返回 ``None``
    """
    if not value:
        return "missing"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return "invalid"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    if parsed - current > VERIFIED_TS_FUTURE_TOLERANCE:
        return "invalid"
    if ttl_days <= 0:
        return None
    effective_ttl = min(ttl_days, MAX_VERIFIED_TTL_DAYS)
    if current - parsed > timedelta(days=effective_ttl):
        return "stale"
    return None
