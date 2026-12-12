# SnapSync 开发文档

> 文档类型：开发文档入口
> 状态：当前
> 读者：维护者、贡献者、需要修改或调试 SnapSync 的开发者
> 最后更新：2026-12-12

本目录面向要修改 SnapSync 代码的人，回答「怎么开发、代码在哪、改哪里、
怎么验证」。用户安装、配置和使用说明在 [`../user/README.md`](../user/README.md)。

---

## 1. 推荐阅读顺序

```text
项目根 README.md            知道工具做什么
  → development.md          能跑起来、找到代码
  → architecture.md         理解分层、依赖方向和运行时装配
  → design/*.md             按任务阅读对应设计
  → progress.md             当前进度、待验收、质量指标
```

---

## 2. 文档地图

| 文档 | 内容 |
|---|---|
| [`development.md`](development.md) | 开发环境、常用命令、代码结构、扩展方式、测试、构建、开发约定 |
| [`architecture.md`](architecture.md) | 包结构、依赖方向、运行时装配、测试结构 |
| [`progress.md`](progress.md) | 当前进度、待验收/未实现清单、覆盖率、质量指标 |
| [`design/ledger-design.md`](design/ledger-design.md) | 账本、缓存、删除/恢复、对账/审计、多机扩展 |
| [`design/fast-skip-design.md`](design/fast-skip-design.md) | L0/L1 分类、滚动校验、漏传边界 |
| [`design/card-detection-design.md`](design/card-detection-design.md) | DCF/EXIF 识别、udev、卷枚举、`inspect`、验收记录 |
| [`design/watch-mode-design.md`](design/watch-mode-design.md) | 单次等待、锁、卸载、平台差异、Windows 验收 |
| [`design/audio-notification-design.md`](design/audio-notification-design.md) | 音频、桌面通知、蜂鸣器回退、配置模型 |
| [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) | 下一阶段多卡队列草案，未实现、未验证 |
| [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) | Windows 批量回归清单、验收步骤、配置模板、判定标准 |
| [`archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md) | `watch` 模式实施过程记录，仅用于追溯 |

---

## 3. 单一事实来源

| 事实 | 唯一权威来源 |
|---|---|
| 用户安装步骤、平台差异 | [`../user/install-*.md`](../user/README.md) |
| 配置字段、默认值、适用平台 | [`../user/configuration.md`](../user/configuration.md) |
| 用户命令、参数、退出码 | [`../user/commands.md`](../user/commands.md) |
| 日常使用、快速跳过、卸载、通知 | [`../user/daily-use.md`](../user/daily-use.md)、[`../user/notifications.md`](../user/notifications.md) |
| 账本的用户语义与恢复操作 | [`../user/ledger-and-recovery.md`](../user/ledger-and-recovery.md) |
| 账本事件、状态、审计内部语义 | [`design/ledger-design.md`](design/ledger-design.md) |
| 快速跳过算法与边界 | [`design/fast-skip-design.md`](design/fast-skip-design.md) |
| 相机卡识别规则、udev、卷枚举 | [`design/card-detection-design.md`](design/card-detection-design.md) |
| `watch` 生命周期、锁、卸载、平台差异 | [`design/watch-mode-design.md`](design/watch-mode-design.md) |
| 声音/通知后端选择与文案 | [`design/audio-notification-design.md`](design/audio-notification-design.md) |
| 开发环境、测试、构建、约定 | [`development.md`](development.md) |
| 包结构与依赖方向 | [`architecture.md`](architecture.md) |
| 当前进度、待验收、质量指标 | [`progress.md`](progress.md) |
| 验收记录 | [`design/card-detection-design.md`](design/card-detection-design.md) 第 18 节、[`design/watch-mode-design.md`](design/watch-mode-design.md) 第 14.2 节 |
| Windows 回归结果 | [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) 第 8 节 |
| 历史实施过程 | [`archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md) |

设计文档只解释「为什么」和「数据格式」，不复制用户文档的完整配置示例和
命令清单；需要时使用相对链接。

---

## 4. 修改代码时的文档同步

| 改动类型 | 需要更新 |
|---|---|
| 新增 / 修改配置字段 | `src/snapsync/app/config_defaults.py`、`../user/configuration.md`；必要时更新 `config.py` 校验 |
| 新增 / 修改 CLI 命令或参数 | `src/snapsync/cli/parser.py`、`../user/commands.md` |
| 改变平台安装步骤或前置条件 | 对应的 `../user/install-*.md` |
| 改变用户可见的同步行为 | `../user/daily-use.md`、相关设计文档、`progress.md` |
| 改变账本/恢复语义 | `../user/ledger-and-recovery.md`、`design/ledger-design.md` |
| 改变识别规则 | `../user/supported-cards.md`、`design/card-detection-design.md` |
| 改变声音/通知行为 | `../user/notifications.md`、`design/audio-notification-design.md` |
| 新增验收结果 | 对应设计文档的验收章节、`progress.md`、`test-plans/` |

---

## 5. 文档维护约定

- 所有文档在标题下保留元数据：

  ```markdown
  > 文档类型：
  > 状态：
  > 最后更新：
  ```

- 用户文档不解释内部算法和数据模型；需要时链接到 `design/`；
- 开发文档不复制完整的用户配置表和命令清单；需要时链接到 `../user/`；
- 使用相对链接，不写死仓库绝对路径；
- 章节引用尽量指向标题锚点或明确章节名，避免「第 X 节」在改章节后失效；
- 文档链接由 `tests/test_docs_links.py` 检查，修改文档后运行：

  ```bash
  .venv/bin/python -m pytest tests/test_docs_links.py -q --no-cov
  ```

- 模块/类/函数 docstring 由 `scripts/check-docstrings.py` 检查，pre-commit
  自动执行；也可以手动运行：

  ```bash
  .venv/bin/python scripts/check-docstrings.py
  ```

---

## 6. 文档状态约定

- **当前**：与当前代码一致，可作为实现依据；
- **当前（含历史记录）**：主体为当前实现，文末保留迁移/评审/验收历史；
- **草案**：尚未实现，不得据此判断当前行为；
- **历史已验证，重构后待回归**：验收发生在重构之前，结论仍有参考价值，
  但需要在目标平台重新确认；
- **归档**：过程记录或已被取代的文档，仅用于追溯，不进入主阅读路径。

---

## 7. 归档

- [`archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md)：
  `watch` 模式 Phase 1–8 的 AI 实施跟踪、会话日志与逐阶段任务清单。
  该文档中的模块路径和配置字段反映实施当时的状态，不代表当前实现。
