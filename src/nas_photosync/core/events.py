"""
账本事件模型

账本使用只追加的 JSONL 段文件保存事件。每个事件描述一个内容哈希的处理结果。
事件来自远端账本段，必须按不可信输入做严格 schema 校验，避免损坏或恶意
字段进入 SQLite 缓存、污染位置表或通过极大数值压制后续状态。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from nas_photosync.core.capture import (
    MAX_UTC_OFFSET_MINUTES,
    MIN_UTC_OFFSET_MINUTES,
    VALID_OFFSET_SOURCES,
    VALID_TIME_SOURCES,
    local_to_utc,
)

HASH_PATTERN = re.compile(r"[0-9a-f]{64}")

# 主机标识与账本路径组件的约束；与 core/filenames.py 的规则保持语义一致，
# 但 core 模块之间不互相导入，因此这里独立定义最小校验集合。
_HOST_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# 事件字段上限：防止超长字符串与超出 SQLite INTEGER 范围的数值。
MAX_REV = 1_000_000
MAX_EVENT_SIZE = (1 << 63) - 1
MAX_NAME_BYTES = 1024
MAX_COMPONENT_BYTES = 255
MAX_SRC_BYTES = 255
MAX_TIME_LENGTH = 64
MAX_NOTE_LENGTH = 512

# 账本 media kind：事件未提供该字段时按 photo 处理
KIND_PHOTO = "photo"
KIND_VIDEO = "video"
VALID_KINDS = frozenset({KIND_PHOTO, KIND_VIDEO})


class RevisionLimitError(ValueError):
    """账本事件 ``rev`` 已达到上限，无法继续递增"""


def utc_now_iso() -> str:
    """当前 UTC 时间的 ISO8601 字符串"""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


EVENT_UPLOADED = "uploaded"
EVENT_ADOPTED = "adopted"
EVENT_IGNORED = "ignored"
EVENT_FORGOTTEN = "forgotten"

VALID_EVENTS = {
    EVENT_UPLOADED,
    EVENT_ADOPTED,
    EVENT_IGNORED,
    EVENT_FORGOTTEN,
}

STATE_PROCESSED = "processed"
STATE_FORGOTTEN = "forgotten"


def _is_strict_int(value: object) -> bool:
    """判断是否为非 ``bool`` 的整数"""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_control_character(char: str) -> bool:
    """判断字符是否为控制字符、代理项或 Unicode 行分隔符"""
    code = ord(char)
    return (
        code < 0x20
        or 0x7F <= code <= 0x9F
        or 0xD800 <= code <= 0xDFFF
        or code in (0x2028, 0x2029)
    )


def _contains_control_character(text: str) -> bool:
    """判断字符串是否包含控制字符、代理项或行分隔符"""
    return any(_is_control_character(char) for char in text)


def _parse_iso(value: object, field: str, *, require_utc: bool = False) -> None:
    """
    校验 ISO8601 时间字符串

    Args:
        value: 待校验值
        field: 字段名，用于错误信息
        require_utc: 是否要求带零偏移时区（UTC）

    Raises:
        ValueError: 类型、长度、字符或时间格式不合法
    """
    if not isinstance(value, str):
        raise ValueError(f"Field {field} must be a string")
    if not value or len(value) > MAX_TIME_LENGTH or _contains_control_character(value):
        raise ValueError(f"Field {field} is invalid: {value!r}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Field {field} is not a valid ISO8601 time: {value}") from exc
    if require_utc and (parsed.tzinfo is None or parsed.utcoffset() != timedelta(0)):
        raise ValueError(f"Field {field} must be a UTC ISO8601 time: {value}")


def _parse_local_time(value: object, field: str = "captured_local") -> datetime:
    """
    校验本地 naive ISO8601 时间并返回解析结果

    只接受不带时区的 ISO 字符串，避免把本地墙上时间与绝对时刻混在一起。

    Args:
        value: 待校验值
        field: 字段名，用于错误信息

    Returns:
        解析后的 naive datetime

    Raises:
        ValueError: 类型、长度、字符或格式不合法
    """
    if not isinstance(value, str):
        raise ValueError(f"Field {field} must be a string")
    if not value or len(value) > MAX_TIME_LENGTH or _contains_control_character(value):
        raise ValueError(f"Field {field} is invalid: {value!r}")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"Field {field} is not a valid ISO8601 local time: {value}"
        ) from exc
    if parsed.tzinfo is not None:
        raise ValueError(f"Field {field} must not contain a timezone: {value}")
    return parsed


def _validate_offset_source(value: object) -> None:
    """校验 UTC 偏移来源枚举"""
    if not isinstance(value, str) or value not in VALID_OFFSET_SOURCES:
        raise ValueError(
            f"offset_source must be one of {sorted(VALID_OFFSET_SOURCES)}: {value!r}"
        )


def _validate_host(value: object) -> None:
    """校验事件主机标识"""
    if not isinstance(value, str):
        raise ValueError("host must be a string")
    if not value:
        raise ValueError("host must not be empty")
    if _HOST_PATTERN.fullmatch(value) is None or value in {".", ".."}:
        raise ValueError(f"Invalid host id: {value!r}")


def _validate_event_name(value: object) -> None:
    """
    校验事件 ``name`` 为规范相对 POSIX 路径

    拒绝绝对路径、空段、``.``/``..``、反斜杠、冒号（Windows ADS/盘符语义）、
    控制字符/代理项、超长组件与超长总路径，防止位置表被污染或出现越界路径。
    """
    if not isinstance(value, str):
        raise ValueError("name must be a string")
    if not value:
        raise ValueError("name must not be empty")
    if _contains_control_character(value):
        raise ValueError(f"name contains control character: {value!r}")
    if "\\" in value or ":" in value:
        raise ValueError(f"name contains forbidden character: {value!r}")
    if value.startswith("/") or value.endswith("/"):
        raise ValueError(f"name must be a relative POSIX path: {value!r}")
    if len(value.encode("utf-8")) > MAX_NAME_BYTES:
        raise ValueError(f"name exceeds {MAX_NAME_BYTES} UTF-8 bytes")
    parts = value.split("/")
    for part in parts:
        if part in {"", ".", ".."}:
            raise ValueError(f"name contains invalid path segment: {value!r}")
        if len(part.encode("utf-8")) > MAX_COMPONENT_BYTES:
            raise ValueError(
                f"name component exceeds {MAX_COMPONENT_BYTES} UTF-8 bytes"
            )


def _validate_src(value: object) -> None:
    """校验原始文件名 ``src`` 为安全 basename"""
    if not isinstance(value, str):
        raise ValueError("src must be a string")
    if not value:
        raise ValueError("src must not be empty")
    if _contains_control_character(value):
        raise ValueError(f"src contains control character: {value!r}")
    if "/" in value or "\\" in value or ":" in value:
        raise ValueError(f"src is not a valid basename: {value!r}")
    if value in {".", ".."}:
        raise ValueError(f"src is not a regular basename: {value!r}")
    if len(value.encode("utf-8")) > MAX_SRC_BYTES:
        raise ValueError(f"src exceeds {MAX_SRC_BYTES} UTF-8 bytes")


def _validate_note(value: object) -> None:
    """校验可选备注字段"""
    if not isinstance(value, str):
        raise ValueError("note must be a string")
    if len(value) > MAX_NOTE_LENGTH or _contains_control_character(value):
        raise ValueError("note is invalid or too long")


@dataclass(frozen=True)
class LedgerEvent:
    """账本事件

    Attributes:
        event: 事件类型，见 ``VALID_EVENTS``
        hash: 文件内容的 SHA-256（64 位小写 hex）
        rev: 该哈希的状态版本号
        host: 产生事件的主机 ID
        ts: 事件时间（UTC ISO8601）
        name: 相对照片根目录的 POSIX 相对路径；月度布局包含
            ``YYYY-MM/`` 前缀
        size: 文件大小
        src: 原始文件名
        captured_local: 用于展示和命名的本地 naive 时间
        captured_at_utc: 归一化后的 UTC 绝对拍摄时刻
        utc_offset_minutes: 本地时间相对 UTC 的偏移分钟数
        time_source: ``exif`` / ``container`` / ``mtime``
        offset_source: UTC 偏移来源
        kind: 媒体类型 ``photo`` / ``video``
        note: 备注
        v: schema 版本，当前只允许 ``2``
        algo: 哈希算法，当前只允许 ``sha256``
    """

    event: str
    hash: str
    rev: int
    host: str
    ts: str
    name: str | None = None
    size: int | None = None
    src: str | None = None
    captured_local: str | None = None
    captured_at_utc: str | None = None
    utc_offset_minutes: int | None = None
    time_source: str | None = None
    offset_source: str | None = None
    kind: str | None = None
    note: str | None = None
    v: int = 2
    algo: str = "sha256"

    def __post_init__(self) -> None:
        """构造时做严格字段类型、范围与一致性校验"""
        if not _is_strict_int(self.v):
            raise ValueError(f"Ledger version must be an integer: {self.v!r}")
        if self.v != 2:
            raise ValueError(f"Unsupported ledger version: {self.v}")
        if not isinstance(self.event, str) or self.event not in VALID_EVENTS:
            raise ValueError(f"Unknown event type: {self.event!r}")
        if not isinstance(self.hash, str) or HASH_PATTERN.fullmatch(self.hash) is None:
            raise ValueError(f"Invalid hash format: {self.hash!r}")
        if not isinstance(self.algo, str) or self.algo != "sha256":
            raise ValueError(f"Unsupported hash algorithm: {self.algo!r}")
        if not _is_strict_int(self.rev):
            raise ValueError(f"rev must be an integer: {self.rev!r}")
        if self.rev < 1:
            raise ValueError(f"rev must be >= 1: {self.rev}")
        if self.rev > MAX_REV:
            raise ValueError(f"rev exceeds maximum allowed value {MAX_REV}: {self.rev}")
        _validate_host(self.host)
        if not isinstance(self.ts, str):
            raise ValueError("ts must be a string")
        if not self.ts:
            raise ValueError("ts must not be empty")
        _parse_iso(self.ts, "ts", require_utc=True)

        if self.size is not None:
            if not _is_strict_int(self.size):
                raise ValueError(f"size must be an integer: {self.size!r}")
            if self.size < 0:
                raise ValueError(f"size must be >= 0: {self.size}")
            if self.size > MAX_EVENT_SIZE:
                raise ValueError(f"size exceeds maximum allowed value: {self.size}")

        if self.name is not None:
            _validate_event_name(self.name)
        if self.src is not None:
            _validate_src(self.src)
        captured_local: datetime | None = None
        if self.captured_local is not None:
            captured_local = _parse_local_time(self.captured_local)
        if self.captured_at_utc is not None:
            _parse_iso(self.captured_at_utc, "captured_at_utc", require_utc=True)
        if self.utc_offset_minutes is not None:
            if not _is_strict_int(self.utc_offset_minutes):
                raise ValueError(
                    f"utc_offset_minutes must be an integer: "
                    f"{self.utc_offset_minutes!r}"
                )
            if not (
                MIN_UTC_OFFSET_MINUTES
                <= self.utc_offset_minutes
                <= MAX_UTC_OFFSET_MINUTES
            ):
                raise ValueError(
                    f"utc_offset_minutes out of range: {self.utc_offset_minutes}"
                )
        if self.time_source is not None:
            if (
                not isinstance(self.time_source, str)
                or self.time_source not in VALID_TIME_SOURCES
            ):
                raise ValueError(
                    f"time_source must be one of {sorted(VALID_TIME_SOURCES)}: "
                    f"{self.time_source!r}"
                )
        if self.offset_source is not None:
            _validate_offset_source(self.offset_source)
        if (
            captured_local is not None
            and self.captured_at_utc is not None
            and self.utc_offset_minutes is not None
        ):
            parsed_utc = datetime.fromisoformat(
                self.captured_at_utc.replace("Z", "+00:00")
            )
            expected = local_to_utc(captured_local, self.utc_offset_minutes)
            if parsed_utc.astimezone(UTC) != expected:
                raise ValueError(
                    "captured_local, utc_offset_minutes and captured_at_utc "
                    "are inconsistent"
                )
        if self.kind is not None:
            if not isinstance(self.kind, str) or self.kind not in VALID_KINDS:
                raise ValueError(f"Unknown media kind: {self.kind!r}")
        if self.note is not None:
            _validate_note(self.note)

        if self.event in {EVENT_UPLOADED, EVENT_ADOPTED}:
            if not self.name:
                raise ValueError(f"{self.event} event must include name")
            if not self.captured_local:
                raise ValueError(f"{self.event} event must include captured_local")
            if not self.captured_at_utc:
                raise ValueError(f"{self.event} event must include captured_at_utc")
            if self.utc_offset_minutes is None:
                raise ValueError(f"{self.event} event must include utc_offset_minutes")
            if self.time_source not in VALID_TIME_SOURCES:
                raise ValueError(
                    f"{self.event} event time_source must be one of "
                    f"{sorted(VALID_TIME_SOURCES)}"
                )
            if self.offset_source not in VALID_OFFSET_SOURCES:
                raise ValueError(
                    f"{self.event} event must include a valid offset_source"
                )
        if self.event == EVENT_FORGOTTEN and self.name is not None:
            raise ValueError("forgotten event must not include name")

    @property
    def state(self) -> str:
        """事件对应的状态"""
        return STATE_FORGOTTEN if self.event == EVENT_FORGOTTEN else STATE_PROCESSED

    @property
    def media_kind(self) -> str:
        """媒体类型；事件未提供时缺省为 ``photo``"""
        return self.kind or KIND_PHOTO

    def to_dict(self) -> dict[str, Any]:
        """转换为可序列化字典（省略空字段）"""
        data: dict[str, Any] = {
            "v": self.v,
            "event": self.event,
            "hash": self.hash,
            "algo": self.algo,
            "rev": self.rev,
            "host": self.host,
            "ts": self.ts,
        }
        optional = {
            "name": self.name,
            "size": self.size,
            "src": self.src,
            "captured_local": self.captured_local,
            "captured_at_utc": self.captured_at_utc,
            "utc_offset_minutes": self.utc_offset_minutes,
            "time_source": self.time_source,
            "offset_source": self.offset_source,
            "kind": self.kind,
            "note": self.note,
        }
        for key, value in optional.items():
            if value is not None:
                data[key] = value
        return data

    def to_json(self) -> str:
        """序列化为单行 JSON"""
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LedgerEvent:
        """
        从字典构造事件

        不做字符串/整数强制转换：字段类型、长度与范围全部交给
        ``__post_init__`` 严格校验，避免恶意 JSON 通过隐式转换通过校验。

        Args:
            data: 反序列化后的 JSON 字典

        Returns:
            :class:`LedgerEvent`

        Raises:
            ValueError: 缺少必填字段或存在非法字段
        """
        if not isinstance(data, dict):
            raise ValueError("Ledger line must be a JSON object")
        missing = [
            key for key in ("event", "hash", "rev", "host", "ts") if key not in data
        ]
        if missing:
            raise ValueError("Missing required ledger field(s): " + ", ".join(missing))
        return cls(
            event=data["event"],
            hash=data["hash"],
            rev=data["rev"],
            host=data["host"],
            ts=data["ts"],
            name=data.get("name"),
            size=data.get("size"),
            src=data.get("src"),
            captured_local=data.get("captured_local"),
            captured_at_utc=data.get("captured_at_utc"),
            utc_offset_minutes=data.get("utc_offset_minutes"),
            time_source=data.get("time_source"),
            offset_source=data.get("offset_source"),
            kind=data.get("kind"),
            note=data.get("note"),
            v=data.get("v", 2),
            algo=data.get("algo", "sha256"),
        )

    @classmethod
    def from_json(cls, line: str) -> LedgerEvent:
        """从单行 JSON 构造事件"""
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError("Ledger line must be a JSON object")
        return cls.from_dict(data)
