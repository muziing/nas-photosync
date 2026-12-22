"""
上传批次 journal 测试

覆盖批次开始/逐项记录/结束、中断项识别、过期裁剪和损坏数据容错。
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nas_photosync.core.filenames import InvalidHostIdError
from nas_photosync.storage.journal import (
    JOURNAL_RETENTION_DAYS,
    JournalItem,
    UploadJournal,
)


def make_journal(tmp_path: Path, **kwargs) -> UploadJournal:
    """创建测试 journal"""
    return UploadJournal(tmp_path / "journal", "host-1", **kwargs)


def test_invalid_host_id_is_rejected(tmp_path: Path) -> None:
    """非法 host_id 在初始化时拒绝，避免 host_dir 路径穿越"""
    with pytest.raises(InvalidHostIdError):
        UploadJournal(tmp_path / "journal", "../evil")
    assert not (tmp_path / "journal").exists()


def make_items() -> list[JournalItem]:
    """构造两个 journal 文件项"""
    return [
        JournalItem(0, "DSC_0001.JPG", "20261201_171230_000_DSC_0001.JPG", 100),
        JournalItem(
            1,
            "DSC_0002.NEF",
            "20261201_171231_000_DSC_0002.NEF",
            200,
            content_hash="a" * 64,
            cached_path=Path("/cache/DSC_0002.NEF"),
        ),
    ]


def read_records(path: Path) -> list[dict]:
    """读取 journal 文件的全部 JSON 记录"""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestBegin:
    """批次开始测试"""

    def test_creates_host_dir_and_start_record(self, tmp_path):
        """开始时创建主机目录并写入完整批次信息"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")

        assert batch_id is not None
        path = journal.host_dir / f"{batch_id}.jsonl"
        assert path.exists()
        record = read_records(path)[0]
        assert record["type"] == "batch_start"
        assert record["batch"] == batch_id
        assert record["host"] == "host-1"
        assert record["remote"] == "/photos"
        assert record["items"][0]["name"] == "20261201_171230_000_DSC_0001.JPG"
        assert record["items"][1]["hash"] == "a" * 64
        assert record["items"][1]["cached"].endswith("DSC_0002.NEF")

    def test_journal_uses_lf_newlines(self, tmp_path):
        """journal 文件使用 LF 行尾，Windows 下不写入 CRLF"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        assert batch_id is not None
        raw = (journal.host_dir / f"{batch_id}.jsonl").read_bytes()
        assert raw.endswith(b"\n")
        assert b"\r\n" not in raw

    def test_records_nested_name_and_flat_temp_name(self, tmp_path):
        """月度布局写入相对路径，同时记录扁平临时文件名"""
        journal = make_journal(tmp_path)
        item = JournalItem(
            0,
            "DSC_0001.JPG",
            "2026-12/20261201_171230_000_DSC_0001.JPG",
            100,
            temp_name="20261201_171230_000_DSC_0001.JPG",
        )
        batch_id = journal.begin([item], "/photos")

        assert batch_id is not None
        records = read_records(journal.host_dir / f"{batch_id}.jsonl")
        assert records[0]["items"][0]["name"].startswith("2026-12/")
        assert records[0]["items"][0]["temp"] == "20261201_171230_000_DSC_0001.JPG"

    def test_batch_ids_are_unique(self, tmp_path):
        """同一秒内连续开始也生成不同 ID"""
        journal = make_journal(tmp_path)
        first = journal.begin([], "/photos")
        second = journal.begin([], "/photos")
        assert first is not None and second is not None
        assert first != second

    def test_write_failure_returns_none(self, tmp_path, monkeypatch):
        """写入失败时返回 None，调用方继续同步"""
        journal = make_journal(tmp_path)

        def fail_open(*args, **kwargs):
            raise OSError("read-only")

        monkeypatch.setattr(
            "nas_photosync.storage.journal.open_regular_file", fail_open
        )
        assert journal.begin([], "/photos") is None

    def test_retention_days_negative_clamped(self, tmp_path):
        """负数保留天数按 0 处理"""
        journal = make_journal(tmp_path, retention_days=-5)
        assert journal.retention_days == 0


class TestRecordAndFinish:
    """逐项记录与结束测试"""

    def test_record_none_batch_is_noop(self, tmp_path):
        """没有批次 ID 时跳过记录"""
        journal = make_journal(tmp_path)
        journal.record(None, 0, success=True)
        assert not journal.host_dir.exists() or not list(journal.host_dir.iterdir())

    def test_records_uploaded_and_failed(self, tmp_path):
        """逐项记录成功与失败状态"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        journal.record(
            batch_id,
            0,
            success=True,
            remote_name="final.JPG",
            verification="hash",
            existing=True,
            seconds=1.5,
        )
        journal.record(batch_id, 1, success=False, error="upload timed out")
        journal.finish(batch_id, uploaded=1, failed=1, seconds=3.0)

        records = read_records(journal.host_dir / f"{batch_id}.jsonl")
        assert records[1]["state"] == "uploaded"
        assert records[1]["existing"] is True
        assert records[1]["verify"] == "hash"
        assert records[2]["state"] == "failed"
        assert records[2]["error"] == "upload timed out"
        assert records[3]["type"] == "batch_end"
        assert (records[3]["uploaded"], records[3]["failed"]) == (1, 1)

    def test_finish_success_removes_journal(self, tmp_path):
        """全部成功时删除 journal"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        journal.record(batch_id, 0, success=True)
        journal.finish(batch_id, uploaded=1, failed=0)

        assert not (journal.host_dir / f"{batch_id}.jsonl").exists()

    def test_finish_failure_keeps_journal(self, tmp_path):
        """存在失败项时保留 journal"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        journal.record(batch_id, 0, success=False, error="boom")
        journal.finish(batch_id, uploaded=0, failed=1)

        assert (journal.host_dir / f"{batch_id}.jsonl").exists()

    def test_finish_none_batch_is_noop(self, tmp_path):
        """没有批次 ID 时跳过结束记录"""
        journal = make_journal(tmp_path)
        journal.finish(None, uploaded=0, failed=0)
        assert not journal.host_dir.exists() or not list(journal.host_dir.iterdir())

    def test_unserializable_record_is_ignored(self, tmp_path):
        """无法序列化的记录只告警，不抛异常"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        journal.record(batch_id, 0, success=True, seconds=object())
        records = read_records(journal.host_dir / f"{batch_id}.jsonl")
        assert len(records) == 1


class TestPendingTempNames:
    """中断批次临时文件识别测试"""

    def test_missing_host_dir_returns_empty(self, tmp_path):
        """目录不存在时返回空列表"""
        assert make_journal(tmp_path).pending_temp_names() == []

    def test_collects_only_unfinished_items(self, tmp_path):
        """只收集未成功上传的临时文件名"""
        journal = make_journal(tmp_path)
        batch_id = journal.begin(make_items(), "/photos")
        journal.record(batch_id, 0, success=True)
        journal.record(batch_id, 1, success=False, error="boom")
        journal.finish(batch_id, uploaded=1, failed=1)

        assert journal.pending_temp_names() == ["20261201_171231_000_DSC_0002.NEF"]

    def test_crash_before_any_record_collects_all(self, tmp_path):
        """上传前崩溃时批次内全部文件都视为待清理"""
        journal = make_journal(tmp_path)
        journal.begin(make_items(), "/photos")
        assert len(journal.pending_temp_names()) == 2

    def test_prefers_temp_field_over_nested_name(self, tmp_path):
        """月度 name 含目录时使用显式 temp 字段清理"""
        journal = make_journal(tmp_path)
        item = JournalItem(
            0,
            "DSC_0001.JPG",
            "2026-12/20261201_171230_000_DSC_0001.JPG",
            100,
            temp_name="20261201_171230_000_DSC_0001.JPG",
        )
        journal.begin([item], "/photos")
        assert journal.pending_temp_names() == ["20261201_171230_000_DSC_0001.JPG"]

    def test_skips_corrupt_and_invalid_records(self, tmp_path):
        """损坏行、非对象记录和字段缺失都被跳过"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "broken.jsonl"
        path.write_text(
            "\n".join(
                [
                    "",
                    "{not-json",
                    "",
                    "[]",
                    json.dumps({"type": "batch_start", "items": "nope"}),
                    json.dumps(
                        {
                            "type": "batch_start",
                            "items": [
                                "not-a-dict",
                                {"id": "x", "name": "bad"},
                                {"id": 1, "name": ""},
                                {"id": 2, "name": "keep.JPG"},
                            ],
                        }
                    ),
                    json.dumps({"type": "item", "state": "uploaded", "id": "x"}),
                ]
            ),
            encoding="utf-8",
        )

        assert journal.pending_temp_names() == ["keep.JPG"]

    def test_read_failure_returns_empty(self, tmp_path, monkeypatch):
        """读取失败时只告警并跳过该文件"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        (journal.host_dir / "bad.jsonl").write_text("{}", encoding="utf-8")

        def fail_read(self, *args, **kwargs):
            raise OSError("permission denied")

        monkeypatch.setattr(Path, "read_text", fail_read)
        assert journal.pending_temp_names() == []

    def test_size_limit_skips_oversized_journal(self, tmp_path, monkeypatch, caplog):
        """journal 文件超过大小上限时完全跳过并记录英文告警"""
        import nas_photosync.storage.journal as journal_module

        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "huge.jsonl"
        path.write_text(
            json.dumps({"type": "batch_start", "items": [{"id": 1, "name": "a.JPG"}]})
            + "\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(journal_module, "MAX_JOURNAL_FILE_BYTES", 10)
        with caplog.at_level("WARNING"):
            assert journal.pending_temp_names() == []
        assert "exceeds limit" in caplog.text

    def test_line_limit_stops_streaming_and_logs(self, tmp_path, monkeypatch, caplog):
        """超过行数上限后停止读取，只保留已解析的前几行"""
        import nas_photosync.storage.journal as journal_module

        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "many.jsonl"
        lines = [
            json.dumps({"type": "batch_start", "items": [{"id": 1, "name": "a.JPG"}]}),
            json.dumps({"type": "item", "id": 1, "state": "uploaded"}),
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        monkeypatch.setattr(journal_module, "MAX_JOURNAL_LINES", 1)
        with caplog.at_level("WARNING"):
            # 第二行 uploaded 未被读取，因此第一行中的临时文件仍视为待清理
            assert journal.pending_temp_names() == ["a.JPG"]
        assert "limit 1" in caplog.text

    def test_read_records_streams_parses_and_skips_bad_lines(self, tmp_path):
        """流式逐行解析直接跳过损坏行与非对象记录"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "mixed.jsonl"
        path.write_text(
            "\n".join(
                [
                    "",
                    "{bad-json",
                    "[]",
                    json.dumps({"type": "batch_start", "items": []}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        records = journal._read_records(path)
        assert records == [{"type": "batch_start", "items": []}]


class TestPrune:
    """过期裁剪测试"""

    def test_missing_host_dir_returns_zero(self, tmp_path):
        """目录不存在时不删除任何文件"""
        assert make_journal(tmp_path).prune() == 0

    def test_removes_expired_and_keeps_recent(self, tmp_path):
        """只删除超过保留天数的 journal"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        old = journal.host_dir / "old.jsonl"
        recent = journal.host_dir / "recent.jsonl"
        old.write_text("{}\n", encoding="utf-8")
        recent.write_text("{}\n", encoding="utf-8")
        old_time = datetime.now(UTC) - timedelta(days=JOURNAL_RETENTION_DAYS + 1)
        os.utime(old, (old_time.timestamp(), old_time.timestamp()))

        assert journal.prune() == 1
        assert not old.exists()
        assert recent.exists()

    def test_stat_failure_is_skipped(self, tmp_path, monkeypatch):
        """无法读取 mtime 时跳过该文件"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "a.jsonl"
        path.write_text("{}\n", encoding="utf-8")

        original_stat = Path.stat

        def fake_stat(self, *args, **kwargs):
            if self == path:
                raise OSError("stat failed")
            return original_stat(self, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", fake_stat)
        assert journal.prune() == 0
        # 不能直接调用 path.exists()：Python 3.12 的 Path.exists() 仍会走
        # 被替换的 stat 并抛出 OSError；用 iterdir() 确认文件未被删除。
        assert path.name in {entry.name for entry in journal.host_dir.iterdir()}

    def test_unlink_failure_is_reported_but_not_raised(self, tmp_path, monkeypatch):
        """删除失败时返回 0 且不抛异常"""
        journal = make_journal(tmp_path)
        journal.host_dir.mkdir(parents=True)
        path = journal.host_dir / "old.jsonl"
        path.write_text("{}\n", encoding="utf-8")
        old_time = datetime.now(UTC) - timedelta(days=JOURNAL_RETENTION_DAYS + 1)
        os.utime(path, (old_time.timestamp(), old_time.timestamp()))
        monkeypatch.setattr(
            Path,
            "unlink",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("locked")),
        )

        assert journal.prune() == 0
