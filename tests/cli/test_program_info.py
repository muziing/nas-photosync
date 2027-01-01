"""程序版本与许可证声明测试"""

from __future__ import annotations

from nas_photosync.cli.program_info import (
    COPYRIGHT_NOTICE,
    LICENSE_FILE_URL,
    LICENSE_ID,
    LICENSE_URL,
    license_notice,
    version_notice,
)
from nas_photosync.core.version import __version__


def test_version_notice_contains_legal_summary() -> None:
    """--version 文本包含稳定版本首行、版权、SPDX 标识与免责声明"""
    text = version_notice()
    first_line, *rest = text.splitlines()
    assert first_line == f"nasphotosync {__version__}"
    assert COPYRIGHT_NOTICE in rest
    assert f"License: {LICENSE_ID} <{LICENSE_URL}>" in rest
    assert any("NO WARRANTY" in line for line in rest)
    assert any("LICENSE" in line for line in rest)


def test_license_notice_contains_gpl_short_notice() -> None:
    """--license 文本包含 GPL 标准简短声明与完整许可证链接"""
    text = license_notice()
    assert text.splitlines()[0] == f"nasphotosync {__version__}"
    assert LICENSE_ID in text
    assert LICENSE_URL in text
    assert "GNU General Public License" in text
    assert "WITHOUT ANY WARRANTY" in text
    assert LICENSE_FILE_URL in text
    assert "https://www.gnu.org/licenses/" in text
