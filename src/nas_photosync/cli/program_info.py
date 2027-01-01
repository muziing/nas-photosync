"""
程序版本与许可证声明

集中维护 ``--version``、``--license`` 与帮助页脚使用的 SPDX 许可证标识、
版权声明和简短 GNU 风格法律提示；完整许可证文本仍以仓库 ``LICENSE`` 为准。
"""

from __future__ import annotations

from nas_photosync.core.version import __version__

# 机器可读许可证标识与官方/仓库许可证链接
LICENSE_ID = "GPL-3.0-or-later"
LICENSE_URL = "https://www.gnu.org/licenses/gpl-3.0.html"
LICENSE_FILE_URL = "https://github.com/muziing/nas-photosync/blob/master/LICENSE"

# 版权声明与免责声明采用英文规范措辞，不随界面语言翻译
COPYRIGHT_NOTICE = "Copyright (C) 2026-2027 Muzing"


def version_notice() -> str:
    """
    构造 ``--version`` 输出的简短 GNU 风格声明

    Returns:
        第一行为稳定的 ``nasphotosync <version>``，随后是版权、许可证与免责声明
    """
    return "\n".join(
        [
            f"nasphotosync {__version__}",
            COPYRIGHT_NOTICE,
            f"License: {LICENSE_ID} <{LICENSE_URL}>",
            "This is free software: you are free to change and redistribute it.",
            "There is NO WARRANTY, to the extent permitted by law. "
            "See LICENSE for details.",
        ]
    )


def license_notice() -> str:
    """
    构造 ``--license`` 输出的许可证摘要

    Returns:
        包含版权、SPDX 标识、GPL 标准简短声明与完整许可证链接的多行文本
    """
    return "\n".join(
        [
            f"nasphotosync {__version__}",
            COPYRIGHT_NOTICE,
            f"License: {LICENSE_ID} <{LICENSE_URL}>",
            "",
            "This program is free software: you can redistribute it and/or modify",
            "it under the terms of the GNU General Public License as published by",
            "the Free Software Foundation, either version 3 of the License, or",
            "(at your option) any later version.",
            "",
            "This program is distributed in the hope that it will be useful,",
            "but WITHOUT ANY WARRANTY; without even the implied warranty of",
            "MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the",
            "GNU General Public License for more details.",
            "",
            "You should have received a copy of the GNU General Public License",
            "along with this program. If not, see <https://www.gnu.org/licenses/>.",
            "",
            "Full license text:",
            LICENSE_FILE_URL,
        ]
    )
