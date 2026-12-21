"""
账本格式公共逻辑测试

覆盖段文件名问题分类两条检查顺序、换行候选摘要与摘要解析。
"""

from __future__ import annotations

from nas_photosync.storage.ledger_format import (
    ledger_segment_problem,
    parse_checksum_digest,
    sha256_candidates,
    sha256_text,
)


def test_segment_problem_order_and_variants() -> None:
    """段名问题分类覆盖过长顺序、非法名、不可移植与错误后缀"""
    long_segment = "a" * 252 + ".jsonl"
    assert ledger_segment_problem(long_segment) == "too_long"
    assert (
        ledger_segment_problem(long_segment, length_before_sanitize=False) == "too_long"
    )
    assert ledger_segment_problem("") == "invalid_name"
    assert ledger_segment_problem("bad:name.jsonl") == "not_portable"
    assert ledger_segment_problem("seg.txt") == "invalid_suffix"
    assert ledger_segment_problem("seg.jsonl") is None


def test_candidate_hashes_and_digest_parser() -> None:
    """CRLF/LF 候选摘要与边车摘要解析保持兼容"""
    raw = b"line1\r\nline2\n"
    candidates = sha256_candidates(raw)
    assert len(candidates) == 3
    text_hash = sha256_text("abc")
    assert len(text_hash) == 64
    assert all(char in "0123456789abcdef" for char in text_hash)
    assert parse_checksum_digest("") is None
    assert parse_checksum_digest("a" * 64 + "  seg.jsonl\n") == "a" * 64
