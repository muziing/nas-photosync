"""
声音提示后端

负责把音调模式转换为桌面音频或主板蜂鸣器。桌面端优先使用
PipeWire / PulseAudio / ALSA 播放合成 WAV；不可用时回退到 ``beep``
或 ``/dev/console``。Windows 使用 ``winsound.Beep``。

所有播放失败都只记录日志，不得影响同步主流程。
"""

from __future__ import annotations

import hashlib
import importlib
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from pathlib import Path

from nas_photosync.platforms.session import DesktopSession, session_environment

logger = logging.getLogger(__name__)

# 采样率与淡入淡出长度
SAMPLE_RATE = 44_100
FADE_SECONDS = 0.005
TONE_GAP_SECONDS = 0.05

# 音调模式：频率 Hz、持续时间秒
TONES: dict[str, list[tuple[int, float]]] = {
    "rising": [
        (800, 0.15),
        (1000, 0.15),
        (1200, 0.15),
        (1500, 0.25),
    ],
    "falling": [
        (1200, 0.20),
        (1000, 0.20),
        (800, 0.20),
        (600, 0.30),
    ],
    "double": [
        (1000, 0.12),
        (1000, 0.12),
    ],
    "none": [],
}

# 桌面音频播放命令，按优先级排列
DESKTOP_PLAYERS: tuple[str, ...] = ("pw-play", "paplay", "aplay")

# 单次播放超时，避免提示音拖慢同步流程
PLAY_TIMEOUT_SEC = 3.0


def _default_cache_dir() -> Path:
    """返回默认的提示音缓存目录"""
    cache_home = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(cache_home) if cache_home else Path.home() / ".cache"
    return base / "nas-photosync" / "sounds"


class SoundPlayer:
    """按配置选择后端并播放提示音"""

    def __init__(
        self,
        *,
        mode: str = "auto",
        volume: float = 0.8,
        success_pattern: str = "rising",
        failure_pattern: str = "falling",
        session: DesktopSession | None = None,
        cache_dir: Path | None = None,
        platform: str | None = None,
    ) -> None:
        """
        初始化声音播放器

        Args:
            mode: ``auto`` / ``desktop`` / ``buzzer`` / ``off``
            volume: 桌面音频音量，0.0–1.0
            success_pattern: 成功音调模式
            failure_pattern: 失败音调模式
            session: 桌面会话；``None`` 表示无桌面会话
            cache_dir: WAV 缓存目录；默认 ``~/.cache/nas-photosync/sounds``
            platform: 平台标识，默认使用当前进程平台；便于测试
        """
        self.mode = mode
        self.volume = min(1.0, max(0.0, volume))
        self.success_pattern = success_pattern
        self.failure_pattern = failure_pattern
        self.session = session
        self.cache_dir = cache_dir if cache_dir is not None else _default_cache_dir()
        self._platform = platform if platform is not None else sys.platform
        self._warned: set[str] = set()

    def play_success(self) -> None:
        """播放成功提示音"""
        self.play(self.success_pattern)

    def play_failure(self) -> None:
        """播放失败提示音"""
        self.play(self.failure_pattern)

    def play(self, pattern: str) -> None:
        """
        播放指定音调模式

        Args:
            pattern: ``rising`` / ``falling`` / ``double`` / ``none``
        """
        if self.mode == "off":
            return

        tones = TONES.get(pattern)
        if tones is None:
            logger.warning("Unknown chime pattern: %r; falling back to rising", pattern)
            tones = TONES["rising"]
        if not tones:
            return

        try:
            if self._is_windows():
                if self.mode in {"auto", "buzzer"}:
                    self._play_windows(tones)
                return

            if self.mode in {"auto", "desktop"} and self.session is not None:
                if self._play_desktop(pattern):
                    return
                if self.mode == "desktop":
                    logger.debug(
                        "Desktop audio unavailable and mode=desktop; skipping chime"
                    )
                    return

            if self.mode in {"auto", "buzzer"}:
                self._play_buzzer(tones)
        except Exception as exc:  # noqa: BLE001 - 提示音不得影响主流程
            logger.debug("Failed to play chime: %s", exc)

    def _is_windows(self) -> bool:
        """判断当前是否按 Windows 分支运行"""
        return self._platform == "win32"

    def _play_desktop(self, pattern: str) -> bool:
        """
        尝试使用桌面音频播放 WAV

        Args:
            pattern: 音调模式

        Returns:
            ``True`` 表示已成功播放；``False`` 表示需要回退
        """
        wav_path = self._wav_for(pattern)
        if wav_path is None:
            return False

        # 传给播放器的路径必须为绝对路径，并用 -- 结束选项解析
        absolute_wav_path = str(wav_path.resolve())
        for command in DESKTOP_PLAYERS:
            if shutil.which(command) is None:
                continue
            argv = [command]
            if command == "aplay":
                argv.append("-q")
            argv.extend(["--", absolute_wav_path])
            try:
                subprocess.run(
                    argv,
                    check=True,
                    timeout=PLAY_TIMEOUT_SEC,
                    capture_output=True,
                    env=session_environment(self.session),
                )
                return True
            except (OSError, subprocess.SubprocessError) as exc:
                self._warn_once(
                    f"desktop:{command}",
                    "桌面提示音播放失败（%s）: %s，将尝试下一后端",
                    command,
                    exc,
                )
        return False

    def _play_buzzer(self, tones: list[tuple[int, float]]) -> None:
        """
        使用主板蜂鸣器播放音调序列

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）
        """
        if shutil.which("beep") is None:
            self._console_bell()
            return

        for frequency, duration in tones:
            duration_ms = max(1, int(duration * 1000))
            try:
                subprocess.run(
                    ["beep", "-f", str(frequency), "-l", str(duration_ms)],
                    check=True,
                    timeout=PLAY_TIMEOUT_SEC,
                    capture_output=True,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self._warn_once(
                    "buzzer:beep",
                    "beep 播放失败: %s，回退为控制台响铃",
                    exc,
                )
                self._console_bell()
                return
            time.sleep(TONE_GAP_SECONDS)

    def _play_windows(self, tones: list[tuple[int, float]]) -> None:
        """
        使用 ``winsound.Beep`` 播放音调序列

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）
        """
        try:
            winsound = importlib.import_module("winsound")
        except ImportError as exc:
            logger.debug("winsound unavailable: %s", exc)
            return

        try:
            for frequency, duration in tones:
                winsound.Beep(frequency, max(1, int(duration * 1000)))
                time.sleep(TONE_GAP_SECONDS)
        except Exception as exc:  # noqa: BLE001 - Windows 无提示音时静默降级
            logger.debug("Failed to play Windows chime: %s", exc)

    def _console_bell(self) -> None:
        """向 ``/dev/console`` 写响铃字符，作为最后的蜂鸣回退"""
        try:
            with open("/dev/console", "w") as console:
                console.write("\a")
        except OSError as exc:
            logger.debug("Console bell failed: %s", exc)

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        """同一后端失败只记录一次警告，避免日志刷屏"""
        if key in self._warned:
            return
        self._warned.add(key)
        logger.warning(message, *args)

    def _wav_for(self, pattern: str) -> Path | None:
        """
        获取或生成指定模式的 WAV 文件

        Args:
            pattern: 音调模式

        Returns:
            WAV 路径；生成失败或音量为 0 时返回 ``None``
        """
        if self.volume <= 0:
            return None

        tones = TONES.get(pattern, TONES["rising"])
        digest = hashlib.sha256(
            f"{pattern}:{self.volume:.3f}:{tones}".encode()
        ).hexdigest()[:12]
        path = self.cache_dir / f"{pattern}-{digest}.wav"
        if path.exists():
            return path

        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            fd, temporary_name = tempfile.mkstemp(
                dir=str(self.cache_dir),
                prefix=f".{pattern}-",
                suffix=".wav",
            )
            os.close(fd)
            temporary = Path(temporary_name)
            try:
                self._write_wav(temporary, tones)
                os.replace(temporary, path)
            finally:
                if temporary.exists():
                    temporary.unlink()
        except Exception as exc:  # noqa: BLE001 - 生成失败只影响提示音
            logger.warning("Failed to generate chime WAV: %s", exc)
            return None
        return path

    def _write_wav(self, path: Path, tones: list[tuple[int, float]]) -> None:
        """
        把音调序列写入 WAV 文件

        Args:
            path: 目标文件
            tones: 音调列表
        """
        samples = array("h")
        fade_samples = max(1, int(SAMPLE_RATE * FADE_SECONDS))
        gap_samples = int(SAMPLE_RATE * TONE_GAP_SECONDS)

        for frequency, duration in tones:
            if frequency <= 0 or duration <= 0:
                continue
            sample_count = int(SAMPLE_RATE * duration)
            for index in range(sample_count):
                envelope = min(
                    1.0,
                    index / fade_samples,
                    (sample_count - 1 - index) / fade_samples,
                )
                value = math.sin(2 * math.pi * frequency * index / SAMPLE_RATE)
                samples.append(int(32767 * self.volume * envelope * value))
            samples.extend([0] * gap_samples)

        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes(samples.tobytes())
