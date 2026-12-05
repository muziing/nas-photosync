"""
上传模块

负责将照片上传到NAS
支持 SSH 连接复用和 SFTP 批量传输
"""

import logging
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from snapsync.scanner import PhotoFile

logger = logging.getLogger(__name__)


class NASUploader:
    """NAS上传器"""

    def __init__(
        self, host: str, port: int, username: str, key_path: str, remote_path: str
    ) -> None:
        """
        初始化上传器

        Args:
            host: NAS主机地址
            port: SSH端口
            username: SSH用户名
            key_path: SSH密钥路径
            remote_path: NAS上的远程目录
        """
        self.host = host
        self.port = port
        self.username = username
        self.key_path = Path(key_path).expanduser()
        self.remote_path = remote_path

        # SSH 连接复用配置
        self._control_path = "/tmp/snapsync-ssh-%r@%h:%p"
        self._control_persist = "60"  # 连接保持 60 秒

        self._ssh_base_cmd = self._build_ssh_base_cmd()

    def _build_ssh_base_cmd(self) -> list[str]:
        """构建SSH基础命令（包含连接复用配置）"""
        return [
            "ssh",
            "-p",
            str(self.port),
            "-i",
            str(self.key_path),
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            # SSH 连接复用配置
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={self._control_path}",
            "-o",
            f"ControlPersist={self._control_persist}",
            f"{self.username}@{self.host}",
        ]

    def _build_scp_base_cmd(self) -> list[str]:
        """构建SCP基础命令（包含连接复用配置）"""
        return [
            "scp",
            "-P",
            str(self.port),
            "-i",
            str(self.key_path),
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            # SSH 连接复用配置
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={self._control_path}",
            "-o",
            f"ControlPersist={self._control_persist}",
        ]

    def _build_sftp_base_cmd(self) -> list[str]:
        """构建SFTP基础命令（包含连接复用配置）"""
        return [
            "sftp",
            "-P",
            str(self.port),
            "-i",
            str(self.key_path),
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            # SSH 连接复用配置
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={self._control_path}",
            "-o",
            f"ControlPersist={self._control_persist}",
        ]

    def test_connection(self) -> bool:
        """
        测试SSH连接

        Returns:
            是否连接成功
        """
        try:
            cmd = self._ssh_base_cmd + ["echo", "test"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return result.returncode == 0
        except Exception as e:
            logger.error(f"SSH连接测试失败: {e}")
            return False

    def upload_file(self, local_path: Path, remote_filename: str) -> bool:
        """
        上传单个文件到NAS

        使用临时文件策略，先上传到临时目录，完成后重命名

        Args:
            local_path: 本地文件路径
            remote_filename: 远程文件名

        Returns:
            是否成功
        """
        temp_dir = f"{self.remote_path}/.temp"
        temp_path = f"{temp_dir}/{remote_filename}"
        final_path = f"{self.remote_path}/{remote_filename}"

        try:
            # 确保远程目录存在
            self._ensure_remote_dir(self.remote_path)
            self._ensure_remote_dir(temp_dir)

            # 使用scp上传到临时目录（带连接复用）
            scp_cmd = self._build_scp_base_cmd() + [
                str(local_path),
                f"{self.username}@{self.host}:{temp_path}",
            ]

            result = subprocess.run(
                scp_cmd,
                capture_output=True,
                timeout=300,  # 5分钟超时
            )

            if result.returncode != 0:
                logger.error(f"上传失败: {result.stderr.decode()}")
                return False

            # 重命名为最终文件名（原子操作）
            mv_cmd = self._ssh_base_cmd + ["mv", temp_path, final_path]

            result = subprocess.run(mv_cmd, capture_output=True, timeout=10)

            if result.returncode != 0:
                logger.error(f"重命名失败: {result.stderr.decode()}")
                return False

            logger.info(f"已上传: {remote_filename}")
            return True

        except subprocess.TimeoutExpired:
            logger.error(f"上传超时: {local_path}")
            return False
        except Exception as e:
            logger.error(f"上传异常: {e}")
            return False

    def upload_files_batch(
        self,
        files: list[tuple[Path, str]],
    ) -> tuple[int, int]:
        """
        使用 SFTP 批量上传文件（单连接传输多个文件）

        Args:
            files: [(本地路径, 远程文件名), ...] 列表

        Returns:
            (成功数, 失败数)
        """
        if not files:
            return 0, 0

        temp_dir = f"{self.remote_path}/.temp"

        try:
            # 确保远程目录存在
            self._ensure_remote_dir(self.remote_path)
            self._ensure_remote_dir(temp_dir)

            # 创建 SFTP 批处理脚本
            sftp_commands: list[str] = []

            for local_path, remote_filename in files:
                temp_path = f"{temp_dir}/{remote_filename}"
                sftp_commands.append(f'put "{local_path}" "{temp_path}"')

            # 写入临时批处理文件
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".sftp", delete=False
            ) as f:
                f.write("\n".join(sftp_commands))
                batch_file = f.name

            # 执行 SFTP 批量上传
            sftp_cmd = self._build_sftp_base_cmd() + [
                "-b",
                batch_file,
                f"{self.username}@{self.host}:",
            ]

            result = subprocess.run(
                sftp_cmd,
                capture_output=True,
                timeout=600,  # 10分钟超时
            )

            # 清理批处理文件
            Path(batch_file).unlink(missing_ok=True)

            if result.returncode != 0:
                logger.error(f"SFTP批量上传失败: {result.stderr.decode()}")
                # 回退到逐个上传
                return self._upload_files_fallback(files, temp_dir)

            # 批量重命名
            success_count = 0
            fail_count = 0

            for _, remote_filename in files:
                temp_path = f"{temp_dir}/{remote_filename}"
                final_path = f"{self.remote_path}/{remote_filename}"

                mv_cmd = self._ssh_base_cmd + ["mv", temp_path, final_path]
                mv_result = subprocess.run(mv_cmd, capture_output=True, timeout=10)

                if mv_result.returncode == 0:
                    success_count += 1
                    logger.info(f"已上传: {remote_filename}")
                else:
                    fail_count += 1
                    logger.error(f"重命名失败: {remote_filename}")

            return success_count, fail_count

        except Exception as e:
            logger.error(f"SFTP批量上传异常: {e}")
            return self._upload_files_fallback(files, temp_dir)

    def _upload_files_fallback(
        self,
        files: list[tuple[Path, str]],
        temp_dir: str,
    ) -> tuple[int, int]:
        """
        回退到逐个上传（当批量上传失败时）

        Args:
            files: [(本地路径, 远程文件名), ...] 列表
            temp_dir: 远程临时目录

        Returns:
            (成功数, 失败数)
        """
        success_count = 0
        fail_count = 0

        for local_path, remote_filename in files:
            temp_path = f"{temp_dir}/{remote_filename}"
            final_path = f"{self.remote_path}/{remote_filename}"

            try:
                # SCP 上传
                scp_cmd = self._build_scp_base_cmd() + [
                    str(local_path),
                    f"{self.username}@{self.host}:{temp_path}",
                ]
                result = subprocess.run(scp_cmd, capture_output=True, timeout=300)

                if result.returncode != 0:
                    fail_count += 1
                    continue

                # 重命名
                mv_cmd = self._ssh_base_cmd + ["mv", temp_path, final_path]
                result = subprocess.run(mv_cmd, capture_output=True, timeout=10)

                if result.returncode == 0:
                    success_count += 1
                    logger.info(f"已上传: {remote_filename}")
                else:
                    fail_count += 1

            except Exception as e:
                logger.error(f"上传失败 {remote_filename}: {e}")
                fail_count += 1

        return success_count, fail_count

    def _ensure_remote_dir(self, remote_dir: str) -> bool:
        """
        确保远程目录存在

        Args:
            remote_dir: 远程目录路径

        Returns:
            是否成功
        """
        cmd = self._ssh_base_cmd + ["mkdir", "-p", remote_dir]

        try:
            result = subprocess.run(cmd, capture_output=True, timeout=10)
            return result.returncode == 0
        except Exception as e:
            logger.error(f"创建远程目录失败: {e}")
            return False

    def upload_files(
        self,
        files: list[PhotoFile],
        rename_func: Callable[[str, float | datetime], str],
        photo_timezones: dict[int, str] | None = None,
        parallel: int = 1,
    ) -> tuple[int, int]:
        """
        批量上传文件

        Args:
            files: 照片文件列表
            rename_func: 重命名函数，接受文件名和照片时间
            photo_timezones: 照片时区字典，key 为照片 id，value 为时区名称
            parallel: 并行上传数量，默认为 1（串行）

        Returns:
            (成功数, 失败数)
        """
        # 准备上传任务
        upload_tasks: list[tuple[Path, str]] = []
        for photo in files:
            # 确定照片时间
            photo_time = (
                photo.exif_datetime if photo.exif_datetime else photo.modification_time
            )

            # 如果有时区信息，转换时间
            if photo_timezones and id(photo) in photo_timezones:
                timezone_name = photo_timezones[id(photo)]
                timezone = ZoneInfo(timezone_name)

                if isinstance(photo_time, datetime):
                    if photo_time.tzinfo is None:
                        photo_time = photo_time.replace(tzinfo=timezone)
                else:
                    photo_time = datetime.fromtimestamp(photo_time, tz=timezone)

            # 生成新文件名
            new_filename = rename_func(photo.filename, photo_time)
            upload_tasks.append((photo.path, new_filename))

        # 使用 SFTP 批量上传（单连接，无需并行）
        logger.info(f"使用 SFTP 批量上传 {len(upload_tasks)} 个文件")
        return self.upload_files_batch(upload_tasks)
