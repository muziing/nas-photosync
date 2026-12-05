"""
音频提示模块

负责播放提示音，通知用户上传状态。

平台差异：

- Windows：使用 :mod:`winsound` 的 ``Beep``；不可用时静默降级；
- POSIX：保留 ``beep`` 命令，失败时回退到向 ``/dev/console`` 写响铃字符。

任何音频失败都只记录日志，不得影响同步主流程。
"""

import importlib
import logging
import subprocess
import sys
import time

logger = logging.getLogger(__name__)

# 运行平台标识，便于测试替换
IS_WINDOWS = sys.platform == "win32"


class AudioNotifier:
    """音频通知器"""

    def __init__(self, use_pc_speaker: bool = True) -> None:
        """
        初始化通知器

        Args:
            use_pc_speaker: 是否使用主板蜂鸣器
        """
        self.use_pc_speaker = use_pc_speaker

    def play_success(self) -> None:
        """播放成功提示音（上升音调）"""
        logger.info("播放成功提示音")

        if self.use_pc_speaker:
            # 上升音调序列: 800Hz -> 1000Hz -> 1200Hz -> 1500Hz
            tones = [
                (800, 0.15),
                (1000, 0.15),
                (1200, 0.15),
                (1500, 0.25),
            ]
            self._play_tones(tones)

    def play_failure(self) -> None:
        """播放失败提示音（下降音调）"""
        logger.info("播放失败提示音")

        if self.use_pc_speaker:
            # 下降音调序列: 1200Hz -> 1000Hz -> 800Hz -> 600Hz
            tones = [
                (1200, 0.2),
                (1000, 0.2),
                (800, 0.2),
                (600, 0.3),
            ]
            self._play_tones(tones)

    def play_progress(self) -> None:
        """播放进度提示音（短促单音）"""
        if self.use_pc_speaker:
            self._play_tones([(1000, 0.05)])

    def _play_tones(self, tones: list[tuple[int, float]]) -> None:
        """
        播放音调序列

        Args:
            tones: 音调列表，每项为 (频率Hz, 持续时间秒)
        """
        for freq, duration in tones:
            try:
                self._beep(freq, int(duration * 1000))
                time.sleep(0.05)  # 间隔50ms
            except Exception as e:
                # _beep 内部已处理平台差异，这里仅是最后的安全网
                logger.debug(f"播放音调失败: {e}")

    def _beep(self, frequency: int, duration_ms: int) -> None:
        """
        发出蜂鸣声

        Args:
            frequency: 频率（Hz）
            duration_ms: 持续时间（毫秒）
        """
        if IS_WINDOWS:
            try:
                self._beep_windows(frequency, duration_ms)
            except Exception as e:
                # Windows 无可用提示音时静默降级，只记录一次 debug
                logger.debug(f"Windows 提示音播放失败: {e}")
            return

        try:
            # 尝试使用beep命令（需要安装beep包）
            subprocess.run(
                ["beep", "-f", str(frequency), "-l", str(duration_ms)],
                check=True,
                capture_output=True,
            )
        except FileNotFoundError:
            # beep命令不存在，使用备用方案
            self._beep_fallback(frequency, duration_ms)
        except subprocess.CalledProcessError as e:
            logger.warning(f"beep命令失败: {e}")
            self._beep_fallback(frequency, duration_ms)

    def _beep_windows(self, frequency: int, duration_ms: int) -> None:
        """
        Windows 下使用 ``winsound.Beep`` 播放提示音

        延迟导入 ``winsound``，避免 POSIX 环境因缺少该模块而导入失败。

        Args:
            frequency: 频率（Hz）
            duration_ms: 持续时间（毫秒）
        """
        winsound = importlib.import_module("winsound")
        winsound.Beep(frequency, duration_ms)

    def _beep_fallback(self, frequency: int, duration_ms: int) -> None:
        """
        备用蜂鸣方案（使用echo到console）

        Args:
            frequency: 频率（Hz）
            duration_ms: 持续时间（毫秒）
        """
        try:
            # 使用echo发送bell字符到console
            with open("/dev/console", "w") as console:
                console.write("\a")
        except Exception as e:
            logger.debug(f"备用蜂鸣方案也失败: {e}")
