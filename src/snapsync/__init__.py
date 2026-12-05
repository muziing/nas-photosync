"""
SnapSync - 相机SD卡照片自动同步到NAS的工具

自动检测SD卡插入，识别新增照片，上传到NAS并记录日志。
"""

__version__ = "0.1.0"
__author__ = "SnapSync Team"


def main() -> None:
    """主程序入口"""
    from snapsync.main import run

    run()
