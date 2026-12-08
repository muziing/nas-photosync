"""
音频提示边缘情况测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from snapsync.platforms.audio import AudioNotifier


class TestAudioEdgeCases:
    """音频边缘情况测试"""

    def test_play_with_invalid_frequency(self):
        """测试使用无效频率"""
        notifier = AudioNotifier(use_pc_speaker=True)

        # 应该不抛出异常
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier._beep(0, 100)  # 0Hz
            notifier._beep(-100, 100)  # 负频率

    def test_play_with_zero_duration(self):
        """测试使用0时长"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier._beep(1000, 0)

    def test_fallback_with_console_error(self):
        """测试备用方案时console打开失败"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch("subprocess.run", side_effect=FileNotFoundError):
            with patch("builtins.open", side_effect=OSError("Permission denied")):
                # 应该不抛出异常
                notifier._beep(1000, 100)

    def test_play_tones_with_empty_list(self):
        """测试播放空音调列表"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch.object(notifier, "_beep") as mock_beep:
            notifier._play_tones([])
            mock_beep.assert_not_called()
