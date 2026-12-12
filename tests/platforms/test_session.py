"""
桌面会话探测测试
"""

from __future__ import annotations

import pytest

import nas_photosync.platforms.session as session_module
from nas_photosync.platforms.session import detect_desktop_session, session_environment


class TestDetectDesktopSession:
    """桌面会话探测测试"""

    def test_complete_environment_is_used(self, tmp_path):
        """完整且总线存在的环境变量直接返回会话"""
        runtime_dir = tmp_path / "run" / "user" / "1000"
        runtime_dir.mkdir(parents=True)
        bus = runtime_dir / "bus"
        bus.touch()

        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(runtime_dir),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}",
            }
        )

        assert session is not None
        assert session.runtime_dir == runtime_dir
        assert session.bus_address == f"unix:path={bus}"
        assert session.env["XDG_RUNTIME_DIR"] == str(runtime_dir)

    def test_bus_only_derives_runtime_dir(self, tmp_path):
        """只有总线地址时从 unix:path 推导运行时目录"""
        bus = tmp_path / "bus"
        bus.touch()

        session = detect_desktop_session(
            environ={"DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}"}
        )

        assert session is not None
        assert session.runtime_dir == tmp_path

    def test_stale_environment_is_ignored(self, tmp_path):
        """udev 注入的会话路径失效时返回 None"""
        stale = tmp_path / "missing"
        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(stale),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={stale / 'bus'}",
            },
            uid=1000,
            run_user_root=tmp_path / "missing-run-user",
        )

        assert session is None

    def test_bus_address_with_guid_is_parsed(self, tmp_path):
        """带 guid 或多个候选项的 D-Bus 地址仍能提取路径"""
        bus = tmp_path / "bus"
        bus.touch()

        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(tmp_path),
                "DBUS_SESSION_BUS_ADDRESS": (
                    f"unix:path={tmp_path / 'stale'};"
                    f"unix:path={bus},guid=0123456789abcdef"
                ),
            }
        )

        assert session is not None
        assert session.bus_address.startswith("unix:path=")

    def test_stale_bus_uses_runtime_socket(self, tmp_path):
        """环境总线失效但运行时目录里有可用 socket 时使用它"""
        runtime_dir = tmp_path / "run" / "user" / "1000"
        runtime_dir.mkdir(parents=True)
        bus = runtime_dir / "bus"
        bus.touch()

        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(runtime_dir),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'stale'}",
            }
        )

        assert session is not None
        assert session.bus_address == f"unix:path={bus}"

    def test_runtime_only_uses_existing_bus(self, tmp_path):
        """只有运行时目录时检查 bus 套接字是否存在"""
        runtime_dir = tmp_path / "run" / "user" / "1000"
        runtime_dir.mkdir(parents=True)
        (runtime_dir / "bus").touch()

        session = detect_desktop_session(environ={"XDG_RUNTIME_DIR": str(runtime_dir)})

        assert session is not None
        assert session.bus_address == f"unix:path={runtime_dir / 'bus'}"

    def test_runtime_only_without_bus_returns_none(self, tmp_path):
        """运行时目录存在但 bus 不存在时视为无会话"""
        session = detect_desktop_session(
            environ={"XDG_RUNTIME_DIR": str(tmp_path)},
            uid=1000,
            run_user_root=tmp_path / "missing",
        )

        assert session is None

    def test_falls_back_to_run_user_socket(self, tmp_path):
        """systemd 服务没有环境变量时检查 /run/user/<uid>/bus"""
        run_user_root = tmp_path / "run" / "user"
        bus = run_user_root / "1000" / "bus"
        bus.parent.mkdir(parents=True)
        bus.touch()

        session = detect_desktop_session(
            environ={},
            uid=1000,
            run_user_root=run_user_root,
        )

        assert session is not None
        assert session.runtime_dir == bus.parent
        assert session.bus_address == f"unix:path={bus}"

    def test_no_uid_returns_none(self, monkeypatch):
        """没有 getuid 且没有环境变量时返回 None"""
        monkeypatch.setattr(session_module, "_current_uid", lambda: None)

        assert detect_desktop_session(environ={}) is None


class TestCurrentUid:
    """当前 UID 读取测试"""

    def test_returns_numeric_uid(self, monkeypatch):
        """正常平台返回整数 UID"""
        monkeypatch.setattr(
            session_module.os,
            "getuid",
            lambda: 1000,
            raising=False,
        )
        assert session_module._current_uid() == 1000

    def test_returns_none_without_getuid(self, monkeypatch):
        """平台没有 getuid 时返回 None"""
        monkeypatch.setattr(session_module.os, "getuid", None, raising=False)
        assert session_module._current_uid() is None

    def test_returns_none_when_getuid_raises(self, monkeypatch):
        """getuid 抛出 OSError 时返回 None"""
        if not hasattr(session_module.os, "getuid"):
            pytest.skip("当前平台没有 os.getuid")

        def broken_getuid() -> int:
            raise OSError("no uid")

        monkeypatch.setattr(session_module.os, "getuid", broken_getuid)
        assert session_module._current_uid() is None


class TestBusAddressHelpers:
    """D-Bus 地址解析辅助函数测试"""

    def test_first_bus_path_skips_abstract_and_returns_path(self, tmp_path):
        """跳过 abstract，提取后续 unix:path"""
        address = f"unix:abstract=/tmp/abstract;unix:path={tmp_path / 'bus'},guid=x"
        assert session_module._first_bus_path(address) == tmp_path / "bus"

    def test_first_bus_path_without_path_returns_none(self):
        """没有 unix:path 时返回 None"""
        assert session_module._first_bus_path("unix:abstract=/tmp/abstract") is None

    def test_empty_address_is_unavailable(self):
        """空地址不可用"""
        assert session_module._bus_address_available("") is False
        assert session_module._bus_address_available(";;") is False

    def test_abstract_or_non_unix_is_available(self):
        """abstract 与非 unix 传输无法用文件校验，按可用处理"""
        assert session_module._bus_address_available("unix:abstract=/tmp/a") is True
        assert session_module._bus_address_available("tcp:host=localhost") is True

    def test_missing_unix_path_is_unavailable(self, tmp_path):
        """unix:path 文件不存在时不可用"""
        assert (
            session_module._bus_address_available(f"unix:path={tmp_path / 'missing'}")
            is False
        )


class TestSessionEnvironment:
    """子进程环境变量测试"""

    def test_merges_session_values(self, tmp_path):
        """会话变量覆盖当前进程环境"""
        (tmp_path / "bus").touch()
        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(tmp_path),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'bus'}",
            }
        )
        assert session is not None

        env = session_environment(session)

        assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
        assert env["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={tmp_path / 'bus'}"

    def test_without_session_returns_process_env(self):
        """无会话时只返回当前进程环境"""
        env = session_environment(None)

        assert "PATH" in env
