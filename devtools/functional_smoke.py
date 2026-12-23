#!/usr/bin/env python3
"""
跨平台功能冒烟测试入口

在隔离的临时目录中复用 ``nasphotosync`` 的用户行为，覆盖：

- 配置模板生成与离线预检错误；
- ``inspect`` / ``preview`` / ``feedback-test --check-only``；
- ``local`` / ``sftp`` / ``webdav`` 三种后端的 ``doctor``、在线 dry-run、
  首次同步、状态、核验、审计、对账、账本拉取/导出、缓存重建与二次快速跳过；
- 外部钩子 ``started`` / ``success`` / ``no_photos`` 事件；
- ``watch`` 单次同步与无卡超时退出码；
- 空卡、普通 U 盘、重复内容与同名不同内容冲突（原子不覆盖）；
- 可选的真实 SD 卡只读 ``inspect`` / ``preview`` / ``dry-run``。

脚本支持 Linux 与 Windows。所有本地状态、缓存、日志和配置均位于独立测试
根目录；远程后端只使用显式指定且名称包含 ``smoke`` 的全新隔离根目录，写入
标记并在结束后清理。默认不改写真实配置、真实照片目录、真实账本目录，也不会
卸载真实 SD 卡。

典型用法::

    # 完全离线：只测试 local 后端，不需要 NAS 或真实 SD 卡
    uv run python devtools/functional_smoke.py

    # 三后端 + 真实卡只读检查
    STAMP=...
    uv run python devtools/functional_smoke.py \\
      --backends local,sftp,webdav \\
      --real-card /run/media/$USER/DA0C-005E \\
      --sftp-config ~/.config/nas-photosync/config.yaml \\
      --sftp-remote-root "/vol1/1000/.smoke-${STAMP}-sftp" \\
      --webdav-config ~/.config/nas-photosync/config.yaml \\
      --webdav-remote-root "/WebDAV_Files/.smoke-${STAMP}-webdav"

退出码：0 全部通过；1 冒烟或清理失败；2 参数或环境错误。
"""

from __future__ import annotations

import sys
from pathlib import Path

_DEVTOOLS_DIR = Path(__file__).resolve().parent
if str(_DEVTOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVTOOLS_DIR))

from smoke.cli import main  # noqa: E402
from smoke.platform import configure_stdio  # noqa: E402

if __name__ == "__main__":
    configure_stdio()
    raise SystemExit(main())
