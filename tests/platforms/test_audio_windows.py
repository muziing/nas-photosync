"""
Windows 提示音实现测试
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from snapsync.platforms.audio import AudioNotifier


class TestBeepWindows:
    """_beep_windows 延迟导入测试"""

    def test_calls_winsound_beep(self):
        """延迟导入 winsound 并调用 Beep"""
        notifier = AudioNotifier()
        fake_winsound = MagicMock()

        with patch(
            "snapsync.platforms.audio.importlib.import_module",
            return_value=fake_winsound,
        ) as import_module:
            notifier._beep_windows(1000, 200)

        import_module.assert_called_once_with("winsound")
        fake_winsound.Beep.assert_called_once_with(1000, 200)

    def test_missing_winsound_is_handled_by_caller(self, monkeypatch):
        """导入失败向上抛出，由 _beep 统一静默处理"""
        notifier = AudioNotifier()
        monkeypatch.setattr("snapsync.platforms.audio.IS_WINDOWS", True)

        with patch(
            "snapsync.platforms.audio.importlib.import_module",
            side_effect=ImportError("no winsound"),
        ):
            # _beep 捕获异常并静默返回
            notifier._beep(1000, 200)

    def test_progress_tone_disabled(self):
        """禁用蜂鸣器时进度提示音不播放"""
        notifier = AudioNotifier(use_pc_speaker=False)

        with patch.object(notifier, "_play_tones") as play:
            notifier.play_progress()

        play.assert_not_called()
