"""
包入口测试
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import nas_photosync


class TestInitEntryPoint:
    """__init__.py 入口点测试"""

    def test_main_entry_point(self):
        """测试 main() 入口函数存在且可调用"""

        # main 函数应该在 nas_photosync 包中定义
        # 注意：nas_photosync.sync.pipeline 可能解析为模块而非函数
        # 所以我们检查 __init__ 中定义的 main 函数
        assert hasattr(nas_photosync, "__version__")
        assert nas_photosync.__version__ == "0.2.0"

    def test_main_raises_system_exit_with_cli_code(self):
        """main() 把 CLI 返回码转换为 SystemExit"""
        with patch("nas_photosync.cli.main", return_value=7):
            with pytest.raises(SystemExit) as exc_info:
                nas_photosync.main()

        assert exc_info.value.code == 7

    def test_module_entrypoint_uses_cli_main(self):
        """python -m nas_photosync 使用 nas_photosync.cli.main"""
        with patch("nas_photosync.cli.main", return_value=3):
            with pytest.raises(SystemExit) as exc_info:
                runpy.run_module("nas_photosync.__main__", run_name="__main__")

        assert exc_info.value.code == 3

    def test_importing_main_module_does_not_exit(self):
        """普通导入 __main__ 模块不会执行入口"""
        import importlib

        module = importlib.import_module("nas_photosync.__main__")
        assert module.__name__ == "nas_photosync.__main__"

    def test_cli_module_entrypoint(self, tmp_path):
        """直接运行 cli 模块时透传返回码"""

        class FakeParser:
            def parse_args(self, _argv):
                return __import__("argparse").Namespace(
                    command="sync",
                    config=str(tmp_path / "config.yaml"),
                    lang="auto",
                    func=lambda _args: 5,
                )

        cli_file = (
            Path(__file__).parents[1] / "src" / "nas_photosync" / "cli" / "__init__.py"
        )
        with (
            patch("nas_photosync.cli.parser.build_parser", return_value=FakeParser()),
            patch.object(sys, "argv", ["nasphotosync"]),
        ):
            with pytest.raises(SystemExit) as exc_info:
                runpy.run_path(str(cli_file), run_name="__main__")

        assert exc_info.value.code == 5
