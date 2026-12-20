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

from nas_photosync.core.feedback import FeedbackBackendResult, FeedbackChannelStatus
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

# 无头 Linux 控制台响铃设备
CONSOLE_PATH = "/dev/console"


def _command_error_detail(exc: BaseException) -> str:
    """
    把子进程异常转换为简短英文细节

    Args:
        exc: 捕获到的异常

    Returns:
        不含完整命令行的简短失败原因，避免把缓存路径或 PowerShell 脚本写入结果
    """
    if isinstance(exc, subprocess.CalledProcessError):
        return f"exit code {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timed out"
    text = str(exc).strip()
    return text or type(exc).__name__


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

        tones = self._tones_for(pattern)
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

    def probe(self, pattern: str | None = None) -> FeedbackBackendResult:
        """
        探测当前配置下可用的声音后端，不播放也不生成 WAV

        Args:
            pattern: 待检查的音调模式；默认使用 ``success_pattern``

        Returns:
            结构化后端探测结果，不抛出异常
        """
        if self.mode == "off":
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "sound mode is off",
            )
        requested = self.success_pattern if pattern is None else pattern
        if not self._tones_for(requested):
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "chime pattern is none",
            )
        try:
            if self._is_windows():
                if self.mode == "desktop":
                    return FeedbackBackendResult(
                        FeedbackChannelStatus.UNAVAILABLE,
                        None,
                        "desktop audio is not supported on Windows",
                    )
                if self.mode in {"auto", "buzzer"}:
                    return self._probe_windows()
                return FeedbackBackendResult(
                    FeedbackChannelStatus.DISABLED,
                    None,
                    "unsupported sound mode",
                )

            if self.mode == "desktop":
                if self.session is None:
                    return FeedbackBackendResult(
                        FeedbackChannelStatus.UNAVAILABLE,
                        None,
                        "no desktop session",
                    )
                return self._probe_desktop()

            if self.mode == "auto" and self.session is not None:
                desktop = self._probe_desktop()
                if desktop.status is FeedbackChannelStatus.OK:
                    return desktop

            if self.mode in {"auto", "buzzer"}:
                return self._probe_buzzer()
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "unsupported sound mode",
            )
        except Exception as exc:  # noqa: BLE001 - 诊断不得抛出异常
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                f"sound probe failed: {_command_error_detail(exc)}",
            )

    def test_pattern(self, pattern: str | None = None) -> FeedbackBackendResult:
        """
        实际播放提示音并返回结果化诊断

        使用与 :meth:`play` 相同的模式选择与降级链，但把最终后端或失败原因
        返回给调用方，供 ``feedback-test`` 报告；不向调用方抛出异常。

        Args:
            pattern: 待测试的音调模式；默认使用 ``success_pattern``

        Returns:
            结构化后端测试结果
        """
        if self.mode == "off":
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "sound mode is off",
            )
        requested = self.success_pattern if pattern is None else pattern
        tones = self._tones_for(requested)
        if not tones:
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "chime pattern is none",
            )
        try:
            if self._is_windows():
                if self.mode == "desktop":
                    return FeedbackBackendResult(
                        FeedbackChannelStatus.UNAVAILABLE,
                        None,
                        "desktop audio is not supported on Windows",
                    )
                if self.mode in {"auto", "buzzer"}:
                    return self._play_windows_result(tones)
                return FeedbackBackendResult(
                    FeedbackChannelStatus.DISABLED,
                    None,
                    "unsupported sound mode",
                )

            if self.mode == "desktop":
                if self.session is None:
                    return FeedbackBackendResult(
                        FeedbackChannelStatus.UNAVAILABLE,
                        None,
                        "no desktop session",
                    )
                desktop = self._play_desktop_result(requested)
                if desktop.status is not FeedbackChannelStatus.OK:
                    logger.debug(
                        "Desktop audio unavailable and mode=desktop; skipping chime"
                    )
                return desktop

            if self.mode == "auto" and self.session is not None:
                desktop = self._play_desktop_result(requested)
                if desktop.status is FeedbackChannelStatus.OK:
                    return desktop

            if self.mode in {"auto", "buzzer"}:
                return self._play_buzzer_result(tones)
            return FeedbackBackendResult(
                FeedbackChannelStatus.DISABLED,
                None,
                "unsupported sound mode",
            )
        except Exception as exc:  # noqa: BLE001 - 诊断不得抛出异常
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                f"sound test failed: {_command_error_detail(exc)}",
            )

    def _tones_for(self, pattern: str) -> list[tuple[int, float]]:
        """
        解析音调模式，未知模式回退 ``rising`` 并记录警告

        Args:
            pattern: 音调模式名称

        Returns:
            音调列表；``none`` 返回空列表
        """
        tones = TONES.get(pattern)
        if tones is None:
            logger.warning("Unknown chime pattern: %r; falling back to rising", pattern)
            return TONES["rising"]
        return tones

    def _is_windows(self) -> bool:
        """判断当前是否按 Windows 分支运行"""
        return self._platform == "win32"

    def _probe_desktop(self) -> FeedbackBackendResult:
        """
        探测桌面音频播放器，不生成 WAV、不执行命令

        Returns:
            结构化后端探测结果
        """
        if self.volume <= 0:
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                "volume is 0",
            )
        for command in DESKTOP_PLAYERS:
            if shutil.which(command) is not None:
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    f"desktop:{command}",
                )
        return FeedbackBackendResult(
            FeedbackChannelStatus.UNAVAILABLE,
            None,
            "no desktop audio player available",
        )

    def _probe_windows(self) -> FeedbackBackendResult:
        """
        探测 Windows ``winsound`` 是否可用，不调用 ``Beep``

        Returns:
            结构化后端探测结果
        """
        try:
            winsound = importlib.import_module("winsound")
        except Exception as exc:  # noqa: BLE001 - 导入失败转为结构化结果
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                f"winsound unavailable: {_command_error_detail(exc)}",
            )
        if not callable(getattr(winsound, "Beep", None)):
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                "winsound.Beep unavailable",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "windows:winsound",
        )

    def _probe_buzzer(self) -> FeedbackBackendResult:
        """
        探测蜂鸣器命令与控制台设备，不实际发声

        Returns:
            结构化后端探测结果
        """
        if shutil.which("beep") is not None:
            return FeedbackBackendResult(
                FeedbackChannelStatus.OK,
                "buzzer:beep",
            )
        if self._console_bell_available():
            return FeedbackBackendResult(
                FeedbackChannelStatus.OK,
                "buzzer:console",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.UNAVAILABLE,
            None,
            "no buzzer backend available",
        )

    def _console_bell_available(self) -> bool:
        """
        检查控制台响铃设备是否存在且可写，不实际打开写入

        Returns:
            设备存在且当前进程可写时返回 ``True``
        """
        return os.path.exists(CONSOLE_PATH) and os.access(CONSOLE_PATH, os.W_OK)

    def _play_desktop(self, pattern: str) -> bool:
        """
        尝试使用桌面音频播放 WAV

        Args:
            pattern: 音调模式

        Returns:
            ``True`` 表示已成功播放；``False`` 表示需要回退
        """
        result = self._play_desktop_result(pattern)
        return result.status is FeedbackChannelStatus.OK

    def _play_desktop_result(self, pattern: str) -> FeedbackBackendResult:
        """
        尝试使用桌面音频播放 WAV 并返回结果化状态

        Args:
            pattern: 音调模式

        Returns:
            结构化后端测试结果
        """
        if self.volume <= 0:
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                "volume is 0",
            )
        wav_path = self._wav_for(pattern)
        if wav_path is None:
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                None,
                "failed to generate chime WAV",
            )

        # 传给播放器的路径必须为绝对路径，并用 -- 结束选项解析
        absolute_wav_path = str(wav_path.resolve())
        attempted: str | None = None
        for command in DESKTOP_PLAYERS:
            if shutil.which(command) is None:
                continue
            attempted = command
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
                return FeedbackBackendResult(
                    FeedbackChannelStatus.OK,
                    f"desktop:{command}",
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self._warn_once(
                    f"desktop:{command}",
                    "桌面提示音播放失败（%s）: %s，将尝试下一后端",
                    command,
                    exc,
                )
        if attempted is None:
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                "no desktop audio player available",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.FAILED,
            f"desktop:{attempted}",
            f"desktop audio player failed: {attempted}",
        )

    def _play_buzzer(self, tones: list[tuple[int, float]]) -> None:
        """
        使用主板蜂鸣器播放音调序列

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）
        """
        self._play_buzzer_result(tones)

    def _play_buzzer_result(
        self, tones: list[tuple[int, float]]
    ) -> FeedbackBackendResult:
        """
        使用主板蜂鸣器或控制台响铃播放并返回结果

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）

        Returns:
            结构化后端测试结果
        """
        if shutil.which("beep") is None:
            return self._console_bell_result()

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
                return self._console_bell_result()
            time.sleep(TONE_GAP_SECONDS)
        return FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "buzzer:beep",
        )

    def _play_windows(self, tones: list[tuple[int, float]]) -> None:
        """
        使用 ``winsound.Beep`` 播放音调序列

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）
        """
        self._play_windows_result(tones)

    def _play_windows_result(
        self, tones: list[tuple[int, float]]
    ) -> FeedbackBackendResult:
        """
        使用 ``winsound.Beep`` 播放并返回结果化状态

        Args:
            tones: 音调列表，每项为（频率 Hz，持续秒）

        Returns:
            结构化后端测试结果
        """
        try:
            winsound = importlib.import_module("winsound")
        except Exception as exc:  # noqa: BLE001 - 导入失败转为结构化结果
            logger.debug("winsound unavailable: %s", exc)
            return FeedbackBackendResult(
                FeedbackChannelStatus.UNAVAILABLE,
                None,
                f"winsound unavailable: {_command_error_detail(exc)}",
            )

        try:
            for frequency, duration in tones:
                winsound.Beep(frequency, max(1, int(duration * 1000)))
                time.sleep(TONE_GAP_SECONDS)
        except Exception as exc:  # noqa: BLE001 - Windows 无提示音时静默降级
            logger.debug("Failed to play Windows chime: %s", exc)
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                "windows:winsound",
                f"winsound.Beep failed: {_command_error_detail(exc)}",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "windows:winsound",
        )

    def _console_bell_result(self) -> FeedbackBackendResult:
        """
        向 ``/dev/console`` 写响铃字符并返回结果

        Returns:
            结构化后端测试结果
        """
        try:
            with open(CONSOLE_PATH, "w") as console:
                console.write("\a")
        except OSError as exc:
            logger.debug("Console bell failed: %s", exc)
            return FeedbackBackendResult(
                FeedbackChannelStatus.FAILED,
                "buzzer:console",
                f"console bell failed: {_command_error_detail(exc)}",
            )
        return FeedbackBackendResult(
            FeedbackChannelStatus.OK,
            "buzzer:console",
        )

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
