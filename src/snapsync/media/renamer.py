"""
文件重命名模块

根据照片的拍摄时间生成新的文件名
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


class PhotoRenamer:
    """照片重命名器"""

    def __init__(self, timezone: str = "Asia/Shanghai") -> None:
        """
        初始化重命名器

        Args:
            timezone: 时区名称，如 "Asia/Shanghai"、"UTC" 等
        """
        self._used_names: set[str] = set()
        self._timezone = ZoneInfo(timezone)
        logger.debug(f"使用时区: {timezone}")

    def generate_new_filename(
        self,
        original_filename: str,
        photo_time: float | datetime,
        counter: int = 0,
    ) -> str:
        """
        根据照片时间生成新文件名

        格式: YYYYMMDD_HHMMSS_mmm_原文件名
        例如: 20261112_231637_810_DSC_0001.JPG

        Args:
            original_filename: 原始文件名
            photo_time: 照片时间，可以是Unix时间戳(float)或datetime对象
            counter: 计数器，用于处理同一毫秒的多张照片

        Returns:
            新文件名
        """
        # 统一转换为datetime对象
        if isinstance(photo_time, datetime):
            dt = photo_time
            # 如果是naive datetime（无时区），假设它是配置的时区
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=self._timezone)
            # 提取毫秒部分（从微秒转换）
            milliseconds = dt.microsecond // 1000
        else:
            # float时间戳转换为指定时区的datetime
            dt = datetime.fromtimestamp(photo_time, tz=self._timezone)
            # 提取毫秒部分
            milliseconds = int((photo_time % 1) * 1000)

        # 生成时间戳部分
        timestamp_part = dt.strftime("%Y%m%d_%H%M%S") + f"_{milliseconds:03d}"

        # 如果有计数器，添加计数器
        if counter > 0:
            timestamp_part += f"_{counter:03d}"

        # 组合新文件名
        new_filename = f"{timestamp_part}_{original_filename}"

        return new_filename

    def rename_photo(self, original_filename: str, photo_time: float | datetime) -> str:
        """
        重命名照片文件，确保文件名唯一

        Args:
            original_filename: 原始文件名
            photo_time: 照片时间，可以是Unix时间戳(float)或datetime对象

        Returns:
            新的唯一文件名
        """
        counter = 0

        while True:
            new_filename = self.generate_new_filename(
                original_filename, photo_time, counter
            )

            # 检查是否已使用
            if new_filename not in self._used_names:
                self._used_names.add(new_filename)
                logger.debug(f"重命名: {original_filename} -> {new_filename}")
                return new_filename

            counter += 1

            # 防止无限循环
            if counter > 999:
                raise ValueError(f"无法生成唯一文件名: {original_filename}")

    def reset(self) -> None:
        """重置已使用文件名记录"""
        self._used_names.clear()


def original_filename(renamed: str) -> str:
    """从重命名后的文件名中提取原始文件名

    支持两种格式：

    - ``YYYYMMDD_HHMMSS_mmm_原名.JPG``
    - ``YYYYMMDD_HHMMSS_mmm_001_原名.JPG``（带冲突计数器）
    """
    parts = renamed.split("_")
    if len(parts) < 4:
        return renamed

    # 前三段是日期、时间、毫秒
    prefix = parts[:3]
    remainder = parts[3:]
    if len(remainder) >= 2 and remainder[0].isdigit() and len(remainder[0]) == 3:
        remainder = remainder[1:]
    if not prefix or not remainder:
        return renamed
    return "_".join(remainder)
