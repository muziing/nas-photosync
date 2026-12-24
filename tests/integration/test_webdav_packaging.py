"""
可选依赖打包与基础安装导入检查

验证 pyproject 的 ``webdav`` / ``timezone`` extra、wheel metadata 校验以及
未安装 httpx 时导入包不会失败。devtools 不随 sdist 分发，相关检查在 sdist
环境跳过。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = PROJECT_ROOT / "pyproject.toml"
CHECK_WHEEL = PROJECT_ROOT / "devtools" / "release" / "check-wheel.py"


def _load_check_wheel_module():
    """按路径加载 devtools/release/check-wheel.py 模块"""
    spec = importlib.util.spec_from_file_location("check_wheel", CHECK_WHEEL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_fake_wheel(
    tmp_path: Path,
    *,
    version: str,
    required_suffixes: tuple[str, ...],
    metadata: str,
) -> Path:
    """构造只满足 check-wheel 文件清单的最小 wheel"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    wheel_path = tmp_path / "nas_photosync-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w") as archive:
        for suffix in required_suffixes:
            if suffix.startswith(".dist-info/"):
                name = (
                    f"nas_photosync-{version}.dist-info/"
                    f"{suffix.removeprefix('.dist-info/')}"
                )
            else:
                name = suffix
            payload = metadata.encode("utf-8") if name.endswith("METADATA") else b""
            archive.writestr(name, payload)
    return wheel_path


def test_pyproject_declares_optional_extras() -> None:
    """httpx 与 timezonefinder 仅存在于对应 extra 与 dev 组"""
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project = data["project"]
    base_dependencies = project["dependencies"]
    assert all("httpx" not in item for item in base_dependencies)
    assert all("timezonefinder" not in item for item in base_dependencies)
    assert all("watchdog" not in item for item in base_dependencies)
    assert project["optional-dependencies"]["webdav"] == ["httpx>=0.29,<1"]
    assert project["optional-dependencies"]["timezone"] == ["timezonefinder>=9.0.0,<10"]
    assert all(
        "watchdog" not in item
        for deps in project["optional-dependencies"].values()
        for item in deps
    )
    dev_dependencies = data["dependency-groups"]["dev"]
    assert any(item.startswith("httpx>=0.29") for item in dev_dependencies)
    assert any(item.startswith("timezonefinder>=9.0") for item in dev_dependencies)


@pytest.mark.skipif(not CHECK_WHEEL.is_file(), reason="devtools 不随 sdist 分发")
def test_check_wheel_requires_optional_extra_metadata(tmp_path: Path) -> None:
    """check-wheel 必须检查 webdav / timezone extra 与基础依赖隔离"""
    module = _load_check_wheel_module()
    version = module.project_version()
    metadata = (
        "Metadata-Version: 2.4\n"
        "Name: nas-photosync\n"
        f"Version: {version}\n"
        "Requires-Python: >=3.12\n"
        "Requires-Dist: pyyaml>=6.0\n"
        "Requires-Dist: httpx>=0.29,<1 ; extra == 'webdav'\n"
        "Requires-Dist: timezonefinder>=9.0.0,<10 ; extra == 'timezone'\n"
        "Provides-Extra: webdav\n"
        "Provides-Extra: timezone\n"
    )
    valid = _make_fake_wheel(
        tmp_path,
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata,
    )
    assert module.check_wheel(valid) == []

    missing_extra = _make_fake_wheel(
        tmp_path / "missing-extra",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace("Provides-Extra: webdav\n", ""),
    )
    assert "metadata missing Provides-Extra: webdav" in module.check_wheel(
        missing_extra
    )

    missing_requirement = _make_fake_wheel(
        tmp_path / "missing-req",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace(
            "Requires-Dist: httpx>=0.29,<1 ; extra == 'webdav'\n", ""
        ),
    )
    assert "metadata missing webdav extra httpx requirement" in module.check_wheel(
        missing_requirement
    )

    base_httpx = _make_fake_wheel(
        tmp_path / "base-httpx",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace(
            "Requires-Dist: pyyaml>=6.0\n",
            "Requires-Dist: pyyaml>=6.0\nRequires-Dist: httpx>=0.29\n",
        ),
    )
    assert "metadata httpx must only be required by webdav extra" in module.check_wheel(
        base_httpx
    )

    missing_tz_extra = _make_fake_wheel(
        tmp_path / "missing-tz-extra",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace("Provides-Extra: timezone\n", ""),
    )
    assert "metadata missing Provides-Extra: timezone" in module.check_wheel(
        missing_tz_extra
    )

    missing_tz_requirement = _make_fake_wheel(
        tmp_path / "missing-tz-req",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace(
            "Requires-Dist: timezonefinder>=9.0.0,<10 ; extra == 'timezone'\n",
            "",
        ),
    )
    assert (
        "metadata missing timezone extra timezonefinder requirement"
        in module.check_wheel(missing_tz_requirement)
    )

    base_timezonefinder = _make_fake_wheel(
        tmp_path / "base-timezonefinder",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace(
            "Requires-Dist: pyyaml>=6.0\n",
            "Requires-Dist: pyyaml>=6.0\nRequires-Dist: timezonefinder>=9.0\n",
        ),
    )
    assert (
        "metadata timezonefinder must only be required by timezone extra"
        in module.check_wheel(base_timezonefinder)
    )

    wrong_extra = _make_fake_wheel(
        tmp_path / "wrong-extra",
        version=version,
        required_suffixes=module.REQUIRED_SUFFIXES,
        metadata=metadata.replace(
            "Requires-Dist: timezonefinder>=9.0.0,<10 ; extra == 'timezone'",
            "Requires-Dist: timezonefinder>=9.0.0,<10 ; extra == 'webdav'",
        ),
    )
    errors = module.check_wheel(wrong_extra)
    assert "metadata missing timezone extra timezonefinder requirement" in errors
    assert "metadata timezonefinder must only be required by timezone extra" in errors


def test_import_package_without_httpx_installed() -> None:
    """阻断 httpx 导入时，导入 CLI 与 webdav 模块仍应成功"""
    code = (
        "import sys\n"
        "sys.modules['httpx'] = None\n"
        "import nas_photosync.cli\n"
        "from nas_photosync.target.webdav import httpx_available\n"
        "print(httpx_available())\n"
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"
