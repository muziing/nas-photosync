"""
拍摄时间偏移解析

把文件提供的本地时间或绝对时刻，结合显式 EXIF 偏移、GPS 时钟差、可选的
Timezone Finder、同相机会话继承和配置默认时区，统一解析为
:class:`~nas_photosync.core.capture.ResolvedCapture`。

本模块只在确实需要按 GPS 坐标推断时才延迟导入可选依赖 ``timezonefinder``；
未安装时继续使用其余偏移来源，不把 IANA 时区名写入账本。
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from nas_photosync.core.capture import (
    MAX_UTC_OFFSET_MINUTES,
    MIN_UTC_OFFSET_MINUTES,
    OFFSET_SOURCE_DEFAULT,
    OFFSET_SOURCE_EXIF,
    OFFSET_SOURCE_GPS,
    OFFSET_SOURCE_SESSION,
    OFFSET_SOURCE_TIMEZONEFINDER,
    TIME_SOURCE_MTIME,
    CaptureCandidate,
    ResolvedCapture,
    local_to_utc,
    utc_to_local,
)

logger = logging.getLogger(__name__)

# 可选时区扩展的安装提示
TIMEZONE_EXTRA_INSTALL_HINT = "pip install 'nas-photosync[timezone]'"

# 同一相机相邻照片继承偏移的最大时间间隔（小时）
DEFAULT_SESSION_GAP_HOURS = 12.0

# GPS 时钟差允许的秒级舍入误差
GPS_CLOCK_TOLERANCE_SECONDS = 2.0


def load_timezonefinder() -> Any | None:
    """
    延迟加载可选的 Timezone Finder 模块

    Returns:
        ``timezonefinder`` 模块；未安装时返回 ``None``
    """
    try:
        return importlib.import_module("timezonefinder")
    except ImportError:
        return None


def timezonefinder_available() -> bool:
    """
    检查可选 Timezone Finder 是否可导入

    Returns:
        ``True`` 表示可用
    """
    return load_timezonefinder() is not None


@dataclass
class _PendingOffset:
    """批量解析过程中尚未最终确定偏移的媒体条目"""

    index: int
    candidate: CaptureCandidate
    base_local: datetime | None
    base_utc: datetime | None
    reference: datetime
    offset_minutes: int | None = None
    offset_source: str | None = None


class CaptureTimeResolver:
    """把媒体时间候选解析为本地时间、UTC 偏移与绝对时刻"""

    def __init__(
        self,
        default_timezone: str = "Asia/Shanghai",
        *,
        session_gap_hours: float = DEFAULT_SESSION_GAP_HOURS,
    ) -> None:
        """
        初始化解析器

        Args:
            default_timezone: 无其他偏移来源时使用的 IANA 默认时区
            session_gap_hours: 同相机会话继承偏移的最大时间间隔
        """
        self._default_timezone_name = default_timezone
        self._default_zone = ZoneInfo(default_timezone)
        self._session_gap = timedelta(hours=session_gap_hours)
        self._finder: Any | None = None
        self._finder_checked = False

    @property
    def default_timezone(self) -> str:
        """配置的默认 IANA 时区名，仅作为推断策略，不写入账本"""
        return self._default_timezone_name

    def _get_finder(self) -> Any | None:
        """延迟创建 Timezone Finder 实例；未安装时返回 ``None``"""
        if self._finder_checked:
            return self._finder
        self._finder_checked = True
        module = load_timezonefinder()
        if module is None:
            logger.debug(
                "Optional timezonefinder extra is not installed; using fallback "
                "offset sources"
            )
            return None
        try:
            self._finder = module.TimezoneFinder()
        except Exception as exc:  # noqa: BLE001 - 可选依赖异常不能阻断同步
            logger.warning(
                "Failed to initialise optional TimezoneFinder (%s); using fallback",
                type(exc).__name__,
            )
            self._finder = None
        return self._finder

    def _zone_from_gps(self, latitude: float, longitude: float) -> str | None:
        """
        使用可选 Timezone Finder 根据坐标查询 IANA 区域

        Args:
            latitude: 纬度
            longitude: 经度

        Returns:
            区域名；扩展缺失、查询失败或海洋返回 ``None``
        """
        finder = self._get_finder()
        if finder is None:
            return None
        try:
            zone = finder.timezone_at(lat=latitude, lng=longitude)
        except Exception as exc:  # noqa: BLE001 - 第三方异常不能泄露坐标
            logger.warning(
                "GPS time zone lookup failed (%s); using fallback offset source",
                type(exc).__name__,
            )
            return None
        if zone:
            logger.debug("GPS time zone inferred: %s", zone)
        return str(zone) if zone else None

    @staticmethod
    def _offset_for_local(local: datetime, zone: ZoneInfo) -> int:
        """
        计算某本地时间在指定 IANA 区域的 UTC 偏移

        Args:
            local: 本地 naive 时间
            zone: 目标 IANA 区域

        Returns:
            偏移分钟数
        """
        offset = local.replace(tzinfo=zone).utcoffset()
        if offset is None:  # pragma: no cover - ZoneInfo 总返回有效偏移
            return 0
        return int(offset.total_seconds() // 60)

    @staticmethod
    def _offset_for_utc(moment: datetime, zone: ZoneInfo) -> int:
        """
        计算某 UTC 时刻在指定 IANA 区域的 UTC 偏移

        Args:
            moment: 带时区时间
            zone: 目标 IANA 区域

        Returns:
            偏移分钟数
        """
        offset = moment.astimezone(zone).utcoffset()
        if offset is None:  # pragma: no cover - ZoneInfo 总返回有效偏移
            return 0
        return int(offset.total_seconds() // 60)

    @staticmethod
    def _gps_clock_offset(local: datetime, gps_datetime: datetime | None) -> int | None:
        """
        用 GPS UTC 时间与本地拍摄时间之差推导偏移

        Args:
            local: 本地 naive 拍摄时间
            gps_datetime: GPS UTC 时间

        Returns:
            合法且与整分钟误差不超过容差的偏移；否则返回 ``None``
        """
        if gps_datetime is None:
            return None
        gps_naive = gps_datetime.astimezone(UTC).replace(tzinfo=None)
        seconds = (local - gps_naive).total_seconds()
        minutes = round(seconds / 60)
        if abs(seconds - minutes * 60) > GPS_CLOCK_TOLERANCE_SECONDS:
            return None
        if not MIN_UTC_OFFSET_MINUTES <= minutes <= MAX_UTC_OFFSET_MINUTES:
            return None
        return int(minutes)

    def _default_offset(
        self,
        local: datetime | None,
        utc: datetime | None,
    ) -> int:
        """按配置默认时区计算本地或绝对时刻对应的偏移"""
        if local is not None:
            return self._offset_for_local(local, self._default_zone)
        assert utc is not None
        return self._offset_for_utc(utc, self._default_zone)

    def _timezonefinder_offset(
        self,
        candidate: CaptureCandidate,
        local: datetime | None,
        utc: datetime | None,
    ) -> int | None:
        """用可选 Timezone Finder 查询区域并换算为该时刻偏移"""
        if candidate.gps_latitude is None or candidate.gps_longitude is None:
            return None
        zone_name = self._zone_from_gps(
            candidate.gps_latitude,
            candidate.gps_longitude,
        )
        if zone_name is None:
            return None
        try:
            zone = ZoneInfo(zone_name)
        except Exception as exc:  # noqa: BLE001 - 第三方区域名异常时回退
            logger.warning(
                "Unrecognised time zone %r from optional lookup (%s)",
                zone_name,
                type(exc).__name__,
            )
            return None
        if local is not None:
            return self._offset_for_local(local, zone)
        assert utc is not None
        return self._offset_for_utc(utc, zone)

    @staticmethod
    def _initial_times(
        candidate: CaptureCandidate,
    ) -> tuple[datetime | None, datetime | None, datetime]:
        """
        归一化候选条目的基础本地时间、UTC 时间与比较基准

        Args:
            candidate: 时间候选

        Returns:
            ``(本地时间或 None, UTC 时间或 None, 会话比较用 naive 时间)``
        """
        if candidate.local is not None:
            return candidate.local, None, candidate.local
        if candidate.utc is not None:
            utc = candidate.utc.astimezone(UTC)
            return None, utc, utc.replace(tzinfo=None)
        utc = datetime.fromtimestamp(candidate.modification_time, tz=UTC)
        return None, utc, utc.replace(tzinfo=None)

    def _direct_offset(
        self,
        candidate: CaptureCandidate,
        local: datetime | None,
        utc: datetime | None,
    ) -> tuple[int, str] | None:
        """
        依次使用显式标签、GPS 时钟差与可选时区库解析偏移

        Args:
            candidate: 时间候选
            local: 本地时间或 ``None``
            utc: UTC 时间或 ``None``

        Returns:
            ``(偏移分钟数, 来源)``；没有直接来源时返回 ``None``
        """
        if local is not None and candidate.explicit_offset_minutes is not None:
            return candidate.explicit_offset_minutes, OFFSET_SOURCE_EXIF
        if local is not None:
            gps_offset = self._gps_clock_offset(local, candidate.gps_datetime)
            if gps_offset is not None:
                return gps_offset, OFFSET_SOURCE_GPS
        inferred = self._timezonefinder_offset(candidate, local, utc)
        if inferred is not None:
            return inferred, OFFSET_SOURCE_TIMEZONEFINDER
        return None

    def _resolve_pending(self, item: _PendingOffset) -> ResolvedCapture:
        """把已确定偏移的挂起条目转换为最终解析结果"""
        assert item.offset_minutes is not None and item.offset_source is not None
        if item.base_local is not None:
            local = item.base_local
            utc = local_to_utc(local, item.offset_minutes)
        else:
            assert item.base_utc is not None
            utc = item.base_utc.astimezone(UTC)
            local = utc_to_local(utc, item.offset_minutes)
        return ResolvedCapture(
            captured_local=local,
            captured_at_utc=utc,
            utc_offset_minutes=item.offset_minutes,
            time_source=item.candidate.time_source,
            offset_source=item.offset_source,
        )

    @staticmethod
    def _session_key(item: _PendingOffset) -> str | None:
        """返回可用于会话继承的相机键；mtime 或缺少相机标识时不参与推断"""
        if item.candidate.time_source == TIME_SOURCE_MTIME:
            return None
        return item.candidate.camera_key or None

    def _propagate_session_offsets(self, pending: list[_PendingOffset]) -> None:
        """
        在尚未确定偏移的同相机会话条目之间传播最近的可靠偏移

        对每个相机分组按时间排序，先向后传播再向前传播；只有时间间隔不
        超过配置窗口时继承，并统一标记为 ``session`` 来源。没有相机标识
        的条目（例如视频容器时间）不属于「同相机」会话，既不继承也不作为
        其他照片的锚点，避免跨设备或重新解释视频的绝对 UTC 时刻。

        Args:
            pending: 已完成直接来源解析的挂起条目列表
        """
        groups: dict[str, list[_PendingOffset]] = {}
        for item in pending:
            key = self._session_key(item)
            if key is not None:
                groups.setdefault(key, []).append(item)

        for items in groups.values():
            items.sort(key=lambda entry: entry.reference)
            # 向后传播：较早的可靠锚点影响后续未解析照片
            anchor: _PendingOffset | None = None
            for item in items:
                if item.offset_minutes is not None:
                    anchor = item
                    continue
                if anchor is None:
                    continue
                if item.reference - anchor.reference <= self._session_gap:
                    item.offset_minutes = anchor.offset_minutes
                    item.offset_source = OFFSET_SOURCE_SESSION
            # 向前反向传播：较晚的可靠锚点回填更早的未解析照片
            anchor = None
            for item in reversed(items):
                if item.offset_minutes is not None:
                    anchor = item
                    continue
                if anchor is None:
                    continue
                if anchor.reference - item.reference <= self._session_gap:
                    item.offset_minutes = anchor.offset_minutes
                    item.offset_source = OFFSET_SOURCE_SESSION

    def resolve_batch(
        self,
        candidates: Sequence[CaptureCandidate],
    ) -> list[ResolvedCapture]:
        """
        批量解析媒体拍摄时间偏移

        顺序为显式 EXIF 偏移、GPS 时钟差、可选 Timezone Finder、同相机
        会话继承、配置默认时区。返回顺序与输入一致。

        Args:
            candidates: 时间候选序列

        Returns:
            :class:`ResolvedCapture` 列表
        """
        pending: list[_PendingOffset] = []
        for index, candidate in enumerate(candidates):
            local, utc, reference = self._initial_times(candidate)
            item = _PendingOffset(
                index=index,
                candidate=candidate,
                base_local=local,
                base_utc=utc,
                reference=reference,
            )
            direct = self._direct_offset(candidate, local, utc)
            if direct is not None:
                item.offset_minutes, item.offset_source = direct
            pending.append(item)

        self._propagate_session_offsets(pending)

        for item in pending:
            if item.offset_minutes is None:
                item.offset_minutes = self._default_offset(
                    item.base_local,
                    item.base_utc,
                )
                item.offset_source = OFFSET_SOURCE_DEFAULT

        resolved = [self._resolve_pending(item) for item in pending]
        distribution: dict[int, int] = {}
        for result in resolved:
            distribution[result.utc_offset_minutes] = (
                distribution.get(result.utc_offset_minutes, 0) + 1
            )
        logger.info("UTC offset distribution (minutes): %s", distribution)
        return resolved

    def resolve(self, candidate: CaptureCandidate) -> ResolvedCapture:
        """
        解析单个媒体时间候选

        Args:
            candidate: 时间候选

        Returns:
            :class:`ResolvedCapture`
        """
        return self.resolve_batch([candidate])[0]
