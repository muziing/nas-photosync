"""
上传模块

负责将照片上传到 NAS。上传结果按文件返回，供账本记录使用。
支持 SSH 连接复用和 SFTP 批量传输。
"""

from __future__ import annotations

import logging
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from snapsync.media.scanner import PhotoFile
from snapsync.remote import SSHConfig

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"

# 远端 mv 是元数据操作，正常情况下很快；慢 NAS 或网络抖动时 10 秒过短，
# 会导致文件已重命名成功但命令超时，从而误报上传失败。
REMOTE_MOVE_TIMEOUT_SECONDS = 60

# 超时后检查最终文件是否存在时使用的较短超时
REMOTE_EXISTS_TIMEOUT_SECONDS = 10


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


class NASUploader:
    """NAS 上传器"""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        key_path: str,
        remote_path: str,
        known_hosts: str = "~/.ssh/known_hosts",
        strict_host_key_checking: bool = True,
        batch_mode: bool = True,
    ) -> None:
        """
        初始化上传器

        Args:
            host: NAS 主机地址
            port: SSH 端口
            username: SSH 用户名
            key_path: SSH 密钥路径
            remote_path: NAS 上的照片目录
            known_hosts: known_hosts 路径
            strict_host_key_checking: 是否严格校验主机密钥
            batch_mode: 是否使用 BatchMode（禁止交互式密码提示）
        """
        self.host = host
        self.port = port
        self.username = username
        self.remote_path = remote_path

        self._ssh_config = SSHConfig(
            host=host,
            port=port,
            username=username,
            key_path=key_path,
            known_hosts=known_hosts,
            strict_host_key_checking=strict_host_key_checking,
            batch_mode=batch_mode,
        )
        self._ssh_base_cmd = self._ssh_config.ssh_base_cmd()
        self._scp_base_cmd = self._ssh_config.scp_base_cmd()
        self._sftp_base_cmd = self._ssh_config.sftp_base_cmd()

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
            logger.error("SSH 连接测试失败: %s", exc)
            return False

    def _ensure_remote_dir(self, remote_dir: str) -> bool:
        """确保远程目录存在"""
        cmd = self._ssh_base_cmd + ["mkdir", "-p", shlex.quote(remote_dir)]
        try:
            result = subprocess.run(cmd, capture_output=True, timeout=10)
            return result.returncode == 0
        except Exception as exc:
            logger.error("创建远程目录失败: %s", exc)
            return False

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
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0

    def _move_temp_to_final(
        self, temp_path: str, final_path: str
    ) -> tuple[bool, str | None]:
        """把临时文件重命名为最终文件"""
        cmd = self._ssh_base_cmd + [
            "mv",
            shlex.quote(temp_path),
            shlex.quote(final_path),
        ]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=REMOTE_MOVE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # NAS 较慢时 mv 可能已经完成，只是 SSH 命令迟迟没有返回。
            # 此时以最终文件是否存在为准，避免把成功上传误报为失败。
            if self._remote_file_exists(final_path):
                logger.warning(
                    "远端 mv 超时，但最终文件已存在，按成功处理: %s",
                    final_path,
                )
                return True, None
            return False, f"远端 mv 超时（{REMOTE_MOVE_TIMEOUT_SECONDS} 秒）"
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
        self, local_path: Path, remote_path: str
    ) -> tuple[bool, str | None]:
        """
        使用 SFTP ``put`` 上传单个文件

        Windows 下 ``scp`` 会把 ``C:\\...`` 中的冒号误认为远程主机分隔符，
        因此单文件回退改用 SFTP 批处理，并把本地路径转换为 POSIX 形式。

        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径（POSIX 风格）

        Returns:
            ``(是否成功, 错误信息)``
        """
        command = f'put "{local_path.as_posix()}" "{remote_path}"'
        try:
            result = self._run_sftp_batch([command], timeout=300)
        except subprocess.TimeoutExpired:
            return False, "上传超时"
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

    def _upload_one(
        self, local_path: Path, remote_filename: str
    ) -> tuple[bool, str | None]:
        """上传单个文件（临时文件 + mv）"""
        temp_dir = f"{self.remote_path}/.temp"
        temp_path = f"{temp_dir}/{remote_filename}"
        final_path = f"{self.remote_path}/{remote_filename}"

        try:
            self._ensure_remote_dir(self.remote_path)
            self._ensure_remote_dir(temp_dir)

            if IS_WINDOWS:
                # Windows 下禁用 scp，避免盘符冒号被解释为 host:path
                ok, error = self._upload_one_sftp(local_path, temp_path)
                if not ok:
                    return False, error
            else:
                scp_cmd = self._scp_base_cmd + [
                    str(local_path),
                    f"{self.username}@{self.host}:{temp_path}",
                ]
                result = subprocess.run(scp_cmd, capture_output=True, timeout=300)
                if result.returncode != 0:
                    stderr = (
                        result.stderr.decode(errors="replace")
                        if isinstance(result.stderr, bytes)
                        else str(result.stderr)
                    )
                    return False, stderr

            ok, error = self._move_temp_to_final(temp_path, final_path)
            if not ok:
                return False, error
            logger.info("已上传: %s", remote_filename)
            return True, None

        except subprocess.TimeoutExpired:
            return False, "上传超时"
        except Exception as exc:
            return False, str(exc)

    def upload_file(self, local_path: Path, remote_filename: str) -> bool:
        """上传单个文件，返回是否成功"""
        ok, _ = self._upload_one(local_path, remote_filename)
        return ok

    # ------------------------------------------------------------------
    # 批量上传
    # ------------------------------------------------------------------

    def upload_files_batch_detailed(
        self,
        files: list[tuple[Path, str]],
    ) -> list[tuple[Path, str, bool, str | None]]:
        """
        批量上传文件，返回每个文件的结果

        Args:
            files: ``[(本地路径, 远程文件名), ...]``

        Returns:
            ``[(本地路径, 远程文件名, 是否成功, 错误信息), ...]``，
            顺序与输入一致。
        """
        if not files:
            return []

        temp_dir = f"{self.remote_path}/.temp"
        self._ensure_remote_dir(self.remote_path)
        self._ensure_remote_dir(temp_dir)

        try:
            sftp_commands = [
                f'put "{local_path.as_posix()}" "{temp_dir}/{remote_filename}"'
                for local_path, remote_filename in files
            ]

            # 本地路径统一使用 POSIX 分隔符，远程路径本身已是 POSIX 风格。
            result = self._run_sftp_batch(sftp_commands, timeout=600)

            if result.returncode != 0:
                stderr = (
                    result.stderr.decode(errors="replace")
                    if isinstance(result.stderr, bytes)
                    else str(result.stderr)
                )
                logger.error("SFTP 批量上传失败: %s", stderr)
                return self._upload_files_fallback_detailed(files, temp_dir)

            results: list[tuple[Path, str, bool, str | None]] = []
            for local_path, remote_filename in files:
                temp_path = f"{temp_dir}/{remote_filename}"
                final_path = f"{self.remote_path}/{remote_filename}"
                ok, error = self._move_temp_to_final(temp_path, final_path)
                if ok:
                    logger.info("已上传: %s", remote_filename)
                else:
                    logger.error("重命名失败: %s", remote_filename)
                results.append((local_path, remote_filename, ok, error))
            return results

        except Exception as exc:
            logger.error("SFTP 批量上传异常: %s", exc)
            return self._upload_files_fallback_detailed(files, temp_dir)

    def _upload_files_fallback_detailed(
        self,
        files: list[tuple[Path, str]],
        temp_dir: str,
    ) -> list[tuple[Path, str, bool, str | None]]:
        """回退到逐个 SCP 上传"""
        results: list[tuple[Path, str, bool, str | None]] = []
        for local_path, remote_filename in files:
            ok, error = self._upload_one(local_path, remote_filename)
            results.append((local_path, remote_filename, ok, error))
        return results

    def upload_files_batch(self, files: list[tuple[Path, str]]) -> tuple[int, int]:
        """批量上传文件，返回 ``(成功数, 失败数)``"""
        results = self.upload_files_batch_detailed(files)
        success = sum(1 for _, _, ok, _ in results if ok)
        fail = len(results) - success
        return success, fail

    def _upload_files_fallback(
        self, files: list[tuple[Path, str]], temp_dir: str
    ) -> tuple[int, int]:
        """兼容旧接口：回退上传并返回计数"""
        results = self._upload_files_fallback_detailed(files, temp_dir)
        success = sum(1 for _, _, ok, _ in results if ok)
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
    ) -> list[UploadResult]:
        """
        批量上传照片，返回每张照片的详细结果

        Args:
            files: 照片列表
            rename_func: 重命名函数
            photo_timezones: ``id(photo) -> IANA 时区``
            parallel: 并行数量（当前 SFTP 批量模式忽略）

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

        batch_results = self.upload_files_batch_detailed(
            [(task.local_path, task.remote_name) for task in tasks]
        )

        results: list[UploadResult] = []
        for task, (_, _, ok, error) in zip(tasks, batch_results, strict=True):
            results.append(
                UploadResult(
                    photo=task.photo,
                    remote_name=task.remote_name,
                    success=ok,
                    error=error,
                    tz=task.tz,
                    photo_time=task.photo_time,
                    taken_at=task.taken_at,
                    time_source=task.time_source,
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
