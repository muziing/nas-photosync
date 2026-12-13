"""
运行时文案翻译

维护当前语言与消息目录，并提供 ``tr()`` / ``trn()`` 查询接口。

本模块只做内存查表，不读取文件、不访问环境变量；语言协商与目录加载由
``nas_photosync.app.i18n`` 负责，这样 ``core`` 继续保持无 I/O 的定位。
"""

from __future__ import annotations

# 源语言：英文原文即 msgid，未命中时原样返回
DEFAULT_LANGUAGE = "en"

# 当前生效的语言标签
_language: str = DEFAULT_LANGUAGE

# 英文 msgid 到译文的映射
_catalog: dict[str, str] = {}


def set_catalog(language: str, catalog: dict[str, str]) -> None:
    """
    安装消息目录并切换当前语言

    Args:
        language: 语言标签，例如 ``zh-Hans``
        catalog: 英文 msgid 到译文的映射
    """
    global _language, _catalog
    _language = language
    _catalog = dict(catalog)


def current_language() -> str:
    """
    返回当前生效的语言标签

    Returns:
        语言标签；尚未安装目录时为默认语言 ``en``
    """
    return _language


def reset() -> None:
    """恢复默认语言与空目录，供测试隔离使用"""
    global _language, _catalog
    _language = DEFAULT_LANGUAGE
    _catalog = {}


def tr(msgid: str, *args: object, **kwargs: object) -> str:
    """
    翻译一条消息并可选地格式化

    未命中目录时返回 ``msgid`` 本身，这样缺翻译时界面显示英文原文而不是报错。

    Args:
        msgid: 英文原文，同时作为消息键
        *args: 传给 ``%`` 格式化的位置参数
        **kwargs: 传给 ``%`` 格式化的命名参数

    Returns:
        译文；带参数时已完成格式化
    """
    template = _catalog.get(msgid, msgid)
    if args:
        return template % args
    if kwargs:
        return template % kwargs
    return template


def trn(singular: str, plural: str, n: int, **kwargs: object) -> str:
    """
    根据数量选择单数或复数模板并翻译

    中文目录通常把两个键映射到同一句，英文目录按单复数分开。

    Args:
        singular: 数量为 1 时使用的英文模板
        plural: 其他数量使用的英文模板
        n: 数量
        **kwargs: 额外的命名参数；``n`` 会自动注入

    Returns:
        译文；``%(n)d`` 等命名占位符已完成替换
    """
    template = _catalog.get(singular if n == 1 else plural)
    if template is None:
        template = singular if n == 1 else plural
    values: dict[str, object] = {"n": n, **kwargs}
    return template % values
