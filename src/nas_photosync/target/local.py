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
import stat
import subprocess
from collections.abc import Collection, Sequence
from pathlib import Path

from nas_photosync.core.filenames import contains_control_character
from nas_photosync.core.fsutil import (
    atomic_write_text,
    iter_regular_files,
    open_regular_file,
    remove_regular_file,
)
from nas_photosync.target.contracts import (
    TARGET_UNKNOWN,
    TARGET_UNWRITABLE,
    TARGET_WRITABLE,
    TEMP_DIR_NAME,
    RemoteFile,
    TargetCapabilities,
    TargetNotFoundError,
    TargetUnavailableError,
    TargetUnsupportedError,
)

logger = logging.getLogger(__name__)

# 本地哈希与复制使用的块大小
_CHUNK_SIZE = 1024 * 1024

# 本地文本/账本段读取上限（与账本段 16 MiB 上限对齐）
MAX_TEXT_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_SIDECAR_RESPONSE_BYTES = 4096

# 固定使用导入时平台的 Path 实现，避免运行期测试替换 os.name 时 pathlib
# 工厂构造出与当前平台不匹配的路径对象。
_PATH_TYPE = type(Path("__nas_photosync__"))


class LocalBackend:
    """本地目录目标后端

    Args:
        root: 本地根目录；``None`` 表示按绝对路径直接访问
    """

    def __init__(self, root: str | Path | None) -> None:
        """保存本地根目录并按需创建"""
        self.root = _PATH_TYPE(root).expanduser() if root is not None else None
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
        """
        把目标绝对路径映射到本地路径并逐段校验

        除 ``resolve().is_relative_to(root)`` 外，还逐段 ``lstat`` 已存在的
        中间/最终组件，拒绝任何符号链接组件，避免根内符号链接重定向写入或
        清理到其他敏感目录。``root`` 自身是信任锚（允许用户把根目录指向
        挂载目录或符号链接目录），只检查根以下的路径组件；``root=None``
        时对传入的绝对/相对路径从文件系统根或当前目录逐段校验。

        Args:
            remote_path: 逻辑远端路径

        Returns:
            映射后的本地路径

        Raises:
            ValueError: 路径越出配置根目录、经过符号链接或中间组件不是目录
        """
        if self.root is None:
            path = _PATH_TYPE(str(remote_path))
            if path.is_absolute():
                parts = path.parts
                current = _PATH_TYPE(parts[0]) if parts else path
                components = parts[1:] if parts else ()
            else:
                current = _PATH_TYPE(os.getcwd())
                components = path.parts
            for index, part in enumerate(components):
                current = current / part
                try:
                    info = current.lstat()
                except FileNotFoundError:
                    break
                except OSError as exc:
                    raise ValueError(
                        f"local backend path cannot be inspected: "
                        f"{remote_path!r}: {exc}"
                    ) from exc
                if stat.S_ISLNK(info.st_mode):
                    raise ValueError(
                        f"local backend path traverses symlink: {remote_path!r}"
                    )
                if index != len(components) - 1 and not stat.S_ISDIR(info.st_mode):
                    raise ValueError(
                        f"local backend path has a non-directory component: "
                        f"{remote_path!r}"
                    )
            return path
        relative = str(remote_path).lstrip("/")
        candidate = self.root / relative
        if not candidate.resolve().is_relative_to(self.root.resolve()):
            raise ValueError(
                f"local backend path escapes configured root: {remote_path!r}"
            )
        parts = _PATH_TYPE(relative).parts
        current = self.root
        for index, part in enumerate(parts):
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                break
            except OSError as exc:
                raise ValueError(
                    f"local backend path cannot be inspected: {remote_path!r}: {exc}"
                ) from exc
            if stat.S_ISLNK(info.st_mode):
                raise ValueError(
                    f"local backend path traverses symlink: {remote_path!r}"
                )
            if index != len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
                raise ValueError(
                    f"local backend path has a non-directory component: {remote_path!r}"
                )
        return candidate

    @staticmethod
    def _open_dir_no_follow(path: Path) -> int:
        """
        以 ``O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC`` 打开目录，仅用于 POSIX

        Args:
            path: 目录路径

        Returns:
            目录文件描述符

        Raises:
            OSError: 目录不存在、不是目录或是符号链接
        """
        flags = (
            os.O_RDONLY
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        return os.open(path, flags)

    # ------------------------------------------------------------------
    # 文件存储
    # ------------------------------------------------------------------

    def ensure_dir(self, remote_dir: str) -> None:
        """确保本地映射目录存在"""
        self._local_path(remote_dir).mkdir(parents=True, exist_ok=True)

    def list_files(self, remote_dir: str, suffix: str = "") -> list[RemoteFile]:
        """
        列出本地映射目录下的真实普通文件

        使用不跟随符号链接的遍历方式，跳过符号链接目录/文件与内部
        ``.temp`` 目录；符号链接文件不会出现在结果中。

        Args:
            remote_dir: 逻辑远端目录
            suffix: 可选文件后缀过滤

        Returns:
            相对路径、大小与 mtime 列表
        """
        base = self._local_path(remote_dir)
        if not base.exists():
            return []
        files: list[RemoteFile] = []
        for path in iter_regular_files(base, suffix):
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            try:
                info = path.lstat()
            except OSError:
                continue
            files.append(
                RemoteFile(
                    path=relative.as_posix(),
                    size=info.st_size,
                    mtime=info.st_mtime,
                )
            )
        return files

    def read_text(self, remote_path: str) -> str:
        """
        读取本地映射文件（保留原始换行，不做平台换行转换）

        使用 ``O_NOFOLLOW`` 打开并校验为普通文件；读取前按
        :data:`MAX_TEXT_RESPONSE_BYTES`（16 MiB）限制文件大小并只读取上限
        加一字节，避免被攻陷的本地/共享 NAS 文件耗尽内存。

        Args:
            remote_path: 逻辑远端路径

        Returns:
            UTF-8 文本内容

        Raises:
            TargetUnavailableError: 文件超过大小上限
            OSError: 打开或读取失败
        """
        path = self._local_path(remote_path)
        limit = (
            MAX_SIDECAR_RESPONSE_BYTES
            if remote_path.endswith(".sha256")
            else MAX_TEXT_RESPONSE_BYTES
        )
        fd = open_regular_file(
            path,
            os.O_RDONLY,
            enforce_mode=None,
            purpose="local target file",
            trusted_root=self.root,
        )
        try:
            info = os.fstat(fd)
            if info.st_size > limit:
                raise TargetUnavailableError(
                    f"Local target file exceeds size limit of "
                    f"{limit} bytes: {remote_path}"
                )
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                data = handle.read(limit + 1)
            if len(data) > limit:
                raise TargetUnavailableError(
                    f"Local target file exceeds size limit of "
                    f"{limit} bytes: {remote_path}"
                )
            return data.decode("utf-8")
        finally:
            if fd >= 0:
                os.close(fd)

    def write_text_atomic(self, remote_path: str, content: str) -> None:
        """
        原子写入本地映射文件（保留 LF，不做平台换行转换）

        使用同目录随机临时文件、fsync 与 ``os.replace``，文件权限为
        ``0o600``；路径包含符号链接（中间或最终组件）时由 :meth:`_local_path`
        抛出 ``ValueError`` 拒绝写入，不会写穿符号链接目标。
        """
        path = self._local_path(remote_path)
        atomic_write_text(path, content, mode=0o600)

    def delete_file(self, remote_path: str) -> None:
        """删除本地映射文件"""
        self._local_path(remote_path).unlink(missing_ok=True)

    def download_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        max_bytes: int | None = None,
    ) -> int:
        """
        流式复制本地映射文件到指定本地路径

        Args:
            remote_path: 逻辑远端路径
            local_path: 本地目标文件路径
            max_bytes: 可选实际复制的字节上限；超出时安全失败

        Returns:
            实际写入的字节数

        Raises:
            TargetNotFoundError: 源文件不存在
            TargetUnavailableError: 源文件超过大小上限
            OSError: 本地读写失败
        """
        source = self._local_path(remote_path)
        target = _PATH_TYPE(local_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        limit = None if max_bytes is None else max(0, int(max_bytes))
        total = 0
        try:
            source_fd = open_regular_file(
                source,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="local target file",
                trusted_root=self.root,
            )
        except FileNotFoundError as exc:
            raise TargetNotFoundError(
                f"Local file not found for download: {remote_path}"
            ) from exc
        target_fd = -1
        try:
            if limit is not None and os.fstat(source_fd).st_size > limit:
                raise TargetUnavailableError(
                    f"Local download exceeded size limit of {limit} bytes: "
                    f"{remote_path}"
                )
            target_fd = open_regular_file(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                create_mode=0o600,
                enforce_mode=0o600,
                purpose="download target",
            )
            with os.fdopen(source_fd, "rb") as handle:
                source_fd = -1
                destination = os.fdopen(target_fd, "wb")
                target_fd = -1
                with destination:
                    while True:
                        chunk = handle.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if limit is not None and total > limit:
                            raise TargetUnavailableError(
                                f"Local download exceeded size limit of {limit} "
                                f"bytes: {remote_path}"
                            )
                        destination.write(chunk)
        finally:
            if source_fd >= 0:
                os.close(source_fd)
            if target_fd >= 0:
                os.close(target_fd)
        return total

    def exists(self, remote_path: str) -> bool:
        """判断本地映射路径是否存在"""
        return self._local_path(remote_path).exists()

    @staticmethod
    def _validate_exiftool_root(photo_root: str) -> str:
        """
        校验本地 ``exiftool`` 导入根目录

        必须是绝对路径（POSIX 逻辑路径 ``/...`` 或宿主平台绝对路径）、
        不以 ``-`` 开头且不含控制字符/NUL，避免被 ``exiftool`` 当作选项或
        参数文件解析。

        Args:
            photo_root: 照片根目录字符串

        Returns:
            原样返回通过校验的路径

        Raises:
            ValueError: 路径为空、非绝对路径、以 ``-`` 开头或含控制字符
        """
        if not photo_root:
            raise ValueError("photo root must not be empty")
        if photo_root.startswith("-"):
            raise ValueError(f"photo root must not start with '-': {photo_root!r}")
        if contains_control_character(photo_root):
            raise ValueError(
                f"photo root contains control character or surrogate: {photo_root!r}"
            )
        is_absolute = photo_root.startswith("/") or _PATH_TYPE(photo_root).is_absolute()
        if not is_absolute:
            raise ValueError(f"photo root must be an absolute path: {photo_root!r}")
        return photo_root

    def run_exiftool(self, photo_root: str, timeout: int = 60) -> str:
        """
        以 argv 列表调用本地 ``exiftool`` 读取照片元数据

        不经过 shell：参数固定为 JSON 输出与所需 EXIF/文件字段，路径前加
        ``--`` 结束选项解析并拒绝相对路径/``-`` 开头等危险输入。``exiftool``
        在部分文件轻微错误时返回 1，此时 stdout 仍可能是可解析 JSON，只有
        返回码大于 1 才视为致命失败。

        Args:
            photo_root: 已校验的照片根目录
            timeout: 命令超时秒数

        Returns:
            ``exiftool`` 的标准输出 JSON 文本

        Raises:
            ValueError: ``photo_root`` 不合法
            RuntimeError: ``exiftool`` 返回码大于 1
            OSError: ``exiftool`` 不存在或无法执行
        """
        root = self._validate_exiftool_root(photo_root)
        argv = [
            "exiftool",
            "-j",
            "-n",
            "-DateTimeOriginal",
            "-CreateDate",
            "-ModifyDate",
            "-FileModifyDate",
            "-GPSLatitude",
            "-GPSLongitude",
            "-FileSize",
            "-r",
            "--",
            root,
        ]
        result = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if result.returncode > 1:
            raise RuntimeError(
                f"Local exiftool failed ({result.returncode}): "
                f"{' '.join(argv)}\n{result.stderr}"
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
        for path in iter_regular_files(base):
            relative = path.relative_to(base)
            if relative.parts and relative.parts[0] == TEMP_DIR_NAME:
                continue
            if allowed is not None and path.suffix.lower() not in allowed:
                continue
            try:
                info = path.lstat()
            except OSError:
                continue
            if since is not None and info.st_mtime < since:
                continue
            if max_size is not None and info.st_size > max_size:
                continue
            digest = hashlib.sha256()
            fd = -1
            try:
                fd = open_regular_file(
                    path,
                    os.O_RDONLY,
                    enforce_mode=None,
                    purpose="local target file",
                    trusted_root=self.root,
                )
                with os.fdopen(fd, "rb") as handle:
                    fd = -1
                    for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
                        digest.update(chunk)
            except OSError:
                continue
            finally:
                if fd >= 0:
                    os.close(fd)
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
        target: Path | None = None
        target_opened = False
        try:
            target = self._local_path(remote_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            source_fd = open_regular_file(
                local_path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="upload source file",
            )
            target_fd = -1
            try:
                target_fd = open_regular_file(
                    target,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                    create_mode=0o666,
                    enforce_mode=None,
                    purpose="upload target file",
                    trusted_root=self.root,
                )
                target_opened = True
                with os.fdopen(source_fd, "rb") as source:
                    source_fd = -1
                    destination = os.fdopen(target_fd, "wb")
                    target_fd = -1
                    with destination:
                        shutil.copyfileobj(source, destination, length=_CHUNK_SIZE)
                        destination.flush()
                        os.fsync(destination.fileno())
            finally:
                if source_fd >= 0:
                    os.close(source_fd)
                if target_fd >= 0:
                    os.close(target_fd)
            return True, None
        except Exception as exc:  # noqa: BLE001 - 单文件失败返回结构化错误
            if target is not None and target_opened:
                remove_regular_file(target)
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
        """
        使用硬链接原子创建最终文件，目标存在时绝不覆盖（忽略超时）

        临时文件通过 ``O_NOFOLLOW`` 打开并校验为普通文件；POSIX 下使用目录
        文件描述符执行硬链接、状态复核与清理，链接使用
        ``follow_symlinks=False``，并在放置后确认最终文件 inode/device 与
        已校验 fd 一致。

        Args:
            temp_path: 逻辑远端临时路径
            final_path: 逻辑远端最终路径
            timeout: 忽略（TARGET 不参与超时）

        Returns:
            ``(状态, 错误信息)``；状态为 ``new`` / ``exists`` / ``error``
        """
        del timeout
        try:
            temp = self._local_path(temp_path)
            final = self._local_path(final_path)
        except ValueError as exc:
            return "error", str(exc)
        temp_fd = -1
        temp_dir_fd = -1
        final_dir_fd = -1
        try:
            temp_fd = open_regular_file(
                temp,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="local temp file",
                trusted_root=self.root,
            )
            temp_info = os.fstat(temp_fd)
            if os.name != "nt":
                try:
                    temp_dir_fd = self._open_dir_no_follow(temp.parent)
                    final_dir_fd = self._open_dir_no_follow(final.parent)
                except OSError as exc:
                    return "error", str(exc)
                try:
                    os.link(
                        temp.name,
                        final.name,
                        src_dir_fd=temp_dir_fd,
                        dst_dir_fd=final_dir_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    return "exists", None
                except OSError as exc:
                    return "error", str(exc)
                try:
                    final_info = os.stat(
                        final.name,
                        dir_fd=final_dir_fd,
                        follow_symlinks=False,
                    )
                except OSError as exc:
                    return "error", str(exc)
                if (
                    stat.S_ISLNK(final_info.st_mode)
                    or not stat.S_ISREG(final_info.st_mode)
                    or (final_info.st_ino, final_info.st_dev)
                    != (temp_info.st_ino, temp_info.st_dev)
                ):
                    try:
                        os.unlink(final.name, dir_fd=final_dir_fd)
                    except OSError:
                        pass
                    return "error", "local final path changed during placement"
                try:
                    os.unlink(temp.name, dir_fd=temp_dir_fd)
                except OSError:
                    logger.debug(
                        "Failed to remove local temp file after link: %s", temp
                    )
                return "new", None

            try:
                # Windows 的 os.link 不保证支持 follow_symlinks 关键字；
                # 临时/最终路径已逐段 lstat 与 O_NOFOLLOW 打开校验。
                os.link(temp, final)
            except FileExistsError:
                return "exists", None
            except OSError as exc:
                return "error", str(exc)
            try:
                final_info = final.lstat()
            except OSError as exc:
                return "error", str(exc)
            if (
                stat.S_ISLNK(final_info.st_mode)
                or not stat.S_ISREG(final_info.st_mode)
                or (final_info.st_ino, final_info.st_dev)
                != (temp_info.st_ino, temp_info.st_dev)
            ):
                try:
                    final.unlink()
                except OSError:
                    pass
                return "error", "local final path changed during placement"
            # Windows 上打开的文件默认不允许删除；先关闭临时文件句柄再移除
            # 目录项，否则硬链接放置成功后 .temp 中会残留临时文件名。
            os.close(temp_fd)
            temp_fd = -1
            if not remove_regular_file(temp):
                logger.debug("Failed to remove local temp file after link: %s", temp)
            return "new", None
        except OSError as exc:
            return "error", str(exc)
        finally:
            for fd in (temp_fd, temp_dir_fd, final_dir_fd):
                if fd >= 0:
                    os.close(fd)

    def remote_size(self, remote_path: str) -> int | None:
        """读取目标普通文件大小；符号链接或非普通文件返回 ``None``"""
        try:
            path = self._local_path(remote_path)
        except ValueError:
            return None
        try:
            info = path.lstat()
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            return None
        return info.st_size

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """计算目标普通文件 SHA-256（不跟随符号链接）"""
        digest = hashlib.sha256()
        fd = -1
        try:
            path = self._local_path(remote_path)
            fd = open_regular_file(
                path,
                os.O_RDONLY,
                enforce_mode=None,
                purpose="local target file",
                trusted_root=self.root,
            )
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
                    digest.update(chunk)
        except (OSError, ValueError):
            return None
        finally:
            if fd >= 0:
                os.close(fd)
        return digest.hexdigest()

    def sync_paths(self, paths: Sequence[str]) -> None:
        """对目标文件及其父目录执行 fsync"""
        for remote_path in paths:
            try:
                path = self._local_path(remote_path)
            except ValueError as exc:
                logger.debug(
                    "Refusing to fsync redirected path %s: %s", remote_path, exc
                )
                continue
            try:
                fd = open_regular_file(
                    path,
                    os.O_RDONLY,
                    enforce_mode=None,
                    purpose="local target file",
                    trusted_root=self.root,
                )
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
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

    @staticmethod
    def _unlink_temp_regular(path: Path, *, dir_fd: int | None = None) -> bool:
        """
        仅删除确认为普通文件的临时文件

        Args:
            path: 临时文件路径（``dir_fd`` 非空时仅使用 basename）
            dir_fd: 已校验的父目录文件描述符（POSIX）

        Returns:
            删除成功返回 ``True``；不存在、符号链接、非普通文件或失败返回 ``False``
        """
        try:
            if dir_fd is not None:
                info = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            else:
                info = path.lstat()
        except FileNotFoundError:
            return False
        except OSError as exc:
            logger.debug("Cannot inspect temp file %s: %s", path, exc)
            return False
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            logger.warning("Refusing to remove non-regular temp file: %s", path)
            return False
        try:
            if dir_fd is not None:
                os.unlink(path.name, dir_fd=dir_fd)
            else:
                path.unlink()
        except OSError as exc:
            logger.debug("Failed to remove temp file %s: %s", path, exc)
            return False
        return True

    def remove_temp_files(self, names: Sequence[str], chunk_chars: int = 30000) -> int:
        """删除 ``temp_dir`` 下的指定临时文件（只删除真实普通文件）"""
        del chunk_chars
        try:
            temp_dir_path = self._local_path(self.temp_dir)
        except ValueError as exc:
            logger.warning("Refusing to clean local temp directory: %s", exc)
            return 0
        removed = 0
        if os.name != "nt":
            try:
                dir_fd = self._open_dir_no_follow(temp_dir_path)
            except FileNotFoundError:
                return 0
            except OSError as exc:
                logger.warning(
                    "Refusing to clean local temp directory %s: %s",
                    temp_dir_path,
                    exc,
                )
                return 0
            try:
                for name in names:
                    if not name or name in {".", ".."} or _PATH_TYPE(name).name != name:
                        logger.debug("Ignoring invalid temp file name: %r", name)
                        continue
                    if self._unlink_temp_regular(temp_dir_path / name, dir_fd=dir_fd):
                        removed += 1
            finally:
                os.close(dir_fd)
            return removed
        for name in names:
            if not name or name in {".", ".."} or _PATH_TYPE(name).name != name:
                logger.debug("Ignoring invalid temp file name: %r", name)
                continue
            path = temp_dir_path / name
            if self._unlink_temp_regular(path):
                removed += 1
        return removed

    def remove_temp_chunk(self, quoted_paths: Sequence[str]) -> int:
        """删除已引用的本地临时路径（兼容批量清理接口）"""
        removed = 0
        for raw in quoted_paths:
            try:
                path = self._local_path(raw.strip("'\""))
            except ValueError as exc:
                logger.warning("Refusing to remove redirected temp path: %s", exc)
                continue
            if os.name != "nt":
                try:
                    parent_fd = self._open_dir_no_follow(path.parent)
                except OSError as exc:
                    logger.debug("Cannot open temp parent %s: %s", path.parent, exc)
                    continue
                try:
                    if self._unlink_temp_regular(path, dir_fd=parent_fd):
                        removed += 1
                finally:
                    os.close(parent_fd)
            elif self._unlink_temp_regular(path):
                removed += 1
        return removed

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """
        清理 ``temp_dir`` 中超过阈值时间的临时文件

        拒绝被符号链接重定向的临时目录；POSIX 下通过已校验的目录 fd 枚举
        和删除普通文件，保证清理范围严格位于预期临时目录。

        Args:
            temp_dir: 逻辑临时目录
            max_age_hours: 最大保留小时数；非正数表示关闭

        Returns:
            删除的临时文件数量
        """
        if max_age_hours <= 0:
            return 0
        import time

        deadline = time.time() - max_age_hours * 3600
        try:
            directory = self._local_path(temp_dir)
        except ValueError as exc:
            logger.warning(
                "Refusing to clean redirected local temp directory %s: %s",
                temp_dir,
                exc,
            )
            return 0
        try:
            dir_info = directory.lstat()
        except FileNotFoundError:
            return 0
        except OSError as exc:
            logger.debug("Failed to inspect temp directory %s: %s", directory, exc)
            return 0
        if stat.S_ISLNK(dir_info.st_mode) or not stat.S_ISDIR(dir_info.st_mode):
            logger.warning("Refusing to clean non-directory temp path: %s", directory)
            return 0
        if self.root is not None:
            expected = self.root.resolve() / str(temp_dir).lstrip("/")
        else:
            expected = _PATH_TYPE(str(temp_dir))
        if directory.resolve() != expected.resolve():
            logger.warning(
                "Refusing to clean redirected local temp directory %s", temp_dir
            )
            return 0

        removed = 0
        if os.name != "nt":
            try:
                dir_fd = self._open_dir_no_follow(directory)
            except OSError as exc:
                logger.warning(
                    "Refusing to clean local temp directory %s: %s", directory, exc
                )
                return 0
            try:
                names: list[str] = []
                with os.scandir(dir_fd) as entries:
                    for entry in entries:
                        names.append(entry.name)
                for name in sorted(names):
                    path = directory / name
                    try:
                        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                    except OSError as exc:
                        logger.debug("Failed to inspect stale temp %s: %s", path, exc)
                        continue
                    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                        continue
                    if info.st_mtime < deadline and self._unlink_temp_regular(
                        path, dir_fd=dir_fd
                    ):
                        removed += 1
            finally:
                os.close(dir_fd)
        else:
            for path in directory.iterdir():
                try:
                    info = path.lstat()
                except OSError as exc:
                    logger.debug("Failed to inspect stale temp %s: %s", path, exc)
                    continue
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_mtime < deadline and self._unlink_temp_regular(path):
                    removed += 1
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
