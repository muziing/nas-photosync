"""
语言协商与消息目录加载

负责把命令行、环境变量、配置文件与系统设置归并成一个语言标签，并按
fallback 链加载 ``locales/*.json``，最后安装到 ``core.i18n``。

英文是源语言：英文原文直接作为 msgid，因此英文不需要目录文件；其他语言
只需提供一份 JSON 即可，缺少的键自动回落到英文。
"""

from __future__ import annotations

import json
import locale
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources

from nas_photosync.core import i18n as core_i18n

logger = logging.getLogger(__name__)

# 自动跟随系统/环境
AUTO = "auto"

# 源语言；也是所有 fallback 链的终点
DEFAULT_LANGUAGE = core_i18n.DEFAULT_LANGUAGE

# 繁体中文暂用简体版本，待注册 zh-Hant 后由精确匹配接管
ZH_FALLBACK = "zh-Hans"


@dataclass(frozen=True)
class Language:
    """
    一种受支持的语言

    Attributes:
        tag: BCP-47 语言标签，例如 ``zh-Hans``
        native: 该语言的自称，供将来的语言列表展示
        catalog: 目录文件名；``None`` 表示源语言（英文），无需目录
        fallback: 缺键时回落到哪个语言标签
    """

    tag: str
    native: str
    catalog: str | None
    fallback: str | None


# 受支持语言注册表；新增语言只改这里并添加对应 JSON
LANGUAGES: dict[str, Language] = {
    "en": Language(tag="en", native="English", catalog=None, fallback=None),
    "zh-Hans": Language(
        tag="zh-Hans",
        native="简体中文",
        catalog="zh-Hans.json",
        fallback="en",
    ),
}


def available_languages() -> list[str]:
    """
    返回受支持的语言标签

    Returns:
        按注册顺序排列的语言标签列表，供 ``--lang`` 的 choices 使用
    """
    return list(LANGUAGES)


def normalize_tag(raw: str) -> str | None:
    """
    把 POSIX 或写法的语言标识规范化为 BCP-47 风格

    例如 ``zh_CN.UTF-8`` → ``zh-CN``，``zh-hans`` → ``zh-Hans``。

    Args:
        raw: 原始语言标识

    Returns:
        规范化后的标签；无法识别时返回 ``None``
    """
    text = raw.strip()
    if not text:
        return None
    # 去掉编码、修饰符等后缀
    text = text.split(".", 1)[0].split("@", 1)[0]
    parts = [part for part in text.replace("_", "-").split("-") if part]
    if not parts:
        return None

    cleaned: list[str] = []
    for index, part in enumerate(parts):
        if index == 0:
            if len(part) not in (2, 3):
                return None
            cleaned.append(part.lower())
        elif len(part) == 4:
            # 文字系统：Hans / Hant
            cleaned.append(part.title())
        elif len(part) in (2, 3):
            # 地区：CN / US / 419
            cleaned.append(part.upper())
        else:
            return None
    return "-".join(cleaned)


def negotiate(raw: str | None) -> str | None:
    """
    把任意语言标识协商成受支持的语言标签

    顺序为：精确匹配 → 语言基座匹配 → 中文统一回落到简体。

    Args:
        raw: 原始语言标识

    Returns:
        受支持的标签；不受支持时返回 ``None``
    """
    if raw is None:
        return None
    tag = normalize_tag(raw)
    if tag is None:
        return None
    if tag in LANGUAGES:
        return tag
    base = tag.split("-", 1)[0]
    if base in LANGUAGES:
        return base
    if base == "zh":
        return ZH_FALLBACK
    return None


def _candidate_tag(raw: object) -> str | None:
    """
    把单个候选值转换成受支持的语言标签

    ``C`` / ``POSIX`` 是显式的“无本地化”环境，直接视为英文。

    Args:
        raw: 候选值，可能不是字符串

    Returns:
        受支持的标签；无法使用时返回 ``None``
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.upper() in {"C", "POSIX"}:
        return "en"
    return negotiate(text)


def detect_env_language(environ: Mapping[str, str]) -> str | None:
    """
    从环境变量推断语言

    只读取语言相关变量，不读取 ``NASPHOTOSYNC_LANG``；该变量的优先级由
    ``resolve_language`` 单独处理。

    Args:
        environ: 环境变量映射

    Returns:
        推断出的语言标签；没有任何可用值时返回 ``None``
    """
    for key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        raw = environ.get(key)
        if not raw:
            continue
        if key == "LANGUAGE":
            for item in raw.split(":"):
                tag = _candidate_tag(item)
                if tag is not None:
                    return tag
            continue
        tag = _candidate_tag(raw)
        if tag is not None:
            return tag
    return None


def _unix_locale_language() -> str | None:
    """
    在 POSIX 系统上读取当前消息语言

    Returns:
        语言标签；系统设置为 ``C`` 或无法读取时返回 ``None``
    """
    # Windows 没有 locale.LC_MESSAGES（typeshed 也不暴露该属性）；
    # 取不到时退回默认类别，其余平台按 LC_MESSAGES 查询。
    category: int | None = getattr(locale, "LC_MESSAGES", None)
    if category is None:
        tag, _encoding = locale.getlocale()
    else:
        try:
            tag, _encoding = locale.getlocale(category)
        except ValueError:
            # 某些平台不支持按 LC_MESSAGES 查询，退回默认类别
            tag, _encoding = locale.getlocale()
    return _candidate_tag(tag)


def _language_from_langid(langid: int) -> str:
    """
    把 Windows LANGID 映射成语言标签

    Args:
        langid: Windows 返回的语言标识

    Returns:
        中文（含繁简）统一为 ``zh-Hans``，其他语言为 ``en``
    """
    primary = langid & 0x03FF
    return "zh-Hans" if primary == 0x04 else "en"


def _windows_ui_language() -> str | None:
    """
    读取 Windows 系统 UI 语言

    Returns:
        语言标签；非 Windows 平台或调用失败时返回 ``None``
    """
    try:
        import ctypes

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        langid = windll.kernel32.GetUserDefaultUILanguage()
    except (AttributeError, OSError):
        return None
    return _language_from_langid(int(langid))


def detect_system_language() -> str | None:
    """
    读取操作系统当前用户界面语言

    Returns:
        语言标签；无法判断时返回 ``None``
    """
    if sys.platform == "win32":
        return _windows_ui_language()
    return _unix_locale_language()


def resolve_language(
    cli: str | None = None,
    config: str | None = None,
    environ: Mapping[str, str] | None = None,
    system: str | None = None,
) -> str:
    """
    按优先级归并出一个语言标签

    优先级：``--lang`` > ``NASPHOTOSYNC_LANG`` > 配置 ``language`` >
    ``LC_ALL``/``LC_MESSAGES``/``LANGUAGE``/``LANG`` > 系统 UI 语言 > 英文。

    Args:
        cli: 命令行 ``--lang`` 的取值；``auto`` 表示不覆盖
        config: 配置文件中的 ``language``；``auto`` 表示不覆盖
        environ: 环境变量映射，默认使用 ``os.environ``
        system: 系统 UI 语言

    Returns:
        最终生效的语言标签，保证是受支持的语言
    """
    env = os.environ if environ is None else environ

    for raw in (cli, env.get("NASPHOTOSYNC_LANG")):
        tag = _candidate_tag(raw)
        if tag is not None:
            return tag

    if config is not None and config != AUTO:
        tag = _candidate_tag(config)
        if tag is not None:
            return tag

    env_tag = detect_env_language(env)
    if env_tag is not None:
        return env_tag

    system_tag = _candidate_tag(system)
    if system_tag is not None:
        return system_tag
    return DEFAULT_LANGUAGE


def _parse_catalog(text: str, name: str) -> dict[str, str]:
    """
    解析语言目录 JSON

    Args:
        text: 文件内容
        name: 文件名，用于日志

    Returns:
        有效的字符串映射；格式错误时返回空目录
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning("Language catalog %s is not valid JSON: %s", name, exc)
        return {}
    if not isinstance(data, dict):
        logger.warning("Language catalog %s must be a JSON object", name)
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, str)}


def _read_catalog_text(name: str) -> str:
    """
    读取语言目录文件内容

    Args:
        name: 目录文件名

    Returns:
        文件文本

    Raises:
        OSError: 文件缺失或不可读
    """
    return (
        resources.files("nas_photosync")
        .joinpath("locales", name)
        .read_text(encoding="utf-8")
    )


def load_catalog(tag: str) -> dict[str, str]:
    """
    加载指定语言的目录文件

    Args:
        tag: 语言标签

    Returns:
        msgid 到译文的映射；源语言、未知语言或读取失败时返回空目录
    """
    spec = LANGUAGES.get(tag)
    if spec is None or spec.catalog is None:
        return {}
    try:
        text = _read_catalog_text(spec.catalog)
    except OSError as exc:
        logger.warning("Failed to read language catalog %s: %s", spec.catalog, exc)
        return {}
    return _parse_catalog(text, spec.catalog)


def activate(tag: str) -> str:
    """
    激活一种语言并安装合并后的目录

    目录按 fallback 链从英文开始逐层覆盖，因此部分翻译也能正常工作。

    Args:
        tag: 期望的语言标签

    Returns:
        实际生效的语言标签
    """
    resolved = tag if tag in LANGUAGES else negotiate(tag) or DEFAULT_LANGUAGE

    chain: list[str] = []
    current: str | None = resolved
    while current is not None:
        chain.append(current)
        spec = LANGUAGES.get(current)
        current = spec.fallback if spec is not None else None
    if DEFAULT_LANGUAGE not in chain:
        chain.append(DEFAULT_LANGUAGE)

    catalog: dict[str, str] = {}
    for item in reversed(chain):
        catalog.update(load_catalog(item))
    core_i18n.set_catalog(resolved, catalog)
    return resolved


def language_from_argv(argv: Sequence[str]) -> str | None:
    """
    在正式解析参数前预扫描 ``--lang``

    ``--help`` 会在 argparse 解析过程中直接退出，因此必须在构造解析器之前
    就知道目标语言。

    Args:
        argv: 不含程序名的参数序列

    Returns:
        ``--lang`` 的取值；未出现时返回 ``None``
    """
    for index, arg in enumerate(argv):
        if arg == "--lang":
            return argv[index + 1] if index + 1 < len(argv) else None
        if arg.startswith("--lang="):
            return arg.split("=", 1)[1]
    return None


def setup_startup(argv: Sequence[str]) -> str:
    """
    启动期语言设置

    只考虑命令行、环境变量与系统设置，不读取配置文件，避免 ``--help``
    依赖配置文件是否存在。

    Args:
        argv: 不含程序名的参数序列

    Returns:
        启动期生效的语言标签
    """
    tag = resolve_language(
        cli=language_from_argv(argv),
        config=AUTO,
        environ=os.environ,
        system=detect_system_language(),
    )
    return activate(tag)
