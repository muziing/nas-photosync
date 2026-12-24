#!/usr/bin/env python3
"""
检查版本号一致性

发布前确认三处版本一致：

1. ``pyproject.toml`` 的 ``project.version``（唯一事实来源）；
2. ``src/nas_photosync/core/version.py`` 的 ``__version__``；
3. 可选的期望版本（通常是 Git tag 去掉前缀 ``v``）。

用法::

    python devtools/checks/check-version.py
    python devtools/checks/check-version.py --expect 0.7.0
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"
VERSION_FILE = REPO_ROOT / "src" / "nas_photosync" / "core" / "version.py"

# 只匹配模块级简单赋值，避免误读注释中的示例
VERSION_RE = re.compile(r'^__version__\s*=\s*"(?P<version>[^"]+)"', re.MULTILINE)


def read_pyproject_version() -> str:
    """
    读取 ``pyproject.toml`` 中的项目版本

    Returns:
        项目版本字符串

    Raises:
        KeyError: 缺少 ``project.version`` 字段
    """
    with PYPROJECT.open("rb") as handle:
        data = tomllib.load(handle)
    return str(data["project"]["version"])


def read_package_version() -> str:
    """
    读取包内 ``__version__``

    Returns:
        包版本字符串

    Raises:
        ValueError: 文件里找不到 ``__version__``
    """
    text = VERSION_FILE.read_text(encoding="utf-8")
    match = VERSION_RE.search(text)
    if match is None:
        raise ValueError(f"__version__ not found in {VERSION_FILE}")
    return match.group("version")


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    """
    执行检查并输出结果

    Args:
        argv: 命令行参数；默认使用 ``sys.argv``

    Returns:
        0 表示一致，1 表示不一致或读取失败
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Check version consistency")
    parser.add_argument(
        "--expect",
        default=None,
        help="Expected version, usually the Git tag without the 'v' prefix",
    )
    args = parser.parse_args(argv)

    try:
        pyproject_version = read_pyproject_version()
        package_version = read_package_version()
    except (OSError, KeyError, ValueError) as exc:
        print(f"ERROR: cannot read version: {exc}", file=sys.stderr)
        return 1

    versions = {
        "pyproject.toml": pyproject_version,
        "src/nas_photosync/core/version.py": package_version,
    }
    if args.expect is not None:
        versions["--expect"] = args.expect

    if len(set(versions.values())) != 1:
        for source, version in versions.items():
            print(f"{source}: {version}", file=sys.stderr)
        print("ERROR: version mismatch", file=sys.stderr)
        return 1

    print(f"version OK: {pyproject_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
