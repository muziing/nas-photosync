"""
上传模块

负责将照片上传到 NAS。上传结果按文件返回，供账本记录使用。
支持 SSH 连接复用、SFTP 批量传输、目标文件不覆盖和上传后校验。
"""

from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nas_photosync.core.filenames import InvalidHostIdError, validate_host_id
from nas_photosync.core.fsutil import open_regular_file
from nas_photosync.core.photo import PhotoFile
from nas_photosync.target import TEMP_DIR_NAME
from nas_photosync.target.contracts import UploadBackend
from nas_photosync.target.sftp import SSHBackend, SSHConfig

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 批量上传超时下限（秒）；小批次也至少留出连接与调度时间
BATCH_TIMEOUT_FLOOR_SECONDS = 600

# 批量上传超时在逐文件预算之和上的余量比例与固定开销
BATCH_TIMEOUT_SLACK_RATIO = 1.2
BATCH_TIMEOUT_OVERHEAD_SECONDS = 120

# 超时后检查最终文件是否存在时使用的较短超时
REMOTE_EXISTS_TIMEOUT_SECONDS = 10

# 远端 stat / sha256sum 等查询命令的默认超时
REMOTE_QUERY_TIMEOUT_SECONDS = 60

# 远端尽力 fsync 的超时；不支持时快速放弃，不影响上传结果
REMOTE_SYNC_TIMEOUT_SECONDS = 30

# 单次 rm 命令允许的最大参数长度，避免超过远端 shell 限制
REMOVE_TEMP_CHUNK_CHARS = 30000

# 哈希校验按文件大小估算超时，避免大视频沿用固定 300 秒
VERIFY_MIN_TIMEOUT_SECONDS = 300
VERIFY_MAX_TIMEOUT_SECONDS = 3600
VERIFY_BYTES_PER_SECOND = 20 * 1024 * 1024

# 冲突候选名上限，防止异常情况下无限循环
CONFLICT_CANDIDATE_LIMIT = 100

# 远端临时文件名中 basename 的安全长度上限；超过时改用哈希截断，
# 避免 host_id + run_id + 长文件名超过常见文件系统的 255 字节限制。
TEMP_BASENAME_MAX_CHARS = 160

# 上传目标目录可写性检查结果
TARGET_WRITABLE = "writable"
TARGET_UNWRITABLE = "unwritable"
TARGET_UNKNOWN = "unknown"

# 上传后校验模式
VERIFY_MODES = frozenset({"off", "size", "hash", "sample"})

# 目标后端缺少原子不覆盖能力且配置强制要求时的统一错误信息
ATOMIC_UNSUPPORTED_ERROR = (
    "Target backend does not support atomic no-overwrite placement "
    "(transfer.require_atomic_rename is true)"
)

# 远端 fsync 策略
REMOTE_FSYNC_MODES = frozenset({"auto", "off"})

# 1 MiB 的字节数，用于吞吐估算
_MIB = 1024 * 1024

# 上传任务规划完成、真正开始传输前的回调：``(照片, 初始远端文件名)``
type PlannedUploadCallback = Callable[[Sequence[tuple[PhotoFile, str]]], None]


@dataclass(frozen=True)
class UploadTimeouts:
    """
    单文件上传超时策略

    ``auto`` 模式按文件大小追加预算，避免大视频沿用固定 300 秒；``fixed``
    模式保持固定超时，供链路稳定或需要严格上限的环境使用。

    Attributes:
        mode: ``auto`` 或 ``fixed``
        base_sec: ``auto`` 的基础预算，``fixed`` 的固定超时（秒）
        min_speed_mib_s: ``auto`` 模式估算吞吐下限（MiB/s）
        max_sec: ``auto`` 模式的单文件超时上限（秒）
    """

    mode: str = "auto"
    base_sec: int = 300
    min_speed_mib_s: float = 2.0
    max_sec: int = 21600

    def for_size(self, size: int) -> int:
        """
        计算单个文件的超时秒数

        Args:
            size: 文件字节数

        Returns:
            超时秒数；``fixed`` 模式返回 ``base_sec``，``auto`` 模式按大小
            估算并限制在 ``base_sec`` 与 ``max_sec`` 之间
        """
        if self.mode == "fixed" or self.min_speed_mib_s <= 0:
            return max(1, int(self.base_sec))

        estimated = int(size / (self.min_speed_mib_s * _MIB)) + int(self.base_sec)
        upper = max(int(self.base_sec), int(self.max_sec))
        return max(int(self.base_sec), min(upper, estimated))


@dataclass(frozen=True)
class UploadItem:
    """一个待上传文件的完整描述"""

    local_path: Path
    remote_name: str
    size: int
    content_hash: str | None = None
    # 上传开始时的本地文件快照；用于在放置最终文件前发现文件被修改。
    # 旧调用方或测试可以不传，此时跳过复核。
    expected_size: int | None = None
    expected_mtime_ns: int | None = None
    expected_inode: int | None = None
    expected_device: int | None = None


@dataclass(frozen=True)
class UploadOutcome:
    """单个文件的上传与校验结果"""

    item: UploadItem
    remote_name: str
    success: bool
    error: str | None = None
    verified: bool = False
    verification: str | None = None
    existing: bool = False


@dataclass
class UploadResult:
    """单张照片的上传结果"""

    photo: PhotoFile
    remote_name: str | None
    success: bool
    error: str | None = None
    tz: str | None = None
    photo_time: datetime | None = None
    taken_at: datetime | None = None
    time_source: str | None = None
    verified: bool = False
    verification: str | None = None
    existing: bool = False


@dataclass
class _UploadTask:
    """内部上传任务"""

    photo: PhotoFile
    local_path: Path
    remote_name: str
    tz: str | None
    photo_time: datetime
    taken_at: datetime | None
    time_source: str


def iter_conflict_candidates(
    remote_name: str,
    content_hash: str | None,
    limit: int = CONFLICT_CANDIDATE_LIMIT,
) -> Iterator[str]:
    """
    生成目标文件重名时的候选文件名

    规则：

    1. 首选规范名；
    2. 已有内容哈希时，使用 ``stem__<hash8><ext>``；
    3. 极端情况下再追加 ``_2``、``_3`` 等计数器。

    内容哈希后缀是确定性的：同一内容重复上传时总是得到同一组候选名，
    因此崩溃后重试可以复用已有文件，而不会不断生成新名字。候选名保留
    ``remote_name`` 中的目录前缀，例如 ``2026-12/a.JPG`` 冲突时生成
    ``2026-12/a__<hash8>.JPG``。

    Args:
        remote_name: 规范最终相对路径
        content_hash: 照片内容 SHA-256；缺失时只生成规范名
        limit: 最大候选数量

    Yields:
        按优先级排列的候选文件名
    """
    yield remote_name
    if not content_hash or limit <= 1:
        return

    stem, extension = posixpath.splitext(remote_name)
    hash_suffix = content_hash[:8].lower()
    yield f"{stem}__{hash_suffix}{extension}"

    for index in range(2, limit):
        yield f"{stem}__{hash_suffix}_{index}{extension}"


@dataclass(frozen=True)
class RenamePolicy:
    """
    远端文件最终放置的超时与重试策略

    Attributes:
        timeout_sec: 单次改名尝试的超时秒数
        retries: 首次失败后的额外重试次数；``0`` 表示不重试
        retry_backoff_sec: 每次重试前的固定等待秒数；``0`` 表示立即重试
    """

    timeout_sec: float = 60.0
    retries: int = 1
    retry_backoff_sec: float = 1.0

    @property
    def max_attempts(self) -> int:
        """计算总尝试次数（至少 1 次）"""
        return max(1, int(self.retries) + 1)


class UploadEngine:
    """NAS 上传器"""

    def __init__(
        self,
        backend: UploadBackend,
        remote_path: str,
        *,
        verify_mode: str = "off",
        verify_sample_percent: int = 10,
        remote_fsync: str = "auto",
        timeouts: UploadTimeouts | None = None,
        rename_policy: RenamePolicy | None = None,
        temp_max_age_hours: float = 72.0,
        host_id: str = "",
        run_id: str | None = None,
        require_atomic_rename: bool = True,
    ) -> None:
        """
        初始化上传引擎

        Args:
            backend: 目标端上传后端
            remote_path: NAS 上的照片目录
            verify_mode: 上传后校验模式：``off`` / ``size`` / ``hash`` / ``sample``
            verify_sample_percent: ``sample`` 模式下执行哈希校验的百分比
            remote_fsync: 远端 fsync 策略：``auto`` 尽力而为，``off`` 跳过
            timeouts: 单文件/批次上传超时策略；``None`` 使用默认自动策略
            rename_policy: 远端最终放置超时与重试策略；``None`` 使用默认值
            temp_max_age_hours: 远端 ``.temp`` 过期清理阈值（小时）；
                ``0`` 表示关闭
            host_id: 账本主机标识；与 ``run_id`` 一起用于隔离多主机的远端
                临时文件，避免两台机器同时上传同名目标时互相覆盖
            run_id: 本次运行的随机标识；``None`` 时在 ``host_id`` 非空时
                自动生成，便于测试注入固定值
            require_atomic_rename: 是否强制要求后端支持原子不覆盖放置；
                为 ``True`` 且后端缺少该能力时拒绝上传
        """
        self.backend = backend
        self.remote_path = remote_path
        self.require_atomic_rename = bool(require_atomic_rename)
        # 降级告警只记录一次，避免批量上传时刷屏
        self._atomic_fallback_warned = False
        ssh_config = getattr(backend, "config", None)
        self._ssh_config = ssh_config
        self.host = str(getattr(ssh_config, "host", ""))
        self.port = int(getattr(ssh_config, "port", 0))
        self.username = str(getattr(ssh_config, "username", ""))

        self.verify_mode = verify_mode if verify_mode in VERIFY_MODES else "off"
        self.verify_sample_percent = max(0, min(100, int(verify_sample_percent)))
        self.remote_fsync = (
            remote_fsync if remote_fsync in REMOTE_FSYNC_MODES else "auto"
        )
        self.timeouts = timeouts or UploadTimeouts()
        self.rename_policy = rename_policy or RenamePolicy()
        self.temp_max_age_hours = max(0.0, float(temp_max_age_hours))
        # 远端临时文件名前缀；为空时保持旧行为（仅 basename），便于
        # 兼容测试和未配置 host_id 的调用方。生产装配始终传入 host_id。
        self._temp_prefix = self._build_temp_prefix(host_id, run_id)
        # 让后端知道当前照片根下的临时目录，便于清理 journal 残留
        self.backend.temp_dir = self.temp_dir

    @property
    def _ssh_base_cmd(self) -> list[str]:
        """返回 SSH 基础命令；非 SSH 后端返回空列表"""
        base_cmd = getattr(self.backend, "_base_cmd", None)
        if not callable(base_cmd):
            return []
        return list(base_cmd())

    @_ssh_base_cmd.setter
    def _ssh_base_cmd(self, value: list[str]) -> None:
        """覆盖后端 SSH 基础命令，仅供测试或特殊部署使用"""
        self.backend._ssh_base_cmd_override = list(value)

    @property
    def backend_supports_atomic_no_overwrite(self) -> bool:
        """目标后端能力声明是否支持原子不覆盖放置"""
        capabilities = getattr(self.backend, "capabilities", None)
        return bool(getattr(capabilities, "atomic_no_overwrite", False))

    def check_atomic_requirement(self) -> bool:
        """
        检查目标后端是否满足 ``transfer.require_atomic_rename``

        上传引擎在真正传输前调用；强制要求且后端缺少能力时拒绝上传。

        Returns:
            ``True`` 表示允许继续上传；``False`` 表示拒绝本次上传
        """
        if self.backend_supports_atomic_no_overwrite:
            return True
        if self.require_atomic_rename:
            logger.error(
                "Target backend does not support atomic no-overwrite placement; "
                "refusing to upload because transfer.require_atomic_rename is true"
            )
            return False
        if not self._atomic_fallback_warned:
            logger.warning(
                "Target backend does not support atomic no-overwrite placement; "
                "continuing because transfer.require_atomic_rename is false"
            )
            self._atomic_fallback_warned = True
        return True

    @property
    def _remote_sync_available(self) -> bool | None:
        """后端是否支持 ``sync -f``；``None`` 表示尚未探测"""
        value = getattr(self.backend, "remote_sync_available", None)
        return bool(value) if value is not None else None

    @_remote_sync_available.setter
    def _remote_sync_available(self, value: bool | None) -> None:
        """记录后端 ``sync -f`` 探测结果"""
        self.backend.remote_sync_available = value

    @staticmethod
    def _build_temp_prefix(host_id: str, run_id: str | None) -> str:
        """
        构造远端临时文件名前缀

        Args:
            host_id: 账本主机标识
            run_id: 运行标识；``None`` 时自动生成

        Returns:
            ``<host_id>-<run_id>``；``host_id`` 为空时返回空字符串，
            保持旧的 basename 临时文件名行为

        Raises:
            InvalidHostIdError: 非空 ``host_id`` 或显式 ``run_id`` 不符合
                安全主机标识字符规则
        """
        normalized_host = str(host_id or "").strip()
        if not normalized_host:
            return ""
        normalized_host = validate_host_id(normalized_host)
        raw_run_id = str(run_id or uuid.uuid4().hex[:8]).strip()
        try:
            token = validate_host_id(raw_run_id)
        except InvalidHostIdError as exc:
            raise InvalidHostIdError(
                f"invalid upload run_id {raw_run_id!r}: {exc}"
            ) from exc
        return f"{normalized_host}-{token}"

    def check_known_host(self) -> bool:
        """检查目标端主机身份是否可信"""
        return self.backend.check_known_host()

    # ------------------------------------------------------------------
    # 基础命令
    # ------------------------------------------------------------------

    def test_connection(self) -> bool:
        """测试目标端连接"""
        return self.backend.test_connection()

    def check_target_writable(self) -> str:
        """检查目标照片目录是否可写"""
        return self.backend.probe_writable(self.remote_path)

    def _ensure_remote_dir(self, remote_dir: str) -> bool:
        """确保目标目录存在"""
        try:
            self.backend.ensure_dir(remote_dir)
            return True
        except Exception as exc:
            logger.error("Failed to create remote directory: %s", exc)
            return False

    def _run_remote_script(self, script: str, timeout: int) -> str | None:
        """在目标端执行脚本并返回标准输出"""
        return self.backend.run_script(script, timeout)

    def _remote_file_exists(self, remote_path: str) -> bool:
        """检查目标文件是否存在"""
        return self.backend.file_exists(remote_path)

    @staticmethod
    def _exists_expression(remote_path: str) -> str:
        """构造同时识别普通文件与符号链接的 shell 判断表达式"""
        quoted = shlex.quote(remote_path)
        return f"[ -e {quoted} ] || [ -L {quoted} ]"

    def _try_place_no_overwrite(
        self, temp_path: str, final_path: str
    ) -> tuple[str, str | None]:
        """
        把临时文件放到最终路径，目标存在时绝不覆盖，并按策略安全重试

        只有后端在不确定错误后探测确认“临时文件仍在、最终文件不存在”时
        才返回 ``retry``；每次尝试仍然使用不覆盖放置原语，最终文件存在时
        返回 ``exists`` 交给冲突复用或哈希后缀处理。

        Args:
            temp_path: 远端临时文件路径
            final_path: 远端最终文件路径

        Returns:
            ``("new", None)`` / ``("exists", None)`` / ``("error", 错误信息)``
        """
        policy = self.rename_policy
        attempts = policy.max_attempts
        timeout = max(0.001, float(policy.timeout_sec))
        backoff = max(0.0, float(policy.retry_backoff_sec))
        last_error: str | None = None
        for attempt in range(1, attempts + 1):
            status, error = self.backend.place_no_overwrite(
                temp_path,
                final_path,
                timeout=timeout,
            )
            if status != "retry":
                return status, error
            last_error = error
            if attempt >= attempts:
                break
            logger.warning(
                "Remote rename not completed for %s (attempt %s/%s, timeout=%s s): "
                "%s; retrying in %s s",
                final_path,
                attempt,
                attempts,
                timeout,
                error or "<unknown>",
                backoff,
            )
            if backoff > 0:
                time.sleep(backoff)
        return (
            "error",
            f"远端改名未完成（已尝试 {attempts} 次）: {last_error or '未知错误'}",
        )

    def _remote_size(self, remote_path: str) -> int | None:
        """读取目标文件大小"""
        return self.backend.remote_size(remote_path)

    def _remote_sha256(
        self, remote_path: str, timeout: int | None = None
    ) -> str | None:
        """计算目标文件 SHA-256"""
        return self.backend.sha256(remote_path, timeout)

    def _remote_sync_paths(self, paths: Sequence[str]) -> None:
        """尽力同步目标端文件到持久存储"""
        if self.remote_fsync == "off" or not paths:
            return
        self.backend.sync_paths(paths)

    def _run_remote_sync(self, quoted_paths: list[str]) -> None:
        """执行一次目标端同步命令"""
        self.backend.run_sync(quoted_paths)

    # ------------------------------------------------------------------
    # 上传后校验
    # ------------------------------------------------------------------

    def _should_hash(self, item: UploadItem) -> bool:
        """
        判断 ``sample`` 模式下该文件是否执行哈希校验

        使用内容哈希做确定性抽样：同一文件重试时抽中结果一致，不会因为
        批次顺序变化而改变校验范围。

        Args:
            item: 待上传文件

        Returns:
            需要执行哈希校验时返回 ``True``
        """
        if self.verify_mode != "sample":
            return False
        if not item.content_hash:
            return False
        digest = hashlib.sha256(item.content_hash.encode("utf-8")).hexdigest()
        bucket = int(digest[:8], 16) % 100
        return bucket < self.verify_sample_percent

    def _verification_timeout(self, item: UploadItem, hashing: bool) -> int:
        """
        按文件大小估算校验超时

        Args:
            item: 待上传文件
            hashing: 是否执行 SHA-256 校验

        Returns:
            超时秒数
        """
        if not hashing:
            return REMOTE_QUERY_TIMEOUT_SECONDS
        estimated = item.size // VERIFY_BYTES_PER_SECOND + 60
        return min(
            VERIFY_MAX_TIMEOUT_SECONDS,
            max(VERIFY_MIN_TIMEOUT_SECONDS, estimated),
        )

    def _verify_temp(
        self, item: UploadItem, temp_path: str
    ) -> tuple[bool, str, str | None]:
        """
        校验远端临时文件

        Args:
            item: 待上传文件
            temp_path: 远端临时文件路径

        Returns:
            ``(是否通过, 校验方式, 错误信息)``；校验方式为
            ``none`` / ``size`` / ``hash``
        """
        if self.verify_mode == "off":
            return True, "none", None

        actual_size = self._remote_size(temp_path)
        if actual_size is None:
            return False, "none", "无法读取远端临时文件大小"
        if actual_size != item.size:
            return (
                False,
                "none",
                f"远端文件大小不符：期望 {item.size}，实际 {actual_size}",
            )

        should_hash = self.verify_mode == "hash" or (
            self.verify_mode == "sample" and self._should_hash(item)
        )
        if not should_hash:
            return True, "size", None

        if not item.content_hash:
            return False, "none", "缺少内容哈希，无法执行哈希校验"
        actual_hash = self._remote_sha256(
            temp_path,
            timeout=self._verification_timeout(item, True),
        )
        if actual_hash is None:
            return False, "none", "无法计算远端临时文件 SHA-256"
        if actual_hash != item.content_hash.lower():
            return (
                False,
                "none",
                f"远端文件哈希不符：期望 {item.content_hash.lower()}，"
                f"实际 {actual_hash}",
            )
        return True, "hash", None

    def _same_content(self, remote_path: str, item: UploadItem, kind: str) -> bool:
        """
        判断远端已有文件与待上传内容是否一致

        大小始终比较；``kind`` 为 ``hash`` 时再比较 SHA-256。冲突复用
        路径始终由调用方传入 ``hash``，避免默认 ``size`` 校验下把同大小
        不同内容误判为同一张；没有内容哈希时拒绝复用。

        Args:
            remote_path: 远端已有文件路径
            item: 待上传文件
            kind: 已确定的校验方式（``size`` 或 ``hash``）

        Returns:
            内容一致返回 ``True``
        """
        actual_size = self._remote_size(remote_path)
        if actual_size is None or actual_size != item.size:
            return False
        if kind != "hash":
            return True
        if not item.content_hash:
            return False
        actual_hash = self._remote_sha256(
            remote_path,
            timeout=self._verification_timeout(item, True),
        )
        return actual_hash == item.content_hash.lower()

    def _discard_temp(self, temp_path: str) -> None:
        """尽力删除目标临时文件，失败不影响已经完成的上传"""
        try:
            self.backend.delete_file(temp_path)
        except Exception as exc:  # noqa: BLE001 - 清理失败不能掩盖主结果
            logger.debug("Failed to remove remote temp file %s: %s", temp_path, exc)

    @property
    def temp_dir(self) -> str:
        """远端临时文件目录"""
        return f"{self.remote_path}/{TEMP_DIR_NAME}"

    def temp_name(self, remote_name: str) -> str:
        """
        计算远端临时文件名

        临时文件始终放在 ``.temp`` 第一层，不跟随最终文件的分月目录，
        保证 SFTP 不需要创建子目录，journal 清理也只处理 basename。

        配置了 ``host_id`` 时，文件名带 ``<host_id>-<run_id>-`` 前缀，
        避免多台机器同时上传同名目标时共用同一个临时文件。basename 过长
        时使用哈希截断，保证不超过常见文件系统的文件名限制。

        Args:
            remote_name: 最终文件相对路径，例如 ``2026-12/xxx.JPG``

        Returns:
            临时文件名（不含目录）
        """
        basename = posixpath.basename(remote_name)
        if not self._temp_prefix:
            return basename

        if len(basename) > TEMP_BASENAME_MAX_CHARS:
            stem, extension = posixpath.splitext(basename)
            digest = hashlib.sha256(basename.encode("utf-8")).hexdigest()[:16]
            basename = f"{stem[: TEMP_BASENAME_MAX_CHARS // 2]}-{digest}{extension}"
        return f"{self._temp_prefix}-{basename}"

    def _temp_path(self, remote_name: str) -> str:
        """最终相对路径对应的远端临时文件完整路径"""
        return f"{self.temp_dir}/{self.temp_name(remote_name)}"

    def _final_path(self, remote_name: str) -> str:
        """最终相对路径对应的远端完整路径"""
        return posixpath.join(self.remote_path, remote_name)

    def _ensure_final_dir(self, remote_name: str) -> bool:
        """
        确保最终文件所在目录存在

        ``flat`` 布局与照片根目录相同，不需要额外创建；``monthly`` 布局
        会创建 ``<root>/YYYY-MM``。

        Args:
            remote_name: 最终文件相对路径

        Returns:
            目录已存在或创建成功返回 ``True``
        """
        final_dir = posixpath.dirname(self._final_path(remote_name))
        if not final_dir or final_dir == self.remote_path:
            return True
        return self._ensure_remote_dir(final_dir)

    def remove_temp_files(self, names: Iterable[str]) -> int:
        """删除目标 ``.temp`` 下指定名称的临时文件"""
        return self.backend.remove_temp_files(
            list(names), chunk_chars=REMOVE_TEMP_CHUNK_CHARS
        )

    def _remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """执行一次批量删除"""
        return self.backend.remove_temp_chunk(quoted_paths)

    def cleanup_stale_temp(self) -> int:
        """清理目标 ``.temp`` 中超过阈值时间的临时文件"""
        return self.backend.cleanup_stale_temp(self.temp_dir, self.temp_max_age_hours)

    def _finalize_and_cleanup(self, item: UploadItem, temp_path: str) -> UploadOutcome:
        """
        校验并放到最终路径；失败时删除临时文件

        校验失败或改名失败后临时文件不再有用：下次重试会重新上传整个文件，
        保留只会占用 NAS 空间。

        Args:
            item: 待上传文件
            temp_path: 远端临时文件路径

        Returns:
            结构化上传结果
        """
        try:
            outcome = self._finalize_item(item, temp_path)
        except Exception:
            self._discard_temp(temp_path)
            raise
        if not outcome.success:
            self._discard_temp(temp_path)
        return outcome

    @staticmethod
    def _local_snapshot(
        local_path: Path,
    ) -> tuple[int, int | None, int | None, int | None]:
        """
        以 ``O_NOFOLLOW`` 读取本地文件上传前快照

        Args:
            local_path: 本地文件路径

        Returns:
            ``(size, mtime_ns, inode, device)``；文件不可读或不是普通文件时
            返回 ``(0, None, None, None)``
        """
        try:
            fd = open_regular_file(
                local_path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="upload source file",
            )
        except OSError:
            return 0, None, None, None
        try:
            info = os.fstat(fd)
        except OSError:
            return 0, None, None, None
        finally:
            os.close(fd)
        return info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev

    @staticmethod
    def _local_file_changed(item: UploadItem) -> bool:
        """
        判断本地待上传文件是否在上传期间发生变化

        通过 ``O_NOFOLLOW`` 重新打开并校验普通文件，比较大小、mtime、
        inode 与 device；符号链接替换或任何字段变化都视为已变化。

        Args:
            item: 待上传文件

        Returns:
            ``True`` 表示文件变化、被替换为符号链接或无法读取；没有快照
            时返回 ``False``，保持旧调用方兼容
        """
        if (
            item.expected_size is None
            and item.expected_mtime_ns is None
            and item.expected_inode is None
            and item.expected_device is None
        ):
            return False
        try:
            fd = open_regular_file(
                item.local_path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="upload source file",
            )
        except OSError:
            return True
        try:
            info = os.fstat(fd)
        except OSError:
            return True
        finally:
            os.close(fd)
        if item.expected_size is not None and info.st_size != item.expected_size:
            return True
        if (
            item.expected_mtime_ns is not None
            and info.st_mtime_ns != item.expected_mtime_ns
        ):
            return True
        if item.expected_inode is not None and info.st_ino != item.expected_inode:
            return True
        if item.expected_device is not None and info.st_dev != item.expected_device:
            return True
        return False

    def _finalize_item(self, item: UploadItem, temp_path: str) -> UploadOutcome:
        """
        校验临时文件并放到不覆盖的最终路径

        Args:
            item: 待上传文件
            temp_path: 已上传的远端临时文件

        Returns:
            结构化上传结果
        """
        if self._local_file_changed(item):
            return UploadOutcome(
                item=item,
                remote_name=item.remote_name,
                success=False,
                error="Local file changed during upload",
            )

        verified, kind, error = self._verify_temp(item, temp_path)
        if not verified:
            return UploadOutcome(
                item=item,
                remote_name=item.remote_name,
                success=False,
                error=error,
                verified=False,
                verification=kind,
            )

        for candidate in iter_conflict_candidates(item.remote_name, item.content_hash):
            final_path = posixpath.join(self.remote_path, candidate)
            status, place_error = self._try_place_no_overwrite(temp_path, final_path)
            if status == "new":
                logger.info("Uploaded: %s (verify=%s)", candidate, kind)
                return UploadOutcome(
                    item=item,
                    remote_name=candidate,
                    success=True,
                    verified=True,
                    verification=kind,
                )
            if status == "exists":
                if not item.content_hash:
                    return UploadOutcome(
                        item=item,
                        remote_name=candidate,
                        success=False,
                        error=("目标文件已存在且缺少内容哈希，拒绝覆盖或复用"),
                        verification=kind,
                    )
                # 冲突复用必须比较内容哈希，不能沿用 ``size`` 校验：
                # 两台机器可能生成同名且同大小的不同照片，仅按大小会误判
                # 为同一张，导致内容丢失。哈希不可用时拒绝复用。
                if self._same_content(final_path, item, "hash"):
                    self._discard_temp(temp_path)
                    logger.info("Reused existing target: %s", candidate)
                    return UploadOutcome(
                        item=item,
                        remote_name=candidate,
                        success=True,
                        verified=True,
                        verification="hash",
                        existing=True,
                    )
                continue
            return UploadOutcome(
                item=item,
                remote_name=candidate,
                success=False,
                error=place_error,
                verification=kind,
            )

        return UploadOutcome(
            item=item,
            remote_name=item.remote_name,
            success=False,
            error="没有可用的远端最终文件名",
            verification=kind,
        )

    # ------------------------------------------------------------------
    # 超时与吞吐
    # ------------------------------------------------------------------

    def _file_timeout(self, item: UploadItem) -> int:
        """
        计算单个文件的上传超时

        Args:
            item: 待上传文件

        Returns:
            超时秒数
        """
        return self.timeouts.for_size(item.size)

    def _batch_timeout(self, items: Sequence[UploadItem]) -> int:
        """
        计算一批文件的总超时

        批量 SFTP 在一个进程里传输所有文件，因此超时取逐文件预算之和，并
        留出连接与调度余量；下限避免小批次被过早中断。

        Args:
            items: 待上传文件列表

        Returns:
            批次超时秒数
        """
        total = sum(self._file_timeout(item) for item in items)
        estimated = int(total * BATCH_TIMEOUT_SLACK_RATIO)
        estimated += BATCH_TIMEOUT_OVERHEAD_SECONDS
        return max(BATCH_TIMEOUT_FLOOR_SECONDS, estimated)

    def _log_transfer(self, item: UploadItem, seconds: float) -> None:
        """
        记录单个文件的传输耗时与平均吞吐

        Args:
            item: 待上传文件
            seconds: 实际耗时秒数
        """
        elapsed = max(seconds, 0.001)
        mib = item.size / _MIB
        logger.info(
            "Uploaded %s: %.1f MiB in %.1f s (%.2f MiB/s)",
            item.remote_name,
            mib,
            seconds,
            mib / elapsed,
        )

    # ------------------------------------------------------------------
    # 单文件上传
    # ------------------------------------------------------------------

    def _run_sftp_batch(
        self, commands: list[str], timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        """通过后端执行批量传输命令"""
        return self.backend.run_sftp_batch(commands, timeout)

    def _upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """使用后端单文件回退上传"""
        return self.backend.upload_one_sftp(local_path, remote_path, timeout)

    def _upload_to_temp(
        self, item: UploadItem, temp_path: str
    ) -> tuple[bool, str | None]:
        """把本地文件上传到目标临时路径"""
        return self.backend.upload(item.local_path, temp_path, self._file_timeout(item))

    def _upload_one_item(self, item: UploadItem) -> UploadOutcome:
        """
        上传单个文件到临时路径，再校验并放到最终路径

        Args:
            item: 待上传文件

        Returns:
            结构化上传结果
        """
        if not self.check_atomic_requirement():
            return UploadOutcome(
                item=item,
                remote_name=item.remote_name,
                success=False,
                error=ATOMIC_UNSUPPORTED_ERROR,
            )

        temp_dir = self.temp_dir
        temp_path = self._temp_path(item.remote_name)

        try:
            self._ensure_remote_dir(self.remote_path)
            self._ensure_remote_dir(temp_dir)
            if not self._ensure_final_dir(item.remote_name):
                return UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=False,
                    error="无法创建远端目标目录",
                )
            started = time.monotonic()
            ok, error = self._upload_to_temp(item, temp_path)
            elapsed = time.monotonic() - started
            if not ok:
                logger.warning(
                    "Upload failed for %s after %.1f s (%.1f MiB, timeout=%s s): %s",
                    item.remote_name,
                    elapsed,
                    item.size / _MIB,
                    self._file_timeout(item),
                    error,
                )
                self._discard_temp(temp_path)
                return UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=False,
                    error=error,
                )
            self._log_transfer(item, elapsed)
            self._remote_sync_paths([temp_path])
            return self._finalize_and_cleanup(item, temp_path)
        except Exception as exc:
            self._discard_temp(temp_path)
            return UploadOutcome(
                item=item,
                remote_name=item.remote_name,
                success=False,
                error=str(exc),
            )

    def _move_temp_to_final(
        self, temp_path: str, final_path: str
    ) -> tuple[bool, str | None]:
        """
        把临时文件放到最终文件，目标存在时拒绝覆盖

        保留该辅助方法供单文件调用和测试使用；批量上传使用
        :meth:`_finalize_item` 以支持冲突候选名。

        Args:
            temp_path: 临时文件路径
            final_path: 最终文件路径

        Returns:
            ``(是否成功, 错误信息)``
        """
        status, error = self._try_place_no_overwrite(temp_path, final_path)
        if status == "new":
            return True, None
        if status == "exists":
            return False, "远端目标文件已存在，拒绝覆盖"
        return False, error

    def _upload_one(
        self, local_path: Path, remote_filename: str
    ) -> tuple[bool, str | None]:
        """
        上传单个文件并返回 ``(是否成功, 错误信息)``

        保留该辅助方法供单文件调用和测试使用。

        Args:
            local_path: 本地文件路径
            remote_filename: 远端文件名

        Returns:
            ``(是否成功, 错误信息)``
        """
        size, mtime_ns, inode, device = self._local_snapshot(local_path)
        item = UploadItem(
            local_path=local_path,
            remote_name=remote_filename,
            size=size,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
            expected_inode=inode,
            expected_device=device,
        )
        outcome = self._upload_one_item(item)
        return outcome.success, outcome.error

    def upload_file(self, local_path: Path, remote_filename: str) -> bool:
        """上传单个文件，返回是否成功"""
        ok, _ = self._upload_one(local_path, remote_filename)
        return ok

    # ------------------------------------------------------------------
    # 批量上传
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_items(
        files: Sequence[UploadItem | tuple[Path, str]],
    ) -> list[UploadItem]:
        """
        把 ``(本地路径, 远端名)`` 元组转换为 :class:`UploadItem`

        Args:
            files: 上传项或元组列表

        Returns:
            规范化后的上传项列表
        """
        items: list[UploadItem] = []
        for entry in files:
            if isinstance(entry, UploadItem):
                items.append(entry)
                continue
            local_path, remote_name = entry
            size, mtime_ns, inode, device = UploadEngine._local_snapshot(local_path)
            items.append(
                UploadItem(
                    local_path=local_path,
                    remote_name=remote_name,
                    size=size,
                    expected_size=size,
                    expected_mtime_ns=mtime_ns,
                    expected_inode=inode,
                    expected_device=device,
                )
            )
        return items

    def upload_files_batch_detailed(
        self,
        files: Sequence[UploadItem | tuple[Path, str]],
    ) -> list[UploadOutcome]:
        """
        批量上传文件，返回每个文件的结果

        Args:
            files: 上传项列表；也接受 ``(本地路径, 远端文件名)`` 元组

        Returns:
            与输入顺序一致的上传结果列表
        """
        items = self._coerce_items(files)
        if not items:
            return []

        if not self.check_atomic_requirement():
            return [
                UploadOutcome(
                    item=item,
                    remote_name=item.remote_name,
                    success=False,
                    error=ATOMIC_UNSUPPORTED_ERROR,
                )
                for item in items
            ]

        temp_dir = self.temp_dir
        self._ensure_remote_dir(self.remote_path)
        self._ensure_remote_dir(temp_dir)

        # 最终文件可能位于 ``YYYY-MM`` 子目录；传输前一次性创建所有唯一目录，
        # 避免每个文件改名时重复执行 mkdir。
        final_dirs = {
            posixpath.dirname(self._final_path(item.remote_name)) for item in items
        }
        for final_dir in sorted(final_dirs):
            if final_dir and final_dir != self.remote_path:
                self._ensure_remote_dir(final_dir)

        total_size = sum(item.size for item in items)
        total_mib = total_size / _MIB
        batch_timeout = self._batch_timeout(items)
        logger.info(
            "Uploading %s files (%.1f MiB) with batch timeout %s s "
            "(file timeout mode=%s, base=%s s, min speed=%.1f MiB/s)",
            len(items),
            total_mib,
            batch_timeout,
            self.timeouts.mode,
            self.timeouts.base_sec,
            self.timeouts.min_speed_mib_s,
        )

        try:
            upload_items = [
                (item.local_path, self._temp_path(item.remote_name)) for item in items
            ]

            started = time.monotonic()
            ok, error = self.backend.upload_many(upload_items, timeout=batch_timeout)
            elapsed = time.monotonic() - started

            if not ok:
                logger.error(
                    "Batch upload failed after %.1f s: %s",
                    elapsed,
                    error or "<unknown>",
                )
                return self._upload_files_fallback_detailed(items)

            logger.info(
                "Batch transfer complete: %s files, %.1f MiB in %.1f s (%.2f MiB/s)",
                len(items),
                total_mib,
                elapsed,
                total_mib / max(elapsed, 0.001),
            )

            self._remote_sync_paths(
                [self._temp_path(item.remote_name) for item in items]
            )

            outcomes: list[UploadOutcome] = []
            total = len(items)
            for index, item in enumerate(items, 1):
                temp_path = self._temp_path(item.remote_name)
                logger.debug("Finalizing %s/%s: %s", index, total, item.remote_name)
                try:
                    outcomes.append(self._finalize_and_cleanup(item, temp_path))
                except Exception as exc:
                    outcomes.append(
                        UploadOutcome(
                            item=item,
                            remote_name=item.remote_name,
                            success=False,
                            error=str(exc),
                        )
                    )
            return outcomes

        except subprocess.TimeoutExpired:
            logger.warning(
                "SFTP batch transfer timed out after %s s (%.1f MiB); "
                "retrying file by file",
                batch_timeout,
                total_mib,
            )
            return self._upload_files_fallback_detailed(items)

        except Exception as exc:
            logger.error("SFTP batch upload error: %s", exc)
            return self._upload_files_fallback_detailed(items)

    def _upload_files_fallback_detailed(
        self,
        items: Iterable[UploadItem],
    ) -> list[UploadOutcome]:
        """回退到逐个上传"""
        return [self._upload_one_item(item) for item in items]

    def upload_files_batch(
        self, files: Sequence[UploadItem | tuple[Path, str]]
    ) -> tuple[int, int]:
        """批量上传文件，返回 ``(成功数, 失败数)``"""
        results = self.upload_files_batch_detailed(files)
        success = sum(1 for outcome in results if outcome.success)
        fail = len(results) - success
        return success, fail

    # ------------------------------------------------------------------
    # 照片上传
    # ------------------------------------------------------------------

    def _resolve_photo_time(self, photo: PhotoFile, tz: str | None) -> datetime:
        """确定照片的本地拍摄时间"""
        if isinstance(photo.exif_datetime, datetime):
            if tz:
                zone = ZoneInfo(tz)
                if photo.exif_datetime.tzinfo is None:
                    return photo.exif_datetime.replace(tzinfo=zone)
                # 视频容器时间通常是 UTC；转换到配置时区后再决定月度目录
                return photo.exif_datetime.astimezone(zone)
            return photo.exif_datetime

        if tz:
            return datetime.fromtimestamp(photo.modification_time, tz=ZoneInfo(tz))
        return datetime.fromtimestamp(photo.modification_time)

    def _to_utc(self, photo_time: datetime, tz: str | None) -> datetime | None:
        """转换为 UTC；没有时区时返回 None"""
        if photo_time.tzinfo is None:
            if not tz:
                return None
            photo_time = photo_time.replace(tzinfo=ZoneInfo(tz))
        return photo_time.astimezone(UTC)

    def upload_files_detailed(
        self,
        files: list[PhotoFile],
        rename_func: Callable[[str, float | datetime], str],
        photo_timezones: dict[int, str] | None = None,
        planned_callback: PlannedUploadCallback | None = None,
    ) -> list[UploadResult]:
        """
        批量上传照片，返回每张照片的详细结果

        Args:
            files: 照片列表
            rename_func: 重命名函数
            photo_timezones: ``id(photo) -> IANA 时区``
            planned_callback: 规划完成后、传输开始前的回调；参数为
                ``(照片, 初始远端文件名)`` 列表。journal 用它记录准确的
                临时文件名，避免重复调用有状态的重命名函数。

        Returns:
            与输入顺序一致的 ``UploadResult`` 列表
        """
        tasks: list[_UploadTask] = []
        for photo in files:
            tz = photo_timezones.get(id(photo)) if photo_timezones else None
            photo_time = self._resolve_photo_time(photo, tz)
            taken_at = self._to_utc(photo_time, tz)
            time_source = photo.time_source or (
                "exif" if photo.exif_datetime else "mtime"
            )
            remote_name = rename_func(photo.filename, photo_time)
            tasks.append(
                _UploadTask(
                    photo=photo,
                    local_path=photo.path,
                    remote_name=remote_name,
                    tz=tz,
                    photo_time=photo_time,
                    taken_at=taken_at,
                    time_source=time_source,
                )
            )

        if planned_callback is not None:
            planned_callback([(task.photo, task.remote_name) for task in tasks])

        upload_items: list[UploadItem] = []
        for task in tasks:
            size, mtime_ns, inode, device = self._local_snapshot(task.local_path)
            upload_items.append(
                UploadItem(
                    local_path=task.local_path,
                    remote_name=task.remote_name,
                    size=size,
                    content_hash=task.photo.content_hash,
                    expected_size=size,
                    expected_mtime_ns=mtime_ns,
                    expected_inode=inode,
                    expected_device=device,
                )
            )
        outcomes = self.upload_files_batch_detailed(upload_items)

        results: list[UploadResult] = []
        for task, outcome in zip(tasks, outcomes, strict=True):
            results.append(
                UploadResult(
                    photo=task.photo,
                    remote_name=outcome.remote_name,
                    success=outcome.success,
                    error=outcome.error,
                    tz=task.tz,
                    photo_time=task.photo_time,
                    taken_at=task.taken_at,
                    time_source=task.time_source,
                    verified=outcome.verified,
                    verification=outcome.verification,
                    existing=outcome.existing,
                )
            )
        return results

    def upload_files(
        self,
        files: list[PhotoFile],
        rename_func: Callable[[str, float | datetime], str],
        photo_timezones: dict[int, str] | None = None,
    ) -> tuple[int, int]:
        """批量上传照片，返回 ``(成功数, 失败数)``"""
        results = self.upload_files_detailed(
            files,
            rename_func,
            photo_timezones=photo_timezones,
        )
        success = sum(1 for result in results if result.success)
        return success, len(results) - success


class NASUploader(UploadEngine):
    """SSH/SFTP 上传器兼容门面

    新代码应直接构造 :class:`UploadEngine` 并注入后端；保留该类是为了
    现有运行时与测试可以继续使用 ``SSHConfig``。
    """

    def __init__(
        self,
        ssh_config: SSHConfig,
        remote_path: str,
        *,
        verify_mode: str = "off",
        verify_sample_percent: int = 10,
        remote_fsync: str = "auto",
        timeouts: UploadTimeouts | None = None,
        rename_policy: RenamePolicy | None = None,
        temp_max_age_hours: float = 72.0,
        host_id: str = "",
        run_id: str | None = None,
        require_atomic_rename: bool = True,
    ) -> None:
        """
        使用 SSH 配置构造上传器

        Args:
            ssh_config: SSH 连接参数
            remote_path: NAS 上的照片目录
            verify_mode: 上传后校验模式
            verify_sample_percent: ``sample`` 模式的哈希校验百分比
            remote_fsync: 远端 fsync 策略
            timeouts: 单文件/批次超时策略
            rename_policy: 远端最终放置超时与重试策略
            temp_max_age_hours: 远端 ``.temp`` 过期清理阈值
            host_id: 账本主机标识
            run_id: 本次运行标识
            require_atomic_rename: 是否强制要求后端支持原子不覆盖放置
        """
        super().__init__(
            SSHBackend(ssh_config),
            remote_path,
            verify_mode=verify_mode,
            verify_sample_percent=verify_sample_percent,
            remote_fsync=remote_fsync,
            timeouts=timeouts,
            rename_policy=rename_policy,
            temp_max_age_hours=temp_max_age_hours,
            host_id=host_id,
            run_id=run_id,
            require_atomic_rename=require_atomic_rename,
        )
