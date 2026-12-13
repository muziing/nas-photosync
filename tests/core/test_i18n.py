"""
core.i18n 单元测试
"""

from __future__ import annotations

from nas_photosync.core import i18n


class TestCatalog:
    """消息目录与当前语言"""

    def test_default_language_is_english(self) -> None:
        """未安装目录时默认英文"""
        i18n.reset()
        assert i18n.current_language() == "en"

    def test_set_catalog_switches_language(self) -> None:
        """安装目录后切换语言"""
        i18n.set_catalog("zh-Hans", {"Sync complete": "同步完成"})
        assert i18n.current_language() == "zh-Hans"
        assert i18n.tr("Sync complete") == "同步完成"

    def test_set_catalog_copies_mapping(self) -> None:
        """安装目录时复制映射，外部修改不影响已安装目录"""
        catalog = {"Sync complete": "同步完成"}
        i18n.set_catalog("zh-Hans", catalog)
        catalog["Sync complete"] = "被外部修改"
        assert i18n.tr("Sync complete") == "同步完成"

    def test_reset_restores_defaults(self) -> None:
        """reset 后回到英文与空目录"""
        i18n.set_catalog("zh-Hans", {"Sync complete": "同步完成"})
        i18n.reset()
        assert i18n.current_language() == "en"
        assert i18n.tr("Sync complete") == "Sync complete"


class TestTr:
    """tr 查表与格式化"""

    def test_missing_msgid_returns_source(self) -> None:
        """缺翻译时返回英文原文"""
        assert i18n.tr("Not translated") == "Not translated"

    def test_positional_formatting(self) -> None:
        """位置参数按 % 格式化"""
        i18n.set_catalog("zh-Hans", {"Uploaded %d photos": "已上传 %d 张照片"})
        assert i18n.tr("Uploaded %d photos", 3) == "已上传 3 张照片"

    def test_named_formatting(self) -> None:
        """命名参数按 % 格式化"""
        i18n.set_catalog(
            "zh-Hans",
            {"Uploaded %(count)d photos": "已上传 %(count)d 张照片"},
        )
        assert i18n.tr("Uploaded %(count)d photos", count=2) == "已上传 2 张照片"

    def test_literal_percent_without_arguments(self) -> None:
        """无参数时不执行格式化，百分号原样保留"""
        i18n.set_catalog("zh-Hans", {"Progress: 100%": "进度：100%"})
        assert i18n.tr("Progress: 100%") == "进度：100%"


class TestTrn:
    """trn 单复数选择"""

    def test_singular_selected(self) -> None:
        """数量为 1 时使用单数模板"""
        i18n.set_catalog(
            "zh-Hans",
            {"%(n)d photo": "%(n)d 张照片", "%(n)d photos": "%(n)d 张照片"},
        )
        assert i18n.trn("%(n)d photo", "%(n)d photos", 1) == "1 张照片"

    def test_plural_selected(self) -> None:
        """其他数量使用复数模板"""
        i18n.set_catalog(
            "zh-Hans",
            {"%(n)d photo": "%(n)d 张照片", "%(n)d photos": "%(n)d 张照片"},
        )
        assert i18n.trn("%(n)d photo", "%(n)d photos", 3) == "3 张照片"

    def test_missing_templates_fall_back_to_source(self) -> None:
        """缺翻译时使用英文模板"""
        assert i18n.trn("%(n)d photo", "%(n)d photos", 1) == "1 photo"
        assert i18n.trn("%(n)d photo", "%(n)d photos", 2) == "2 photos"

    def test_extra_named_arguments(self) -> None:
        """额外命名参数可用于补充信息"""
        i18n.set_catalog(
            "zh-Hans",
            {"%(n)d photos in %(dir)s": "%(dir)s 中有 %(n)d 张照片"},
        )
        assert (
            i18n.trn(
                "%(n)d photos in %(dir)s",
                "%(n)d photos in %(dir)s",
                4,
                dir="/tmp",
            )
            == "/tmp 中有 4 张照片"
        )
