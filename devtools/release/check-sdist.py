#!/usr/bin/env python3
"""
检查 sdist 内容是否符合发布契约

用法::

    python devtools/release/check-sdist.py dist/nas_photosync-*.tar.gz

只做静态 tar 检查：确认 sdist 带有源码审查、面向用户的脚本、文档、测试和
Docker 示例所需内容，并且不包含开发工具脚本、个人笔记、过程文档、缓存、
覆盖率或数据库文件。
"""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import tomllib
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"

# sdist 中必须存在的仓库相对路径
REQUIRED_FILES = (
    "PKG-INFO",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "README.en.md",
    "LICENSE",
    "CHANGELOG.md",
    "SECURITY.md",
    "SECURITY.en.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.en.md",
    "docs/README.md",
    "hooks/cjk_linebreak.py",
    "mkdocs.yml",
    "overrides/main.html",
    "scripts/README.md",
    "scripts/diagnose-udev.sh",
    "scripts/export-image.sh",
    "scripts/install-udev.sh",
    "src/nas_photosync/udev/99-nas-photosync.rules",
    "src/nas_photosync/systemd/nas-photosync-trigger@.service",
    "src/nas_photosync/systemd/nas-photosync-trigger@.service.d/50-automount.conf",
    "scripts/nas-photosync-watch.sh",
    "scripts/nas-photosync-watch.cmd",
    "scripts/i18n/en.sh",
    "scripts/i18n/zh-Hans.sh",
    "tests/conftest.py",
    "docker/compose.example.yaml",
    "src/nas_photosync/py.typed",
    "src/nas_photosync/locales/zh-Hans.json",
)

# sdist 中不得出现的路径（仓库相对路径前缀或目录名片段）
FORBIDDEN_PREFIXES = (
    ".local-notes",
    "docs/dev/archive",
    "docs/dev/progress.md",
    "devtools",
    ".venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "htmlcov",
)

# sdist 中不得出现的文件名后缀
FORBIDDEN_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".db",
    ".db-journal",
    ".db-wal",
    ".sqlite",
    ".sqlite3",
)

# sdist 中不得出现的文件名
FORBIDDEN_NAMES = (
    ".coverage",
    ".env",
    ".env.local",
    "id_rsa",
    "id_ed25519",
    "known_hosts",
)


def project_version() -> str:
    """
    读取项目版本

    Returns:
        ``pyproject.toml`` 中的版本号
    """
    with PYPROJECT.open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def _relative_name(name: str) -> str:
    """
    去掉 sdist 顶层目录，得到仓库相对路径

    Args:
        name: tar 成员路径

    Returns:
        仓库相对路径；顶层目录本身返回空字符串
    """
    parts = PurePosixPath(name).parts
    if len(parts) <= 1:
        return ""
    return PurePosixPath(*parts[1:]).as_posix()


def check_sdist(path: Path) -> list[str]:
    """
    检查单个 sdist

    Args:
        path: sdist 文件路径

    Returns:
        错误消息列表；空列表表示通过
    """
    errors: list[str] = []
    version = project_version()
    try:
        with tarfile.open(path, "r:gz") as archive:
            members = [member for member in archive.getmembers() if member.isfile()]
            names = {_relative_name(member.name): member for member in members}
            pkg_info_member = names.get("PKG-INFO")
            pkg_info = (
                archive.extractfile(pkg_info_member).read().decode("utf-8")
                if pkg_info_member is not None
                else ""
            )
    except (OSError, tarfile.TarError) as exc:
        return [f"cannot read sdist: {exc}"]

    for required in REQUIRED_FILES:
        if required != "PKG-INFO" and required not in names:
            errors.append(f"missing sdist file: {required}")

    for relative in names:
        parts = PurePosixPath(relative).parts
        if any(
            relative == prefix or relative.startswith(f"{prefix}/") or prefix in parts
            for prefix in FORBIDDEN_PREFIXES
        ):
            errors.append(f"forbidden sdist content: {relative}")
            continue
        filename = parts[-1]
        if filename in FORBIDDEN_NAMES or filename.endswith(FORBIDDEN_SUFFIXES):
            errors.append(f"forbidden sdist content: {relative}")

    if not pkg_info:
        errors.append("PKG-INFO not found")
    else:
        if "Name: nas-photosync" not in pkg_info:
            errors.append("PKG-INFO name is not nas-photosync")
        if "Requires-Python: >=3.12" not in pkg_info:
            errors.append("PKG-INFO Requires-Python is not >=3.12")
        if not re.search(
            r"^Version: " + re.escape(version) + r"$", pkg_info, re.MULTILINE
        ):
            errors.append(f"PKG-INFO version does not match {version}")
    return errors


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
    检查命令行给出的所有 sdist

    Args:
        argv: 参数列表；默认使用 ``sys.argv``

    Returns:
        0 表示全部通过，1 表示存在问题
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Check sdist contents")
    parser.add_argument("sdists", nargs="+", type=Path)
    args = parser.parse_args(argv)

    failed = False
    for sdist in args.sdists:
        errors = check_sdist(sdist)
        if errors:
            failed = True
            print(f"FAILED: {sdist}", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
        else:
            print(f"OK: {sdist}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
