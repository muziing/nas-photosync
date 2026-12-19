"""
ledger export 敏感输出安全测试

覆盖导出文件 0600、随机临时文件原子替换、目标符号链接不写穿、
本地镜像符号链接段跳过以及空段/缺尾换行处理。
"""

from __future__ import annotations

import argparse
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.cli.commands.ledger import cmd_ledger_export

posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


@contextmanager
def _umask(value: int):
    """临时设置进程 umask 并在退出时恢复"""
    previous = os.umask(value)
    try:
        yield
    finally:
        os.umask(previous)


def _args(config_path: Path, output: Path) -> argparse.Namespace:
    """构造 ledger export 参数"""
    return argparse.Namespace(config=str(config_path), out=str(output), lang="en")


def _run_export(tmp_path: Path, local_root: Path, output: Path) -> int:
    """以最小假运行时执行导出命令"""
    config_path = tmp_path / "config.yaml"
    config = Config(str(config_path))
    config._config["logging"]["file"] = ""
    config.save()
    runtime = MagicMock()
    runtime.paths.local_root = local_root
    fake_cm = MagicMock()
    fake_cm.__enter__.return_value = runtime
    with patch("nas_photosync.cli.commands.ledger.build_runtime", return_value=fake_cm):
        return cmd_ledger_export(_args(config_path, output))


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_export_is_private_and_atomic(tmp_path: Path, mask: int) -> None:
    """导出文件 0600，保留段顺序并补齐缺失尾换行"""
    local_root = tmp_path / f"ledger-{mask:o}"
    local_root.mkdir()
    (local_root / "a.jsonl").write_text("line-1\n", encoding="utf-8")
    (local_root / "b.jsonl").write_text("line-2", encoding="utf-8")
    (local_root / "empty.jsonl").write_text("", encoding="utf-8")
    output = tmp_path / f"export-{mask:o}.jsonl"

    with _umask(mask):
        assert _run_export(tmp_path, local_root, output) == 0

    assert output.read_text(encoding="utf-8") == "line-1\nline-2\n\n"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


@posix_only
def test_export_replaces_symlink_and_skips_symlink_segments(
    tmp_path: Path,
) -> None:
    """输出符号链接只替换链接本身；镜像中的符号链接段被跳过"""
    local_root = tmp_path / "ledger"
    local_root.mkdir()
    (local_root / "a.jsonl").write_text("ok\n", encoding="utf-8")
    outside_segment = tmp_path / "outside.jsonl"
    outside_segment.write_text("secret\n", encoding="utf-8")
    (local_root / "link.jsonl").symlink_to(outside_segment)
    outside = tmp_path / "outside-output.jsonl"
    outside.write_text("keep\n", encoding="utf-8")
    output = tmp_path / "export.jsonl"
    output.symlink_to(outside)

    assert _run_export(tmp_path, local_root, output) == 0

    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert not output.is_symlink()
    assert output.read_text(encoding="utf-8") == "ok\n"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600


@posix_only
def test_export_closes_fd_when_segment_fdopen_fails(
    tmp_path: Path, monkeypatch
) -> None:
    """段读取 fdopen 失败时关闭 fd 并清理原子输出临时文件"""
    local_root = tmp_path / "ledger"
    local_root.mkdir()
    (local_root / "a.jsonl").write_text("ok\n", encoding="utf-8")
    output = tmp_path / "export.jsonl"
    import nas_photosync.cli.commands.ledger as ledger_command

    real_fdopen = os.fdopen

    def fail_read_fdopen(fd: int, mode: str = "r", *args, **kwargs):
        if mode == "r":
            raise OSError("read fdopen failed")
        return real_fdopen(fd, mode, *args, **kwargs)

    monkeypatch.setattr(ledger_command.os, "fdopen", fail_read_fdopen)
    with pytest.raises(OSError, match="read fdopen failed"):
        _run_export(tmp_path, local_root, output)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []
