"""
打包元数据与随包数据测试

这些测试不真正构建 wheel，只检查源码树中的发布契约：版本一致、入口点、
随包数据文件存在，以及 README 不包含 PyPI 上会失效的仓库相对链接。
"""

from __future__ import annotations

import re
import tomllib
from importlib import resources
from pathlib import Path

import nas_photosync

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict[str, object]:
    """读取并解析 pyproject.toml"""
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


class TestProjectMetadata:
    """pyproject.toml 中的发布契约"""

    def test_version_matches_package(self):
        """pyproject 与包内 __version__ 必须一致"""
        project = _pyproject()["project"]
        assert isinstance(project, dict)
        assert project["version"] == nas_photosync.__version__

    def test_console_script_is_declared(self):
        """console script 名称与目标保持稳定"""
        project = _pyproject()["project"]
        assert isinstance(project, dict)
        scripts = project["scripts"]
        assert scripts == {"nasphotosync": "nas_photosync:main"}

    def test_readme_points_to_absolute_urls(self):
        """根 README 会被 PyPI 渲染，链接不能依赖仓库相对路径"""
        for name in ("README.md", "README.en.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            relative_targets = re.findall(r"\]\((?!https?://|#)([^)]+)\)", text)
            assert relative_targets == [], name

    def test_license_and_typed_marker_are_declared(self):
        """许可证表达式与 typed 标记存在"""
        project = _pyproject()["project"]
        assert isinstance(project, dict)
        assert project["license"] == "GPL-3.0-or-later"
        assert "Typing :: Typed" in project["classifiers"]

    def test_sdist_excludes_local_process_documents(self):
        """sdist 的显式包含规则不能把本地过程文档打进源码包"""
        build = _pyproject()["tool"]
        assert isinstance(build, dict)
        uv_build = build["uv"]["build-backend"]
        assert isinstance(uv_build, dict)
        excluded = uv_build["source-exclude"]
        assert "docs/dev/archive/**" in excluded
        assert "docs/dev/progress.md" in excluded

    def test_root_bilingual_docs_are_included_in_sdist(self):
        """根贡献与安全文档的中英版本都要进入 sdist"""
        build = _pyproject()["tool"]
        assert isinstance(build, dict)
        uv_build = build["uv"]["build-backend"]
        assert isinstance(uv_build, dict)
        included = uv_build["source-include"]
        for name in (
            "CONTRIBUTING.md",
            "CONTRIBUTING.en.md",
            "SECURITY.md",
            "SECURITY.en.md",
        ):
            assert name in included


class TestPackagedData:
    """wheel 中必须存在的数据文件"""

    def test_chinese_catalog_is_packaged(self):
        """简体中文目录通过 importlib.resources 可读"""
        catalog = resources.files("nas_photosync").joinpath("locales", "zh-Hans.json")
        assert catalog.is_file()
        assert "显示程序版本并退出" in catalog.read_text(encoding="utf-8")

    def test_py_typed_marker_is_packaged(self):
        """py.typed 必须随包分发"""
        marker = resources.files("nas_photosync").joinpath("py.typed")
        assert marker.is_file()

    def test_udev_helper_source_is_packaged(self):
        """受保护 udev helper 的来源模块随 wheel 分发且带隔离 shebang"""
        source = resources.files("nas_photosync").joinpath("platforms", "mounting.py")
        assert source.is_file()
        text = source.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/python3 -I\n")

    def test_system_integration_templates_are_packaged(self):
        """udev/systemd 模板必须随 wheel 分发，供 system 命令读取"""
        root = resources.files("nas_photosync")
        for name in (
            "udev/99-nas-photosync.rules",
            "systemd/nas-photosync-trigger@.service",
            "systemd/nas-photosync-trigger@.service.d/50-automount.conf",
            "systemd/nas-photosync-reconcile.service",
            "systemd/nas-photosync-reconcile.timer",
            "systemd/nas-photosync-audit.service",
            "systemd/nas-photosync-audit.timer",
        ):
            assert root.joinpath(*name.split("/")).is_file()
