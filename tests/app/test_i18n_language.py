"""
app.i18n 语言协商与目录加载测试
"""

from __future__ import annotations

import ctypes
import locale
import sys

import pytest

from nas_photosync.app import i18n
from nas_photosync.app.config_parsers import parse_language
from nas_photosync.core import i18n as core_i18n


class TestRegistry:
    """语言注册表"""

    def test_available_languages(self) -> None:
        """注册表包含英文与简体中文，英文在前"""
        assert i18n.available_languages() == ["en", "zh-Hans"]

    def test_source_language_has_no_catalog(self) -> None:
        """英文是源语言，不需要目录文件"""
        assert i18n.LANGUAGES["en"].catalog is None
        assert i18n.LANGUAGES["zh-Hans"].catalog == "zh-Hans.json"


class TestNormalizeTag:
    """语言标签规范化"""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("zh_CN.UTF-8", "zh-CN"),
            ("zh-hans", "zh-Hans"),
            ("en_US@euro", "en-US"),
            ("zh-Hant-TW", "zh-Hant-TW"),
            ("", None),
            ("   ", None),
            ("C", None),
            ("POSIX", None),
            ("abcdef", None),
            ("zh-Hans-CN-x", None),
            ("-", None),
        ],
    )
    def test_normalize_tag(self, raw: str, expected: str | None) -> None:
        """POSIX 写法应转换为 BCP-47 风格"""
        assert i18n.normalize_tag(raw) == expected


class TestNegotiate:
    """受支持语言协商"""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (None, None),
            ("zh-Hans", "zh-Hans"),
            ("zh_CN.UTF-8", "zh-Hans"),
            ("zh-TW", "zh-Hans"),
            ("zh-Hant", "zh-Hans"),
            ("en_US", "en"),
            ("ja_JP", None),
            ("C", None),
        ],
    )
    def test_negotiate(self, raw: str | None, expected: str | None) -> None:
        """繁体暂时回落到简体，其他未知语言返回 None"""
        assert i18n.negotiate(raw) == expected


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


class TestEnvDetection:
    """环境变量语言探测"""

    def test_lc_all_wins_over_lang(self) -> None:
        """LC_ALL 优先于 LANG"""
        env = {"LC_ALL": "zh_CN.UTF-8", "LANG": "en_US.UTF-8"}
        assert i18n.detect_env_language(env) == "zh-Hans"

    def test_lc_messages(self) -> None:
        """LC_MESSAGES 生效"""
        assert i18n.detect_env_language({"LC_MESSAGES": "en_US.UTF-8"}) == "en"

    def test_language_list_uses_first_supported(self) -> None:
        """LANGUAGE 的冒号列表取第一个可用项"""
        assert i18n.detect_env_language({"LANGUAGE": "ja_JP:zh_CN:en"}) == "zh-Hans"

    def test_language_list_without_supported_item(self) -> None:
        """LANGUAGE 全部不可用时继续看 LANG"""
        env = {"LANGUAGE": "ja_JP:ko_KR", "LANG": "en_US.UTF-8"}
        assert i18n.detect_env_language(env) == "en"

    def test_c_locale_forces_english(self) -> None:
        """LC_ALL=C 视为英文"""
        assert i18n.detect_env_language({"LC_ALL": "C"}) == "en"

    def test_empty_values_are_skipped(self) -> None:
        """空值被忽略"""
        assert i18n.detect_env_language({"LC_ALL": "", "LANG": "  "}) is None

    def test_no_variables(self) -> None:
        """没有任何语言变量时返回 None"""
        assert i18n.detect_env_language({}) is None


class TestSystemDetection:
    """系统语言探测"""

    def test_unix_locale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Linux 下读取 LC_MESSAGES"""
        monkeypatch.setattr(
            locale, "getlocale", lambda category=None: ("zh_CN", "UTF-8")
        )
        assert i18n._unix_locale_language() == "zh-Hans"

    def test_unix_locale_fallback_category(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """不支持 LC_MESSAGES 时退回默认类别"""

        def fake_getlocale(category: int | None = None) -> tuple[str, str]:
            """模拟平台不支持 LC_MESSAGES 的情况"""
            if category is not None:
                raise ValueError("unsupported")
            return ("en_US", "UTF-8")

        monkeypatch.setattr(locale, "getlocale", fake_getlocale)
        assert i18n._unix_locale_language() == "en"

    def test_unix_locale_without_lc_messages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """平台没有 LC_MESSAGES 时退回默认类别"""
        monkeypatch.delattr(locale, "LC_MESSAGES", raising=False)

        def fake_getlocale(category: int | None = None) -> tuple[str, str]:
            """只接受默认类别，确认没有传入不存在的 LC_MESSAGES"""
            assert category is None
            return ("en_US", "UTF-8")

        monkeypatch.setattr(locale, "getlocale", fake_getlocale)
        assert i18n._unix_locale_language() == "en"

    def test_unix_locale_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """系统未设置语言时返回 None"""
        monkeypatch.setattr(locale, "getlocale", lambda category=None: (None, None))
        assert i18n._unix_locale_language() is None

    def test_langid_chinese(self) -> None:
        """中文 LANGID 映射为简体中文"""
        assert i18n._language_from_langid(0x0804) == "zh-Hans"
        assert i18n._language_from_langid(0x0409) == "en"

    def test_windows_ui_language_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """windll 不可用时返回 None（不依赖宿主平台）"""
        monkeypatch.setattr(ctypes, "windll", None, raising=False)
        assert i18n._windows_ui_language() is None

    def test_windows_ui_language_call_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """调用 Windows API 失败时返回 None"""

        class FakeKernel:
            """模拟调用失败的 kernel32"""

            def GetUserDefaultUILanguage(self) -> int:  # noqa: N802
                """模拟 API 异常"""
                raise OSError("boom")

        class FakeWinDLL:
            """模拟 windll"""

            kernel32 = FakeKernel()

        monkeypatch.setattr(ctypes, "windll", FakeWinDLL(), raising=False)
        assert i18n._windows_ui_language() is None

    def test_windows_ui_language_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Windows API 返回中文 LANGID"""

        class FakeKernel:
            """模拟返回中文 LANGID 的 kernel32"""

            def GetUserDefaultUILanguage(self) -> int:  # noqa: N802
                """返回简体中文的 LANGID"""
                return 0x0804

        class FakeWinDLL:
            """模拟 windll"""

            kernel32 = FakeKernel()

        monkeypatch.setattr(ctypes, "windll", FakeWinDLL(), raising=False)
        assert i18n._windows_ui_language() == "zh-Hans"

    def test_detect_system_language_windows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Windows 分支使用 UI 语言"""
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(i18n, "_windows_ui_language", lambda: "zh-Hans")
        assert i18n.detect_system_language() == "zh-Hans"

    def test_detect_system_language_linux(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POSIX 分支读取 locale"""
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(i18n, "_unix_locale_language", lambda: "en")
        assert i18n.detect_system_language() == "en"


class TestResolveLanguage:
    """优先级归并"""

    def test_cli_wins(self) -> None:
        """--lang 最高优先"""
        env = {"NASPHOTOSYNC_LANG": "zh-Hans", "LANG": "zh_CN.UTF-8"}
        assert i18n.resolve_language("en", "zh-Hans", env, "zh-Hans") == "en"

    def test_env_override_wins_over_config(self) -> None:
        """NASPHOTOSYNC_LANG 优先于配置"""
        env = {"NASPHOTOSYNC_LANG": "en", "LANG": "zh_CN.UTF-8"}
        assert i18n.resolve_language(None, "zh-Hans", env, None) == "en"

    def test_config_wins_over_env_locale(self) -> None:
        """配置语言优先于环境 locale"""
        env = {"LANG": "zh_CN.UTF-8"}
        assert i18n.resolve_language(None, "en", env, None) == "en"

    def test_env_locale_used_when_config_auto(self) -> None:
        """配置为 auto 时使用环境 locale"""
        env = {"LANG": "zh_CN.UTF-8"}
        assert i18n.resolve_language(None, "auto", env, None) == "zh-Hans"

    def test_system_language_fallback(self) -> None:
        """环境无信息时使用系统语言"""
        assert i18n.resolve_language(None, "auto", {}, "zh-Hans") == "zh-Hans"

    def test_default_is_english(self) -> None:
        """全部不可用时兜底英文"""
        assert i18n.resolve_language(None, "auto", {}, None) == "en"

    def test_invalid_cli_and_env_are_skipped(self) -> None:
        """非法候选值不会中断判定"""
        env = {"NASPHOTOSYNC_LANG": "ja-JP", "LANG": "en_US.UTF-8"}
        assert i18n.resolve_language("ja-JP", "auto", env, None) == "en"

    def test_auto_values_are_ignored(self) -> None:
        """auto 表示不覆盖"""
        assert i18n.resolve_language("auto", "auto", {}, None) == "en"

    def test_invalid_config_falls_through(self) -> None:
        """配置值非法时继续看环境"""
        env = {"LC_ALL": "zh_CN.UTF-8"}
        assert i18n.resolve_language(None, "ja-JP", env, None) == "zh-Hans"


class TestCatalogLoading:
    """目录加载"""

    def test_source_language_returns_empty(self) -> None:
        """英文没有目录文件"""
        assert i18n.load_catalog("en") == {}

    def test_unknown_language_returns_empty(self) -> None:
        """未知语言返回空目录"""
        assert i18n.load_catalog("xx") == {}

    def test_real_catalog_is_valid(self) -> None:
        """仓库中的中文目录可以被解析"""
        assert isinstance(i18n.load_catalog("zh-Hans"), dict)

    def test_read_failure_warns(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """读取文件失败时返回空目录并记录警告"""

        class BrokenTraversable:
            """模拟读取失败的资源对象"""

            def joinpath(self, *_parts: str) -> BrokenTraversable:
                """返回自身，模拟路径链"""
                return self

            def read_text(self, encoding: str) -> str:
                """模拟文件缺失"""
                raise OSError("missing")

        monkeypatch.setattr(
            i18n.resources, "files", lambda _package: BrokenTraversable()
        )
        assert i18n.load_catalog("zh-Hans") == {}
        assert "Failed to read language catalog" in caplog.text

    def test_invalid_json_warns(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """JSON 非法时返回空目录"""
        monkeypatch.setattr(
            i18n,
            "_read_catalog_text",
            lambda _name: "{not json",
            raising=False,
        )
        assert i18n.load_catalog("zh-Hans") == {}
        assert "is not valid JSON" in caplog.text

    def test_non_object_warns(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """顶层不是对象时返回空目录"""
        monkeypatch.setattr(
            i18n, "_read_catalog_text", lambda _name: "[]", raising=False
        )
        assert i18n.load_catalog("zh-Hans") == {}
        assert "must be a JSON object" in caplog.text

    def test_non_string_values_filtered(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """非字符串译文被丢弃"""
        monkeypatch.setattr(
            i18n,
            "_read_catalog_text",
            lambda _name: '{"A": "甲", "B": 2}',
            raising=False,
        )
        assert i18n.load_catalog("zh-Hans") == {"A": "甲"}


class TestActivate:
    """语言激活与 fallback 合并"""

    def test_activate_chinese(self) -> None:
        """激活简体中文"""
        assert i18n.activate("zh-Hans") == "zh-Hans"
        assert core_i18n.current_language() == "zh-Hans"

    def test_activate_traditional_maps_to_simplified(self) -> None:
        """繁体暂用简体"""
        assert i18n.activate("zh-Hant") == "zh-Hans"

    def test_activate_unknown_falls_back(self) -> None:
        """未知语言回落到英文"""
        assert i18n.activate("xx") == "en"

    def test_fallback_chain_merges_catalogs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """fallback 链从英文开始逐层覆盖"""

        def fake_load(tag: str) -> dict[str, str]:
            """按语言返回不同目录"""
            return {
                "en": {"A": "a-en", "B": "b-en"},
                "zh-Hans": {"A": "a-zh"},
            }.get(tag, {})

        monkeypatch.setattr(i18n, "load_catalog", fake_load)
        i18n.activate("zh-Hans")
        assert core_i18n.tr("A") == "a-zh"
        assert core_i18n.tr("B") == "b-en"


class TestArgvScan:
    """启动期参数预扫描"""

    def test_no_lang_option(self) -> None:
        """未出现 --lang"""
        assert i18n.language_from_argv(["status"]) is None

    def test_separate_value(self) -> None:
        """--lang 后跟取值"""
        assert i18n.language_from_argv(["--lang", "en", "status"]) == "en"

    def test_equals_form(self) -> None:
        """--lang=取值 形式"""
        assert i18n.language_from_argv(["--lang=zh-Hans"]) == "zh-Hans"

    def test_missing_value(self) -> None:
        """--lang 位于末尾时没有取值"""
        assert i18n.language_from_argv(["status", "--lang"]) is None

    def test_setup_startup_activates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """启动期按环境与参数激活语言"""
        monkeypatch.setattr(i18n, "detect_system_language", lambda: "en")
        monkeypatch.setenv("NASPHOTOSYNC_LANG", "zh-Hans")
        assert i18n.setup_startup(["status"]) == "zh-Hans"
        assert core_i18n.current_language() == "zh-Hans"


class TestParsingEdgeCases:
    """内部辅助函数边界"""

    def test_candidate_rejects_non_string(self) -> None:
        """非字符串候选值被忽略"""
        assert i18n._candidate_tag(123) is None
        assert i18n._candidate_tag(None) is None

    def test_candidate_accepts_c_locale(self) -> None:
        """C/POSIX 视为英文"""
        assert i18n._candidate_tag("C") == "en"
        assert i18n._candidate_tag("POSIX") == "en"

    def test_activate_appends_english_when_chain_lacks_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """fallback 链没有英文时补上终点"""
        fake_registry = {
            **i18n.LANGUAGES,
            "xx": i18n.Language(
                tag="xx", native="Test", catalog="xx.json", fallback=None
            ),
            "yy": i18n.Language(
                tag="yy", native="Test", catalog=None, fallback="missing"
            ),
        }
        monkeypatch.setattr(i18n, "LANGUAGES", fake_registry)
        monkeypatch.setattr(i18n, "load_catalog", lambda _tag: {})
        assert i18n.activate("xx") == "xx"
        assert core_i18n.current_language() == "xx"
        assert i18n.activate("yy") == "yy"
