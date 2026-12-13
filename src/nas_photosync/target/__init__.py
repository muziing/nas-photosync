"""
目标后端模块

为账本同步和照片上传提供统一的目标访问抽象：

- ``SSHBackend``：通过 SSH/SFTP 访问 NAS
- ``LocalBackend``：把本地目录当作目标根，供测试与本地目标使用

具体后端由 ``app/runtime.py`` 按配置装配；本包对上层暴露契约、共享模型和
可用实现。所有目标路径都使用 POSIX 风格字符串。
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TEMP_DIR_NAME,
    RemoteBackend,
    RemoteFile,
    TargetAuthError,
    TargetBackend,
    TargetCapabilities,
    TargetConflictError,
    TargetError,
    TargetPermissionError,
    TargetUnavailableError,
    TargetUnsupportedError,
)
from nas_photosync.target.sftp import SSHBackend, SSHConfig

logger = logging.getLogger(__name__)


class LocalBackend:
    """把本地目录当作目标根的后端，主要用于测试

    绝对目标路径会被映射到 ``root`` 下：``/ledger/a.jsonl``
    对应 ``<root>/ledger/a.jsonl``。
    """

    def __init__(self, root: str | Path) -> None:
        """保存本地根目录并确保其存在"""
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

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
        """把目标绝对路径映射到本地根目录下"""
        return self.root / str(remote_path).lstrip("/")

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
        """读取本地映射文件"""
        return self._local_path(remote_path).read_text(encoding="utf-8")

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """原子写入本地映射文件"""
        path = self._local_path(remote_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)

    def delete_file(self, remote_path: str) -> None:
        """删除本地映射文件"""
        self._local_path(remote_path).unlink(missing_ok=True)

    def exists(self, remote_path: str) -> bool:
        """判断本地映射路径是否存在"""
        return self._local_path(remote_path).exists()

    def run_shell(self, command: str, timeout: int = 60) -> str:
        """在本地执行 shell 命令（测试用）"""
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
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
    ) -> dict[str, str]:
        """计算本地映射目录下所有文件的 SHA-256（忽略 nice/ionice）"""
        import hashlib

        base = self._local_path(remote_dir)
        hashes: dict[str, str] = {}
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[relative.as_posix()] = digest.hexdigest()
        return hashes


__all__ = [
    "TEMP_DIR_NAME",
    "TARGET_UNKNOWN",
    "TARGET_UNWRITABLE",
    "TARGET_WRITABLE",
    "LocalBackend",
    "RemoteBackend",
    "RemoteFile",
    "SSHBackend",
    "SSHConfig",
    "TargetAuthError",
    "TargetBackend",
    "TargetCapabilities",
    "TargetConflictError",
    "TargetError",
    "TargetPermissionError",
    "TargetUnavailableError",
    "TargetUnsupportedError",
]
