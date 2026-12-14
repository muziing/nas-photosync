"""
账本事件模型

账本使用只追加的 JSONL 段文件保存事件。每个事件描述一个内容哈希的处理结果。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")

# 账本 media kind：旧事件没有该字段时按 photo 处理
KIND_PHOTO = "photo"
KIND_VIDEO = "video"
VALID_KINDS = frozenset({KIND_PHOTO, KIND_VIDEO})

# 允许的时间来源；container 表示 MP4/MOV 等容器的创建时间
VALID_TIME_SOURCES = frozenset({"exif", "container", "mtime"})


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


def _parse_iso(value: str, field: str) -> None:
    """校验 ISO8601 时间字符串"""
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Field {field} is not a valid ISO8601 time: {value}") from exc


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
        exif_time: 原始 EXIF 本地时间（naive ISO）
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
        """构造时做基本校验"""
        if self.v != 1:
            raise ValueError(f"Unsupported ledger version: {self.v}")
        if self.event not in VALID_EVENTS:
            raise ValueError(f"Unknown event type: {self.event}")
        if not HASH_PATTERN.match(self.hash):
            raise ValueError(f"Invalid hash format: {self.hash}")
        if self.algo != "sha256":
            raise ValueError(f"Unsupported hash algorithm: {self.algo}")
        if self.rev < 1:
            raise ValueError(f"rev must be >= 1: {self.rev}")
        if not self.host:
            raise ValueError("host must not be empty")
        if not self.ts:
            raise ValueError("ts must not be empty")
        _parse_iso(self.ts, "ts")

        if self.kind is not None and self.kind not in VALID_KINDS:
            raise ValueError(f"Unknown media kind: {self.kind}")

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

        if self.taken_at:
            _parse_iso(self.taken_at, "taken_at")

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
        """从字典构造事件"""
        return cls(
            event=str(data["event"]),
            hash=str(data["hash"]),
            rev=int(data["rev"]),
            host=str(data["host"]),
            ts=str(data["ts"]),
            name=data.get("name"),
            size=data.get("size"),
            src=data.get("src"),
            exif_time=data.get("exif_time"),
            tz=data.get("tz"),
            taken_at=data.get("taken_at"),
            time_source=data.get("time_source"),
            kind=data.get("kind"),
            note=data.get("note"),
            v=int(data.get("v", 1)),
            algo=str(data.get("algo", "sha256")),
        )

    @classmethod
    def from_json(cls, line: str) -> LedgerEvent:
        """从单行 JSON 构造事件"""
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError("Ledger line must be a JSON object")
        return cls.from_dict(data)
