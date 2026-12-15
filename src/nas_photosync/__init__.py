"""
NAS PhotoSync - 相机SD卡照片自动同步到NAS的工具

自动检测SD卡插入，识别新增照片，上传到NAS并记录账本。
"""

from nas_photosync.core.version import __version__ as __version__

__author__ = "NAS PhotoSync Team"


def main() -> None:
    """主程序入口"""
    from nas_photosync.cli import main as cli_main

    raise SystemExit(cli_main())
