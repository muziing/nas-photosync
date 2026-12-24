"""包版本号一致性测试"""

from __future__ import annotations

import tomllib
from pathlib import Path

import nas_photosync
from nas_photosync.core.version import __version__


def test_version_matches_pyproject() -> None:
    """包内静态版本号与 pyproject 项目版本保持一致"""
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == project["project"]["version"]
    assert nas_photosync.__version__ == __version__
