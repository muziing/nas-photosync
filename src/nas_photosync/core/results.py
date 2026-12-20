"""
同步结果模块

定义同步流程的结构化结果，供命令行入口、``watch`` 等调用方统一判断
同步是否完成，并把结果映射为进程退出码。

退出码约定（与需求规格保持一致）：

- ``0``：同步完成，包括上传成功、没有新照片、空卡等情况；
- ``1``：已识别到相机卡但同步失败，或未找到相机卡。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class SyncStatus(Enum):
    """同步结果状态枚举"""

    # 上传成功，或没有新照片需要上传
    SUCCESS = "success"
    # 卡内没有匹配的照片（空卡），按成功处理
    NO_PHOTOS = "no_photos"
    # 挂载点不是相机卡（缺 DCIM、容量不符或没有照片）
    NOT_CAMERA_CARD = "not_camera_card"
    # 无法根据设备名找到挂载点
    MOUNT_NOT_FOUND = "mount_not_found"
    # NAS 不可达或账本拉取失败
    NAS_UNREACHABLE = "nas_unreachable"
    # known_hosts 中缺少主机密钥
    HOST_KEY_MISSING = "host_key_missing"
    # NAS 目标目录不存在且父目录不可写，或目标目录不可写
    TARGET_UNWRITABLE = "target_unwritable"
    # 目标后端缺少配置强制要求的能力（例如原子不覆盖放置）
    TARGET_UNSUPPORTED = "target_unsupported"
    # 本地缓存可用空间不足，无法安全开始复制
    LOCAL_CACHE_FULL = "local_cache_full"
    # 同步过程中源卡身份发生变化
    SOURCE_CHANGED = "source_changed"
    # 部分或全部照片上传失败
    UPLOAD_FAILED = "upload_failed"
    # CLI 层：本地操作锁被其他进程占用（不是流水线状态）
    LOCK_BUSY = "lock_busy"
    # 未预期的异常
    ERROR = "error"


# 视为“同步完成”的状态：这些状态对应退出码 0
_SUCCESS_STATUSES = frozenset({SyncStatus.SUCCESS, SyncStatus.NO_PHOTOS})


@dataclass
class SyncResult:
    """
    同步结果

    Attributes:
        status: 结果状态
        uploaded: 成功上传的照片数量
        failed: 上传失败的照片数量
        verified: 通过 SHA-256 校验的照片数量
        size_only: 仅通过大小校验的照片数量
        verification_mode: 本次上传使用的校验模式
        message: 便于日志或用户阅读的说明（英文诊断信息）
        mount_point: 本次处理的挂载点；未识别到相机卡时为 ``None``
        device: 相关设备名；仅 ``mount_not_found`` 等少数状态使用
        detail: 附带的技术细节（例如异常文本），通常不翻译
        benign: 是否按“良性跳过”处理；为 ``True`` 时退出码为 0
        ejected: 程序是否在本次同步结束后实际成功卸载了相机卡。这是内部
            生命周期状态，不加入 ``sync --json`` 输出 schema；用于在同步
            结果事件之后触发 ``ejected`` 外部钩子。
    """

    status: SyncStatus
    uploaded: int = 0
    failed: int = 0
    verified: int = 0
    size_only: int = 0
    verification_mode: str = "off"
    message: str = ""
    mount_point: Path | None = None
    device: str | None = None
    detail: str = ""
    benign: bool = False
    ejected: bool = False

    @property
    def exit_code(self) -> int:
        """
        进程退出码

        Returns:
            ``0`` 表示同步完成（含无照片、空卡），``1`` 表示失败
        """
        if self.benign:
            return 0
        return 0 if self.status in _SUCCESS_STATUSES else 1

    @property
    def ok(self) -> bool:
        """同步是否按成功处理"""
        return self.exit_code == 0
