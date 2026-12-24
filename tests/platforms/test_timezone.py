"""本机 IANA 时区检测测试"""

from __future__ import annotations

import sys

from nas_photosync.platforms.timezone import (
    _timezone_from_env,
    _timezone_from_windows,
    _valid_zone,
    detect_local_timezone,
)


class TestTimezoneDetection:
    """本机 IANA 时区检测"""

    def test_valid_zone(self):
        """合法时区可通过校验，非法返回 None"""
        assert _valid_zone("Asia/Shanghai") == "Asia/Shanghai"
        assert _valid_zone("Not/AZone") is None
        assert _valid_zone(" ") is None

    def test_from_env(self, monkeypatch):
        """TZ 环境变量支持可选的冒号前缀"""
        monkeypatch.setenv("TZ", ":Asia/Tokyo")
        assert _timezone_from_env() == "Asia/Tokyo"
        monkeypatch.setenv("TZ", "Not/AZone")
        assert _timezone_from_env() is None
        monkeypatch.delenv("TZ", raising=False)
        assert _timezone_from_env() is None

    def test_from_windows(self, monkeypatch):
        """Windows tzutil 输出映射到 IANA 时区"""

        class Result:
            """假 subprocess 结果"""

            returncode = 0
            stdout = "China Standard Time\n"

        monkeypatch.setattr("subprocess.run", lambda *a, **k: Result())
        assert _timezone_from_windows() == "Asia/Shanghai"

        class BadResult:
            """失败结果"""

            returncode = 1
            stdout = ""

        monkeypatch.setattr("subprocess.run", lambda *a, **k: BadResult())
        assert _timezone_from_windows() is None

        class UnknownResult:
            """未知 Windows 时区 ID"""

            returncode = 0
            stdout = "Unknown Zone\n"

        monkeypatch.setattr("subprocess.run", lambda *a, **k: UnknownResult())
        assert _timezone_from_windows() is None

        def fail(*_a, **_k):
            """模拟 tzutil 不存在"""
            raise OSError("no tzutil")

        monkeypatch.setattr("subprocess.run", fail)
        assert _timezone_from_windows() is None

    def test_detect_prefers_env_then_platform(self, monkeypatch):
        """检测顺序：环境变量优先，其次按平台分支"""
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_env",
            lambda: "Asia/Tokyo",
        )
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_localtime",
            lambda: "Asia/Shanghai",
        )
        assert detect_local_timezone() == "Asia/Tokyo"
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_env", lambda: None
        )
        monkeypatch.setattr(sys, "platform", "linux")
        assert detect_local_timezone() == "Asia/Shanghai"
        monkeypatch.setattr(
            "nas_photosync.platforms.timezone._timezone_from_windows", lambda: None
        )
        monkeypatch.setattr(sys, "platform", "win32")
        assert detect_local_timezone() is None
