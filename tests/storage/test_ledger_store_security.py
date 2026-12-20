"""
账本缓存完整性与非法事件测试

覆盖非法事件跳过/汇总告警、严格模式拒绝、损坏编码段以及本地镜像重建前
的摘要/边车校验。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from nas_photosync.core.events import (
    EVENT_UPLOADED,
    MAX_REV,
    LedgerEvent,
    RevisionLimitError,
    utc_now_iso,
)
from nas_photosync.storage.ledger_store import (
    LedgerStore,
    _validate_mirror_relative,
    parse_checksum_digest,
)


def _hash(value: str) -> str:
    """生成测试内容哈希"""
    return hashlib.sha256(value.encode()).hexdigest()


def _event(value: str = "a", **overrides: object) -> LedgerEvent:
    """构造合法上传事件"""
    data: dict[str, object] = {
        "event": EVENT_UPLOADED,
        "hash": _hash(value),
        "rev": 1,
        "host": "host-1",
        "ts": utc_now_iso(),
        "name": f"{value}.JPG",
        "size": 100,
        "src": f"{value}.JPG",
        "exif_time": "2026-12-01T17:12:30",
        "tz": "Asia/Shanghai",
        "taken_at": "2026-12-01T09:12:30Z",
        "time_source": "exif",
    }
    data.update(overrides)
    return LedgerEvent(**data)  # type: ignore[arg-type]


def _corrupt_event(event: LedgerEvent, field: str, value: object) -> LedgerEvent:
    """绕过构造校验篡改不可变事件字段，模拟伪造事件对象"""
    object.__setattr__(event, field, value)
    return event


def _write_exact(path: Path, text: str) -> None:
    """按 UTF-8 精确字节写入，避免 Windows 文本模式转换换行"""
    path.write_bytes(text.encode("utf-8"))


class TestApplyEventsValidation:
    """apply_events 对非法事件的安全处理"""

    def test_skips_invalid_events_and_summarizes(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        bad_size = _corrupt_event(_event("bad-size"), "size", True)
        bad_name = _corrupt_event(_event("bad-name"), "name", "../evil")
        bad_rev = _corrupt_event(_event("bad-rev"), "rev", 10**9)
        try:
            with caplog.at_level("WARNING"):
                updated = store.apply_events(
                    [good, bad_size, bad_name, bad_rev, object()]  # type: ignore[list-item]
                )
            assert updated == 1
            assert store.processed_hashes() == {good.hash}
            assert store.all_locations() == [
                {"hash": good.hash, "name": "good.JPG", "source": EVENT_UPLOADED}
            ]
            assert "Skipping invalid ledger event" in caplog.text
            assert "Skipped 4 invalid ledger event(s)" in caplog.text
            assert "size must be an integer" in caplog.text
            assert "name" in caplog.text
            assert "rev exceeds maximum" in caplog.text
        finally:
            store.close()

    def test_strict_apply_events_raises_before_writing(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        bad = _corrupt_event(_event("bad"), "size", -1)
        try:
            with pytest.raises(ValueError, match="size must be >= 0"):
                store.apply_events([good, bad], strict=True)
            assert store.count() == 0
        finally:
            store.close()


class TestRevisionLimit:
    """rev 上限边界"""

    def test_next_rev_raises_at_max_rev(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        event = _event("max", rev=MAX_REV)
        try:
            store.apply_events([event])
            with pytest.raises(RevisionLimitError, match="revision limit reached"):
                store.next_rev(event.hash)
            assert store.next_rev("f" * 64) == 1
        finally:
            store.close()


class TestSegmentReplaySecurity:
    """apply_segment_file 对损坏/恶意内容的边界"""

    def test_mixed_segment_applies_only_valid_events_and_summarizes(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        good = _event("good")
        malicious_lines = [
            "{not-json}",
            '{"event":"uploaded"}',
            '{"event":"uploaded","hash":"' + "a" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"../evil.JPG","tz":"UTC",'
            '"taken_at":"2026-12-01T00:00:00Z","time_source":"exif"}',
            '{"event":"uploaded","hash":"' + "b" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"ok.JPG","size":true,"tz":"UTC",'
            '"taken_at":"2026-12-01T00:00:00Z","time_source":"exif"}',
            '{"event":"uploaded","hash":"'
            + "c" * 64
            + '","rev":'
            + str(10**9)
            + ',"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"ok.JPG","tz":"UTC",'
            '"taken_at":"2026-12-01T00:00:00Z","time_source":"exif"}',
        ]
        segment = tmp_path / "segment.jsonl"
        _write_exact(segment, good.to_json() + "\n" + "\n".join(malicious_lines) + "\n")
        try:
            with caplog.at_level("WARNING"):
                applied = store.apply_segment_file(segment)
            assert applied == 1
            assert store.processed_hashes() == {good.hash}
            assert "Skipped 5 invalid ledger line(s)" in caplog.text
            assert segment.name in caplog.text
        finally:
            store.close()

    def test_strict_segment_rejects_malicious_event(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        _write_exact(
            segment,
            '{"event":"uploaded","hash":"' + "a" * 64 + '","rev":1,'
            '"host":"host-1","ts":"2026-12-01T00:00:00Z",'
            '"name":"../evil.JPG","tz":"UTC",'
            '"taken_at":"2026-12-01T00:00:00Z","time_source":"exif"}\n',
        )
        try:
            with pytest.raises(ValueError, match="invalid ledger line"):
                store.apply_segment_file(segment, strict=True)
            assert store.count() == 0
        finally:
            store.close()

    def test_non_utf8_segment_is_skipped_with_error(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        segment.write_bytes(b"\xff\xfe\x00bad")
        try:
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(segment) == 0
            assert "not valid UTF-8" in caplog.text
            assert store.count() == 0
        finally:
            store.close()

    def test_strict_non_utf8_segment_raises(self, tmp_path) -> None:
        store = LedgerStore(tmp_path / "cache.db")
        segment = tmp_path / "segment.jsonl"
        segment.write_bytes(b"\xff\xfe")
        try:
            with pytest.raises(ValueError, match="encoding"):
                store.apply_segment_file(segment, strict=True)
        finally:
            store.close()


class TestMirrorVerification:
    """rebuild_from_mirror 回放前摘要/边车校验"""

    @staticmethod
    def _mirror(tmp_path, content: str) -> tuple:
        root = tmp_path / "mirror"
        segment = root / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _write_exact(segment, content)
        return root, segment

    def test_rejects_recorded_digest_mismatch(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), "b" * 64)
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert store.list_segments() == []
            assert "failed recorded checksum verification" in caplog.text
            assert "verification failed" in caplog.text
        finally:
            store.close()

    def test_rejects_sidecar_mismatch(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, segment = self._mirror(tmp_path, content)
        _write_exact(segment.with_name(segment.name + ".sha256"), "c" * 64 + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "failed sidecar checksum verification" in caplog.text
        finally:
            store.close()

    def test_accepts_matching_recorded_digest_and_sidecar(self, tmp_path) -> None:
        content = _event("a").to_json() + "\n"
        digest = _hash(content)
        mirror, segment = self._mirror(tmp_path, content)
        _write_exact(segment.with_name(segment.name + ".sha256"), digest + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), digest)
            assert store.rebuild_from_mirror(mirror) == 1
            assert store.processed_hashes() == {_event("a").hash}
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == digest
            assert store.get_segment("missing.jsonl") is None
        finally:
            store.close()

    def test_accepts_matching_recorded_digest_without_sidecar(self, tmp_path) -> None:
        content = _event("a").to_json() + "\n"
        digest = _hash(content)
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(content), digest)
            assert store.rebuild_from_mirror(mirror) == 1
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_unverified_legacy_segment_replays_and_records_digest(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        content = _event("a").to_json() + "\n"
        mirror, _segment = self._mirror(tmp_path, content)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("WARNING"):
                assert store.rebuild_from_mirror(mirror) == 1
            assert "without a recorded digest or sidecar" in caplog.text
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == _hash(content)
        finally:
            store.close()

    def test_rejects_unsafe_paths_and_unusable_sidecars(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        mirror = tmp_path / "mirror"
        nested = mirror / "host-1" / "sub" / "seg.jsonl"
        nested.parent.mkdir(parents=True)
        _write_exact(nested, _event("nested").to_json() + "\n")

        bad_sidecar_segment = mirror / "host-1" / "bad.jsonl"
        _write_exact(bad_sidecar_segment, _event("bad").to_json() + "\n")
        bad_sidecar = bad_sidecar_segment.with_name("bad.jsonl.sha256")
        _write_exact(bad_sidecar, "not-a-digest\n")

        dir_sidecar_segment = mirror / "host-1" / "dir.jsonl"
        _write_exact(dir_sidecar_segment, _event("dir").to_json() + "\n")
        dir_sidecar_segment.with_name("dir.jsonl.sha256").mkdir()

        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "unsafe or unreadable local mirror segment" in caplog.text
            assert "invalid mirror sidecar checksum file" in caplog.text
            assert "cannot read mirror sidecar" in caplog.text
        finally:
            store.close()

    def test_rejects_escaping_symlink_segment(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        mirror = tmp_path / "mirror"
        host_dir = mirror / "host-1"
        host_dir.mkdir(parents=True)
        outside = tmp_path / "outside.jsonl"
        _write_exact(outside, _event("outside").to_json() + "\n")
        (host_dir / "seg.jsonl").symlink_to(outside)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("WARNING"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert store.count() == 0
            assert "Skipping symlink or non-regular file" in caplog.text
        finally:
            store.close()

    def test_rejects_sidecar_escaping_symlink(
        self, tmp_path, caplog: pytest.LogCaptureFixture
    ) -> None:
        if os.name == "nt":
            pytest.skip("symlink privilege is not guaranteed on Windows")
        content = _event("a").to_json() + "\n"
        mirror, segment = self._mirror(tmp_path, content)
        outside = tmp_path / "outside.sha256"
        _write_exact(outside, _hash(content) + "\n")
        segment.with_name(segment.name + ".sha256").symlink_to(outside)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert "escapes its root" in caplog.text
        finally:
            store.close()


class TestMirrorPathValidation:
    """本地镜像路径校验分支"""

    @pytest.mark.parametrize(
        "relative",
        [
            "",
            "/host-1/seg.jsonl",
            "host-1/seg\x00.jsonl",
            "host\\seg.jsonl",
        ],
    )
    def test_rejects_unsafe_paths(self, relative: str) -> None:
        with pytest.raises(ValueError, match="unsafe mirror path"):
            _validate_mirror_relative(relative)

    def test_rejects_wrong_depth_host_basename_and_suffix(self) -> None:
        with pytest.raises(ValueError, match="host_id"):
            _validate_mirror_relative("host-1/sub/seg.jsonl")
        with pytest.raises(ValueError, match="invalid mirror host id"):
            _validate_mirror_relative("../evil.jsonl")
        with pytest.raises(ValueError, match="invalid mirror segment name"):
            _validate_mirror_relative("host-1/..")
        with pytest.raises(ValueError, match="not portable"):
            _validate_mirror_relative("host-1/bad:name.jsonl")
        with pytest.raises(ValueError, match="must end with .jsonl"):
            _validate_mirror_relative("host-1/seg.txt")
        with pytest.raises(ValueError, match="must end with .jsonl"):
            _validate_mirror_relative("host-1/.jsonl")
        assert _validate_mirror_relative("host-1/seg.jsonl") == "host-1/seg.jsonl"


class TestChecksumParser:
    """边车摘要解析"""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("", None),
            ("   ", None),
            ("not-a-digest\n", None),
            ("A" * 64 + "\n", None),
            ("a" * 64 + "\n", "a" * 64),
            ("b" * 64 + "  seg.jsonl\n", "b" * 64),
        ],
    )
    def test_parse_checksum_digest(self, text: str, expected: str | None) -> None:
        assert parse_checksum_digest(text) == expected


class TestMirrorCrlf:
    """重建时对 CRLF 镜像段与摘要保持兼容"""

    def test_rebuild_accepts_crlf_segment_with_lf_digest(self, tmp_path) -> None:
        lf_content = _event("a").to_json() + "\n"
        crlf_content = lf_content.replace("\n", "\r\n")
        lf_digest = _hash(lf_content)
        crlf_digest = _hash(crlf_content)
        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        segment.write_bytes(crlf_content.encode("utf-8"))
        segment.with_name(segment.name + ".sha256").write_bytes(
            (lf_digest + "\n").encode("utf-8")
        )
        store = LedgerStore(tmp_path / "cache.db")
        try:
            store.record_segment("host-1/seg.jsonl", len(crlf_content), lf_digest)
            assert store.rebuild_from_mirror(mirror) == 1
            recorded = store.get_segment("host-1/seg.jsonl")
            assert recorded is not None
            assert recorded["sha256"] == crlf_digest
            assert store.processed_hashes() == {_event("a").hash}
        finally:
            store.close()

    def test_read_mirror_sidecar_uses_exact_newlines(
        self, tmp_path, monkeypatch
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        lf_content = _event("a").to_json() + "\n"
        crlf_content = lf_content.replace("\n", "\r\n")
        digest = _hash(crlf_content)
        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        segment.write_bytes(crlf_content.encode("utf-8"))
        sidecar = segment.with_name(segment.name + ".sha256")
        sidecar.write_bytes((digest + "\r\n").encode("utf-8"))
        seen: list[str | None] = []
        real_fdopen = store_module.os.fdopen

        def spy(fd, *args, **kwargs):
            if kwargs.get("newline") == "":
                seen.append(kwargs.get("newline"))
            return real_fdopen(fd, *args, **kwargs)

        store = LedgerStore(tmp_path / "cache.db")
        try:
            monkeypatch.setattr(store_module.os, "fdopen", spy)
            assert store.rebuild_from_mirror(mirror) == 1
            assert seen and all(value == "" for value in seen)
        finally:
            store.close()


class TestLedgerSegmentResourceLimits:
    """账本段大小、行数与单行大小上限"""

    def test_apply_segment_file_size_limit_non_strict_and_strict(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        path = tmp_path / "seg.jsonl"
        _write_exact(path, _event("a").to_json() + "\n")
        monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(path) == 0
            assert "exceeds size limit" in caplog.text
            with pytest.raises(ValueError, match="exceeds size limit"):
                store.apply_segment_file(path, strict=True)
        finally:
            store.close()

    def test_apply_segment_file_line_and_line_byte_limits(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        path = tmp_path / "seg.jsonl"
        lines = [_event("a").to_json(), _event("b").to_json()]
        _write_exact(path, "\n".join(lines) + "\n")
        store = LedgerStore(tmp_path / "cache.db")
        try:
            monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_LINES", 1)
            with caplog.at_level("ERROR"):
                assert store.apply_segment_file(path) == 0
            assert "line limit" in caplog.text
            with pytest.raises(ValueError, match="line limit"):
                store.apply_segment_file(path, strict=True)

            monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_LINES", 100)
            monkeypatch.setattr(store_module, "MAX_LEDGER_LINE_BYTES", 5)
            with caplog.at_level("WARNING"):
                assert store.apply_segment_file(path) == 0
            assert "Skipping oversized ledger line" in caplog.text
            with pytest.raises(ValueError, match="exceeds 5 bytes"):
                store.apply_segment_file(path, strict=True)
        finally:
            store.close()

    def test_rebuild_skips_oversized_mirror_segment(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        import nas_photosync.storage.ledger_store as store_module

        mirror = tmp_path / "mirror"
        segment = mirror / "host-1" / "seg.jsonl"
        segment.parent.mkdir(parents=True)
        _write_exact(segment, _event("a").to_json() + "\n")
        monkeypatch.setattr(store_module, "MAX_LEDGER_SEGMENT_BYTES", 10)
        store = LedgerStore(tmp_path / "cache.db")
        try:
            with caplog.at_level("ERROR"):
                assert store.rebuild_from_mirror(mirror) == 0
            assert "Skipping unsafe or unreadable" in caplog.text
            assert store.count() == 0
        finally:
            store.close()


def test_mirror_sidecar_size_limit(tmp_path, monkeypatch, caplog) -> None:
    """镜像边车读取前按小上限拒绝超大文件"""
    import nas_photosync.storage.ledger_store as store_module

    mirror = tmp_path / "mirror"
    segment = mirror / "host-1" / "seg.jsonl"
    segment.parent.mkdir(parents=True)
    content = _event("a").to_json() + "\n"
    _write_exact(segment, content)
    sidecar = segment.with_name(segment.name + ".sha256")
    _write_exact(sidecar, _hash(content) + "\n")
    monkeypatch.setattr(store_module, "MAX_LEDGER_SIDECAR_BYTES", 8)
    store = LedgerStore(tmp_path / "cache.db")
    try:
        with caplog.at_level("ERROR"):
            assert store.rebuild_from_mirror(mirror) == 0
        assert "mirror sidecar exceeds size limit" in caplog.text
    finally:
        store.close()
