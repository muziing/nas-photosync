#!/usr/bin/env python3
"""
跨平台功能冒烟测试入口

在隔离的临时目录中复用 ``nasphotosync`` 的用户行为，覆盖：

- 配置模板（全部 profile、已有配置拒绝写入/``--force``、非 TTY 交互、v1→v2
  迁移、非 UTF-8 配置）与离线预检错误；
- ``inspect`` / ``preview`` / ``feedback-test --check-only``，含 HEIF、视频、
  侧车文件与 ``media.include_videos: false``；
- ``local`` / ``sftp`` / ``webdav`` 三种后端的 ``doctor``、在线 dry-run 零写入、
  首次同步、状态、核验、审计、对账、账本拉取/导出、真正重建缓存与二次快速跳过；
- 外部钩子 ``started`` / ``success`` / ``no_photos`` 事件；
- ``watch`` 单次/循环同步、无卡超时退出码与 POSIX 信号退出；
- 锁冲突、未知设备、目标不可写、非法配置/参数等失败路径；
- ``verify-card`` 的 ``safe`` / ``likely_safe`` / ``incomplete`` / ``not_safe`` /
  ``error`` 判定，含 ``--strict-ignored``、DCIM 外媒体、缺失与未上传文件；
- 本地后端的 ``audit`` 缺失/内容变化/未登记检测、``reconcile`` 缺失检测、
  ``restore`` / ``ignore`` 与重新上传流程；
- 空卡、普通 U 盘、重复内容与同名不同内容冲突（原子不覆盖）；
- Linux ``system ... --dry-run`` 与 Windows 含空格/中文路径、非法配置编码、
  ``.cmd`` 启动器参数透传；
- 可选的真实 SD 卡只读 ``inspect`` / ``preview`` / ``dry-run``。

脚本支持 Linux 与 Windows。所有本地状态、缓存、日志和配置均位于独立测试
根目录；远程后端只使用显式指定且名称包含 ``smoke`` 的全新隔离根目录，写入
标记并在结束后清理。默认不改写真实配置、真实照片目录、真实账本目录，也不会
卸载真实 SD 卡。

典型用法::

    # 完全离线：只测试 local 后端，不需要 NAS 或真实 SD 卡
    uv run python devtools/smoke/functional_smoke.py

    # 三后端 + 真实卡只读检查
    STAMP=...
    uv run python devtools/smoke/functional_smoke.py \\
      --backends local,sftp,webdav \\
      --real-card /run/media/$USER/SD_CARD \\
      --sftp-config ~/.config/nas-photosync/config.yaml \\
      --sftp-remote-root "/volume1/.smoke-${STAMP}-sftp" \\
      --webdav-config ~/.config/nas-photosync/config.yaml \\
      --webdav-remote-root "/WebDAVTest/.smoke-${STAMP}-webdav"

退出码：0 全部通过；1 冒烟或清理失败；2 参数或环境错误。
"""

from __future__ import annotations

import sys
from pathlib import Path

_SMOKE_DIR = Path(__file__).resolve().parent
_DEVTOOLS_DIR = _SMOKE_DIR.parent
# 直接运行脚本时 sys.path[0] 是 devtools/smoke，会遮蔽标准库 platform；
# 先移除脚本目录，改为把 devtools/ 放到最前以导入 smoke 共享包。
if sys.path and Path(sys.path[0]).resolve() == _SMOKE_DIR:
    sys.path.pop(0)
if str(_DEVTOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVTOOLS_DIR))

from smoke.cli import main  # noqa: E402
from smoke.platform import configure_stdio  # noqa: E402

if __name__ == "__main__":
    configure_stdio()
    raise SystemExit(main())
