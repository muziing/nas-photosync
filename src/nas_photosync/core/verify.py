"""
卡片备份核验结果模型

本模块只定义无 I/O 的枚举、计数和结果数据结构，供 ``sync/card_verify.py``
生成结果、CLI 输出和测试复用。这里不读取文件、不访问账本，也不依赖
``nas_photosync`` 的其他包。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

# verified_ts 最长有效天数上限（约 100 年）；配置解析与快速跳过共用，
# 避免巨大配置导致 timedelta 溢出或永久绕过验证时间窗口。
MAX_VERIFIED_TTL_DAYS = 36500


class VerifyMode(Enum):
    """卡片核验模式"""

    # 现场对每个媒体文件计算完整 SHA-256
    FULL = "full"
    # 只使用本地清单中曾完整校验且元数据未变的条目
    QUICK = "quick"


class VerifyVerdict(Enum):
    """整张卡的核验结论"""

    # 已证明可以格式化
    SAFE = "safe"
    # quick/offline 模式下的有限结论，不等同于 safe
    LIKELY_SAFE = "likely_safe"
    # 已确认存在未备份或内容不一致的文件
    NOT_SAFE = "not_safe"
    # 无法完成判定，例如文件读不到、NAS 不可达
    INCOMPLETE = "incomplete"
    # 无法开始有效核验，例如配置、路径或卡片识别错误
    ERROR = "error"


class FileState(Enum):
    """单个媒体文件的核验状态"""

    # 账本已处理，NAS 上存在对应位置
    BACKED_UP = "backed_up"
    # 内容哈希不在账本中
    NOT_UPLOADED = "not_uploaded"
    # 账本状态为 forgotten
    FORGOTTEN = "forgotten"
    # 用户显式忽略且没有 NAS 位置
    IGNORED = "ignored"
    # 账本有位置，但 NAS 上不存在
    MISSING_ON_NAS = "missing_on_nas"
    # NAS 文件存在，但大小与账本不一致
    REMOTE_SIZE_MISMATCH = "remote_size_mismatch"
    # 受支持媒体位于同步范围之外
    OUT_OF_SCOPE = "out_of_scope"
    # 0 字节媒体文件
    EMPTY = "empty"
    # 文件无法读取或哈希失败
    UNREADABLE = "unreadable"
    # 哈希期间文件大小或 mtime 发生变化
    CHANGED_DURING_SCAN = "changed_during_scan"
    # quick 模式缺少可信的清单条目/该条目未完整校验
    UNVERIFIED = "unverified"
    # 离线模式且本地缓存的 present 未知
    PRESENCE_UNKNOWN = "presence_unknown"
    # 无法归类
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FileVerdict:
    """单个文件的核验结果"""

    relpath: str
    size: int
    kind: str
    state: FileState
    content_hash: str | None = None
    ledger_state: str | None = None
    ledger_event: str | None = None
    nas_names: tuple[str, ...] = ()
    detail: str = ""


@dataclass
class VerifyCounts:
    """逐文件状态计数"""

    total: int = 0
    backed_up: int = 0
    not_uploaded: int = 0
    forgotten: int = 0
    ignored: int = 0
    missing_on_nas: int = 0
    remote_size_mismatch: int = 0
    out_of_scope: int = 0
    empty: int = 0
    unreadable: int = 0
    changed_during_scan: int = 0
    unverified: int = 0
    presence_unknown: int = 0
    unknown: int = 0

    def add(self, state: FileState, count: int = 1) -> None:
        """
        增加某个状态的计数

        Args:
            state: 文件状态
            count: 增加数量
        """
        self.total += count
        setattr(self, state.value, getattr(self, state.value) + count)


@dataclass
class MediaCounts:
    """同步范围内的媒体分类计数"""

    total: int = 0
    jpg: int = 0
    raw: int = 0
    heif: int = 0
    video: int = 0


@dataclass
class RemoteCounts:
    """NAS 远端位置检查计数（按文件）

    ``checked`` 表示是否实际列举了 NAS 目录并确认位置存在与大小；
    ``content_hashed`` 目前始终为 ``False``，用于明确区分“远端大小确认”与
    “远端内容哈希确认”。
    """

    checked: bool = False
    present: int = 0
    missing: int = 0
    size_mismatch: int = 0
    content_hashed: bool = False


@dataclass
class ManifestCounts:
    """quick 模式清单使用情况"""

    used: bool = False
    verified: int = 0
    unverified: int = 0


@dataclass
class SidecarCounts:
    """侧车文件统计"""

    total: int = 0
    extensions: dict[str, int] = field(default_factory=dict)


@dataclass
class CardVerifyResult:
    """整张卡的核验结果"""

    verdict: VerifyVerdict
    mode: VerifyMode
    mount_point: Path | None
    card_id: str | None
    identity_source: str
    card_reliable: bool
    remote_checked: bool
    offline: bool
    strict_ignored: bool
    counts: VerifyCounts = field(default_factory=VerifyCounts)
    media: MediaCounts = field(default_factory=MediaCounts)
    remote: RemoteCounts = field(default_factory=RemoteCounts)
    manifest: ManifestCounts = field(default_factory=ManifestCounts)
    sidecars: SidecarCounts = field(default_factory=SidecarCounts)
    outbox_pending: int = 0
    warnings: tuple[str, ...] = ()
    issues: tuple[FileVerdict, ...] = ()
    detail: str = ""

    @property
    def exit_code(self) -> int:
        """
        进程退出码

        Returns:
            ``0`` 仅表示 ``safe``；其他结论均返回 ``1``
        """
        return 0 if self.verdict == VerifyVerdict.SAFE else 1
