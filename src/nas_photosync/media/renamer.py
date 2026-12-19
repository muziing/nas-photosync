"""
文件重命名模块

根据照片的拍摄时间生成新的文件名
"""

import logging
import posixpath
from datetime import datetime
from zoneinfo import ZoneInfo

from nas_photosync.core.filenames import MAX_FILENAME_BYTES, sanitize_filename

logger = logging.getLogger(__name__)

# 重命名后文件名中最多可能增加的前缀字节数：
# ``YYYYMMDD_HHMMSS_mmm_001_`` = 24 个 ASCII 字节。原文件名按此预算截断，
# 保证加上时间戳与冲突计数器后仍不超过常见文件系统 255 字节限制。
_RENAMED_PREFIX_RESERVE_BYTES = 24

# 照片目录布局
LAYOUT_FLAT = "flat"
LAYOUT_MONTHLY = "monthly"
VALID_LAYOUTS = frozenset({LAYOUT_FLAT, LAYOUT_MONTHLY})


class PhotoRenamer:
    """照片重命名器"""

    def __init__(
        self,
        timezone: str = "Asia/Shanghai",
        *,
        layout: str = LAYOUT_FLAT,
    ) -> None:
        """
        初始化重命名器

        Args:
            timezone: 时区名称，如 "Asia/Shanghai"、"UTC" 等
            layout: 目录布局，``flat`` 表示平铺，``monthly`` 表示按
                ``YYYY-MM`` 月份分目录；非法值回退 ``flat``
        """
        self._used_names: set[str] = set()
        self._timezone = ZoneInfo(timezone)
        self._layout = layout if layout in VALID_LAYOUTS else LAYOUT_FLAT
        if self._layout != layout:
            logger.warning("Unknown photo layout %r; falling back to flat", layout)
        logger.debug("Using time zone: %s, layout: %s", timezone, self._layout)

    def _resolve_datetime(self, photo_time: float | datetime) -> datetime:
        """
        把照片时间统一转换为带时区的 datetime

        Args:
            photo_time: Unix 时间戳或 datetime 对象

        Returns:
            带时区的 datetime；naive datetime 按配置时区解释
        """
        if isinstance(photo_time, datetime):
            dt = photo_time
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=self._timezone)
            return dt
        return datetime.fromtimestamp(photo_time, tz=self._timezone)

    def _directory_for_time(self, photo_time: float | datetime) -> str:
        """
        计算照片所属的月份目录

        Args:
            photo_time: 照片时间

        Returns:
            ``monthly`` 布局返回 ``YYYY-MM``；``flat`` 返回空字符串
        """
        if self._layout != LAYOUT_MONTHLY:
            return ""
        dt = self._resolve_datetime(photo_time)
        return f"{dt.year:04d}-{dt.month:02d}"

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

        原始文件名会经过统一的安全规范化：控制字符与路径分隔符直接拒绝，
        Windows 非法字符替换为 ``_``，保留名加前缀，超长部分按 UTF-8 字节
        截断并保留扩展名，保证最终文件名不超过 255 字节。

        Args:
            original_filename: 原始文件名
            photo_time: 照片时间，可以是Unix时间戳(float)或datetime对象
            counter: 计数器，用于处理同一毫秒的多张照片

        Returns:
            新文件名

        Raises:
            InvalidFilenameError: 原始文件名包含控制字符或路径分隔符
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

        # 防御性规范化原始文件名：拒绝控制字符与路径分隔符，替换 Windows
        # 非法字符并按字节截断，确保最终远端正/暂存路径可落盘且不携带注入字符。
        # 无论当前是否带计数器都预留最大前缀，保证同一原文件名在不同计数器下
        # 的规范化部分保持一致。
        prefix_bytes = max(
            _RENAMED_PREFIX_RESERVE_BYTES,
            len(timestamp_part.encode("utf-8")) + 1,
        )
        safe_original = sanitize_filename(
            original_filename,
            max_bytes=MAX_FILENAME_BYTES - prefix_bytes,
        )

        # 组合新文件名
        new_filename = f"{timestamp_part}_{safe_original}"

        return new_filename

    def generate_relative_path(
        self,
        original_filename: str,
        photo_time: float | datetime,
        counter: int = 0,
    ) -> str:
        """
        根据照片时间生成相对照片根目录的路径

        Args:
            original_filename: 原始文件名
            photo_time: 照片时间
            counter: 同一毫秒内多张照片的计数器

        Returns:
            ``flat`` 布局返回文件名；``monthly`` 布局返回
            ``YYYY-MM/文件名``；始终使用 POSIX 分隔符
        """
        new_filename = self.generate_new_filename(
            original_filename,
            photo_time,
            counter,
        )
        directory = self._directory_for_time(photo_time)
        if not directory:
            return new_filename
        return posixpath.join(directory, new_filename)

    def rename_photo(self, original_filename: str, photo_time: float | datetime) -> str:
        """
        重命名照片文件，确保相对路径唯一

        Args:
            original_filename: 原始文件名
            photo_time: 照片时间，可以是Unix时间戳(float)或datetime对象

        Returns:
            新的唯一相对路径；``monthly`` 布局包含 ``YYYY-MM/`` 前缀

        Raises:
            InvalidFilenameError: 原始文件名包含控制字符或路径分隔符
            ValueError: 同名计数器超过上限仍无法生成唯一名称
        """
        counter = 0

        while True:
            new_name = self.generate_relative_path(
                original_filename, photo_time, counter
            )

            # 检查是否已使用
            if new_name not in self._used_names:
                self._used_names.add(new_name)
                logger.debug("Renamed: %s -> %s", original_filename, new_name)
                return new_name

            counter += 1

            # 防止无限循环
            if counter > 999:
                raise ValueError(
                    f"Cannot generate a unique file name: {original_filename}"
                )

    def reset(self) -> None:
        """重置已使用文件名记录"""
        self._used_names.clear()


def original_filename(renamed: str) -> str:
    """从重命名后的文件名中提取原始文件名

    支持两种格式：

    - ``YYYYMMDD_HHMMSS_mmm_原名.JPG``
    - ``YYYYMMDD_HHMMSS_mmm_001_原名.JPG``（带冲突计数器）

    也兼容传入带目录的相对路径，例如 ``2026-12/...JPG``。
    """
    renamed = posixpath.basename(renamed)
    parts = renamed.split("_")
    if len(parts) < 4:
        return renamed

    # 前三段是日期、时间、毫秒
    remainder = parts[3:]
    if len(remainder) >= 2 and remainder[0].isdigit() and len(remainder[0]) == 3:
        remainder = remainder[1:]
    return "_".join(remainder)
