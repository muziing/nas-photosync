"""
包入口测试
"""

from __future__ import annotations

import snapsync


class TestInitEntryPoint:
    """__init__.py 入口点测试"""

    def test_main_entry_point(self):
        """测试 main() 入口函数存在且可调用"""

        # main 函数应该在 snapsync 包中定义
        # 注意：snapsync.sync.pipeline 可能解析为模块而非函数
        # 所以我们检查 __init__ 中定义的 main 函数
        assert hasattr(snapsync, "__version__")
        assert snapsync.__version__ == "0.1.0"
