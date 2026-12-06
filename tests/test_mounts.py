"""
候选挂载点发现模块测试

Linux 分支使用临时目录模拟挂载根；Windows 分支在非 Windows 环境通过
monkeypatch ``ctypes`` 验证盘符枚举逻辑。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import snapsync.mounts as mounts
from snapsync.config import Config
from snapsync.mounts import list_candidate_mounts


@pytest.fixture
def config(tmp_path):
    """创建使用临时目录的配置"""
    return Config(config_path=str(tmp_path / "config.yaml"))


def _make_dirs(root: Path, *names: str) -> None:
    """在指定根目录下创建若干子目录"""
    for name in names:
        (root / name).mkdir(parents=True)


class TestLinuxMounts:
    """Linux 候选挂载点发现测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 Linux 候选卷扫描分支"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", False)

    def test_discovers_direct_subdirectories(self, config, tmp_path, monkeypatch):
        """只扫描根目录的直接子目录，忽略普通文件"""
        root = tmp_path / "media"
        _make_dirs(root, "card_b", "card_a")
        (root / "note.txt").write_text("not a dir", encoding="utf-8")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])

        assert list_candidate_mounts(config) == [
            root / "card_a",
            root / "card_b",
        ]

    def test_nonexistent_root_is_ignored(self, config, tmp_path, monkeypatch):
        """不存在的根目录被跳过"""
        monkeypatch.setattr(
            mounts,
            "_default_linux_roots",
            lambda: [tmp_path / "missing"],
        )

        assert list_candidate_mounts(config) == []

    def test_permission_error_root_is_ignored(self, config, tmp_path, monkeypatch):
        """权限不足的根目录被跳过，不抛异常"""
        root = tmp_path / "media"
        root.mkdir()

        def deny(_path):
            raise PermissionError("denied")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])
        monkeypatch.setattr(mounts.os, "scandir", deny)

        assert list_candidate_mounts(config) == []

    def test_mount_roots_merged_and_deduped(self, config, tmp_path, monkeypatch):
        """默认根目录与配置根目录合并，重复候选只保留一次并排序"""
        default_root = tmp_path / "default"
        extra_root = tmp_path / "extra"
        _make_dirs(default_root, "a")
        _make_dirs(extra_root, "b")

        config._config["watch"]["mount_roots"] = [
            str(extra_root),
            str(default_root),
        ]
        # sd_card.mount_point 与默认根目录下的候选重复
        config._config["sd_card"]["mount_point"] = str(default_root / "a")

        monkeypatch.setattr(
            mounts,
            "_default_linux_roots",
            lambda: [default_root],
        )

        assert list_candidate_mounts(config) == [
            default_root / "a",
            extra_root / "b",
        ]

    def test_configured_mount_point_is_added(self, config, tmp_path, monkeypatch):
        """sd_card.mount_point 存在时直接作为候选"""
        card = tmp_path / "SD_CARD"
        card.mkdir()
        config._config["sd_card"]["mount_point"] = str(card)

        monkeypatch.setattr(mounts, "_default_linux_roots", list)

        assert list_candidate_mounts(config) == [card]

    def test_configured_mount_point_missing_is_ignored(
        self, config, tmp_path, monkeypatch
    ):
        """sd_card.mount_point 不存在时不加入候选"""
        config._config["sd_card"]["mount_point"] = str(tmp_path / "missing")

        monkeypatch.setattr(mounts, "_default_linux_roots", list)

        assert list_candidate_mounts(config) == []

    def test_nested_directories_are_not_scanned(self, config, tmp_path, monkeypatch):
        """只扫描一层，不递归进入子目录"""
        root = tmp_path / "media"
        _make_dirs(root, "card/DCIM/100NZ502")

        monkeypatch.setattr(mounts, "_default_linux_roots", lambda: [root])

        assert list_candidate_mounts(config) == [root / "card"]


class FakeKernel32:
    """模拟 Windows kernel32 的盘符枚举接口"""

    def __init__(self, bitmask: int, drive_types: dict[str, int]) -> None:
        self.bitmask = bitmask
        self.drive_types = drive_types
        self.requested: list[str] = []

    def GetLogicalDrives(self) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        return self.bitmask

    def GetDriveTypeW(self, root: str) -> int:  # noqa: N802 - 模拟 Win32 API 名称
        self.requested.append(root)
        return self.drive_types.get(root, 0)


class FakeWindll:
    """模拟 ctypes.windll"""

    def __init__(self, kernel32: FakeKernel32) -> None:
        self.kernel32 = kernel32


def _drive_bitmask(*letters: str) -> int:
    """把盘符转换为 GetLogicalDrives 的位掩码"""
    mask = 0
    for letter in letters:
        mask |= 1 << (ord(letter.upper()) - ord("A"))
    return mask


class TestMountHelpers:
    """Linux 辅助函数与配置边界测试"""

    def test_default_linux_roots_uses_username(self, monkeypatch):
        """默认根目录包含当前用户的 /media 与 /run/media"""
        monkeypatch.setattr(mounts.getpass, "getuser", lambda: "alice")
        assert mounts._default_linux_roots() == [
            Path("/media/alice"),
            Path("/run/media/alice"),
            Path("/mnt"),
        ]

    def test_default_linux_roots_without_username(self, monkeypatch):
        """用户名无法确定时只返回 /mnt"""
        monkeypatch.setattr(mounts, "_current_username", lambda: "")
        assert mounts._default_linux_roots() == [Path("/mnt")]

    def test_current_username_falls_back_to_env(self, monkeypatch):
        """getpass 失败时回退到环境变量"""

        def broken() -> str:
            raise KeyError("no user")

        monkeypatch.setattr(mounts.getpass, "getuser", broken)
        monkeypatch.setenv("USER", "bob")
        monkeypatch.delenv("USERNAME", raising=False)
        assert mounts._current_username() == "bob"

    def test_current_username_returns_empty(self, monkeypatch):
        """既无法读取用户也不存在环境变量时返回空字符串"""

        def broken() -> str:
            raise KeyError("no user")

        monkeypatch.setattr(mounts.getpass, "getuser", broken)
        monkeypatch.delenv("USER", raising=False)
        monkeypatch.delenv("USERNAME", raising=False)
        assert mounts._current_username() == ""

    def test_is_directory_handles_oserror(self, tmp_path, monkeypatch):
        """目录检查遇到 OSError 时返回 False"""

        def broken(_self) -> bool:
            raise OSError("denied")

        monkeypatch.setattr(Path, "is_dir", broken)
        assert mounts._is_directory(tmp_path) is False

    def test_child_dirs_skips_broken_entry(self, tmp_path, monkeypatch):
        """单个目录项读取失败时跳过，不影响整体结果"""

        class BrokenEntry:
            path = str(tmp_path / "broken")

            def is_dir(self, follow_symlinks: bool = False) -> bool:
                raise OSError("broken entry")

        class FakeScandir:
            def __enter__(self):
                return iter([BrokenEntry()])

            def __exit__(self, *exc_info):
                return False

        monkeypatch.setattr(mounts.os, "scandir", lambda _root: FakeScandir())
        assert mounts._list_child_dirs(tmp_path) == []

    def test_configured_roots_ignores_invalid_values(self, config):
        """mount_roots 非列表或包含非字符串时安全跳过"""
        config._config["watch"]["mount_roots"] = "not-a-list"
        assert mounts._configured_roots(config) == []

        config._config["watch"]["mount_roots"] = [123, " ~/extra "]
        assert mounts._configured_roots(config) == [Path("~/extra").expanduser()]

    def test_configured_mount_point_handles_invalid_values(self, config):
        """sd_card.mount_point 非字符串或为空时返回 None"""
        config._config["sd_card"]["mount_point"] = 123
        assert mounts._configured_mount_point(config) is None

        config._config["sd_card"]["mount_point"] = "   "
        assert mounts._configured_mount_point(config) is None


class TestWindowsMounts:
    """Windows 盘符枚举测试（非 Windows 环境通过 mock 验证）"""

    def _install_fake_windll(
        self,
        monkeypatch,
        bitmask: int,
        drive_types: dict[str, int],
    ) -> FakeKernel32:
        kernel32 = FakeKernel32(bitmask, drive_types)
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(kernel32),
            raising=False,
        )
        return kernel32

    def test_removable_drives_only_by_default(self, config, monkeypatch):
        """默认只接受可移动磁盘"""
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("C", "E", "F"),
            {"C:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts(config) == [Path("E:\\")]

    def test_include_fixed_drives(self, config, monkeypatch):
        """include_fixed_drives=true 时包含固定磁盘"""
        config._config["watch"]["include_fixed_drives"] = True
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("C", "E"),
            {"C:\\": mounts.DRIVE_FIXED, "E:\\": mounts.DRIVE_REMOVABLE},
        )

        assert list_candidate_mounts(config) == [Path("C:\\"), Path("E:\\")]

    def test_unknown_drive_types_are_skipped(self, config, monkeypatch):
        """光驱等其他类型不被接受"""
        self._install_fake_windll(
            monkeypatch,
            _drive_bitmask("E", "F"),
            {"E:\\": mounts.DRIVE_REMOVABLE, "F:\\": 5},
        )

        assert list_candidate_mounts(config) == [Path("E:\\")]

    def test_enumerate_error_returns_empty(self, config, monkeypatch):
        """GetLogicalDrives 异常时返回空列表"""

        class BrokenKernel32:
            def GetLogicalDrives(self):  # noqa: N802 - 模拟 Win32 API 名称
                raise AttributeError("not available")

        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(BrokenKernel32()),  # type: ignore[arg-type]
            raising=False,
        )

        assert list_candidate_mounts(config) == []

    def test_missing_windll_returns_empty(self, config, monkeypatch):
        """ctypes 不提供 windll 时安全返回空列表"""
        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.delattr(mounts.ctypes, "windll", raising=False)

        assert list_candidate_mounts(config) == []

    def test_drive_type_error_is_skipped(self, config, monkeypatch):
        """单个盘符类型读取失败时跳过该盘符"""

        class ErrorKernel32:
            def GetLogicalDrives(self) -> int:  # noqa: N802
                return _drive_bitmask("E")

            def GetDriveTypeW(self, root: str) -> int:  # noqa: N802
                raise OSError("cannot read type")

        monkeypatch.setattr(mounts, "IS_WINDOWS", True)
        monkeypatch.setattr(
            mounts.ctypes,
            "windll",
            FakeWindll(ErrorKernel32()),  # type: ignore[arg-type]
            raising=False,
        )

        assert list_candidate_mounts(config) == []
