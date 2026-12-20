# NAS PhotoSync 开发文档

> 文档类型：开发文档入口
> 状态：当前
> 读者：维护者、贡献者、需要修改或调试 NAS PhotoSync 的开发者
> 最后更新：2026-12-20

> **读者提示**：本目录面向需要研究内部原理、修改代码或参与维护的开发者。
> 只想安装和使用 NAS PhotoSync，请先阅读 [用户指南](../user/README.md)。

本目录面向要修改 NAS PhotoSync 代码的人，回答「怎么开发、代码在哪、改哪里、
怎么验证」。用户安装、配置和使用说明在 [`../user/README.md`](../user/README.md)。

---

## 1. 推荐阅读顺序

```text
项目根 README.md            知道工具做什么
  → development.md          能跑起来、找到代码
  → architecture.md         理解分层、依赖方向和运行时装配
  → roadmap.md              知道当前优先级、计划和暂缓项
  → security-hardening.md   了解安全加固待办、阶段与验收要求
  → design/*.md             按任务阅读对应设计
```

---

## 2. 文档地图

| 文档 | 内容 |
|---|---|
| [`development.md`](development.md) | 开发环境、常用命令、代码结构、扩展方式、测试、构建、开发约定 |
| [`architecture.md`](architecture.md) | 包结构、依赖方向、运行时装配、测试结构 |
| [`roadmap.md`](roadmap.md) | 当前进度、已完成、待完成、候选/待评估、暂缓与非目标 |
| [`security-hardening.md`](security-hardening.md) | 安全加固待办、S0/S1/S2 阶段划分、验收项与实现记录 |
| [`release.md`](release.md) | 发布前门禁、版本 bump、TestPyPI/PyPI 操作、回滚 |
| [`design/project-positioning.md`](design/project-positioning.md) | 定位、目标用户、核心不变量、范围与非目标 |
| [`design/platform-support.md`](design/platform-support.md) | 平台矩阵、源卡/NAS 挂载、macOS 策略 |
| [`design/media-support.md`](design/media-support.md) | 照片/RAW/HEIF/视频、时间来源、卡识别影响 |
| [`design/library-integration.md`](design/library-integration.md) | Immich/PhotoPrism 集成、external library、hook |
| [`design/command-hooks-design.md`](design/command-hooks-design.md) | `hooks.commands` 外部命令钩子、事件、载荷与无头通知接入 |
| [`design/competitive-reference.md`](design/competitive-reference.md) | 竞品参照、商品化能力与护城河 |
| [`design/ledger-design.md`](design/ledger-design.md) | 账本、缓存、删除/恢复、对账/审计、多机扩展 |
| [`design/fast-skip-design.md`](design/fast-skip-design.md) | L0/L1 分类、滚动校验、漏传边界 |
| [`design/verify-card-design.md`](design/verify-card-design.md) | `verify-card` 只读备份核验、判定模型、输出与验收 |
| [`design/preview-design.md`](design/preview-design.md) | 本地 `preview` 只读预览、离线 dry-run 语义与文档同步清单 |
| [`design/card-detection-design.md`](design/card-detection-design.md) | DCF/EXIF/容器头识别、udev、`--automount` 自动挂载/卸载、卷枚举、`inspect`、验收记录 |
| [`design/watch-mode-design.md`](design/watch-mode-design.md) | 单次/常驻循环、锁、卸载、平台差异、Windows 验收 |
| [`design/audio-notification-design.md`](design/audio-notification-design.md) | 音频、桌面通知、蜂鸣器回退、配置模型 |
| [`design/upload-safety-design.md`](design/upload-safety-design.md) | 本地落盘、不覆盖改名、上传后校验、超时、临时文件与中断恢复 |
| [`design/backend-architecture.md`](design/backend-architecture.md) | 目标后端契约、local/SFTP/WebDAV、能力模型与扩展 |
| [`design/webdav-backend-design.md`](design/webdav-backend-design.md) | 原生 WebDAV 后端、可选依赖、配置、能力与验收计划 |
| [`design/docker-deployment-design.md`](design/docker-deployment-design.md) | 容器镜像、挂载契约、权限、卡片标识、分发、升级回滚 |
| [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) | PyPI 包名、Python 下限、产物内容、trusted publishing、系统集成命令 |
| [`design/photo-layout-design.md`](design/photo-layout-design.md) | 平铺/月度目录、时间来源、相对路径、混存与验收 |
| [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) | 下一阶段多卡队列草案，未实现、未验证 |
| [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) | Windows 批量回归清单、验收步骤、配置模板、判定标准 |
| [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) | NAS Docker 实机验收清单、结果、未覆盖项 |
| [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md) | fnOS WebDAV 实机验收清单、隔离约束、结果记录 |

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
| 相机卡识别规则、udev、自动挂载/卸载、卷枚举 | [`design/card-detection-design.md`](design/card-detection-design.md) |
| `watch` 生命周期、锁、卸载、平台差异 | [`design/watch-mode-design.md`](design/watch-mode-design.md) |
| 声音/通知后端选择与文案 | [`design/audio-notification-design.md`](design/audio-notification-design.md) |
| 本地落盘、不覆盖、上传后校验、超时与中断恢复 | [`design/upload-safety-design.md`](design/upload-safety-design.md) |
| 目标目录布局、月度目录、账本相对路径 | [`design/photo-layout-design.md`](design/photo-layout-design.md) |
| 原生 WebDAV 后端配置、能力、上传与账本语义 | [`design/webdav-backend-design.md`](design/webdav-backend-design.md) |
| 容器镜像结构、挂载、权限、分发与升级 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md) |
| PyPI 包名、Python 下限、产物内容、发布通道 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) |
| 发布检查、版本 bump、TestPyPI/PyPI 操作、回滚 | [`release.md`](release.md) |
| 开发环境、测试、构建、约定 | [`development.md`](development.md) |
| 包结构与依赖方向 | [`architecture.md`](architecture.md) |
| 当前进度、待完成事项、候选与暂缓/非目标 | [`roadmap.md`](roadmap.md) |
| 安全加固待办、阶段、验收项与完成状态 | [`security-hardening.md`](security-hardening.md) |
| `preview` 本地预览、离线 dry-run 语义与文档同步要求 | [`design/preview-design.md`](design/preview-design.md) |
| 项目定位、目标用户、非目标 | [`design/project-positioning.md`](design/project-positioning.md) |
| 平台支持矩阵、挂载策略、macOS 策略 | [`design/platform-support.md`](design/platform-support.md) |
| 照片/HEIF/视频范围 | [`design/media-support.md`](design/media-support.md) |
| Immich/PhotoPrism 集成 | [`design/library-integration.md`](design/library-integration.md) |
| 外部命令钩子配置、事件与载荷 | [`design/command-hooks-design.md`](design/command-hooks-design.md) |
| 竞品参照 | [`design/competitive-reference.md`](design/competitive-reference.md) |
| 验收记录 | [`design/card-detection-design.md`](design/card-detection-design.md) 第 18 节、[`design/watch-mode-design.md`](design/watch-mode-design.md) 第 14.2.1 节、[`design/verify-card-design.md`](design/verify-card-design.md) 第 16.1 节、[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) 第 4 节、[`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md) 第 5 节 |
| Windows 回归结果 | [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) 第 8 节 |
| NAS Docker 验收结果 | [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) 第 4 节 |
| fnOS WebDAV 验收结果 | [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md) 第 5 节 |

设计文档只解释「为什么」和「数据格式」，不复制用户文档的完整配置示例和
命令清单；需要时使用相对链接。

---

## 4. 修改代码时的文档同步

| 改动类型 | 需要更新 |
|---|---|
| 新增 / 修改配置字段 | `src/nas_photosync/app/config_defaults.py`、`../user/configuration.md`；需要校验时更新 `config.py` / `config_parsers.py` / `config_models.py` |
| 新增 / 修改 CLI 命令或参数 | `src/nas_photosync/cli/parser.py`、`cli/commands/`、`../user/commands.md` |
| 改变同步流水线阶段或结果状态 | `sync/pipeline.py` 与阶段模块、[`architecture.md`](architecture.md)、[`development.md`](development.md)、对应设计文档、`../user/commands.md` |
| 改变上传安全/缓存/journal 语义 | [`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/fast-skip-design.md`](design/fast-skip-design.md)、[`development.md`](development.md) |
| 改变 `verify-card` 判定或输出 | [`design/verify-card-design.md`](design/verify-card-design.md)、[`../user/commands.md`](../user/commands.md)、[`../user/ledger-and-recovery.md`](../user/ledger-and-recovery.md) |
| 改变 Python 版本下限、包元数据或产物内容 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)、[`release.md`](release.md)、`pyproject.toml`、`README*` |
| 改变系统集成（udev/systemd）安装方式或自动挂载/卸载 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)、[`design/card-detection-design.md`](design/card-detection-design.md)、`../user/install-linux-*.md`、`../user/commands.md` |
| 改变项目定位、范围或非目标 | [`design/project-positioning.md`](design/project-positioning.md)、[`roadmap.md`](roadmap.md) |
| 改变平台支持或挂载策略 | [`design/platform-support.md`](design/platform-support.md)、对应 `../user/install-*.md` |
| 改变容器镜像、挂载、权限或分发方式 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md)、`../user/install-nas-docker.md`、重新执行 [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) |
| 改变原生 WebDAV 后端能力或行为 | [`design/webdav-backend-design.md`](design/webdav-backend-design.md)、[`design/backend-architecture.md`](design/backend-architecture.md)、`../user/configuration.md`、`../user/configuration.en.md` |
| 改变支持的照片/HEIF/视频格式 | [`design/media-support.md`](design/media-support.md)、`../user/supported-cards.md` |
| 改变相册集成策略 | [`design/library-integration.md`](design/library-integration.md) |
| 改变外部命令钩子 | [`design/command-hooks-design.md`](design/command-hooks-design.md)、`../user/configuration.md` |
| 改变发布节奏或优先级 | [`roadmap.md`](roadmap.md) |
| 完成安全加固项或改变安全边界 | [`security-hardening.md`](security-hardening.md) 对应项与状态、相关设计/用户文档、[`roadmap.md`](roadmap.md) §4.4 |
| 改变平台安装步骤或前置条件 | 对应的 `../user/install-*.md` |
| 改变用户可见的同步行为 | `../user/daily-use.md`、相关设计文档 |
| 改变账本/恢复语义 | `../user/ledger-and-recovery.md`、`design/ledger-design.md` |
| 改变识别规则 | `../user/supported-cards.md`、`design/card-detection-design.md` |
| 改变声音/通知行为 | `../user/notifications.md`、`design/audio-notification-design.md` |
| 新增/修改用户可见文案 | 走 `tr()`/`trn()`，英文原文即 msgid，中文补 `src/nas_photosync/locales/zh-Hans.json` |
| 新增/修改脚本提示 | `scripts/i18n/en.sh` 与 `scripts/i18n/zh-Hans.sh` 同时补齐 |
| 新增验收结果 | 对应设计文档的验收章节、`test-plans/` |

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
- 用户文档的英文镜像放在 `../user/` 同目录、以 `.en.md` 结尾，中文先行、英文同步；
  本目录开发文档只保留中文，语言规则见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) 第 9 节；
- 使用相对链接，不写死仓库绝对路径；
- 历史迁移、实施记录和评审结论必须在所在章节或文档头部明确标记为历史，
  不再作为当前实现依据；本地过程文档放 `docs/dev/archive/`（已被 `.gitignore`
  和 sdist 排除），不提交跟踪；
- 文档链接由 `tests/test_docs_links.py` 检查，修改文档后运行：

  ```bash
  uv run pytest tests/test_docs_links.py -q --no-cov
  uv run mkdocs build --strict
  ```

- 模块/类/函数 docstring 由 `devtools/check-docstrings.py` 检查，pre-commit
  自动执行；也可以手动运行：

  ```bash
  uv run python devtools/check-docstrings.py
  ```

---

## 6. 文档状态约定

- **当前**：与当前代码一致，可作为实现依据；
- **当前（含历史记录）**：主体为当前实现，明确标记的历史章节只用于追溯；
- **草案**：尚未实现，不得据此判断当前行为；路线图中的“待完成/候选/暂缓”状态以 `roadmap.md` 为准；
- **参考快照**：外部竞品等会变化的信息，不作为承诺；
- **已执行/已验收**：记录日期与范围，验收结论以对应章节为准；
- **已归档/历史**：不再代表当前实现，不随当前文档维护；本地 `docs/dev/archive/`
  不纳入版本控制与 sdist。

实施跟踪、会话日志和临时进度快照不纳入仓库。
