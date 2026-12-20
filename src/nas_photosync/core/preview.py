"""
本地预览模型

定义 ``preview`` 命令的无 I/O 结果模型、状态与稳定 warning code。
预览完全基于本地状态，不访问 NAS，也不修改任何账本或缓存业务数据。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# 离线预览可能出现的降级 warning code（JSON 中不翻译）
PREVIEW_WARNING_CACHE_MISSING = "local_cache_missing"
PREVIEW_WARNING_CACHE_UNREADABLE = "local_cache_unreadable"
PREVIEW_WARNING_MANIFEST_MISSING = "manifest_missing"
PREVIEW_WARNING_MANIFEST_UNREADABLE = "manifest_unreadable"
PREVIEW_WARNING_MANIFEST_UNINITIALIZED = "manifest_uninitialized"
PREVIEW_WARNING_ITEM_FAILED = "preview_item_failed"

# 人类可读预览默认展示的候选条目上限
PREVIEW_DEFAULT_LIMIT = 100


class PreviewStatus(Enum):
    """本地预览结果状态

    仅包含本地流程可能出现的状态，不包含 NAS 不可达、主机密钥缺失等
    在线同步状态。
    """

    SUCCESS = "success"
    NO_PHOTOS = "no_photos"
    NOT_CAMERA_CARD = "not_camera_card"
    MOUNT_NOT_FOUND = "mount_not_found"
    ERROR = "error"


@dataclass(frozen=True)
class PreviewItem:
    """单条候选照片的预览条目

    Attributes:
        source: 源卡上的文件路径
        target: 目标端逻辑路径（由照片根目录与重命名结果拼接）
        size: 文件字节数
        relative_path: 相对目标照片根目录的路径，用于目录汇总
    """

    source: Path
    target: str
    size: int
    relative_path: str = ""


@dataclass(frozen=True)
class PreviewResult:
    """一次本地预览的结构化结果

    Attributes:
        status: 预览状态
        mount_point: 已识别的挂载点；未识别时为 ``None``
        device: 相关设备名；仅 ``mount_not_found`` 等状态使用
        card_id: 卡片稳定标识；不可用时为 ``None``
        card_identity_source: 卡片标识来源
        card_reliable: 卡片标识是否可靠
        layout: 当前照片目录布局
        cache_available: 本地账本缓存是否成功读取
        processed_hashes: 本地缓存中已处理哈希数量
        manifest_available: 本地卡片清单是否成功读取
        manifest_initialized: 该卡清单是否已初始化
        total: 扫描到的媒体总数
        trusted: 本地快速跳过判为可信的数量
        candidate_count: 候选照片总数（含目标路径生成失败的条目）
        l0: L0 命中数量
        l1: L1 命中数量
        classification_reasons: 按键排序的分类原因诊断计数；不保证互斥，
            也不保证求和等于媒体总数
        candidates: 成功生成目标路径的候选预览条目
        warnings: 稳定 warning code 列表
        detail: 英文诊断细节，可能为空
    """

    status: PreviewStatus
    mount_point: Path | None = None
    device: str | None = None
    card_id: str | None = None
    card_identity_source: str = "unknown"
    card_reliable: bool = False
    layout: str = "flat"
    cache_available: bool = False
    processed_hashes: int = 0
    manifest_available: bool = False
    manifest_initialized: bool = False
    total: int = 0
    trusted: int = 0
    candidate_count: int = 0
    l0: int = 0
    l1: int = 0
    classification_reasons: tuple[tuple[str, int], ...] = ()
    candidates: tuple[PreviewItem, ...] = ()
    warnings: tuple[str, ...] = ()
    detail: str = ""

    @property
    def exit_code(self) -> int:
        """
        进程退出码

        Returns:
            ``0`` 表示预览成功（含空卡），``1`` 表示非相机卡或本地错误
        """
        if self.status in {PreviewStatus.SUCCESS, PreviewStatus.NO_PHOTOS}:
            return 0
        return 1
