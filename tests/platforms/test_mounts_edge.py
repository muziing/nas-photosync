"""
挂载点发现边缘情况测试

补充 lsblk 非字典节点、目录项读取失败以及 Windows BusType 查询分支。
"""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import nas_photosync.platforms.mounts as mounts


class FakeScandir:
    """模拟 os.scandir 的上下文管理器"""

    def __init__(self, entries):
        self._entries = entries

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc_info):
        return False


class FakeEntry:
    """模拟 os.DirEntry"""

    def __init__(self, path: Path, *, is_dir_error: Exception | None = None):
        self.path = str(path)
        self.name = path.name
        self._is_dir_error = is_dir_error

    def is_dir(self, follow_symlinks: bool = False) -> bool:
        if self._is_dir_error is not None:
            raise self._is_dir_error
        return True


class TestListChildDirs:
    """目录扫描边缘情况测试"""

    def test_entry_error_is_skipped(self, tmp_path, monkeypatch):
        """单个目录项读取失败时跳过，不影响其他目录"""
        bad = FakeEntry(tmp_path / "bad", is_dir_error=OSError("denied"))
        good = FakeEntry(tmp_path / "good")
        monkeypatch.setattr(
            mounts.os,
            "scandir",
            lambda _root: FakeScandir([bad, good]),
        )

        assert mounts._list_child_dirs(tmp_path) == [tmp_path / "good"]


class TestListLinuxVolumesEdge:
    """lsblk 枚举边界测试"""

    def test_ignores_non_dict_nodes(self, monkeypatch):
        """blockdevices/children 中的非字典节点会被忽略"""
        payload = {
            "blockdevices": [
                "junk",
                {
                    "children": [
                        "junk-child",
                        {
                            "fstype": "exfat",
                            "mountpoint": "/media/card",
                            "tran": "usb",
                        },
                    ]
                },
            ]
        }
        result = MagicMock(stdout=json.dumps(payload), returncode=0)
        monkeypatch.setattr(mounts.subprocess, "run", lambda *a, **k: result)

        assert mounts._list_linux_volumes() == [Path("/media/card")]

    def test_empty_blockdevices(self, monkeypatch):
        """缺少 blockdevices 时返回空列表"""
        result = MagicMock(stdout=json.dumps({}), returncode=0)
        monkeypatch.setattr(mounts.subprocess, "run", lambda *a, **k: result)

        assert mounts._list_linux_volumes() == []


class FakeHandleKernel32:
    """可控制句柄与 DeviceIoControl 结果的 kernel32"""

    def __init__(
        self,
        *,
        handle: int | None = 1234,
        io_ok: bool = True,
        io_error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self.handle = handle
        self.io_ok = io_ok
        self.io_error = io_error
        self.close_error = close_error
        self.closed: list[int] = []

        def create_file(*_args, **_kwargs):
            return handle

        def device_io(
            handle_arg,
            _code,
            _query,
            _query_size,
            output,
            _output_size,
            _returned,
            _overlapped,
        ):
            if io_error is not None:
                raise io_error
            if io_ok:
                descriptor = ctypes.cast(
                    output,
                    ctypes.POINTER(mounts._StorageDeviceDescriptor),
                ).contents
                descriptor.bus_type = mounts.BUS_TYPE_SD
            return 1 if io_ok else 0

        def close_handle(value):
            if close_error is not None:
                raise close_error
            self.closed.append(int(value.value))

        self.CreateFileW = create_file  # noqa: N815 - 模拟 Win32 API 名称
        self.DeviceIoControl = device_io  # noqa: N815
        self.CloseHandle = close_handle  # noqa: N815


class TestWindowsBusType:
    """Windows BusType 查询测试"""

    def test_returns_bus_type_on_success(self, monkeypatch):
        """成功读取 BusType"""
        kernel32 = FakeHandleKernel32()
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD
        assert kernel32.closed == [1234]

    def test_missing_kernel32(self, monkeypatch):
        """kernel32 不可用时返回 None"""
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: None)
        assert mounts._windows_bus_type("D:\\") is None

    def test_missing_required_functions(self, monkeypatch):
        """缺少 CreateFileW/DeviceIoControl 时返回 None"""
        monkeypatch.setattr(
            mounts,
            "_windows_kernel32",
            lambda: SimpleNamespace(),
        )
        assert mounts._windows_bus_type("D:\\") is None

    def test_invalid_handle(self, monkeypatch):
        """无效句柄直接返回 None 且不关闭"""
        kernel32 = FakeHandleKernel32(handle=ctypes.c_void_p(-1).value)
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None
        assert kernel32.closed == []

    def test_device_io_failure(self, monkeypatch):
        """DeviceIoControl 返回失败时返回 None 并关闭句柄"""
        kernel32 = FakeHandleKernel32(io_ok=False)
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None
        assert kernel32.closed == [1234]

    def test_attribute_or_type_error_is_safe(self, monkeypatch):
        """查询过程异常时安全返回 None"""
        kernel32 = FakeHandleKernel32(io_error=TypeError("bad buffer"))
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") is None

    def test_close_error_is_ignored(self, monkeypatch):
        """关闭句柄失败不影响返回值"""
        kernel32 = FakeHandleKernel32(close_error=OSError("already closed"))
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD

    def test_missing_close_handle_still_reads(self, monkeypatch):
        """没有 CloseHandle 时仍可读取 BusType"""
        kernel32 = FakeHandleKernel32()
        del kernel32.CloseHandle
        monkeypatch.setattr(mounts, "_windows_kernel32", lambda: kernel32)

        assert mounts._windows_bus_type("D:\\") == mounts.BUS_TYPE_SD
