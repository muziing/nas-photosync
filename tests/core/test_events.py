"""账本事件模型测试"""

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


def h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def make_event(**overrides):
    data = {
        "event": EVENT_UPLOADED,
        "hash": h("a"),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": "a.JPG",
        "size": 100,
        "src": "DSC_0001.JPG",
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    data.update(overrides)
    return LedgerEvent(**data)


class TestLedgerEvent:
    """事件校验与序列化"""

    def test_roundtrip(self):
        """JSON 往返"""
        event = make_event()
        parsed = LedgerEvent.from_json(event.to_json())
        assert parsed == event

    def test_uploaded_requires_name(self):
        """uploaded 必须有文件名"""
        with pytest.raises(ValueError):
            make_event(name=None)

    def test_uploaded_requires_timezone(self):
        """uploaded 必须有时区"""
        with pytest.raises(ValueError):
            make_event(tz=None)

    def test_uploaded_requires_taken_at(self):
        """uploaded 必须有拍摄时间"""
        with pytest.raises(ValueError):
            make_event(taken_at=None)

    def test_forgotten_does_not_require_name(self):
        """forgotten 不需要文件名/时区"""
        event = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h("a"),
            rev=2,
            host="host-1",
            ts=utc_now_iso(),
        )
        assert event.state == "forgotten"
        assert "name" not in event.to_dict()

    def test_invalid_hash(self):
        """哈希必须是 64 位 hex"""
        with pytest.raises(ValueError):
            make_event(hash="abc")

    def test_invalid_event(self):
        """未知事件类型"""
        with pytest.raises(ValueError):
            make_event(event="unknown")

    def test_invalid_time_source(self):
        """time_source 只允许 exif/mtime"""
        with pytest.raises(ValueError):
            make_event(time_source="gps")

    def test_optional_fields_omitted(self):
        """空字段不会出现在 JSON 中"""
        event = LedgerEvent(
            event=EVENT_FORGOTTEN,
            hash=h("a"),
            rev=1,
            host="host-1",
            ts=utc_now_iso(),
        )
        data = event.to_dict()
        assert "name" not in data
        assert "tz" not in data
        assert "taken_at" not in data


class TestMediaKind:
    """媒体类型与容器时间来源"""

    def test_video_kind_and_container_time_are_valid(self):
        """video + container 是合法组合"""
        event = LedgerEvent(
            event="uploaded",
            hash="a" * 64,
            rev=1,
            host="host",
            ts="2026-12-01T00:00:00Z",
            name="2026-12/a.mp4",
            tz="Asia/Shanghai",
            taken_at="2026-12-01T00:00:00Z",
            time_source="container",
            kind="video",
        )
        assert event.media_kind == "video"
        assert event.to_dict()["kind"] == "video"

    def test_old_event_without_kind_defaults_to_photo(self):
        """旧事件没有 kind 时按 photo 读取"""
        event = LedgerEvent(
            event="forgotten",
            hash="a" * 64,
            rev=1,
            host="host",
            ts="2026-12-01T00:00:00Z",
        )
        assert event.media_kind == "photo"
        assert "kind" not in event.to_dict()

    def test_invalid_kind_rejected(self):
        """未知媒体类型在构造时拒绝"""
        with pytest.raises(ValueError):
            LedgerEvent(
                event="forgotten",
                hash="a" * 64,
                rev=1,
                host="host",
                ts="2026-12-01T00:00:00Z",
                kind="audio",
            )


def _test_events_edge__h(value: str = "a") -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _test_events_edge__make_event(**overrides):
    """构造可覆盖字段的上传事件"""
    data = {
        "event": EVENT_UPLOADED,
        "hash": _test_events_edge__h(),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": "a.JPG",
        "size": 100,
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    data.update(overrides)
    return LedgerEvent(**data)


class TestLedgerEventValidation:
    """字段校验分支测试"""

    def test_rejects_unknown_schema_version(self):
        with pytest.raises(ValueError, match="Unsupported ledger version"):
            _test_events_edge__make_event(v=2)

    def test_rejects_unknown_hash_algorithm(self):
        with pytest.raises(ValueError, match="Unsupported hash algorithm"):
            _test_events_edge__make_event(algo="md5")

    def test_rejects_rev_below_one(self):
        with pytest.raises(ValueError, match="rev must be >= 1"):
            _test_events_edge__make_event(rev=0)

    def test_rejects_empty_host(self):
        with pytest.raises(ValueError, match="host must not be empty"):
            _test_events_edge__make_event(host="")

    def test_rejects_empty_ts(self):
        with pytest.raises(ValueError, match="ts must not be empty"):
            _test_events_edge__make_event(ts="")

    def test_rejects_invalid_ts_format(self):
        with pytest.raises(ValueError, match="is not a valid ISO8601"):
            _test_events_edge__make_event(ts="not-a-time")

    def test_rejects_invalid_taken_at_format(self):
        with pytest.raises(ValueError, match="taken_at"):
            _test_events_edge__make_event(taken_at="not-a-time")

    def test_rejects_non_object_json(self):
        with pytest.raises(ValueError, match="JSON object"):
            LedgerEvent.from_json('["not", "an", "object"]')


def _base(**overrides: object) -> dict[str, object]:
    """构造最小合法 uploaded 事件字典"""
    data: dict[str, object] = {
        "v": 1,
        "event": EVENT_UPLOADED,
        "hash": "a" * 64,
        "algo": "sha256",
        "rev": 1,
        "host": "host-1",
        "ts": "2026-12-01T00:00:00Z",
        "name": "2026-12/a.JPG",
        "size": 100,
        "src": "a.JPG",
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
        "kind": "photo",
        "note": "ok",
    }
    data.update(overrides)
    return data


def _event(**overrides: object) -> LedgerEvent:
    """构造事件对象"""
    return LedgerEvent.from_dict(_base(**overrides))


class TestStrictTypes:
    """字段类型与范围校验"""

    @pytest.mark.parametrize("value", [True, False])
    def test_rejects_bool_size(self, value: bool) -> None:
        with pytest.raises(ValueError, match="size must be an integer"):
            _event(size=value)

    @pytest.mark.parametrize("value", ["100", 1.5, None])
    def test_rejects_non_int_or_none_size(self, value: object) -> None:
        if value is None:
            # None 表示缺省，是合法的事件形态
            assert _event(size=None).size is None
        else:
            with pytest.raises(ValueError, match="size must be an integer"):
                _event(size=value)

    @pytest.mark.parametrize("value", [-1, MAX_EVENT_SIZE + 1])
    def test_rejects_out_of_range_size(self, value: int) -> None:
        with pytest.raises(ValueError, match="size"):
            _event(size=value)

    def test_accepts_zero_and_max_size(self) -> None:
        assert _event(size=0).size == 0
        assert _event(size=MAX_EVENT_SIZE).size == MAX_EVENT_SIZE

    @pytest.mark.parametrize("value", [True, "1", 1.5])
    def test_rejects_non_int_rev_and_version(self, value: object) -> None:
        with pytest.raises(ValueError, match="Ledger version"):
            _event(v=value)
        with pytest.raises(ValueError, match="rev must be an integer"):
            _event(rev=value)

    def test_rejects_rev_upper_bound(self) -> None:
        assert _event(rev=MAX_REV).rev == MAX_REV
        with pytest.raises(ValueError, match="rev exceeds maximum"):
            _event(rev=MAX_REV + 1)

    @pytest.mark.parametrize("field", ["event", "hash", "algo", "host", "ts"])
    def test_rejects_non_string_required_fields(self, field: str) -> None:
        with pytest.raises(ValueError):
            _event(**{field: 123})

    def test_rejects_non_string_event_and_algorithm(self) -> None:
        with pytest.raises(ValueError, match="Unknown event type"):
            _event(event=123)
        with pytest.raises(ValueError, match="Unsupported hash algorithm"):
            _event(algo=123)

    def test_rejects_hash_with_trailing_newline(self) -> None:
        with pytest.raises(ValueError, match="Invalid hash format"):
            _event(hash="a" * 64 + "\n")

    @pytest.mark.parametrize("host", ["", ".", "..", "bad host", "a" * 65, "../x"])
    def test_rejects_invalid_host(self, host: str) -> None:
        with pytest.raises(ValueError, match="host"):
            _event(host=host)

    @pytest.mark.parametrize(
        "ts",
        [
            "",
            "not-a-time",
            "2026-12-01T00:00:00",  # 无时区
            "2026-12-01T08:00:00+08:00",  # 非 UTC
            "2026-12-01T00:00:00Z\n",
            "a" * 65,
        ],
    )
    def test_rejects_invalid_or_non_utc_ts(self, ts: str) -> None:
        with pytest.raises(ValueError, match="ts"):
            _event(ts=ts)

    def test_rejects_non_string_ts(self) -> None:
        with pytest.raises(ValueError, match="ts must be a string"):
            _event(ts=123)

    def test_accepts_utc_offset_ts(self) -> None:
        assert _event(ts="2026-12-01T00:00:00+00:00").ts.endswith("+00:00")


class TestStrictPathsAndStrings:
    """name/src/exif_time/tz/kind/note 校验"""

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
            _event(name=name)

    def test_accepts_nested_and_unicode_names(self) -> None:
        assert _event(name="2026-12/20261201_特殊字符.JPG").name
        assert _event(name="a.JPG").name == "a.JPG"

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
            _event(src=src)

    def test_accepts_src_with_spaces_and_unicode(self) -> None:
        assert _event(src="我的 照片 (1).JPG").src

    @pytest.mark.parametrize(
        "exif_time",
        [
            "",
            123,
            "not-a-time",
            "2026-12-01T17:12:30\n",
            "a" * 65,
            "2026:13:01 12:00:00",
        ],
    )
    def test_rejects_invalid_exif_time(self, exif_time: object) -> None:
        with pytest.raises(ValueError, match="exif_time"):
            _event(exif_time=exif_time)

    def test_accepts_iso_and_exif_time_formats(self) -> None:
        assert _event(exif_time="2026-12-01T17:12:30").exif_time
        assert _event(exif_time="2026:12:01 12:00:00").exif_time
        assert _event(exif_time="2026:12:01 12:00:00.123456").exif_time

    @pytest.mark.parametrize(
        "tz",
        [
            "",
            123,
            "a" * 65,
            "Asia/Shanghai\n",
            "../UTC",
            "Asia//Shanghai",
            "Asia/Shanghai/",
            "123",
        ],
    )
    def test_rejects_invalid_timezone(self, tz: object) -> None:
        with pytest.raises(ValueError, match="timezone"):
            _event(tz=tz)

    def test_accepts_common_timezone_names(self) -> None:
        assert _event(tz="UTC").tz == "UTC"
        assert _event(tz="America/Argentina/Buenos_Aires").tz
        assert _event(tz="Etc/GMT+8").tz

    @pytest.mark.parametrize(
        "taken_at",
        [
            123,
            "not-a-time",
            "2026-12-01T09:12:30",
            "2026-12-01T17:12:30+08:00",
            "2026-12-01T09:12:30Z\n",
        ],
    )
    def test_rejects_invalid_taken_at(self, taken_at: str) -> None:
        with pytest.raises(ValueError, match="taken_at"):
            _event(taken_at=taken_at)

    @pytest.mark.parametrize("time_source", [123, "gps", ["exif"]])
    def test_rejects_invalid_time_source(self, time_source: object) -> None:
        with pytest.raises(ValueError, match="time_source"):
            _event(time_source=time_source)

    @pytest.mark.parametrize("kind", [123, "audio"])
    def test_rejects_invalid_kind(self, kind: object) -> None:
        with pytest.raises(ValueError, match="media kind"):
            _event(kind=kind)

    @pytest.mark.parametrize("note", [123, "a" * 513, "bad\nnote", "bad\x00note"])
    def test_rejects_invalid_note(self, note: object) -> None:
        with pytest.raises(ValueError, match="note"):
            _event(note=note)

    def test_accepts_note_and_none_optionals(self) -> None:
        event = _event(note="manual", src=None, exif_time=None, kind=None, size=None)
        assert event.note == "manual"
        assert event.src is None


class TestConsistencyAndParsing:
    """事件一致性约束与反序列化"""

    def test_uploaded_requires_required_fields(self) -> None:
        for field in ("name", "tz", "taken_at"):
            with pytest.raises(ValueError, match="must include"):
                _event(**{field: None})
        with pytest.raises(ValueError, match="time_source"):
            _event(time_source=None)

    def test_ignored_name_optional_and_other_fields_ignored(self) -> None:
        event = _event(
            event=EVENT_IGNORED,
            name=None,
            tz=None,
            taken_at=None,
            time_source=None,
        )
        assert event.name is None
        assert event.state == "processed"

    def test_forgotten_rejects_name(self) -> None:
        with pytest.raises(ValueError, match="must not include name"):
            _event(event=EVENT_FORGOTTEN)
        event = _event(
            event=EVENT_FORGOTTEN,
            name=None,
            tz=None,
            taken_at=None,
            time_source=None,
        )
        assert event.state == "forgotten"

    def test_from_dict_requires_object_and_keys(self) -> None:
        with pytest.raises(ValueError, match="JSON object"):
            LedgerEvent.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Missing required ledger field"):
            LedgerEvent.from_dict({"event": EVENT_FORGOTTEN})

    def test_from_dict_does_not_coerce_types(self) -> None:
        with pytest.raises(ValueError, match="rev must be an integer"):
            _event(rev="1")
        with pytest.raises(ValueError, match="size must be an integer"):
            _event(size="100")
        with pytest.raises(ValueError, match="Ledger version"):
            _event(v="1")
        with pytest.raises(ValueError, match="Unknown event type"):
            _event(event=1)

    def test_backward_compatible_minimal_v1_event(self) -> None:
        legacy = {
            "event": EVENT_FORGOTTEN,
            "hash": "b" * 64,
            "rev": 1,
            "host": "host-1",
            "ts": "2026-12-01T00:00:00Z",
        }
        event = LedgerEvent.from_json(json.dumps(legacy))
        assert event.v == 1
        assert event.algo == "sha256"
        assert event.media_kind == "photo"
        assert event.to_dict() == {
            "v": 1,
            "event": EVENT_FORGOTTEN,
            "hash": "b" * 64,
            "algo": "sha256",
            "rev": 1,
            "host": "host-1",
            "ts": "2026-12-01T00:00:00Z",
        }

    def test_from_json_rejects_non_object(self) -> None:
        with pytest.raises(ValueError, match="JSON object"):
            LedgerEvent.from_json("[]")
