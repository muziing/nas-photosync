"""
本地目录目标后端

把本机文件系统当作 NAS 目标端，适用于：

- 程序直接运行在 NAS 上；
- Docker bind mount 到 NAS 的照片与账本目录；
- 操作系统已经挂载的 SMB/WebDAV/NFS 共享目录。

与 SFTP 后端不同，本地后端不需要远端 shell；所有传输、哈希与 fsync 都在
本进程内完成。`root` 为 ``None`` 时按绝对路径直接访问，适合生产本地目标；
传入 ``root`` 时把绝对路径映射到该根目录下，便于测试隔离。
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
from collections.abc import Collection, Sequence
from pathlib import Path

from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TEMP_DIR_NAME,
    RemoteFile,
    TargetCapabilities,
    TargetNotFoundError,
    TargetUnsupportedError,
)

logger = logging.getLogger(__name__)

# 本地哈希与复制使用的块大小
_CHUNK_SIZE = 1024 * 1024


class LocalBackend:
    """本地目录目标后端

    Args:
        root: 本地根目录；``None`` 表示按绝对路径直接访问
    """

    def __init__(self, root: str | Path | None) -> None:
        """保存本地根目录并按需创建"""
        self.root = Path(root).expanduser() if root is not None else None
        if self.root is not None:
            self.root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = TEMP_DIR_NAME
        self.remote_sync_available: bool | None = True
        self._ssh_base_cmd_override: list[str] | None = None

    @property
    def capabilities(self) -> TargetCapabilities:
        """本地目录后端能力声明"""
        return TargetCapabilities(
            atomic_no_overwrite=True,
            atomic_replace=True,
            remote_hash=True,
            remote_fsync=True,
            recursive_list=True,
            mtime=True,
            remote_shell=True,
            case_sensitive=os.name != "nt",
        )

    def _local_path(self, remote_path: str) -> Path:
        """把目标绝对路径映射到本地路径，并确保结果不越出配置根目录"""
        if self.root is None:
            return Path(str(remote_path))
        relative = str(remote_path).lstrip("/")
        candidate = self.root / relative
        if not candidate.resolve().is_relative_to(self.root.resolve()):
            raise ValueError(
                f"local backend path escapes configured root: {remote_path!r}"
            )
        return candidate

    # ------------------------------------------------------------------
    # 文件存储
    # ------------------------------------------------------------------

    def ensure_dir(self, remote_dir: str) -> None:
        """确保本地映射目录存在"""
        self._local_path(remote_dir).mkdir(parents=True, exist_ok=True)

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """列出本地映射目录下的文件，跳过内部 ``.temp`` 目录"""
        base = self._local_path(remote_dir)
        if not base.exists():
            return []
        pattern = f"*{suffix}" if suffix else "*"
        files: list[RemoteFile] = []
        for path in sorted(base.rglob(pattern)):
            if not path.is_file():
                continue
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            stat = path.stat()
            files.append(
                RemoteFile(
                    path=relative.as_posix(),
                    size=stat.st_size,
                    mtime=stat.st_mtime,
                )
            )
        return files

    def read_text(self, remote_path: str) -> str:
        """读取本地映射文件（保留原始换行，不做平台换行转换）"""
        with open(
            self._local_path(remote_path), encoding="utf-8", newline=""
        ) as handle:
            return handle.read()

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入本地映射文件（保留 LF，不做平台换行转换）"""
        path = self._local_path(remote_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        with open(tmp_path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(tmp_path, path)

    def delete_file(self, remote_path: str) -> None:
        """删除本地映射文件"""
        self._local_path(remote_path).unlink(missing_ok=True)

    def download_file(self, remote_path: str, local_path: Path) -> int:
        """
        流式复制本地映射文件到指定本地路径

        Args:
            remote_path: 逻辑远端路径
            local_path: 本地目标文件路径

        Returns:
            实际写入的字节数

        Raises:
            TargetNotFoundError: 源文件不存在
            OSError: 本地读写失败
        """
        source = self._local_path(remote_path)
        target = Path(local_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        try:
            handle = open(source, "rb")
        except FileNotFoundError as exc:
            raise TargetNotFoundError(
                f"Local file not found for download: {remote_path}"
            ) from exc
        with handle, open(target, "wb") as destination:
            while True:
                chunk = handle.read(_CHUNK_SIZE)
                if not chunk:
                    break
                destination.write(chunk)
                total += len(chunk)
        return total

    def exists(self, remote_path: str) -> bool:
        """判断本地映射路径是否存在"""
        return self._local_path(remote_path).exists()

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在本地执行 shell 命令（导入/审计等维护命令使用）"""
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Local command failed ({result.returncode}): {command}\n"
                f"{result.stderr}"
            )
        return result.stdout

    def hash_files(
        self,
        remote_dir: str,
        nice: int | None = None,
        ionice_class: int | None = None,
        *,
        extensions: Collection[str] | None = None,
        since: float | None = None,
        max_size: int | None = None,
    ) -> dict[str, str]:
        """计算本地映射目录下文件的 SHA-256（忽略 nice/ionice）"""
        base = self._local_path(remote_dir)
        allowed = {item.lower() for item in extensions} if extensions else None
        hashes: dict[str, str] = {}
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            if allowed is not None and path.suffix.lower() not in allowed:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if since is not None and stat.st_mtime < since:
                continue
            if max_size is not None and stat.st_size > max_size:
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
                    digest.update(chunk)
            hashes[relative.as_posix()] = digest.hexdigest()
        return hashes

    # ------------------------------------------------------------------
    # 上传传输原语
    # ------------------------------------------------------------------

    def check_known_host(self) -> bool:
        """本地后端没有主机身份需要校验"""
        return True

    def test_connection(self) -> bool:
        """测试本地根目录是否可用"""
        return self.root is None or self.root.exists()

    def probe_writable(self, remote_path: str) -> str:
        """检查目标目录最近的已存在祖先是否可写"""
        probe = self._local_path(remote_path)
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        if not probe.exists():
            return TARGET_UNKNOWN
        try:
            return TARGET_WRITABLE if os.access(probe, os.W_OK) else TARGET_UNWRITABLE
        except OSError:
            return TARGET_UNKNOWN

    def run_script(self, script: str, timeout: int) -> str | None:
        """本地后端不支持远端脚本，返回 ``None``"""
        logger.debug("Local backend does not support remote scripts: %s", script)
        return None

    def file_exists(self, remote_path: str) -> bool:
        """判断目标文件是否存在"""
        return self._local_path(remote_path).exists()

    def run_sync(self, quoted_paths: Sequence[str]) -> None:
        """本地路径的 fsync 由 :meth:`sync_paths` 完成"""
        logger.debug("Ignoring run_sync for local backend: %s", quoted_paths)

    def upload(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """复制本地文件到目标临时路径并 fsync"""
        target = self._local_path(remote_path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(local_path, "rb") as source, open(target, "wb") as destination:
                shutil.copyfileobj(source, destination, length=_CHUNK_SIZE)
                destination.flush()
                os.fsync(destination.fileno())
            return True, None
        except Exception as exc:  # noqa: BLE001 - 单文件失败返回结构化错误
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            return False, str(exc)

    def upload_many(
        self, items: Sequence[tuple[Path, str]], timeout: int
    ) -> tuple[bool, str | None]:
        """逐个复制文件；任一失败时返回错误"""
        for local_path, remote_path in items:
            ok, error = self.upload(local_path, remote_path, timeout)
            if not ok:
                return False, error
        return True, None

    def place_no_overwrite(
        self,
        temp_path: str,
        final_path: str,
        *,
        timeout: float | None = None,
    ) -> tuple[str, str | None]:
        """使用硬链接原子创建最终文件，目标存在时绝不覆盖（忽略超时）"""
        del timeout
        temp = self._local_path(temp_path)
        final = self._local_path(final_path)
        try:
            os.link(temp, final)
        except FileExistsError:
            return "exists", None
        except OSError as exc:
            return "error", str(exc)
        try:
            temp.unlink()
        except OSError:
            logger.debug("Failed to remove local temp file after link: %s", temp)
        return "new", None

    def remote_size(self, remote_path: str) -> int | None:
        """读取目标文件大小"""
        try:
            return self._local_path(remote_path).stat().st_size
        except OSError:
            return None

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """计算目标文件 SHA-256"""
        digest = hashlib.sha256()
        try:
            with open(self._local_path(remote_path), "rb") as handle:
                for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
                    digest.update(chunk)
        except OSError:
            return None
        return digest.hexdigest()

    def sync_paths(self, paths: Sequence[str]) -> None:
        """对目标文件及其父目录执行 fsync"""
        for remote_path in paths:
            path = self._local_path(remote_path)
            try:
                with open(path, "rb") as handle:
                    os.fsync(handle.fileno())
            except OSError as exc:
                logger.debug("Failed to fsync %s: %s", path, exc)
                continue
            if os.name != "nt":
                try:
                    directory_fd = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError as exc:
                    logger.debug("Failed to fsync directory %s: %s", path.parent, exc)

    def remove_temp_files(self, names: Sequence[str], chunk_chars: int = 30000) -> int:
        """删除 ``temp_dir`` 下的指定临时文件"""
        del chunk_chars
        removed = 0
        for name in names:
            if not name or name in {".", ".."} or Path(name).name != name:
                logger.debug("Ignoring invalid temp file name: %r", name)
                continue
            path = self._local_path(f"{self.temp_dir}/{name}")
            try:
                if path.exists() or path.is_symlink():
                    path.unlink()
                    removed += 1
            except OSError as exc:
                logger.debug("Failed to remove temp file %s: %s", path, exc)
        return removed

    def remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """删除已引用的本地临时路径（兼容批量清理接口）"""
        removed = 0
        for raw in quoted_paths:
            path = self._local_path(raw.strip("'\""))
            try:
                if path.exists() or path.is_symlink():
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """清理 ``temp_dir`` 中超过阈值时间的临时文件"""
        if max_age_hours <= 0:
            return 0
        import time

        deadline = time.time() - max_age_hours * 3600
        directory = self._local_path(temp_dir)
        removed = 0
        try:
            if not directory.exists():
                return 0
        except OSError as exc:
            # Python 3.12 的 Path.exists() 不吞掉 stat 错误，这里显式降级：
            # 临时目录无法探测时不应中断上传流程。
            logger.debug("Failed to inspect temp directory %s: %s", directory, exc)
            return 0
        for path in directory.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < deadline:
                    path.unlink()
                    removed += 1
            except OSError as exc:
                logger.debug("Failed to clean stale temp %s: %s", path, exc)
        if removed:
            logger.info(
                "Removed %s stale local temp file(s) older than %.1f h",
                removed,
                max_age_hours,
            )
        return removed

    def run_sftp_batch(
        self, commands: list[str], timeout: int
    ) -> subprocess.CompletedProcess[bytes]:
        """本地后端没有 SFTP 批处理"""
        raise TargetUnsupportedError("Local backend does not support SFTP batches")

    def upload_one_sftp(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """本地后端单文件上传等价于普通复制"""
        return self.upload(local_path, remote_path, timeout)
