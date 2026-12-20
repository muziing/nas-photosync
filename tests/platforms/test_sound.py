"""
声音提示后端测试
"""

from __future__ import annotations

import logging
import subprocess
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.platforms.sound as sound_module
from nas_photosync.platforms.session import DesktopSession
from nas_photosync.platforms.sound import SoundPlayer


def make_session(tmp_path: Path) -> DesktopSession:
    """构造用于测试的桌面会话"""
    return DesktopSession(
        runtime_dir=tmp_path,
        bus_address=f"unix:path={tmp_path / 'bus'}",
        env={
            "XDG_RUNTIME_DIR": str(tmp_path),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path / 'bus'}",
        },
    )


def make_player(tmp_path: Path, **kwargs) -> SoundPlayer:
    """构造使用临时缓存目录的播放器"""
    options = {
        "platform": "linux",
        "session": make_session(tmp_path),
        "cache_dir": tmp_path / "sounds",
        "mode": "auto",
    }
    options.update(kwargs)
    return SoundPlayer(**options)


class TestSoundSelection:
    """后端选择测试"""

    def test_off_mode_does_not_play(self, tmp_path):
        """off 模式不调用任何后端"""
        player = make_player(tmp_path, mode="off")

        with patch("nas_photosync.platforms.sound.subprocess.run") as run:
            player.play_success()

        run.assert_not_called()

    def test_none_pattern_does_not_play(self, tmp_path):
        """none 模式不发声"""
        player = make_player(tmp_path, success_pattern="none")

        with patch("nas_photosync.platforms.sound.subprocess.run") as run:
            player.play_success()

        run.assert_not_called()

    def test_desktop_preferred_in_auto(self, tmp_path):
        """auto 模式优先使用桌面音频"""
        player = make_player(tmp_path)

        with patch(
            "nas_photosync.platforms.sound.shutil.which", return_value="/bin/true"
        ):
            with patch("nas_photosync.platforms.sound.subprocess.run") as run:
                player.play_success()

        run.assert_called_once()
        argv = run.call_args.args[0]
        assert argv[0] == "pw-play"
        assert argv[-2] == "--"
        assert argv[-1].endswith(".wav")
        assert Path(argv[-1]).is_absolute()

    def test_aplay_adds_quiet_flag(self, tmp_path):
        """只有 aplay 可用时追加 -q"""
        player = make_player(tmp_path)

        def which(name):
            return "/usr/bin/aplay" if name == "aplay" else None

        with patch("nas_photosync.platforms.sound.shutil.which", side_effect=which):
            with patch("nas_photosync.platforms.sound.subprocess.run") as run:
                player.play_success()

        argv = run.call_args.args[0]
        assert argv[0] == "aplay"
        assert argv[-3:] == ["-q", "--", argv[-1]]
        assert Path(argv[-1]).is_absolute()

    def test_relative_cache_dir_still_passes_absolute_path(self, tmp_path, monkeypatch):
        """相对缓存目录生成的 WAV 也以绝对路径传给播放器"""
        monkeypatch.chdir(tmp_path)
        player = make_player(tmp_path, cache_dir=Path("sounds"))
        with patch(
            "nas_photosync.platforms.sound.shutil.which",
            return_value="/bin/true",
        ):
            with patch("nas_photosync.platforms.sound.subprocess.run") as run:
                player.play_success()
        argv = run.call_args.args[0]
        assert argv[-2] == "--"
        assert Path(argv[-1]).is_absolute()
        assert argv[-1].startswith(str(tmp_path.resolve()))

    def test_desktop_failure_falls_back_to_buzzer(self, tmp_path):
        """auto 模式桌面播放失败后回退蜂鸣器"""
        player = make_player(tmp_path)

        def which(name):
            return f"/bin/{name}" if name in {"pw-play", "beep"} else None

        def run(argv, **kwargs):
            if argv[0] == "pw-play":
                raise subprocess.CalledProcessError(1, argv)
            return MagicMock(returncode=0)

        with patch("nas_photosync.platforms.sound.shutil.which", side_effect=which):
            with patch(
                "nas_photosync.platforms.sound.subprocess.run", side_effect=run
            ) as mock_run:
                player.play_success()

        commands = [call.args[0][0] for call in mock_run.call_args_list]
        assert commands[0] == "pw-play"
        assert "beep" in commands

    def test_desktop_mode_does_not_fall_back(self, tmp_path):
        """desktop 模式播放失败后不再使用蜂鸣器"""
        player = make_player(tmp_path, mode="desktop")

        def which(name):
            return f"/bin/{name}"

        with patch("nas_photosync.platforms.sound.shutil.which", side_effect=which):
            with patch(
                "nas_photosync.platforms.sound.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "pw-play"),
            ) as run:
                player.play_success()

        commands = [call.args[0][0] for call in run.call_args_list]
        assert commands
        assert "beep" not in commands

    def test_buzzer_mode_skips_desktop(self, tmp_path):
        """buzzer 模式只使用蜂鸣器"""
        player = make_player(tmp_path, mode="buzzer")

        with patch(
            "nas_photosync.platforms.sound.shutil.which", return_value="/bin/beep"
        ):
            with patch("nas_photosync.platforms.sound.subprocess.run") as run:
                player.play_failure()

        commands = [call.args[0][0] for call in run.call_args_list]
        assert set(commands) == {"beep"}

    def test_no_session_auto_uses_buzzer(self, tmp_path):
        """无桌面会话时 auto 直接使用蜂鸣器"""
        player = make_player(tmp_path, session=None)

        with patch(
            "nas_photosync.platforms.sound.shutil.which", return_value="/bin/beep"
        ):
            with patch("nas_photosync.platforms.sound.subprocess.run") as run:
                player.play_success()

        commands = [call.args[0][0] for call in run.call_args_list]
        assert set(commands) == {"beep"}

    def test_no_session_desktop_mode_is_silent(self, tmp_path):
        """desktop 模式无会话时不发声"""
        player = make_player(tmp_path, session=None, mode="desktop")

        with patch("nas_photosync.platforms.sound.subprocess.run") as run:
            player.play_success()

        run.assert_not_called()

    def test_unknown_pattern_falls_back_to_rising(self, tmp_path, caplog):
        """Unknown chime pattern回退 rising 并记录警告"""
        player = make_player(tmp_path, mode="buzzer")

        with caplog.at_level(logging.WARNING):
            with patch.object(player, "_play_buzzer") as play:
                player.play("bogus")

        assert play.call_args.args[0] == sound_module.TONES["rising"]
        assert any(
            "Unknown chime pattern" in record.message for record in caplog.records
        )

    def test_backend_exception_is_swallowed(self, tmp_path):
        """后端抛出未预期异常时不影响主流程"""
        player = make_player(tmp_path)

        with patch.object(player, "_play_desktop", side_effect=RuntimeError("boom")):
            player.play_success()

    def test_desktop_without_wav_returns_false(self, tmp_path):
        """无法生成 WAV 时桌面后端返回 False"""
        player = make_player(tmp_path, volume=0.0)
        assert player._play_desktop("rising") is False

    def test_warn_once_deduplicates(self, tmp_path, caplog):
        """同一后端重复失败只记录一次警告"""
        player = make_player(tmp_path, mode="buzzer")

        with caplog.at_level(logging.WARNING):
            player._warn_once("beep", "失败: %s", "x")
            player._warn_once("beep", "失败: %s", "y")

        warnings = [
            record for record in caplog.records if record.levelno == logging.WARNING
        ]
        assert len(warnings) == 1


class TestBuzzerFallback:
    """蜂鸣器回退测试"""

    def test_missing_beep_writes_console_bell(self, tmp_path):
        """beep 不存在时写控制台响铃"""
        player = make_player(tmp_path)
        player.session = None

        with patch("nas_photosync.platforms.sound.shutil.which", return_value=None):
            with patch("builtins.open", create=True) as mock_open:
                player.play_success()

        mock_open.assert_called_once_with("/dev/console", "w")

    def test_beep_failure_writes_console_bell(self, tmp_path):
        """beep 执行失败时回退控制台响铃"""
        player = make_player(tmp_path, mode="buzzer")

        with patch(
            "nas_photosync.platforms.sound.shutil.which", return_value="/bin/beep"
        ):
            with patch(
                "nas_photosync.platforms.sound.subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "beep"),
            ):
                with patch("builtins.open", create=True) as mock_open:
                    player.play_success()

        mock_open.assert_called_once_with("/dev/console", "w")

    def test_console_failure_is_silent(self, tmp_path):
        """控制台不可写时不抛出异常"""
        player = make_player(tmp_path, mode="buzzer")

        with patch("nas_photosync.platforms.sound.shutil.which", return_value=None):
            with patch("builtins.open", side_effect=OSError("denied")):
                player.play_success()


class TestWavGeneration:
    """WAV 合成测试"""

    def test_wav_is_cached_and_valid(self, tmp_path):
        """WAV 生成后重复使用，格式正确"""
        player = make_player(tmp_path)

        first = player._wav_for("rising")
        second = player._wav_for("rising")

        assert first is not None
        assert first == second
        assert first.exists()

        with wave.open(str(first), "rb") as handle:
            assert handle.getnchannels() == 1
            assert handle.getsampwidth() == 2
            assert handle.getframerate() == sound_module.SAMPLE_RATE
            assert handle.getnframes() > 0

    def test_zero_volume_skips_wav(self, tmp_path):
        """音量为 0 时不生成 WAV"""
        player = make_player(tmp_path, volume=0.0)
        assert player._wav_for("rising") is None

    def test_volume_is_clamped(self, tmp_path):
        """音量超出范围时在内部裁剪"""
        player = make_player(tmp_path, volume=5.0)
        assert player.volume == 1.0

        path = player._wav_for("rising")
        assert path is not None
        assert path.exists()

    def test_invalid_frequency_is_skipped(self, tmp_path):
        """非法频率或时长不产生采样"""
        player = make_player(tmp_path)
        path = tmp_path / "empty.wav"
        player._write_wav(path, [(0, 0.1), (1000, 0)])

        with wave.open(str(path), "rb") as handle:
            assert handle.getnframes() == 0

    def test_generation_error_returns_none(self, tmp_path):
        """生成失败时返回 None 并记录警告"""
        player = make_player(tmp_path)

        with patch.object(player, "_write_wav", side_effect=OSError("disk full")):
            assert player._wav_for("rising") is None


class TestWindowsSound:
    """Windows 分支测试"""

    def test_winsound_beep(self, tmp_path):
        """Windows 下调用 winsound.Beep"""
        player = make_player(tmp_path, platform="win32", session=None)
        fake_winsound = MagicMock()

        with patch.object(
            sound_module.importlib,
            "import_module",
            return_value=fake_winsound,
        ):
            player.play_success()

        assert fake_winsound.Beep.call_count == len(sound_module.TONES["rising"])

    def test_missing_winsound_is_silent(self, tmp_path, caplog):
        """winsound 不可用时只记录 debug"""
        player = make_player(tmp_path, platform="win32", session=None)

        with patch.object(
            sound_module.importlib,
            "import_module",
            side_effect=ImportError("no winsound"),
        ):
            with caplog.at_level(logging.DEBUG):
                player.play_success()

        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_desktop_mode_on_windows_is_silent(self, tmp_path):
        """Windows 下 desktop 模式不播放声音"""
        player = make_player(
            tmp_path,
            platform="win32",
            session=None,
            mode="desktop",
        )
        fake_winsound = MagicMock()

        with patch.object(
            sound_module.importlib,
            "import_module",
            return_value=fake_winsound,
        ):
            player.play_success()

        fake_winsound.Beep.assert_not_called()

    def test_winsound_beep_failure_is_silent(self, tmp_path, caplog):
        """winsound.Beep 失败时只记录 debug"""
        player = make_player(tmp_path, platform="win32", session=None)
        fake_winsound = MagicMock()
        fake_winsound.Beep.side_effect = OSError("no sound")

        with patch.object(
            sound_module.importlib,
            "import_module",
            return_value=fake_winsound,
        ):
            with caplog.at_level(logging.DEBUG):
                player.play_success()

        assert all(record.levelno < logging.WARNING for record in caplog.records)


@pytest.mark.parametrize("pattern", ["rising", "falling", "double", "none"])
def test_all_patterns_are_defined(pattern):
    """所有配置允许的音调模式都有定义"""
    assert pattern in sound_module.TONES
