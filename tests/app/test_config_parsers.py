"""配置值解析辅助测试"""

from __future__ import annotations

import pytest

from nas_photosync.app.config_parsers import parse_language


class TestParseLanguage:
    """配置字段解析"""

    def test_auto(self) -> None:
        """显式 auto 保持 auto"""
        assert parse_language("auto") == "auto"
        assert parse_language("AUTO") == "auto"

    def test_supported_tag(self) -> None:
        """受支持的语言标签被规范化"""
        assert parse_language("zh_CN.UTF-8") == "zh-Hans"
        assert parse_language("en") == "en"

    def test_none_means_auto(self) -> None:
        """YAML 中的空值视为 auto"""
        assert parse_language(None) == "auto"

    def test_invalid_value_warns_and_falls_back(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """非法值回退 auto 并记录警告"""
        assert parse_language(123) == "auto"
        assert "Invalid language value" in caplog.text

    def test_unknown_language_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        """未知语言同样回退"""
        assert parse_language("ja-JP") == "auto"
        assert "Invalid language value" in caplog.text
