# SnapSync 文档索引

> 文档类型：索引
> 状态：当前
> 最后更新：2026-12-11

本文是 SnapSync 的文档地图。按读者角色选择入口，避免把设计文档当成
用户手册，也避免在多个文档中寻找同一个事实。

## 按角色阅读

| 角色 | 入口 | 说明 |
|---|---|---|
| 软件用户 | [`../README.md`](../README.md) | 安装、配置、使用、FAQ、退出码 |
| 开发者 / 维护者 | [`development.md`](development.md) | 开发环境、流水线、扩展方式、测试、构建、约定 |
| 进度与质量 | [`progress.md`](progress.md) | 当前进度、待验收/未实现清单、覆盖率与架构评估 |
| 架构与模块 | [`architecture.md`](architecture.md) | 包结构、依赖方向、运行时装配、测试结构 |
| 数据与恢复设计 | [`ledger-design.md`](ledger-design.md) | 账本、缓存、删除/恢复、对账/审计、多机扩展 |
| 快速跳过设计 | [`fast-skip-design.md`](fast-skip-design.md) | L0/L1 分类、滚动校验、漏传边界 |
| 相机卡识别设计 | [`card-detection-design.md`](card-detection-design.md) | DCF/EXIF 识别、udev、卷枚举、`inspect`、验收记录 |
| `watch` 模式设计 | [`watch-mode-design.md`](watch-mode-design.md) | 单次等待、锁、卸载、平台差异、Windows 验收 |
| 声音与通知设计 | [`audio-notification-design.md`](audio-notification-design.md) | 桌面音频、系统通知、蜂鸣器回退、配置模型 |
| 多卡队列草案 | [`multi-card-queue-design.md`](multi-card-queue-design.md) | 下一阶段设计，未实现、未验证 |
| Windows 实机验收 | [`windows-test-plan.md`](windows-test-plan.md) | 批量回归清单、验收步骤、配置模板、判定标准 |

## 文档状态

| 文档 | 状态 | 权威范围 |
|---|---|---|
| [`../README.md`](../README.md) | 当前 | 用户安装、配置字段、日常命令、FAQ |
| [`development.md`](development.md) | 当前 | 开发流程、代码结构、测试、构建、开发约定 |
| [`progress.md`](progress.md) | 当前快照（2026-12-11） | 进度总览、待验收/未实现清单、质量指标、架构评估 |
| [`architecture.md`](architecture.md) | 当前 | 包结构、依赖规则、运行时装配 |
| [`ledger-design.md`](ledger-design.md) | 当前 | 账本数据模型与恢复语义 |
| [`fast-skip-design.md`](fast-skip-design.md) | 当前（Linux、Windows 均已实测） | 快速跳过算法与边界 |
| [`card-detection-design.md`](card-detection-design.md) | 当前（含历史迁移记录；Windows P-01～P-03 已回归） | 相机卡识别与自动触发 |
| [`watch-mode-design.md`](watch-mode-design.md) | 当前 `watch` 流程；Windows 2026-12-11 已实测 | `watch` 生命周期与平台差异 |
| [`audio-notification-design.md`](audio-notification-design.md) | 当前（Linux/Windows 均已实测；Windows 通知回退气泡） | 声音与桌面通知设计 |
| [`multi-card-queue-design.md`](multi-card-queue-design.md) | 草案 | 多卡队列未来设计 |
| [`windows-test-plan.md`](windows-test-plan.md) | 已执行（2026-12-11 全量回归，R-06 BLOCKED） | 第 0 节清单、第 8 节结果与验收步骤 |

## 单一事实来源

| 事实 | 唯一权威来源 |
|---|---|
| 安装步骤、配置字段、用户命令、退出码 | [`../README.md`](../README.md) |
| 开发环境、常用开发命令、扩展步骤 | [`development.md`](development.md) |
| 当前进度、待验收/未实现清单、质量指标 | [`progress.md`](progress.md) |
| 包结构与依赖方向 | [`architecture.md`](architecture.md) |
| 账本事件、状态、恢复与审计语义 | [`ledger-design.md`](ledger-design.md) |
| 快速跳过判定与校验策略 | [`fast-skip-design.md`](fast-skip-design.md) |
| 相机卡识别规则、udev、卷枚举、`inspect` | [`card-detection-design.md`](card-detection-design.md) |
| `watch` 等待、锁、卸载、平台差异 | [`watch-mode-design.md`](watch-mode-design.md) |
| 声音/通知后端选择、降级链与文案 | [`audio-notification-design.md`](audio-notification-design.md) |
| 验收记录 | [`card-detection-design.md`](card-detection-design.md) 第 18 节、[`watch-mode-design.md`](watch-mode-design.md) 第 14.2 节 |
| 历史实施过程 | [`archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md) |

设计文档只解释“为什么”和“数据格式”，不重复 README 的完整配置示例和
命令清单；需要时使用相对链接。

## 文档状态约定

- **当前**：与当前代码一致，可作为实现依据。
- **当前（含历史记录）**：主体为当前实现，文末保留迁移/评审/验收历史。
- **草案**：尚未实现，不得据此判断当前行为。
- **历史已验证，重构后待回归**：验收发生在 2026-12-09 重构之前，结论仍
  有参考价值，但重构后需要在目标平台重新确认。
- **已执行（2026-12-11 全量回归）**：Windows 侧 R-01–R-36 已按当前版本重新
  执行，结果见 [`windows-test-plan.md`](windows-test-plan.md) 第 8 节。
- **归档**：过程记录或已被取代的文档，仅用于追溯，不进入主阅读路径。

## 归档

- [`archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md)：
  `watch` 模式 Phase 1–8 的 AI 实施跟踪、会话日志与逐阶段任务清单。
  该文档中的模块路径和配置字段反映实施当时的状态，不代表当前实现。
