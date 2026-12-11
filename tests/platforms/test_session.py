"""
桌面会话探测测试
"""

from __future__ import annotations

from pathlib import Path

import snapsync.platforms.session as session_module
from snapsync.platforms.session import detect_desktop_session, session_environment


class TestDetectDesktopSession:
    """桌面会话探测测试"""

    def test_complete_environment_is_trusted(self):
        """完整的环境变量直接返回会话"""
        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": "/run/user/1000",
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            }
        )

        assert session is not None
        assert session.runtime_dir == Path("/run/user/1000")
        assert session.bus_address == "unix:path=/run/user/1000/bus"
        assert session.env["XDG_RUNTIME_DIR"] == "/run/user/1000"

    def test_bus_only_derives_runtime_dir(self):
        """只有总线地址时从 unix:path 推导运行时目录"""
        session = detect_desktop_session(
            environ={"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
        )

        assert session is not None
        assert session.runtime_dir == Path("/run/user/1000")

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


class TestSessionEnvironment:
    """子进程环境变量测试"""

    def test_merges_session_values(self, tmp_path):
        """会话变量覆盖当前进程环境"""
        session = detect_desktop_session(
            environ={
                "XDG_RUNTIME_DIR": str(tmp_path),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'bus'}",
            }
        )

        env = session_environment(session)

        assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
        assert env["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={tmp_path / 'bus'}"

    def test_without_session_returns_process_env(self):
        """无会话时只返回当前进程环境"""
        env = session_environment(None)

        assert "PATH" in env
