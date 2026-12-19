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

HASH_PATTERN = re.compile(r"[0-9a-f]{64}")

# 主机标识与账本路径组件的约束；与 core/filenames.py 的规则保持语义一致，
# 但 core 模块之间不互相导入，因此这里独立定义最小校验集合。
_HOST_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TZ_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)*$")

# 事件字段上限：防止超长字符串与超出 SQLite INTEGER 范围的数值。
MAX_REV = 1_000_000
MAX_EVENT_SIZE = (1 << 63) - 1
MAX_NAME_BYTES = 1024
MAX_COMPONENT_BYTES = 255
MAX_SRC_BYTES = 255
MAX_TZ_LENGTH = 64
MAX_TIME_LENGTH = 64
MAX_NOTE_LENGTH = 512

# 账本 media kind：旧事件没有该字段时按 photo 处理
KIND_PHOTO = "photo"
KIND_VIDEO = "video"
VALID_KINDS = frozenset({KIND_PHOTO, KIND_VIDEO})

# 允许的时间来源；container 表示 MP4/MOV 等容器的创建时间
VALID_TIME_SOURCES = frozenset({"exif", "container", "mtime"})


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


def _validate_exif_time(value: object) -> None:
    """
    校验来源拍摄时间字段

    新旧账本中该字段可能是 naive ISO（``2026-12-01T17:12:30``）或相机
    EXIF 风格（``2026:12:01 17:12:30``）；两者都接受，其余拒绝。

    Args:
        value: 待校验值

    Raises:
        ValueError: 类型、长度、字符或格式不合法
    """
    if not isinstance(value, str):
        raise ValueError("Field exif_time must be a string")
    if not value or len(value) > MAX_TIME_LENGTH or _contains_control_character(value):
        raise ValueError(f"Field exif_time is invalid: {value!r}")
    try:
        datetime.fromisoformat(value)
        return
    except ValueError:
        pass
    for pattern in ("%Y:%m:%d %H:%M:%S", "%Y:%m:%d %H:%M:%S.%f"):
        try:
            datetime.strptime(value, pattern)
            return
        except ValueError:
            continue
    raise ValueError(f"Field exif_time is not a valid ISO/EXIF time: {value}")


def _validate_timezone(value: object) -> None:
    """校验 IANA 时区名称的类型、长度与基本格式"""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_TZ_LENGTH
        or _contains_control_character(value)
        or _TZ_PATTERN.fullmatch(value) is None
    ):
        raise ValueError(f"Invalid timezone: {value!r}")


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
        exif_time: 原始 EXIF 本地时间（naive ISO 或 EXIF 风格）
        tz: 解析出的 IANA 时区
        taken_at: 归一化后的 UTC 时间
        time_source: ``exif`` / ``container`` / ``mtime``
        kind: ``photo`` 或 ``video``；缺省时旧事件按 ``photo`` 读取
        note: 备注
        v: schema 版本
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
    exif_time: str | None = None
    tz: str | None = None
    taken_at: str | None = None
    time_source: str | None = None
    kind: str | None = None
    note: str | None = None
    v: int = 1
    algo: str = "sha256"

    def __post_init__(self) -> None:
        """构造时做严格字段类型、范围与一致性校验"""
        if not _is_strict_int(self.v):
            raise ValueError(f"Ledger version must be an integer: {self.v!r}")
        if self.v != 1:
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
        if self.exif_time is not None:
            _validate_exif_time(self.exif_time)
        if self.tz is not None:
            _validate_timezone(self.tz)
        if self.taken_at is not None:
            _parse_iso(self.taken_at, "taken_at", require_utc=True)
        if self.time_source is not None:
            if (
                not isinstance(self.time_source, str)
                or self.time_source not in VALID_TIME_SOURCES
            ):
                raise ValueError(
                    f"time_source must be one of {sorted(VALID_TIME_SOURCES)}: "
                    f"{self.time_source!r}"
                )
        if self.kind is not None:
            if not isinstance(self.kind, str) or self.kind not in VALID_KINDS:
                raise ValueError(f"Unknown media kind: {self.kind!r}")
        if self.note is not None:
            _validate_note(self.note)

        if self.event in {EVENT_UPLOADED, EVENT_ADOPTED}:
            if not self.name:
                raise ValueError(f"{self.event} event must include name")
            if not self.tz:
                raise ValueError(f"{self.event} event must include tz")
            if not self.taken_at:
                raise ValueError(f"{self.event} event must include taken_at")
            if self.time_source not in VALID_TIME_SOURCES:
                raise ValueError(
                    f"{self.event} event time_source must be one of "
                    f"{sorted(VALID_TIME_SOURCES)}"
                )
        if self.event == EVENT_FORGOTTEN and self.name is not None:
            raise ValueError("forgotten event must not include name")

    @property
    def state(self) -> str:
        """事件对应的状态"""
        return STATE_FORGOTTEN if self.event == EVENT_FORGOTTEN else STATE_PROCESSED

    @property
    def media_kind(self) -> str:
        """媒体类型；旧事件缺省为 ``photo``"""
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
            "exif_time": self.exif_time,
            "tz": self.tz,
            "taken_at": self.taken_at,
            "time_source": self.time_source,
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
            exif_time=data.get("exif_time"),
            tz=data.get("tz"),
            taken_at=data.get("taken_at"),
            time_source=data.get("time_source"),
            kind=data.get("kind"),
            note=data.get("note"),
            v=data.get("v", 1),
            algo=data.get("algo", "sha256"),
        )

    @classmethod
    def from_json(cls, line: str) -> LedgerEvent:
        """从单行 JSON 构造事件"""
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError("Ledger line must be a JSON object")
        return cls.from_dict(data)
