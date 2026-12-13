"""
上传模块

负责将照片上传到 NAS。上传结果按文件返回，供账本记录使用。
支持 SSH 连接复用、SFTP 批量传输、目标文件不覆盖和上传后校验。
"""

from __future__ import annotations

import hashlib
import logging
import posixpath
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from nas_photosync.core.photo import PhotoFile
from nas_photosync.remote import TEMP_DIR_NAME, SSHConfig

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 批量上传超时下限（秒）；小批次也至少留出连接与调度时间
BATCH_TIMEOUT_FLOOR_SECONDS = 600

# 批量上传超时在逐文件预算之和上的余量比例与固定开销
BATCH_TIMEOUT_SLACK_RATIO = 1.2
BATCH_TIMEOUT_OVERHEAD_SECONDS = 120

# 远端 mv 是元数据操作，正常情况下很快；慢 NAS 或网络抖动时 10 秒过短，
# 会导致文件已重命名成功但命令超时，从而误报上传失败。
REMOTE_MOVE_TIMEOUT_SECONDS = 60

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


class NASUploader:
    """NAS 上传器"""

    def __init__(
        self,
        ssh_config: SSHConfig,
        remote_path: str,
        *,
        verify_mode: str = "off",
        verify_sample_percent: int = 10,
        remote_fsync: str = "auto",
        timeouts: UploadTimeouts | None = None,
        temp_max_age_hours: float = 72.0,
        host_id: str = "",
        run_id: str | None = None,
    ) -> None:
        """
        初始化上传器

        Args:
            ssh_config: SSH 连接参数
            remote_path: NAS 上的照片目录
            verify_mode: 上传后校验模式：``off`` / ``size`` / ``hash`` / ``sample``
            verify_sample_percent: ``sample`` 模式下执行哈希校验的百分比
            remote_fsync: 远端 fsync 策略：``auto`` 尽力而为，``off`` 跳过
            timeouts: 单文件/批次上传超时策略；``None`` 使用默认自动策略
            temp_max_age_hours: 远端 ``.temp`` 过期清理阈值（小时）；
                ``0`` 表示关闭
            host_id: 账本主机标识；与 ``run_id`` 一起用于隔离多主机的远端
                临时文件，避免两台机器同时上传同名目标时互相覆盖
            run_id: 本次运行的随机标识；``None`` 时在 ``host_id`` 非空时
                自动生成，便于测试注入固定值
        """
        self.host = ssh_config.host
        self.port = ssh_config.port
        self.username = ssh_config.username
        self.remote_path = remote_path

        self._ssh_config = ssh_config
        self._ssh_base_cmd = self._ssh_config.ssh_base_cmd()
        self._scp_base_cmd = self._ssh_config.scp_base_cmd()
        self._sftp_base_cmd = self._ssh_config.sftp_base_cmd()

        self.verify_mode = verify_mode if verify_mode in VERIFY_MODES else "off"
        self.verify_sample_percent = max(0, min(100, int(verify_sample_percent)))
        self.remote_fsync = (
            remote_fsync if remote_fsync in REMOTE_FSYNC_MODES else "auto"
        )
        self.timeouts = timeouts or UploadTimeouts()
        self.temp_max_age_hours = max(0.0, float(temp_max_age_hours))
        # 远端临时文件名前缀；为空时保持旧行为（仅 basename），便于
        # 兼容测试和未配置 host_id 的调用方。生产装配始终传入 host_id。
        self._temp_prefix = self._build_temp_prefix(host_id, run_id)
        # 远端是否支持 ``sync -f``；None 表示尚未探测
        self._remote_sync_available: bool | None = None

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
        """
        normalized_host = str(host_id or "").strip()
        if not normalized_host:
            return ""
        token = str(run_id or uuid.uuid4().hex[:8]).strip()
        return f"{normalized_host}-{token}"

    def check_known_host(self) -> bool:
        """检查 known_hosts 中是否存在 NAS 主机密钥"""
        return self._ssh_config.check_known_host()

    # ------------------------------------------------------------------
    # 基础命令
    # ------------------------------------------------------------------

    def test_connection(self) -> bool:
        """测试 SSH 连接"""
        try:
            result = subprocess.run(
                self._ssh_base_cmd + ["echo", "test"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return result.returncode == 0
        except Exception as exc:
            logger.error("SSH connection test failed: %s", exc)
            return False

    def check_target_writable(self) -> str:
        """
        检查 NAS 照片目标目录是否可写

        目标目录已存在时检查其自身权限；不存在时检查父目录权限，因为上传器
        会用 ``mkdir -p`` 创建目标目录。只在远端明确返回不可写时报告
        ``unwritable``；命令执行失败返回 ``unknown``，由调用方决定是否继续。

        Returns:
            ``writable`` / ``unwritable`` / ``unknown``
        """
        root = shlex.quote(self.remote_path)
        parent_path = posixpath.dirname(self.remote_path.rstrip("/")) or "/"
        parent = shlex.quote(parent_path)
        script = (
            f"if [ -d {root} ]; then\n"
            f"  if [ -w {root} ]; then echo WRITABLE; else echo UNWRITABLE; fi\n"
            f"elif [ -d {parent} ]; then\n"
            f"  if [ -w {parent} ]; then echo WRITABLE; else echo UNWRITABLE; fi\n"
            "else echo UNWRITABLE; fi\n"
        )
        output = self._run_remote_script(script, REMOTE_EXISTS_TIMEOUT_SECONDS)
        if output is None:
            return TARGET_UNKNOWN
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            return TARGET_UNKNOWN
        if lines[-1] == "WRITABLE":
            return TARGET_WRITABLE
        if lines[-1] == "UNWRITABLE":
            return TARGET_UNWRITABLE
        return TARGET_UNKNOWN

    def _ensure_remote_dir(self, remote_dir: str) -> bool:
        """确保远程目录存在"""
        cmd = self._ssh_base_cmd + ["mkdir", "-p", shlex.quote(remote_dir)]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=10)
            return result.returncode == 0
        except Exception as exc:
            logger.error("Failed to create remote directory: %s", exc)
            return False

    def _run_remote_script(self, script: str, timeout: int) -> str | None:
        """
        在远端执行 shell 脚本并返回标准输出

        Args:
            script: 远端 shell 脚本
            timeout: 超时时间（秒）

        Returns:
            标准输出；命令失败、超时或无法执行时返回 ``None``
        """
        try:
            result = subprocess.run(
                self._ssh_base_cmd + [script],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Remote script failed: %s", exc)
            return None
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            logger.debug("Remote script returned %s: %s", result.returncode, stderr)
            return None
        return result.stdout or ""

    def _remote_file_exists(self, remote_path: str) -> bool:
        """
        检查远端文件是否存在

        Args:
            remote_path: 远端 POSIX 路径

        Returns:
            文件存在返回 ``True``；命令失败或超时返回 ``False``
        """
        cmd = self._ssh_base_cmd + ["test", "-e", shlex.quote(remote_path)]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=REMOTE_EXISTS_TIMEOUT_SECONDS,
            )
        except OSError, subprocess.TimeoutExpired:
            return False
        return result.returncode == 0

    @staticmethod
    def _exists_expression(remote_path: str) -> str:
        """构造同时识别普通文件与符号链接的 shell 判断表达式"""
        quoted = shlex.quote(remote_path)
        return f"[ -e {quoted} ] || [ -L {quoted} ]"

    def _try_place_no_overwrite(
        self, temp_path: str, final_path: str
    ) -> tuple[str, str | None]:
        """
        尝试把临时文件放到最终路径，目标存在时绝不覆盖

        优先使用硬链接原子创建目标名；目标已存在时 ``ln`` 会失败，不存在
        竞态窗口。文件系统不支持硬链接时回退到 ``mv -n``。

        Args:
            temp_path: 临时文件路径
            final_path: 最终文件路径

        Returns:
            ``("new", None)`` 表示改名成功；
            ``("exists", None)`` 表示目标已存在；
            ``("error", 错误信息)`` 表示无法判断或执行失败
        """
        quoted_temp = shlex.quote(temp_path)
        quoted_final = shlex.quote(final_path)
        exists = self._exists_expression(final_path)
        script = (
            f"if {exists}; then echo EXISTS; exit 0; fi\n"
            f"if ln -- {quoted_temp} {quoted_final} 2>/dev/null; then\n"
            f"  rm -f -- {quoted_temp}\n"
            "  echo NEW\n"
            "  exit 0\n"
            "fi\n"
            f"if {exists}; then echo EXISTS; exit 0; fi\n"
            f"if mv -n -- {quoted_temp} {quoted_final} 2>/dev/null "
            f"&& [ ! -e {quoted_temp} ]; then echo NEW; exit 0; fi\n"
            f"if {exists}; then echo EXISTS; else echo ERROR; fi\n"
        )

        try:
            result = subprocess.run(
                self._ssh_base_cmd + [script],
                capture_output=True,
                text=True,
                timeout=REMOTE_MOVE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # 慢 NAS 上改名可能已经完成，只是命令没有返回；用最终文件和
            # 临时文件的存在性判断结果，避免把成功误报为失败。
            final_exists = self._remote_file_exists(final_path)
            temp_exists = self._remote_file_exists(temp_path)
            if final_exists and not temp_exists:
                logger.warning(
                    "Remote rename timed out but the target exists; treating as "
                    "success: %s",
                    final_path,
                )
                return "new", None
            if final_exists and temp_exists:
                return "exists", None
            return "error", f"远端改名超时（{REMOTE_MOVE_TIMEOUT_SECONDS} 秒）"
        except Exception as exc:
            return "error", str(exc)

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            return "error", stderr or f"远端改名失败（返回码 {result.returncode}）"

        output = (result.stdout or "").strip().splitlines()
        status = output[-1].strip() if output else ""
        if status == "NEW":
            return "new", None
        if status == "EXISTS":
            return "exists", None
        return "error", f"无法判断远端改名结果: {status or '<empty>'}"

    def _remote_size(self, remote_path: str) -> int | None:
        """
        读取远端文件大小

        Args:
            remote_path: 远端 POSIX 路径

        Returns:
            文件字节数；无法读取时返回 ``None``
        """
        quoted = shlex.quote(remote_path)
        script = f"stat -c %s -- {quoted} 2>/dev/null || wc -c < {quoted}"
        output = self._run_remote_script(script, REMOTE_QUERY_TIMEOUT_SECONDS)
        if output is None:
            return None
        for token in output.split():
            try:
                return int(token)
            except ValueError:
                continue
        return None

    def _remote_sha256(
        self, remote_path: str, timeout: int | None = None
    ) -> str | None:
        """
        计算远端文件 SHA-256

        使用 ``sha256sum -z``，避免文件名中的空白或换行干扰解析；
        兼容只输出普通换行分隔格式的实现。

        Args:
            remote_path: 远端 POSIX 路径
            timeout: 超时时间；``None`` 使用默认查询超时

        Returns:
            小写十六进制摘要；无法计算时返回 ``None``
        """
        quoted = shlex.quote(remote_path)
        output = self._run_remote_script(
            f"sha256sum -z -- {quoted}",
            timeout or REMOTE_QUERY_TIMEOUT_SECONDS,
        )
        if output is None:
            return None
        for entry in output.split("\0"):
            entry = entry.strip()
            if not entry:
                continue
            token = entry.split()[0].lower()
            if len(token) == 64 and all(char in "0123456789abcdef" for char in token):
                return token
        return None

    def _remote_sync_paths(self, paths: Sequence[str]) -> None:
        """
        尝试在远端同步一批临时文件

        GNU coreutils 的 ``sync -f`` 可以只同步指定文件所在文件系统。
        部分 NAS 使用 busybox 或没有该选项，失败时只记录日志并禁用本次
        运行后续尝试，不影响上传结果。

        Args:
            paths: 远端临时文件路径列表
        """
        if self.remote_fsync == "off" or not paths:
            return
        if self._remote_sync_available is False:
            return

        # 控制单条命令长度，避免超过远端 shell 或 SSH 参数限制
        chunk: list[str] = []
        chunk_length = 0
        for path in paths:
            quoted = shlex.quote(path)
            if chunk and chunk_length + len(quoted) > 30000:
                self._run_remote_sync(chunk)
                chunk = []
                chunk_length = 0
            chunk.append(quoted)
            chunk_length += len(quoted) + 1
        self._run_remote_sync(chunk)

    def _run_remote_sync(self, quoted_paths: list[str]) -> None:
        """执行一次远端 ``sync -f``；失败时禁用后续尝试"""
        script = "sync -f -- " + " ".join(quoted_paths)
        try:
            result = subprocess.run(
                self._ssh_base_cmd + [script],
                capture_output=True,
                text=True,
                timeout=REMOTE_SYNC_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Remote sync failed; disabling for this run: %s", exc)
            self._remote_sync_available = False
            return
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            logger.debug(
                "Remote sync -f is not available; disabling for this run: %s",
                stderr,
            )
            self._remote_sync_available = False
            return
        self._remote_sync_available = True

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
        """尽力删除远端临时文件，失败不影响已经完成的上传"""
        quoted = shlex.quote(temp_path)
        try:
            subprocess.run(
                self._ssh_base_cmd + [f"rm -f -- {quoted}"],
                capture_output=True,
                timeout=REMOTE_EXISTS_TIMEOUT_SECONDS,
            )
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
        """
        删除远端 ``.temp`` 下指定名称的临时文件

        只接受纯文件名，拒绝包含路径分隔符的项，避免清理逻辑越界删除。

        Args:
            names: 临时文件名（不含目录）

        Returns:
            成功执行删除命令的文件数量
        """
        valid_names: list[str] = []
        for name in names:
            if not name or name in {".", ".."} or posixpath.basename(name) != name:
                logger.debug("Ignoring invalid temp file name: %r", name)
                continue
            valid_names.append(name)
        if not valid_names:
            return 0

        removed = 0
        chunk: list[str] = []
        chunk_length = 0
        for name in valid_names:
            quoted = shlex.quote(f"{self.temp_dir}/{name}")
            if chunk and chunk_length + len(quoted) > REMOVE_TEMP_CHUNK_CHARS:
                removed += self._remove_temp_chunk(chunk)
                chunk = []
                chunk_length = 0
            chunk.append(quoted)
            chunk_length += len(quoted) + 1
        removed += self._remove_temp_chunk(chunk)
        return removed

    def _remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """
        执行一次 ``rm -f`` 删除临时文件

        Args:
            quoted_paths: 已 shlex 引用的路径列表

        Returns:
            远端实际删除的文件数量；命令失败或输出无法解析时返回 0
        """
        if not quoted_paths:
            return 0
        # 只在文件确实存在时删除并计数，避免 journal 保留期内每次运行都
        # 把“尝试删除”误报为“已清理”。
        script = (
            "n=0\n"
            f"for p in {' '.join(quoted_paths)}; do\n"
            '  if [ -e "$p" ] || [ -L "$p" ]; then\n'
            '    rm -f -- "$p" 2>/dev/null && n=$((n+1))\n'
            "  fi\n"
            "done\n"
            'echo "$n"'
        )
        try:
            result = subprocess.run(
                self._ssh_base_cmd + [script],
                capture_output=True,
                text=True,
                timeout=REMOTE_MOVE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("Failed to remove remote temp files: %s", exc)
            return 0
        if result.returncode != 0:
            raw_stderr = result.stderr or ""
            text = (
                raw_stderr.decode(errors="replace")
                if isinstance(raw_stderr, bytes)
                else str(raw_stderr)
            )
            logger.debug("Failed to remove remote temp files: %s", text.strip())
            return 0
        try:
            return int((result.stdout or "").strip().splitlines()[-1])
        except ValueError, IndexError:
            return 0

    def cleanup_stale_temp(self) -> int:
        """
        清理远端 ``.temp`` 中超过阈值时间的临时文件

        使用 ``find -mmin`` 按修改时间筛选；NAS 不支持时只记录 debug 并跳过。
        journal 驱动的精确清理由调用方通过 :meth:`remove_temp_files` 完成。

        Returns:
            删除的文件数量
        """
        if self.temp_max_age_hours <= 0:
            return 0

        minutes = max(1, int(self.temp_max_age_hours * 60))
        quoted_dir = shlex.quote(self.temp_dir)
        script = f"find {quoted_dir} -maxdepth 1 -type f -mmin +{minutes} -print0"
        output = self._run_remote_script(script, REMOTE_QUERY_TIMEOUT_SECONDS)
        if output is None:
            logger.debug("Stale temp cleanup is unavailable on the remote host")
            return 0

        names = [
            posixpath.basename(entry) for entry in output.split("\0") if entry.strip()
        ]
        removed = self.remove_temp_files(names)
        if removed:
            logger.info(
                "Removed %s stale temp file(s) older than %.1f h",
                removed,
                self.temp_max_age_hours,
            )
        return removed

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
    def _local_snapshot(local_path: Path) -> tuple[int, int | None]:
        """
        读取本地文件上传前快照

        Args:
            local_path: 本地文件路径

        Returns:
            ``(size, mtime_ns)``；文件不可读时返回 ``(0, None)``
        """
        try:
            stat = local_path.stat()
        except OSError:
            return 0, None
        return stat.st_size, stat.st_mtime_ns

    @staticmethod
    def _local_file_changed(item: UploadItem) -> bool:
        """
        判断本地待上传文件是否在上传期间发生变化

        Args:
            item: 待上传文件

        Returns:
            ``True`` 表示文件大小/mtime 变化或无法读取；没有快照时返回
            ``False``，保持旧调用方兼容
        """
        if item.expected_size is None and item.expected_mtime_ns is None:
            return False
        try:
            stat = item.local_path.stat()
        except OSError:
            return True
        if item.expected_size is not None and stat.st_size != item.expected_size:
            return True
        if (
            item.expected_mtime_ns is not None
            and stat.st_mtime_ns != item.expected_mtime_ns
        ):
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
        """
        通过临时批处理文件执行 SFTP 命令

        Args:
            commands: SFTP 批处理命令列表（每行一条）
            timeout: 超时时间（秒）

        Returns:
            ``subprocess.run`` 的执行结果
        """
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".sftp", delete=False, encoding="utf-8"
        ) as handle:
            handle.write("\n".join(commands))
            batch_file = handle.name

        try:
            return subprocess.run(
                self._sftp_base_cmd
                + ["-b", batch_file, f"{self.username}@{self.host}:"],
                capture_output=True,
                timeout=timeout,
            )
        finally:
            Path(batch_file).unlink(missing_ok=True)

    def _upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """
        使用 SFTP ``put`` 上传单个文件

        Windows 下 ``scp`` 会把 ``C:\\...`` 中的冒号误认为远程主机分隔符，
        因此单文件回退改用 SFTP 批处理，并把本地路径转换为 POSIX 形式。

        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径（POSIX 风格）
            timeout: 上传超时秒数

        Returns:
            ``(是否成功, 错误信息)``
        """
        command = f'put "{local_path.as_posix()}" "{remote_path}"'
        try:
            result = self._run_sftp_batch([command], timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, f"上传超时（{timeout} 秒）"
        except Exception as exc:
            return False, str(exc)

        if result.returncode != 0:
            stderr = (
                result.stderr.decode(errors="replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr)
            )
            return False, stderr
        return True, None

    def _upload_to_temp(
        self, item: UploadItem, temp_path: str
    ) -> tuple[bool, str | None]:
        """
        把本地文件上传到远端临时路径

        Args:
            item: 待上传文件
            temp_path: 远端临时路径

        Returns:
            ``(是否成功, 错误信息)``
        """
        timeout = self._file_timeout(item)
        if IS_WINDOWS:
            # Windows 下禁用 scp，避免盘符冒号被解释为 host:path
            return self._upload_one_sftp(item.local_path, temp_path, timeout)

        scp_cmd = self._scp_base_cmd + [
            str(item.local_path),
            f"{self.username}@{self.host}:{temp_path}",
        ]
        try:
            result = subprocess.run(
                scp_cmd,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return False, f"上传超时（{timeout} 秒）"
        except Exception as exc:
            return False, str(exc)
        if result.returncode != 0:
            stderr = (
                result.stderr.decode(errors="replace")
                if isinstance(result.stderr, bytes)
                else str(result.stderr)
            )
            return False, stderr
        return True, None

    def _upload_one_item(self, item: UploadItem) -> UploadOutcome:
        """
        上传单个文件到临时路径，再校验并放到最终路径

        Args:
            item: 待上传文件

        Returns:
            结构化上传结果
        """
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
        size, mtime_ns = self._local_snapshot(local_path)
        item = UploadItem(
            local_path=local_path,
            remote_name=remote_filename,
            size=size,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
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
            size, mtime_ns = NASUploader._local_snapshot(local_path)
            items.append(
                UploadItem(
                    local_path=local_path,
                    remote_name=remote_name,
                    size=size,
                    expected_size=size,
                    expected_mtime_ns=mtime_ns,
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
            sftp_commands = [
                f'put "{item.local_path.as_posix()}" '
                f'"{self._temp_path(item.remote_name)}"'
                for item in items
            ]

            # 本地路径统一使用 POSIX 分隔符，远程路径本身已是 POSIX 风格。
            started = time.monotonic()
            result = self._run_sftp_batch(sftp_commands, timeout=batch_timeout)
            elapsed = time.monotonic() - started

            if result.returncode != 0:
                stderr = (
                    result.stderr.decode(errors="replace")
                    if isinstance(result.stderr, bytes)
                    else str(result.stderr)
                )
                logger.error(
                    "SFTP batch upload failed after %.1f s: %s", elapsed, stderr
                )
                return self._upload_files_fallback_detailed(items)

            logger.info(
                "SFTP batch transfer complete: %s files, %.1f MiB in %.1f s "
                "(%.2f MiB/s)",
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
            if tz and photo.exif_datetime.tzinfo is None:
                return photo.exif_datetime.replace(tzinfo=ZoneInfo(tz))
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
        parallel: int = 1,
        planned_callback: PlannedUploadCallback | None = None,
    ) -> list[UploadResult]:
        """
        批量上传照片，返回每张照片的详细结果

        Args:
            files: 照片列表
            rename_func: 重命名函数
            photo_timezones: ``id(photo) -> IANA 时区``
            parallel: 并行数量（当前 SFTP 批量模式忽略）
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
            time_source = "exif" if photo.exif_datetime else "mtime"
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
            size, mtime_ns = self._local_snapshot(task.local_path)
            upload_items.append(
                UploadItem(
                    local_path=task.local_path,
                    remote_name=task.remote_name,
                    size=size,
                    content_hash=task.photo.content_hash,
                    expected_size=size,
                    expected_mtime_ns=mtime_ns,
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
        parallel: int = 1,
    ) -> tuple[int, int]:
        """批量上传照片，返回 ``(成功数, 失败数)``"""
        results = self.upload_files_detailed(
            files,
            rename_func,
            photo_timezones=photo_timezones,
            parallel=parallel,
        )
        success = sum(1 for result in results if result.success)
        return success, len(results) - success
