#!/usr/bin/env python3
"""
检查 wheel 内容是否符合发布契约

用法::

    python devtools/release/check-wheel.py dist/nas_photosync-*.whl

只做静态 zip 检查，不安装 wheel；安装冒烟由 CI 或 ``docs/dev/release.md``
中的命令完成。
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"

# wheel 中必须存在的数据文件
REQUIRED_SUFFIXES = (
    "nas_photosync/py.typed",
    "nas_photosync/locales/zh-Hans.json",
    "nas_photosync/udev/99-nas-photosync.rules",
    "nas_photosync/systemd/nas-photosync-trigger@.service",
    "nas_photosync/systemd/nas-photosync-trigger@.service.d/50-automount.conf",
    "nas_photosync/systemd/nas-photosync-reconcile.service",
    "nas_photosync/systemd/nas-photosync-reconcile.timer",
    "nas_photosync/systemd/nas-photosync-audit.service",
    "nas_photosync/systemd/nas-photosync-audit.timer",
    ".dist-info/entry_points.txt",
    ".dist-info/METADATA",
)

# wheel 中不得出现的仓库内容
FORBIDDEN_PREFIXES = (
    "tests/",
    "docs/",
    "scripts/",
    "docker/",
    ".local-notes/",
    "htmlcov/",
)


def project_version() -> str:
    """
    读取项目版本

    Returns:
        ``pyproject.toml`` 中的版本号
    """
    with PYPROJECT.open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def check_wheel(path: Path) -> list[str]:
    """
    检查单个 wheel

    Args:
        path: wheel 路径

    Returns:
        错误消息列表；空列表表示通过
    """
    errors: list[str] = []
    version = project_version()
    expected_prefix = f"nas_photosync-{version}.dist-info/"
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()

    for suffix in REQUIRED_SUFFIXES:
        if suffix.startswith(".dist-info/"):
            if not any(
                name.startswith(expected_prefix)
                and name.endswith(suffix.removeprefix(".dist-info/"))
                for name in names
            ):
                errors.append(f"missing dist-info file: {suffix}")
            continue
        if suffix not in names:
            errors.append(f"missing wheel file: {suffix}")

    for name in names:
        if any(
            name.startswith(prefix) or f"/{prefix}" in name
            for prefix in FORBIDDEN_PREFIXES
        ):
            errors.append(f"forbidden wheel content: {name}")

    metadata = next(
        (
            name
            for name in names
            if name.startswith(expected_prefix) and name.endswith("METADATA")
        ),
        None,
    )
    if metadata is None:
        errors.append(f"metadata not found for version {version}")
    else:
        with zipfile.ZipFile(path) as archive:
            text = archive.read(metadata).decode("utf-8")
        if "Name: nas-photosync" not in text:
            errors.append("metadata name is not nas-photosync")
        if "Requires-Python: >=3.12" not in text:
            errors.append("metadata Requires-Python is not >=3.12")
        if not re.search(r"^Version: " + re.escape(version) + r"$", text, re.MULTILINE):
            errors.append(f"metadata version does not match {version}")
        for extra, dependency in (
            ("webdav", "httpx"),
            ("timezone", "timezonefinder"),
        ):
            if not re.search(
                rf"^Provides-Extra:\s*{extra}\s*$",
                text,
                re.MULTILINE | re.IGNORECASE,
            ):
                errors.append(f"metadata missing Provides-Extra: {extra}")
            extra_requirement = re.compile(
                rf"^Requires-Dist:.*\b{dependency}\b.*;\s*extra\s*==\s*"
                rf"['\"]{extra}['\"]\s*$",
                re.MULTILINE | re.IGNORECASE,
            )
            if extra_requirement.search(text) is None:
                errors.append(
                    f"metadata missing {extra} extra {dependency} requirement"
                )
        for line in text.splitlines():
            if not line.lower().startswith("requires-dist:"):
                continue
            requirement = line.split(":", 1)[1].strip()
            name = re.split(r"[\s<>=!~;\[]", requirement, maxsplit=1)[0].lower()
            for extra, dependency in (
                ("webdav", "httpx"),
                ("timezone", "timezonefinder"),
            ):
                if name == dependency and not re.search(
                    rf";\s*extra\s*==\s*['\"]{extra}['\"]\s*$",
                    requirement,
                    re.IGNORECASE,
                ):
                    errors.append(
                        f"metadata {dependency} must only be required by {extra} extra"
                    )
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
    检查命令行给出的所有 wheel

    Args:
        argv: 参数列表；默认使用 ``sys.argv``

    Returns:
        0 表示全部通过，1 表示存在问题
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Check wheel contents")
    parser.add_argument("wheels", nargs="+", type=Path)
    args = parser.parse_args(argv)

    failed = False
    for wheel in args.wheels:
        errors = check_wheel(wheel)
        if errors:
            failed = True
            print(f"FAILED: {wheel}", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
        else:
            print(f"OK: {wheel}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
