"""
账本段格式、完整性与资源上限公共逻辑

集中定义账本段、outbox、边车与本地镜像共用的字节/行数限制、边车摘要解析、
换行规范化候选摘要计算以及段文件名可移植性判断，避免 ``ledger.client`` 与
``storage.ledger_store`` 各自维护一份实现。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from nas_photosync.core.filenames import (
    MAX_FILENAME_BYTES,
    InvalidFilenameError,
    sanitize_filename,
    validate_basename,
)
from nas_photosync.core.fsutil import open_regular_file

# 账本段/outbox 读取上限：避免不可信超大段或单行占满内存/CPU
MAX_LEDGER_SEGMENT_BYTES = 16 * 1024 * 1024
MAX_LEDGER_SEGMENT_LINES = 100_000
MAX_LEDGER_LINE_BYTES = 1024 * 1024
MAX_LEDGER_SIDECAR_BYTES = 4096
MAX_HOST_ID_FILE_BYTES = 1024

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def parse_checksum_digest(text: str) -> str | None:
    """
    解析 ``.sha256`` 边车文本的首个字段

    Args:
        text: 边车文件内容

    Returns:
        合法的小写 64 位 SHA-256；为空或格式非法时返回 ``None``
    """
    parts = text.strip().split()
    if not parts:
        return None
    candidate = parts[0]
    if _SHA256_PATTERN.fullmatch(candidate) is None:
        return None
    return candidate


def sha256_text(content: str) -> str:
    """
    计算文本 UTF-8 字节的 SHA-256

    Args:
        content: 文本内容

    Returns:
        64 位小写十六进制摘要
    """
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def sha256_candidates(data: bytes) -> set[str]:
    """
    生成原始字节与换行规范化形式对应的候选摘要

    Args:
        data: 原始字节

    Returns:
        包含原始、LF 规范化（如适用）与 CRLF 形式（如适用）的摘要集合
    """
    candidates = {hashlib.sha256(data).hexdigest()}
    lf = data.replace(b"\r\n", b"\n")
    if lf != data:
        candidates.add(hashlib.sha256(lf).hexdigest())
    crlf = lf.replace(b"\n", b"\r\n")
    if crlf != data:
        candidates.add(hashlib.sha256(crlf).hexdigest())
    return candidates


def sha256_text_candidates(content: str) -> set[str]:
    """
    计算文本内容的候选 SHA-256 集合（兼容到手的 CRLF/LF 文本）

    Args:
        content: 文本内容

    Returns:
        候选摘要集合
    """
    return sha256_candidates(content.encode("utf-8"))


def sha256_file_candidates(
    path: Path,
    *,
    max_bytes: int = MAX_LEDGER_SEGMENT_BYTES,
    purpose: str = "ledger segment",
    label: str = "ledger segment",
) -> tuple[str, set[str]]:
    """
    计算文件原始摘要以及换行规范化后的候选摘要

    使用 ``O_NOFOLLOW`` 打开并校验普通文件，拒绝符号链接本地镜像段；读取
    前按 ``max_bytes`` 拒绝超大文件，避免不可信账本段占满内存。

    Args:
        path: 待计算文件
        max_bytes: 允许的最大文件字节数
        purpose: 打开文件时的用途说明，用于错误信息
        label: 超限错误中的文件类别说明

    Returns:
        ``(原始字节摘要, 可接受的摘要集合)``
    """
    fd = open_regular_file(
        path,
        os.O_RDONLY,
        enforce_mode=None,
        purpose=purpose,
    )
    try:
        info = os.fstat(fd)
        if info.st_size > max_bytes:
            raise OSError(
                f"{label} exceeds size limit "
                f"({info.st_size} > {max_bytes} bytes): {path}"
            )
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read()
    finally:
        if fd >= 0:
            os.close(fd)
    raw = hashlib.sha256(data).hexdigest()
    return raw, sha256_candidates(data)


def ledger_segment_problem(
    segment: str,
    *,
    length_before_sanitize: bool = True,
) -> str | None:
    """
    判断账本段文件名是否存在可移植性问题

    返回值是稳定的原因代码，由调用方按各自错误类型与文案映射，确保
    ``ledger.client`` 与 ``storage.ledger_store`` 的既有报错行为不变。

    Args:
        segment: 单个文件名组件（不含目录）
        length_before_sanitize: 是否先检查 UTF-8 字节长度再执行文件名清洗；
            ``False`` 保留镜像路径校验原有的先清洗顺序

    Returns:
        ``"invalid_name"`` / ``"too_long"`` / ``"not_portable"`` /
        ``"invalid_suffix"``；合法时返回 ``None``
    """
    try:
        validate_basename(segment)
    except InvalidFilenameError:
        return "invalid_name"
    if length_before_sanitize and len(segment.encode("utf-8")) > MAX_FILENAME_BYTES:
        return "too_long"
    try:
        sanitized = sanitize_filename(segment)
    except InvalidFilenameError:
        return "invalid_name"
    if not length_before_sanitize and len(segment.encode("utf-8")) > MAX_FILENAME_BYTES:
        return "too_long"
    if sanitized != segment:
        return "not_portable"
    if not segment.endswith(".jsonl") or segment == ".jsonl":
        return "invalid_suffix"
    return None
