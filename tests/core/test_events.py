"""账本事件 V2 模型测试"""

from __future__ import annotations

import hashlib
import json

import pytest

from nas_photosync.core.events import (
    EVENT_FORGOTTEN,
    EVENT_IGNORED,
    EVENT_UPLOADED,
    MAX_EVENT_SIZE,
    MAX_REV,
    LedgerEvent,
    utc_now_iso,
)


def h(value: str = "a") -> str:
    """计算测试用 SHA-256"""
    return hashlib.sha256(value.encode()).hexdigest()


def base(**overrides: object) -> dict[str, object]:
    """构造最小合法 V2 uploaded 事件字典"""
    data: dict[str, object] = {
        "v": 2,
        "event": EVENT_UPLOADED,
        "hash": h(),
        "algo": "sha256",
        "rev": 1,
        "host": "host-1",
        "ts": "2026-12-01T00:00:00Z",
        "name": "2026-12/a.JPG",
        "size": 100,
        "src": "a.JPG",
        "captured_local": "2026-12-01T17:12:30",
        "captured_at_utc": "2026-12-01T09:12:30Z",
        "utc_offset_minutes": 480,
        "time_source": "exif",
        "offset_source": "exif_offset",
        "kind": "photo",
        "note": "ok",
    }
    data.update(overrides)
    return data


def event(**overrides: object) -> LedgerEvent:
    """构造事件对象"""
    return LedgerEvent.from_dict(base(**overrides))


class TestLedgerEvent:
    """基础构造、序列化与媒体类型"""

    def test_roundtrip(self):
        """JSON 往返保持一致"""
        original = event()
        assert LedgerEvent.from_json(original.to_json()) == original

    def test_forgotten_does_not_require_time_or_name(self):
        """forgotten 不需要时间字段"""
        item = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h(),
            rev=2,
            host="host-1",
            ts=utc_now_iso(),
        )
        assert item.state == "forgotten"
        assert item.v == 2
        assert "name" not in item.to_dict()
        assert "captured_local" not in item.to_dict()

    def test_uploaded_requires_required_fields(self):
        """uploaded 必须包含完整时间与名称字段"""
        for field in (
            "name",
            "captured_local",
            "captured_at_utc",
            "utc_offset_minutes",
            "offset_source",
        ):
            with pytest.raises(ValueError, match="must include"):
                event(**{field: None})
        with pytest.raises(ValueError, match="time_source"):
            event(time_source=None)

    def test_container_time_requires_invariant(self):
        """容器时间必须与本地时间、偏移一致"""
        item = event(time_source="container", kind="video")
        assert item.media_kind == "video"
        with pytest.raises(ValueError, match="inconsistent"):
            event(captured_at_utc="2026-12-01T08:12:30Z")

    def test_forgotten_does_not_require_name_or_time(self):
        """forgotten 字段可省略"""
        item = event(
            event=EVENT_FORGOTTEN,
            name=None,
            captured_local=None,
            captured_at_utc=None,
            utc_offset_minutes=None,
            time_source=None,
            offset_source=None,
        )
        assert item.state == "forgotten"

    def test_forgotten_rejects_name(self):
        """forgotten 不能携带文件名"""
        with pytest.raises(ValueError, match="must not include name"):
            event(event=EVENT_FORGOTTEN)

    def test_ignored_requires_name_but_not_time(self):
        """ignored 保留名称但可省略时间"""
        item = event(
            event=EVENT_IGNORED,
            captured_local=None,
            captured_at_utc=None,
            utc_offset_minutes=None,
            time_source=None,
            offset_source=None,
        )
        assert item.state == "processed"

    def test_optional_fields_omitted(self):
        """空字段不会出现在序列化结果中"""
        data = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h(),
            rev=1,
            host="host-1",
            ts=utc_now_iso(),
        ).to_dict()
        for field in (
            "name",
            "captured_local",
            "captured_at_utc",
            "utc_offset_minutes",
            "time_source",
            "offset_source",
        ):
            assert field not in data

    def test_old_kind_defaults_to_photo(self):
        """kind 缺省按 photo 处理"""
        item = event(event=EVENT_FORGOTTEN, name=None, kind=None)
        assert item.media_kind == "photo"

    def test_invalid_kind_rejected(self):
        """未知媒体类型被拒绝"""
        with pytest.raises(ValueError, match="Unknown media kind"):
            event(kind="audio")


class TestStrictTypes:
    """字段类型、范围与格式校验"""

    @pytest.mark.parametrize("value", [True, False])
    def test_rejects_bool_size(self, value: bool) -> None:
        with pytest.raises(ValueError, match="size must be an integer"):
            event(size=value)

    @pytest.mark.parametrize("value", ["100", 1.5])
    def test_rejects_non_int_size(self, value: object) -> None:
        with pytest.raises(ValueError, match="size must be an integer"):
            event(size=value)

    def test_accepts_none_size(self) -> None:
        assert event(size=None).size is None

    @pytest.mark.parametrize("value", [-1, MAX_EVENT_SIZE + 1])
    def test_rejects_out_of_range_size(self, value: int) -> None:
        with pytest.raises(ValueError, match="size"):
            event(size=value)

    def test_accepts_zero_and_max_size(self) -> None:
        assert event(size=0).size == 0
        assert event(size=MAX_EVENT_SIZE).size == MAX_EVENT_SIZE

    @pytest.mark.parametrize("value", [True, "2", 1.5])
    def test_rejects_non_int_rev_and_version(self, value: object) -> None:
        with pytest.raises(ValueError, match="Ledger version"):
            event(v=value)
        with pytest.raises(ValueError, match="rev must be an integer"):
            event(rev=value)

    def test_rejects_v1_and_unknown_versions(self) -> None:
        with pytest.raises(ValueError, match="Unsupported ledger version"):
            event(v=1)
        with pytest.raises(ValueError, match="Unsupported ledger version"):
            event(v=3)

    def test_rejects_rev_upper_bound(self) -> None:
        assert event(rev=MAX_REV).rev == MAX_REV
        with pytest.raises(ValueError, match="rev exceeds maximum"):
            event(rev=MAX_REV + 1)

    @pytest.mark.parametrize("field", ["event", "hash", "algo", "host", "ts"])
    def test_rejects_non_string_required_fields(self, field: str) -> None:
        with pytest.raises(ValueError):
            event(**{field: 123})

    def test_rejects_hash_with_trailing_newline(self) -> None:
        with pytest.raises(ValueError, match="Invalid hash format"):
            event(hash="a" * 64 + "\n")

    @pytest.mark.parametrize("host", ["", ".", "..", "bad host", "a" * 65, "../x"])
    def test_rejects_invalid_host(self, host: str) -> None:
        with pytest.raises(ValueError, match="host"):
            event(host=host)

    @pytest.mark.parametrize(
        "ts",
        [
            "",
            "not-a-time",
            "2026-12-01T00:00:00",
            "2026-12-01T08:00:00+08:00",
            "2026-12-01T00:00:00Z\n",
            "a" * 65,
        ],
    )
    def test_rejects_invalid_ts(self, ts: str) -> None:
        with pytest.raises(ValueError, match="ts"):
            event(ts=ts)

    def test_accepts_offset_utc_ts(self) -> None:
        assert event(ts="2026-12-01T00:00:00+00:00").ts.endswith("+00:00")


class TestStrictPathsAndStrings:
    """name、src、时间、来源与备注字段校验"""

    @pytest.mark.parametrize(
        "name",
        [
            "",
            123,
            "/abs/a.JPG",
            "a.JPG/",
            "../a.JPG",
            "2026-12/../a.JPG",
            "2026-12//a.JPG",
            "a\\b.JPG",
            "C:a.JPG",
            "a\x00b.JPG",
            "a\nb.JPG",
            "a\x1bb.JPG",
            "a\u2028b.JPG",
            "a\ud800b.JPG",
            "a" * 256 + ".JPG",
            "a/" * 513 + "b.JPG",
        ],
    )
    def test_rejects_unsafe_names(self, name: object) -> None:
        with pytest.raises(ValueError, match="name"):
            event(name=name)

    def test_accepts_nested_and_unicode_names(self) -> None:
        assert event(name="2026-12/20261201_特殊字符.JPG").name
        assert event(name="a.JPG").name == "a.JPG"

    @pytest.mark.parametrize(
        "src",
        [
            "",
            123,
            "a/b.JPG",
            "a\\b.JPG",
            "C:a.JPG",
            "a\x00b.JPG",
            "a\nb.JPG",
            ".",
            "..",
            "a" * 256,
        ],
    )
    def test_rejects_invalid_src(self, src: object) -> None:
        with pytest.raises(ValueError, match="src"):
            event(src=src)

    def test_accepts_src_with_unicode(self) -> None:
        assert event(src="我的 照片 (1).JPG").src

    @pytest.mark.parametrize(
        "value",
        [
            "",
            123,
            "not-a-time",
            "2026-12-01T17:12:30Z",
            "2026-12-01T17:12:30+08:00",
            "2026:12:01 12:00:00",
            "a" * 65,
        ],
    )
    def test_rejects_invalid_captured_local(self, value: object) -> None:
        with pytest.raises(ValueError, match="captured_local"):
            event(captured_local=value)

    def test_accepts_local_iso_with_microseconds(self) -> None:
        item = event(
            captured_local="2026-12-01T17:12:30.123456",
            captured_at_utc="2026-12-01T09:12:30.123456Z",
        )
        assert item.captured_local == "2026-12-01T17:12:30.123456"

    @pytest.mark.parametrize(
        "value",
        [
            123,
            "not-a-time",
            "2026-12-01T09:12:30",
            "2026-12-01T17:12:30+08:00",
            "2026-12-01T09:12:30Z\n",
        ],
    )
    def test_rejects_invalid_captured_at_utc(self, value: object) -> None:
        with pytest.raises(ValueError, match="captured_at_utc"):
            event(captured_at_utc=value)

    @pytest.mark.parametrize("value", [True, "480", 1.5])
    def test_rejects_non_int_offset(self, value: object) -> None:
        with pytest.raises(ValueError, match="utc_offset_minutes"):
            event(utc_offset_minutes=value)

    @pytest.mark.parametrize("value", [-721, 841])
    def test_rejects_out_of_range_offset(self, value: int) -> None:
        with pytest.raises(ValueError, match="out of range"):
            event(utc_offset_minutes=value)

    def test_accepts_offset_boundaries(self) -> None:
        assert (
            event(
                captured_local="2026-12-01T00:00:00",
                captured_at_utc="2026-12-01T12:00:00Z",
                utc_offset_minutes=-720,
            ).utc_offset_minutes
            == -720
        )
        assert (
            event(
                captured_local="2026-12-01T00:00:00",
                captured_at_utc="2026-11-30T10:00:00Z",
                utc_offset_minutes=840,
            ).utc_offset_minutes
            == 840
        )

    @pytest.mark.parametrize("value", [123, "gps", ["exif"]])
    def test_rejects_invalid_time_source(self, value: object) -> None:
        with pytest.raises(ValueError, match="time_source"):
            event(time_source=value)

    @pytest.mark.parametrize("value", [123, "gps", ["exif"]])
    def test_rejects_invalid_offset_source(self, value: object) -> None:
        with pytest.raises(ValueError, match="offset_source"):
            event(offset_source=value)

    def test_accepts_all_offset_sources(self) -> None:
        for source in (
            "exif_offset",
            "gps_clock",
            "timezonefinder",
            "session",
            "user_rule",
            "default",
            "legacy_v1",
        ):
            assert event(offset_source=source).offset_source == source

    @pytest.mark.parametrize("value", [123, "audio"])
    def test_rejects_invalid_kind(self, value: object) -> None:
        with pytest.raises(ValueError, match="Unknown media kind"):
            event(kind=value)

    @pytest.mark.parametrize("value", [123, "a" * 513, "bad\nnote", "bad\x00note"])
    def test_rejects_invalid_note(self, value: object) -> None:
        with pytest.raises(ValueError, match="note"):
            event(note=value)

    def test_accepts_note_and_none_optionals(self) -> None:
        item = event(
            event=EVENT_IGNORED,
            note="manual",
            src=None,
            captured_local=None,
            captured_at_utc=None,
            utc_offset_minutes=None,
            time_source=None,
            offset_source=None,
            kind=None,
            size=None,
        )
        assert item.note == "manual"
        assert item.src is None


class TestConsistencyAndParsing:
    """反序列化边界"""

    def test_from_dict_requires_object_and_keys(self) -> None:
        with pytest.raises(ValueError, match="JSON object"):
            LedgerEvent.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Missing required ledger field"):
            LedgerEvent.from_dict({"event": EVENT_FORGOTTEN})

    def test_from_dict_does_not_coerce_types(self) -> None:
        with pytest.raises(ValueError, match="rev must be an integer"):
            event(rev="1")
        with pytest.raises(ValueError, match="size must be an integer"):
            event(size="100")
        with pytest.raises(ValueError, match="Ledger version"):
            event(v="2")
        with pytest.raises(ValueError, match="Unknown event type"):
            event(event=1)

    def test_v2_event_without_time_fields_for_forgotten(self) -> None:
        """最小 V2 forgotten 事件可读取"""
        item = LedgerEvent.from_json(
            json.dumps(
                {
                    "event": EVENT_FORGOTTEN,
                    "hash": "b" * 64,
                    "rev": 1,
                    "host": "host-1",
                    "ts": "2026-12-01T00:00:00Z",
                }
            )
        )
        assert item.v == 2
        assert item.to_dict()["v"] == 2
