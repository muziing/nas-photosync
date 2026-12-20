"""
文件名规范化、安全校验与终端/日志文本转义

集中实现跨平台文件名清洗、安全校验与输出文本转义，供扫描、重命名、本地
暂存、目标端批处理、CLI 人类可读输出与日志格式化复用：

- 拒绝控制字符（换行、回车、NUL、ESC 等 C0/C1 控制符、Unicode 行分隔符）
  与代理项字符（``U+D800``–``U+DFFF``；POSIX 文件系统用 surrogateescape
  解码非法 UTF-8 字节时产生）以及路径分隔符（``/``、``\\``），避免日志/
  终端污染、编码崩溃、路径越界与命令注入；
- 把 Windows 非法字符（``: < > " | ? *``）与 glob 通配符（``[``、``]``）
  替换为下划线，并处理 ADS、尾随空格/点、保留设备名与超长文件名；
- 按 UTF-8 字节数确定性截断并保留扩展名，避免超出常见文件系统 255 字节
  的单个文件名限制；
- 校验账本等场景使用的 ``host_id`` 标识，只接受字母、数字、点、下划线和
  连字符，防止标识被用作路径时发生穿越；
- :func:`escape_control_characters` 把任意文本中的控制字符、行分隔符、
  代理项与 Unicode 格式控制字符（如双向文本覆盖符）转义为可见的 ASCII
  序列，供人类可读输出与日志格式化使用，防止终端/日志伪造。

这些函数都是纯函数，不访问文件系统；``media``、``sync``、``target``、
``storage``、``ledger``、``app`` 与 ``cli`` 等上层包都可以导入，不会引入
反向依赖。
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import unicodedata

# 常见文件系统（ext4、NTFS、exFAT 等）对单个文件名组件的保守字节上限
MAX_FILENAME_BYTES = 255

# 主机标识允许的字符集合与长度上限
_HOST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")

# Windows 不允许出现在文件名中的可打印字符；替换为下划线。
# 冒号同时避免 NTFS 的 ADS（``name:stream``）语义；方括号与星号/问号
# 同属 SFTP 批处理 glob 通配符，统一替换以保证与目标端校验规则一致。
_REPLACED_FILENAME_CHARS = frozenset(':<">|?*[]')

# Windows 保留设备名（大小写不敏感，带扩展名时同样保留）
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }
)


class InvalidFilenameError(ValueError):
    """文件名包含控制字符、路径分隔符或非法结构"""


class InvalidHostIdError(ValueError):
    """主机标识不符合允许的字符集合、长度或路径特殊项限制"""


def is_control_character(char: str) -> bool:
    """
    判断单个字符是否为控制字符、代理项或 Unicode 行分隔符

    POSIX 文件系统上的非法 UTF-8 字节经 ``surrogateescape`` 解码会落在
    ``U+D800``–``U+DFFF`` 代理项区间，这类字符无法编码回 UTF-8，必须与
    控制字符一样视为非法输入。

    Args:
        char: 单个字符

    Returns:
        是 C0/C1/DEL 控制字符、代理项或 ``U+2028``/``U+2029`` 行分隔符时
        返回 ``True``
    """
    code = ord(char)
    return (
        code < 0x20
        or 0x7F <= code <= 0x9F
        or 0xD800 <= code <= 0xDFFF
        or code in (0x2028, 0x2029)
    )


def contains_control_character(text: str) -> bool:
    """
    判断字符串是否包含控制字符、代理项或 Unicode 行分隔符

    Args:
        text: 待检查字符串

    Returns:
        包含任意非法字符时返回 ``True``
    """
    return any(is_control_character(char) for char in text)


# 人类可读输出中便于辨认的常见转义
_VISIBLE_CONTROL_ESCAPES = {
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
}


def _is_display_control_character(char: str) -> bool:
    """
    判断字符是否需要从终端/日志文本中转义

    除 :func:`is_control_character` 覆盖的 C0/C1/DEL、代理项与 Unicode 行
    分隔符外，还包括 Unicode 格式控制字符（``Cf``，例如双向文本覆盖符
    ``U+202E``），避免通过不可见控制字符伪造文件名或终端显示。

    Args:
        char: 单个字符

    Returns:
        需要转义时返回 ``True``
    """
    return is_control_character(char) or unicodedata.category(char) == "Cf"


def escape_control_characters(text: str) -> str:
    """
    转义文本中的控制字符以供终端与日志安全展示

    换行、回车、制表符转义为 ``\\n``、``\\r``、``\\t``；其他不可见控制字符、
    行分隔符、代理项与 Unicode 格式控制字符转义为 ``\\xNN``、``\\uNNNN`` 或
    ``\\UNNNNNNNN``。普通可打印字符（包括中文与路径分隔符）保持原样，保留
    正常路径可读性；输出只含可打印 ASCII 转义序列与原始可打印文本，避免
    原始控制字符污染终端或伪造日志行。

    Args:
        text: 待展示的任意文本

    Returns:
        控制字符已转义的文本
    """
    pieces: list[str] = []
    for char in text:
        visible = _VISIBLE_CONTROL_ESCAPES.get(char)
        if visible is not None:
            pieces.append(visible)
            continue
        if not _is_display_control_character(char):
            pieces.append(char)
            continue
        code = ord(char)
        if code <= 0xFF:
            pieces.append(f"\\x{code:02x}")
        elif code <= 0xFFFF:
            pieces.append(f"\\u{code:04x}")
        else:
            pieces.append(f"\\U{code:08x}")
    return "".join(pieces)


def validate_basename(name: str) -> str:
    """
    严格校验单个文件名（basename）

    该函数不修改输入，只拒绝空名称、``.``/``..``、路径分隔符与控制字符。
    危险但可打印的 Windows 非法字符由 :func:`sanitize_filename` 负责替换。

    Args:
        name: 待校验的文件名

    Returns:
        原样返回合法文件名

    Raises:
        InvalidFilenameError: 名称为空、为路径特殊项、含路径分隔符、控制字符或
            代理项字符
    """
    if not name:
        raise InvalidFilenameError("filename is empty")
    if name in {".", ".."}:
        raise InvalidFilenameError(f"filename is not a regular file name: {name!r}")
    if "/" in name or "\\" in name:
        raise InvalidFilenameError(f"filename contains path separator: {name!r}")
    if contains_control_character(name):
        raise InvalidFilenameError(f"filename contains control character: {name!r}")
    return name


def validate_host_id(value: str) -> str:
    """
    严格校验主机标识

    主机标识会被用作本地镜像、outbox、journal 与远端账本目录的路径组件，
    因此只允许 ``[A-Za-z0-9._-]{1,64}``，并额外拒绝 ``.`` 与 ``..``，避免
    路径穿越或隐藏目录语义。

    Args:
        value: 待校验的主机标识

    Returns:
        原样返回合法的主机标识

    Raises:
        InvalidHostIdError: 标识为空、超长、包含非法字符或为 ``.`` / ``..``
    """
    if not _HOST_ID_PATTERN.fullmatch(value) or value in {".", ".."}:
        raise InvalidHostIdError(
            f"invalid host_id {value!r}: expected 1-64 characters from "
            "[A-Za-z0-9._-] and not '.' or '..'"
        )
    return value


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """
    按 UTF-8 字节上限截断字符串且不产生半个字符

    Args:
        text: 待截断文本
        max_bytes: 允许的最大字节数；非正数返回空字符串

    Returns:
        不超过 ``max_bytes`` 字节的文本
    """
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _truncate_filename(name: str, max_bytes: int) -> str:
    """
    按 UTF-8 字节上限截断文件名并尽量保留扩展名

    超长时保留主名头部，追加 ``-<sha256 前 8 位>`` 与扩展名，保证不同原名
    在截断后仍尽量保持唯一且结果确定。扩展名本身过长时才放弃扩展名。

    Args:
        name: 已通过字符规范化的文件名
        max_bytes: 允许的最大 UTF-8 字节数（正整数）

    Returns:
        非空且不超过 ``max_bytes`` 字节的文件名
    """
    if len(name.encode("utf-8")) <= max_bytes:
        return name

    stem, extension = posixpath.splitext(name)
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    suffix = f"-{digest}{extension}"
    if len(suffix.encode("utf-8")) >= max_bytes:
        suffix = f"-{digest}"
    if len(suffix.encode("utf-8")) > max_bytes:
        # 摘要前缀本身是 ASCII，但扩展名可能包含多字节字符；按 UTF-8 字节
        # 截断而非按字符切片，保证结果严格不超过 max_bytes。
        return _truncate_utf8(suffix, max_bytes)

    budget = max_bytes - len(suffix.encode("utf-8"))
    prefix = _truncate_utf8(stem, budget)
    return f"{prefix}{suffix}"


def sanitize_filename(name: str, *, max_bytes: int = MAX_FILENAME_BYTES) -> str:
    """
    规范化任意输入文件名为跨平台安全的 basename

    规则：

    1. 控制字符、代理项（非法 UTF-8 字节的 surrogateescape 表示）与路径
       分隔符直接拒绝（fail-closed，抛出 :class:`InvalidFilenameError`）；
    2. Windows 非法可打印字符 ``: < > " | ? *`` 与 glob 通配符 ``[``、``]``
       替换为 ``_``；
    3. 去掉尾随空格和点，避免 Windows 静默改写；规范化后为空则拒绝；
    4. Windows 保留设备名（``CON``、``NUL``、``COM1`` 等）前加 ``_``；
    5. 超过 ``max_bytes`` 时按 UTF-8 字节截断并保留扩展名。

    Args:
        name: 原始 basename
        max_bytes: 结果的 UTF-8 字节上限，必须为正整数

    Returns:
        可安全用于本地暂存与远端路径的文件名

    Raises:
        ValueError: ``max_bytes`` 不是正整数
        InvalidFilenameError: 名称为空、含控制字符/代理项/路径分隔符或规范化后
            为空
    """
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")

    candidate = validate_basename(name)
    replaced = "".join(
        "_" if char in _REPLACED_FILENAME_CHARS else char for char in candidate
    )
    stripped = replaced.rstrip(" .")
    if not stripped:
        raise InvalidFilenameError(f"filename is empty after normalization: {name!r}")

    device = stripped.split(".", 1)[0].rstrip(" ")
    if device.upper() in _WINDOWS_RESERVED_NAMES:
        stripped = f"_{stripped}"
    return _truncate_filename(stripped, max_bytes)
