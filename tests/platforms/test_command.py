"""
外部命令执行器测试
"""

from __future__ import annotations

import os
import subprocess
import sys

import nas_photosync.platforms.command as command_module
from nas_photosync.platforms.command import CommandOutcome, run_hook_command


class TestCommandOutcome:
    """CommandOutcome 成功判定测试"""

    def test_success(self):
        """退出码 0 且无异常时成功"""
        assert CommandOutcome(returncode=0).succeeded is True

    def test_nonzero_fails(self):
        """非零退出码失败"""
        assert CommandOutcome(returncode=2).succeeded is False

    def test_timeout_fails(self):
        """超时即使退出码为 0 也失败"""
        assert CommandOutcome(returncode=0, timed_out=True).succeeded is False

    def test_error_fails(self):
        """启动异常即使退出码为 0 也失败"""
        assert CommandOutcome(returncode=0, error="boom").succeeded is False


class TestRunHookCommand:
    """run_hook_command 行为测试"""

    def test_success_passes_stdin_and_environment(self):
        """成功命令读取 stdin 与环境变量，stdout/stderr 被捕获"""
        script = (
            "import os, sys; "
            "data = sys.stdin.read(); "
            "print('hidden-stdout'); "
            "sys.stderr.write(data.strip() + '|' + os.environ['HOOK_TEST'])"
        )
        env = dict(os.environ)
        env["HOOK_TEST"] = "ok"

        outcome = run_hook_command(
            [sys.executable, "-X", "utf8", "-c", script],
            stdin_text='{"event": "success"}\n',
            env=env,
            timeout_sec=5,
        )

        assert outcome.succeeded is True
        assert outcome.returncode == 0
        assert outcome.stderr == '{"event": "success"}|ok'
        assert outcome.timed_out is False
        assert outcome.error == ""

    def test_nonzero_exit_returns_code_and_stderr(self):
        """非零退出码与 stderr 原样返回"""
        outcome = run_hook_command(
            [
                sys.executable,
                "-X",
                "utf8",
                "-c",
                "import sys; sys.stderr.write('bad'); sys.exit(3)",
            ],
            stdin_text="{}\n",
            env=dict(os.environ),
            timeout_sec=5,
        )

        assert outcome.succeeded is False
        assert outcome.returncode == 3
        assert outcome.stderr == "bad"

    def test_timeout_is_reported(self, monkeypatch):
        """子进程超时转换为 timed_out 结果"""

        def fake_run(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="hook", timeout=1)

        monkeypatch.setattr(command_module.subprocess, "run", fake_run)
        outcome = run_hook_command(
            ["hook"],
            stdin_text="{}\n",
            env={},
            timeout_sec=1,
        )

        assert outcome.timed_out is True
        assert outcome.returncode is None
        assert outcome.succeeded is False

    def test_oserror_is_reported(self, monkeypatch):
        """命令不存在等启动异常转换为 error 结果"""

        def fake_run(*args, **kwargs):
            raise OSError("not found")

        monkeypatch.setattr(command_module.subprocess, "run", fake_run)
        outcome = run_hook_command(
            ["missing-hook"],
            stdin_text="{}\n",
            env={},
            timeout_sec=1,
        )

        assert outcome.error == "not found"
        assert outcome.returncode is None
        assert outcome.succeeded is False

    def test_stdin_is_utf8_bytes_and_output_decoded(self, monkeypatch):
        """stdin 以 UTF-8 字节传递且不走文本模式，输出字节按 UTF-8 解码"""
        calls: list[dict[str, object]] = []
        completed = subprocess.CompletedProcess(
            args=["hook"],
            returncode=0,
            stdout=b"",
            stderr="错误".encode(),
        )

        def fake_run(*args, **kwargs):
            calls.append(kwargs)
            return completed

        monkeypatch.setattr(command_module.subprocess, "run", fake_run)
        outcome = run_hook_command(
            ["hook"],
            stdin_text='{"detail": "中文"}\n',
            env={},
            timeout_sec=1,
        )

        assert calls[0]["input"] == '{"detail": "中文"}\n'.encode()
        assert "text" not in calls[0]
        assert "encoding" not in calls[0]
        assert outcome.stderr == "错误"

    def test_none_stderr_becomes_empty(self, monkeypatch):
        """模拟异常实现返回 None stderr 时归一化为空字符串"""
        completed = subprocess.CompletedProcess(
            args=["hook"], returncode=0, stdout="", stderr=None
        )
        monkeypatch.setattr(command_module.subprocess, "run", lambda *a, **k: completed)
        outcome = run_hook_command(
            ["hook"],
            stdin_text="{}\n",
            env={},
            timeout_sec=1,
        )

        assert outcome.stderr == ""
