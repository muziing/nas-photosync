"""
外部命令执行器

为同步后钩子提供不经过 shell 的子进程执行封装。命令通过 stdin 接收结构化
JSON，通过环境变量接收便捷字段；stdout/stderr 始终被捕获，避免污染 CLI 的
机器可读输出。失败、超时或启动异常都会转换为 :class:`CommandOutcome`，
由调用方决定如何记录日志。
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


def command_error_detail(exc: BaseException) -> str:
    """
    把子进程异常转换为简短英文细节

    Args:
        exc: 捕获到的异常

    Returns:
        不包含完整命令行或 PowerShell 脚本的简短失败原因
    """
    if isinstance(exc, subprocess.CalledProcessError):
        return f"exit code {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timed out"
    text = str(exc).strip()
    return text or type(exc).__name__


@dataclass(frozen=True)
class CommandOutcome:
    """一次外部命令执行的轻量结果"""

    returncode: int | None
    timed_out: bool = False
    error: str = ""
    stderr: str = ""

    @property
    def succeeded(self) -> bool:
        """命令是否成功启动并以退出码 0 结束"""
        return self.returncode == 0 and not self.timed_out and not self.error


def run_hook_command(
    command: Sequence[str],
    *,
    stdin_text: str,
    env: Mapping[str, str],
    timeout_sec: float,
) -> CommandOutcome:
    """
    执行一条外部钩子命令

    Args:
        command: 命令及参数列表；不会经过 shell 解释
        stdin_text: 写入子进程标准输入的文本
        env: 子进程完整环境变量映射
        timeout_sec: 超时秒数；必须是正数

    Returns:
        :class:`CommandOutcome`；超时、启动异常或非零退出都会如实标记，
        不会向调用方抛出异常
    """
    try:
        # 使用 UTF-8 字节输入避免 Windows 文本模式把 JSON 结尾的 LF 转为
        # CRLF；输出同样按 UTF-8 解码并以替换字符容错。
        completed = subprocess.run(
            list(command),
            input=stdin_text.encode("utf-8"),
            capture_output=True,
            env=dict(env),
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CommandOutcome(returncode=None, timed_out=True)
    except OSError as exc:
        return CommandOutcome(returncode=None, error=str(exc))
    raw_stderr = completed.stderr
    if isinstance(raw_stderr, (bytes, bytearray)):
        stderr = bytes(raw_stderr).decode("utf-8", errors="replace")
    else:
        stderr = str(raw_stderr or "")
    return CommandOutcome(
        returncode=completed.returncode,
        stderr=stderr,
    )
