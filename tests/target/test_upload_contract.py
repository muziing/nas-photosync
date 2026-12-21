"""
上传引擎通用契约测试

使用只实现精简 ``UploadBackend`` 协议的严格替身验证 ``UploadEngine`` 不依赖
任何 SSH/SFTP 专属方法、属性或状态；替身对未知属性立即报错，以捕获隐式的
``getattr`` 访问。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from nas_photosync.target.contracts import TargetCapabilities
from nas_photosync.target.uploader import UploadEngine, UploadItem


class _StrictUploadBackend:
    """只实现精简上传协议的最小内存后端"""

    def __init__(self, *, atomic_no_overwrite: bool = True) -> None:
        """初始化空文件表与调用记录"""
        self._capabilities = TargetCapabilities(
            atomic_no_overwrite=atomic_no_overwrite,
            atomic_replace=True,
            remote_hash=True,
            remote_fsync=True,
            recursive_list=True,
            mtime=True,
            remote_shell=True,
            case_sensitive=True,
        )
        self.files: dict[str, bytes] = {}
        self.sync_calls: list[list[str]] = []
        self.removed_temp_calls: list[tuple[list[str], str]] = []
        self.cleanup_calls: list[tuple[str, float]] = []

    def __getattr__(self, name: str) -> object:
        """拒绝任何协议外属性访问，确保引擎没有隐式协议依赖"""
        raise AssertionError(f"unexpected backend attribute access: {name}")

    @property
    def capabilities(self) -> TargetCapabilities:
        """返回后端能力声明"""
        return self._capabilities

    def check_known_host(self) -> bool:
        """内存后端默认信任"""
        return True

    def test_connection(self) -> bool:
        """内存后端始终可达"""
        return True

    def probe_writable(self, remote_path: str) -> str:
        """内存后端始终可写"""
        del remote_path
        return "writable"

    def ensure_dir(self, remote_dir: str) -> None:
        """内存后端无需创建目录"""
        del remote_dir

    def upload(
        self, local_path: Path, remote_path: str, timeout: int
    ) -> tuple[bool, str | None]:
        """把本地文件内容写入临时路径"""
        del timeout
        if not local_path.is_file():
            return False, "missing local file"
        self.files[remote_path] = local_path.read_bytes()
        return True, None

    def upload_many(
        self, items: Sequence[tuple[Path, str]], timeout: int
    ) -> tuple[bool, str | None]:
        """逐项委托单文件上传"""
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
        """模拟原子不覆盖放置"""
        del timeout
        if final_path in self.files:
            return "exists", None
        if temp_path not in self.files:
            return "error", "missing temp file"
        self.files[final_path] = self.files.pop(temp_path)
        return "new", None

    def remote_size(self, remote_path: str) -> int | None:
        """返回内存文件大小"""
        data = self.files.get(remote_path)
        return len(data) if data is not None else None

    def sha256(self, remote_path: str, timeout: int | None = None) -> str | None:
        """返回内存文件 SHA-256"""
        del timeout
        data = self.files.get(remote_path)
        return hashlib.sha256(data).hexdigest() if data is not None else None

    def sync_paths(self, paths: Sequence[str]) -> None:
        """记录持久化提示路径"""
        self.sync_calls.append(list(paths))

    def delete_file(self, remote_path: str) -> None:
        """删除内存文件"""
        self.files.pop(remote_path, None)

    def remove_temp_files(
        self,
        names: Sequence[str],
        *,
        temp_dir: str,
    ) -> int:
        """记录显式临时目录清理请求"""
        self.removed_temp_calls.append((list(names), temp_dir))
        return len(names)

    def cleanup_stale_temp(self, temp_dir: str, max_age_hours: float) -> int:
        """记录过期临时文件清理请求"""
        self.cleanup_calls.append((temp_dir, max_age_hours))
        return 0


def _make_item(tmp_path: Path, *, name: str = "a.JPG") -> UploadItem:
    """构造来自真实临时文件的 UploadItem 快照"""
    local_path = tmp_path / name
    data = b"photo-payload"
    local_path.write_bytes(data)
    info = local_path.stat()
    return UploadItem(
        local_path=local_path,
        remote_name=f"2026-12/{name}",
        size=info.st_size,
        content_hash=hashlib.sha256(data).hexdigest(),
        expected_size=info.st_size,
        expected_mtime_ns=info.st_mtime_ns,
        expected_inode=info.st_ino,
        expected_device=info.st_dev,
    )


def test_engine_runs_against_slim_protocol_backend(tmp_path: Path) -> None:
    """上传、校验、放置、同步与临时清理只访问精简协议成员"""
    backend = _StrictUploadBackend()
    item = _make_item(tmp_path)
    engine = UploadEngine(
        backend,  # type: ignore[arg-type]
        "/photos",
        verify_mode="hash",
        host_id="host-a",
        run_id="run1",
        temp_max_age_hours=12.0,
    )

    outcomes = engine.upload_files_batch_detailed([item])

    assert len(outcomes) == 1
    assert outcomes[0].success is True
    assert outcomes[0].verification == "hash"
    assert backend.files["/photos/2026-12/a.JPG"] == b"photo-payload"
    assert backend.sync_calls
    assert engine.remove_temp_files(["stale.JPG"]) == 1
    assert backend.removed_temp_calls == [(["stale.JPG"], "/photos/.temp")]
    assert engine.cleanup_stale_temp() == 0
    assert backend.cleanup_calls == [("/photos/.temp", 12.0)]


def test_engine_conflict_reuse_without_protocol_specific_attributes(
    tmp_path: Path,
) -> None:
    """同名冲突时按内容哈希复用，全程不触发未知后端属性访问"""
    backend = _StrictUploadBackend()
    engine = UploadEngine(
        backend,  # type: ignore[arg-type]
        "/photos",
        verify_mode="hash",
        host_id="host-a",
        run_id="run1",
    )
    first = _make_item(tmp_path)

    assert engine.upload_files_batch_detailed([first])[0].success is True
    second = _make_item(tmp_path)
    reused = engine.upload_files_batch_detailed([second])[0]

    assert reused.success is True
    assert reused.existing is True
    assert reused.verification == "hash"
    assert backend.files == {"/photos/2026-12/a.JPG": b"photo-payload"}


def test_engine_rejects_backend_without_atomic_capability(tmp_path: Path) -> None:
    """能力声明直接来自后端协议属性，不满足原子要求时拒绝上传"""
    backend = _StrictUploadBackend(atomic_no_overwrite=False)
    engine = UploadEngine(
        backend,  # type: ignore[arg-type]
        "/photos",
        require_atomic_rename=True,
    )
    item = _make_item(tmp_path)

    with patch.object(engine, "_ensure_remote_dir") as ensure_dir:
        outcomes = engine.upload_files_batch_detailed([item])

    assert outcomes[0].success is False
    assert outcomes[0].error is not None
    assert "atomic" in outcomes[0].error
    assert backend.files == {}
    ensure_dir.assert_not_called()
