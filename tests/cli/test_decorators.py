"""命令行操作锁装饰器测试"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from nas_photosync.cli.decorators import _locked
from nas_photosync.platforms.locking import LockBusyError


def test_locked_runs_command_inside_operation_lock(tmp_path) -> None:
    """命令体在操作锁上下文内执行并原样返回退出码"""
    config = MagicMock()
    config.lock_path = tmp_path / "lock"
    calls: list[tuple[int, str]] = []
    lock = MagicMock(return_value=nullcontext())

    @_locked(blocking=True)
    def command(args: argparse.Namespace) -> int:
        calls.append((1, args.command))
        return 7

    with (
        patch("nas_photosync.cli.decorators.get_config", return_value=config),
        patch("nas_photosync.cli.decorators.operation_lock", lock),
    ):
        code = command(argparse.Namespace(command="sync"))

    assert code == 7
    assert calls == [(1, "sync")]
    lock.assert_called_once_with(config.lock_path, blocking=True)


def test_locked_reports_lock_busy_to_stdout_or_stderr(capsys) -> None:
    """锁冲突返回 1，JSON 模式把错误写到 stderr 保持 stdout 纯净"""
    config = MagicMock()
    config.lock_path = "/tmp/lock"
    lock = MagicMock(side_effect=LockBusyError("busy"))

    @_locked(blocking=False)
    def command(args: argparse.Namespace) -> int:
        raise AssertionError("命令体不应执行")

    with (
        patch("nas_photosync.cli.decorators.get_config", return_value=config),
        patch("nas_photosync.cli.decorators.operation_lock", lock),
    ):
        assert command(argparse.Namespace(json=False)) == 1
        assert "busy" in capsys.readouterr().out

        assert command(argparse.Namespace(json=True)) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "busy" in captured.err
