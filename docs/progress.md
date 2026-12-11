# SnapSync 开发进度与质量快照

> 文档类型：进度快照
> 状态：当前（2026-12-11，代码基线 `4636413`）
> 最后更新：2026-12-11
> 适用平台：Linux / Windows
>
> 本文只回答“做到哪一步、质量如何、还缺什么”。功能语义、配置字段和
> 验收步骤仍以对应设计/验收文档为准：
> [`README.md`](../README.md)、[`docs/README.md`](README.md)、
> [`development.md`](development.md)、[`architecture.md`](architecture.md)、
> [`card-detection-design.md`](card-detection-design.md)、
> [`watch-mode-design.md`](watch-mode-design.md)、
> [`windows-test-plan.md`](windows-test-plan.md)。

---

## 1. 结论

核心同步链路已经完整跑通：

```text
识别相机卡 → 快速跳过已上传照片 → 本地缓存 → 上传 NAS
→ 写只追加账本 → 更新清单 → 提示音/桌面通知 → 按策略卸载
```

Linux 与 Windows 均已完成真实相机卡上传验证；当前剩余工作集中在
**硬件组合验收、多卡能力、外围界面和少量架构收敛**，不是主流程缺失。

---

## 2. 功能进度

### 2.1 已实现并已实机验证

| 能力 | 验证范围 | 证据 |
|---|---|---|
| Linux 内置 mmc / USB 读卡器识别 | 真实相机卡、U 盘负例、udev 自动触发 | [`card-detection-design.md`](card-detection-design.md) 第 18 节 |
| Linux 桌面声音/通知 | `watch` 与 udev 登录态 | [`audio-notification-design.md`](audio-notification-design.md) 第 7 节 |
| 快速跳过与滚动校验 | 559 张 L0 命中、0 新建；Windows 1790 张 | [`fast-skip-design.md`](fast-skip-design.md) 第 5、8 节 |
| NAS 只追加账本、缓存重建、对账/审计 | Linux 实机 + 自动化测试 | [`ledger-design.md`](ledger-design.md) |
| 自动卸载、操作锁冲突 | Linux 实机 | [`card-detection-design.md`](card-detection-design.md) 第 18 节 |
| Windows `watch` | 内置 SDXC + USB 读卡器，1790 张 / 15.9 GiB | [`windows-test-plan.md`](windows-test-plan.md) 第 8 节 |
| Windows 声音/通知 | Toast 不可用时气泡回退；中文/多行/特殊字符 | [`windows-test-plan.md`](windows-test-plan.md) R-24～R-32 |
| CLI 全命令族 | `sync`/`watch`/`inspect`/`status`/`ledger`/`rebuild`/`reconcile`/`audit`/`restore`/`ignore` | 单元测试 + 集成测试 |

### 2.2 已实现、但尚未完成实机验收或补测

| 项目 | 代码状态 | 缺口 | 建议 |
|---|---|---|---|
| 真实 RAW-only 卡 | 扫描/扩展名/文件头识别已实现；混合 JPG+NEF 已实测 | 没有“只有 NEF/CR3 等 RAW”的实卡 | 借一张 RAW-only 卡跑完整上传与二次运行 |
| 多张相机卡同时插入 | 代码按路径排序只处理第一张，其余记日志；单测覆盖 | 没有第二张相机卡做实机告警验证 | 两卡同时插入，确认“只处理第一张 + 明确提示” |
| 固定盘读卡器 / BusType 失败 | 支持显式 `--mount-point`；Windows 回归 R-06 BLOCKED | 无“Windows 识别为固定盘”的读卡器硬件 | 保留为待验证，不要写成已通过 |
| 专用蜂鸣器硬件 | `sound.mode: buzzer` 与降级链已实现 | 只在 Windows `winsound.Beep` 上确认可听 | 在带独立蜂鸣器的机器上验证 |
| 已注册 AUMID 的 Toast | AUMID 检测 + Toast 发送已实现 | 测试机未注册 AUMID，只验证了气泡回退 | 如未来做注册，再验原生 Toast 名称/图标 |
| PowerShell 7 原生 Toast | 已知 PS7 不支持 `ContentType=WindowsRuntime` | 仅验证“自动回退气泡”，原生 Toast 不可用 | 保持现状即可，属于平台限制 |
| Windows 超长路径/策略 | 依赖系统长路径策略 | 未做长路径、只读卡等边界实测 | 纳入后续 Windows 回归清单 |
| 部署脚本 | udev/systemd/PowerShell 脚本已提供 | 脚本语法与安装/卸载冒烟已进 pytest；真实 udev/NAS/Windows 仍需手工 | 保留手工实机验收 |

### 2.3 已设计、尚未开始实现

| 计划项 | 当前状态 | 文档 |
|---|---|---|
| 多卡顺序队列 | 设计草案；当前版本明确只支持单卡 | [`multi-card-queue-design.md`](multi-card-queue-design.md) |
| Web 界面查看上传历史 | 路线图长期方向 | [`development.md`](development.md) 第 12 节 |
| 常驻监听/托盘 GUI | 未实现；`watch` 是单次运行 | [`watch-mode-design.md`](watch-mode-design.md) 第 15 节 |
| Windows 安装包 | 未实现，当前依赖 uv + Python | [`development.md`](development.md) 第 12 节 |
| PTP/MTP 相机协议 | 明确不支持，只支持磁盘形式挂载 | [`README.md`](../README.md) 平台限制 |
| 多机账本 `claim` 原子占位 | 格式已预留，未实现 | [`ledger-design.md`](ledger-design.md) 第 10 节 |
| recent 短期去重标记 | 已评审，当前决定不实现 | [`multi-card-queue-design.md`](multi-card-queue-design.md) 第 7 节 |
| AUMID 注册（开始菜单快捷方式） | 已评审，当前决定不做，保留气泡回退 | [`audio-notification-design.md`](audio-notification-design.md) 第 9 节 |

### 2.4 明确的范围外能力

- Windows 自动触发、自动卸载、开机自启；
- 多卡并行读写；
- PTP/MTP 相机；
- 托盘常驻与 exe 打包；
- 对外发布前的配置向后兼容。

---

## 3. 测试与质量

### 3.1 覆盖率

| 指标 | Linux | Windows |
|---|---|---|
| pytest | 808 passed，4 skipped | 待回归（新增脚本测试含平台跳过项） |
| 行覆盖率 | 99.98% | 以 Windows 回归记录为准 |
| 分支覆盖率 | 99.45% | 未单独统计 |
| 跳过原因 | 3 项 `msvcrt` 字节范围锁 + 1 项缺少 `pwsh` | 待回归 |

Linux 与 Windows 的跳过项互补，合起来覆盖两端平台分支。

### 3.2 尚未覆盖的代码点

| 位置 | 内容 | 影响 |
|---|---|---|
| `sync/fastskip.py:310` | 清单中已存在“仅大小写不同”的重复行时记录 DEBUG | 防御性分支，行为安全，仅未触发 |
| `platforms/feedback.py` | “显示挂载点”在开始/卸载通知中的两个分支；失败通知带日志路径的分支 | 文案分支，不影响主流程 |
| `platforms/session.py` | 空 `unix:path=` 条目、总线地址无法解析出路径的分支 | 环境探测边界，已有相邻用例 |

### 3.3 质量门禁

- `ruff check`、`ruff format --check`：通过；
- `mypy src`（strict）：通过；
- pre-commit：ruff + mypy + pytest 本地执行；
- 总体覆盖率门禁：99%（`fail_under = 99`）；
- 行覆盖率门禁：99%，分支覆盖率门禁：99%，由
  `scripts/check-coverage.py` 在 pre-commit 中分别检查；
- `tests/integration/test_scripts.py` 覆盖脚本静态检查与安装/卸载冒烟：
  `bash -n`、shellcheck、`systemd-analyze verify`、`udevadm verify`、
  Windows 配置模板解析，以及 mount namespace 内的安装/卸载流程；
- 尚无 CI 配置。

建议：把门禁提高到“行/分支均不低于当前基线”，并在 CI 中执行 Linux 测试；
Windows 可用独立任务跑仅 Windows 用例。

---

## 4. 架构与可扩展性

### 4.1 包结构

| 包 | 文件 | 行数 | 实际依赖 |
|---|---:|---:|---|
| `core` | 4 | 299 | 无 |
| `platforms` | 9 | 1973 | `core` |
| `storage` | 4 | 1076 | `core` |
| `media` | 7 | 894 | `core` |
| `device` | 4 | 820 | `media` |
| `remote` | 2 | 901 | `core` |
| `ledger` | 2 | 337 | `core`、`remote`、`storage` |
| `sync` | 13 | 2502 | `core`、`device`、`ledger`、`media`、`platforms`、`remote`、`storage` |
| `app` | 10 | 1555 | 以上全部（组合根） |
| `cli` | 8 | 871 | `app`、`core` |

### 4.2 做得好的地方

- `core`、`storage`、`platforms` 依赖干净，平台差异基本集中在 `platforms/`；
- `SyncDeps` 工厂注入、`watch_once(sync_func=...)` 注入点、`RemoteBackend`
  抽象，使主流程可替换、可测试；
- 测试目录与源码包镜像，单元测试与 10 个集成测试分层清楚；
- 65 个源码模块全部有模块级中文 docstring；
- 所有函数参数与返回值都有类型注解，`mypy --strict` 通过。

### 4.3 耦合治理结果

2026-12-11 已完成：

- `app ↔ sync`：`watch` 编排上移到 `app/watch.py`；`sync` 通过
  `PipelineConfig` Protocol 读取配置，不再引用 `app`；
- `app ↔ device`：`device.lifecycle._maybe_eject_card()` 改为接收卸载
  策略字符串，不再引用 `app.config`；
- `device ↔ media`：扩展名常量集中到 `media/formats.py`，`media` 不再
  引用 `device`；
- `remote/ledger → media`：`PhotoFile` 移到 `core/photo.py`，NAS 导入编排
  移到 `sync/import_nas.py`；
- `cli → device/ledger/platforms/sync`：CLI 统一通过 `app/services.py`
  访问锁、挂载点、诊断和导入服务。

大文件拆分：

- `sync/pipeline.py` 675 → 约 409 行；`discovery`、`verify`、`hashing`、
  `upload` 阶段分别拆到对应模块；
- `sync/fastskip.py` 454 → 约 277 行；模型与阈值拆到 `fastskip_models.py`，
  健康检查拆到 `fastskip_health.py`；
- `app/config.py` 645 → 约 396 行；默认值、设置模型和解析器分别拆到
  `app/config_defaults.py`、`config_models.py`、`config_parsers.py`。

结论：**当前无包级循环依赖、无反向跨层导入，模块级也无导入环**。
剩余工作主要是继续降低单文件复杂度，不再是包边界问题。

---

## 5. 文档与代码文档化

### 5.1 文档现状

- 当前文档 11 篇 + 归档 1 篇，约 9200 行；`README.md` 面向用户，
  `docs/` 面向开发与设计；
- `docs/README.md` 提供按角色入口、文档状态和“单一事实来源”表；
- 近 200 个站内相对链接检查通过，0 个失效；
- 状态表分布在 `README.md`、`development.md` 9.5、`card-detection-design.md`
  18.3、`watch-mode-design.md` 14.2.1、`windows-test-plan.md` 第 8 节，
  当前内容一致，但存在多点维护的漂移风险；
- `architecture.md` 原先的依赖图与代码实际引用不一致，已在 2026-12-11
  按重构结果更新“实际依赖审计”。

### 5.2 代码文档化指标

| 指标 | 结果 |
|---|---|
| 模块 docstring | 65 / 65（100%） |
| 类 docstring | 51 / 51（100%） |
| 函数 docstring | 379 / 392（96.7%） |
| 参数类型注解 | 562 / 562（100%） |
| 返回值类型注解 | 392 / 392（100%） |
| `mypy --strict` | 通过 |

未写 docstring 的 13 个函数主要是 `__enter__`/`__exit__`、`__init__` 和
嵌套装饰器/闭包；3 个运行时工厂已在本轮补齐。

建议：在 ruff 中启用 `D`（pydocstyle）规则，至少要求模块、类、公开函数
有 docstring，避免后续回退。

---

## 6. 建议的下一步

1. **P0 验收**：RAW-only 卡、多卡同时插入、固定盘读卡器（R-06）、专用蜂鸣器；
2. **P1 能力**：按草案实现多卡顺序队列，并借此收敛 `sync` 与 `app` 的边界；
3. **P2 架构**：包级环、反向跨层依赖与大文件拆分均已完成；后续按需继续
   拆分 `sync` 内的批次/导入逻辑；
4. **P3 质量**：增加 CI 与 docstring 规则；行/分支覆盖率门禁、脚本语法与
   安装/卸载冒烟已完成；
5. **P4 外围**：Web 历史界面、托盘 GUI、Windows 安装包（按优先级再排期）。

路线图与设计细节分别见 [`development.md`](development.md) 第 12 节和
[`multi-card-queue-design.md`](multi-card-queue-design.md)。
