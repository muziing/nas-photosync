"""
音频提示模块测试
"""

import logging
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import snapsync.platforms.audio as audio_module
from snapsync.platforms.audio import AudioNotifier


class TestAudioNotifier:
    """音频通知器测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX beep 分支"""
        monkeypatch.setattr(audio_module, "IS_WINDOWS", False)

    @pytest.fixture
    def notifier(self):
        """创建通知器实例"""
        return AudioNotifier(use_pc_speaker=True)

    def test_play_success(self, notifier):
        """测试播放成功提示音"""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier.play_success()

            # 验证调用了beep命令多次（上升音调）
            assert mock_run.call_count >= 3

    def test_play_failure(self, notifier):
        """测试播放失败提示音"""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier.play_failure()

            # 验证调用了beep命令多次（下降音调）
            assert mock_run.call_count >= 3

    def test_play_progress(self, notifier):
        """测试播放进度提示音"""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier.play_progress()

            # 验证调用了beep命令
            assert mock_run.call_count >= 1

    def test_beep_with_beep_command(self, notifier):
        """测试使用beep命令"""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier._beep(1000, 200)

            # 验证调用了beep命令
            mock_run.assert_called_once()
            call_args = mock_run.call_args[0][0]
            assert "beep" in call_args
            assert "-f" in call_args
            assert "1000" in call_args
            assert "-l" in call_args
            assert "200" in call_args

    def test_beep_fallback_when_beep_not_found(self, notifier):
        """测试beep命令不存在时的备用方案"""
        with patch("subprocess.run", side_effect=FileNotFoundError):
            with patch("builtins.open", create=True) as mock_open:
                mock_file = MagicMock()
                mock_open.return_value.__enter__.return_value = mock_file

                notifier._beep(1000, 200)

                # 验证尝试写入/dev/console
                mock_open.assert_called_with("/dev/console", "w")

    def test_beep_fallback_when_beep_fails(self, notifier):
        """测试beep命令失败时的备用方案"""
        with patch(
            "subprocess.run", side_effect=subprocess.CalledProcessError(1, "beep")
        ):
            with patch("builtins.open", create=True) as mock_open:
                mock_file = MagicMock()
                mock_open.return_value.__enter__.return_value = mock_file

                notifier._beep(1000, 200)

                # 验证尝试写入/dev/console
                mock_open.assert_called_with("/dev/console", "w")

    def test_play_tones(self, notifier):
        """测试播放音调序列"""
        tones = [(800, 0.15), (1000, 0.15), (1200, 0.15)]

        with patch.object(notifier, "_beep") as mock_beep:
            notifier._play_tones(tones)

            # 验证调用了3次beep
            assert mock_beep.call_count == 3

            # 验证参数正确
            calls = mock_beep.call_args_list
            assert calls[0][0] == (800, 150)  # 0.15秒 = 150毫秒
            assert calls[1][0] == (1000, 150)
            assert calls[2][0] == (1200, 150)

    def test_disabled_pc_speaker(self, tmp_path):
        """测试禁用PC蜂鸣器"""
        notifier = AudioNotifier(use_pc_speaker=False)

        with patch("subprocess.run") as mock_run:
            notifier.play_success()
            # 不应该调用beep
            mock_run.assert_not_called()

    def test_play_tones_with_beep_exception(self, notifier):
        """测试播放音调时 beep 抛出异常"""
        tones = [(800, 0.15), (1000, 0.15)]

        with patch.object(notifier, "_beep", side_effect=Exception("beep error")):
            # 不应该抛出异常，应该捕获并记录错误
            notifier._play_tones(tones)


class TestWindowsAudio:
    """Windows 提示音平台分支测试（mock）"""

    def test_beep_uses_winsound_branch(self, monkeypatch):
        """Windows 下调用 winsound 分支"""
        notifier = AudioNotifier(use_pc_speaker=True)
        monkeypatch.setattr(audio_module, "IS_WINDOWS", True)

        with patch.object(notifier, "_beep_windows") as mock_beep:
            notifier._beep(1000, 200)
            mock_beep.assert_called_once_with(1000, 200)

    def test_winsound_failure_is_silent(self, monkeypatch, caplog):
        """winsound 失败时静默降级，不抛出异常"""
        notifier = AudioNotifier(use_pc_speaker=True)
        monkeypatch.setattr(audio_module, "IS_WINDOWS", True)

        with patch.object(notifier, "_beep_windows", side_effect=OSError("no sound")):
            with caplog.at_level(logging.DEBUG):
                notifier._beep(1000, 200)

        # 只记录 debug，不应产生 warning/error
        assert all(record.levelno < logging.WARNING for record in caplog.records)

    def test_play_success_does_not_raise_when_winsound_fails(self, monkeypatch):
        """整段成功提示音在 winsound 失败时不影响主流程"""
        notifier = AudioNotifier(use_pc_speaker=True)
        monkeypatch.setattr(audio_module, "IS_WINDOWS", True)

        with patch.object(notifier, "_beep_windows", side_effect=OSError("no sound")):
            notifier.play_success()
