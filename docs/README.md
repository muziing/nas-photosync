# NAS PhotoSync 文档索引

> 文档类型：文档总索引
> 状态：当前
> 最后更新：2026-12-24

本文是 NAS PhotoSync 的文档地图，按读者角色和任务分流。用户文档和开发文档已经分到两套目录，避免把设计文档当用户手册，也避免在多个文档中寻找同一个事实。

---

## 1. 按角色进入

| 角色 | 入口 | 说明 |
|---|---|---|
| 软件用户 | [`user/README.md`](user/README.md)、[`user/quickstart.md`](user/quickstart.md) | 安装、配置、日常使用、账本恢复、排障 |
| English readers | [`../README.en.md`](../README.en.md)、[`user/README.en.md`](user/README.en.md)、[`dev/README.en.md`](dev/README.en.md) | 项目门面、用户文档与开发文档英文镜像 |
| 开发者 / 维护者 | [`dev/README.md`](dev/README.md) | 开发环境、架构、设计、测试、构建、进度 |
| 只想快速了解项目 | [`../README.md`](../README.md) | 项目简介、平台选择、快速开始 |
| 文档站点首页 | [`index.md`](index.md)、[`index.en.md`](index.en.md) | 站点受众分流入口；由 MkDocs Material 构建，在线地址 <https://nas-photosync.muzing.top/>（英文 <https://nas-photosync.muzing.top/en/>） |

---

## 2. 目录结构

```text
README.md                    项目门面（中文，事实来源）
README.en.md                 项目门面（英文翻译）
mkdocs.yml                   文档站点配置（MkDocs Material + i18n）
docs/
  README.md                  本页：仓库文档总索引（不进入站点）
  index.md                   站点首页（中文）
  index.en.md                站点首页（英文镜像）
  user/                      用户文档（中文，事实来源）
    README.md                用户入口与模式选择
    quickstart.md            快速上手：安装、交互式配置、首次同步
    install-nas.md           NAS / SSH 通用准备
    install-linux-desktop.md Linux 桌面
    install-linux-headless.md Linux 无头
    install-windows.md       Windows 桌面
    install-nas-docker.md    NAS 上 Docker + USB 读卡器
    configuration.md         配置字段参考
    commands.md              命令与退出码
    daily-use.md             日常使用
    notifications.md         声音与通知
    ledger-and-recovery.md   账本、缓存与恢复
    supported-cards.md       设备识别规则
    troubleshooting.md       故障排查
    *.en.md                  英文镜像，与中文同目录、文件名主体一一对应
  dev/                       开发文档（中文，事实来源）
    README.md                开发入口与任务索引
    development.md           开发手册（命令与质量门禁唯一权威）
    architecture.md          架构
    testing.md               测试分层、替身与实机验收入口
    windows-compat.md        Windows 编码实现与测试/CI 兼容规则
    roadmap.md               路线图与优先级
    security-hardening.md    安全加固完成基线与边界
    release.md               日常发布流程、门禁、演练与回滚
    release-setup.md         首次发布一次性配置与供应链基线
    design/                  功能设计
    test-plans/              实机验收
    archive/                 本地归档（不入库，构建时排除；含本地 README 索引与 logs/）
    *.en.md                  英文镜像（各层级），与中文同目录、文件名主体一一对应
```

---

## 3. 用户文档地图

| 文档 | 权威范围 |
|---|---|
| [`user/README.md`](user/README.md) | 用户入口、场景选择、任务索引、术语 |
| [`user/quickstart.md`](user/quickstart.md) | 快速上手：安装、`config init --interactive` 交互式配置、预检与首次同步 |
| [`user/install-nas.md`](user/install-nas.md) | NAS 账号、SSH 密钥、`known_hosts`、目录权限 |
| [`user/install-linux-desktop.md`](user/install-linux-desktop.md) | Linux 桌面安装、`watch` 与 udev、桌面行为 |
| [`user/install-linux-headless.md`](user/install-linux-headless.md) | 无头安装、`--automount` 自动挂载/卸载、系统级挂载、udev、定时维护 |
| [`user/install-windows.md`](user/install-windows.md) | Windows 安装、OpenSSH、盘符、平台限制 |
| [`user/install-nas-docker.md`](user/install-nas-docker.md) | NAS 上 Docker、USB 挂载、容器状态与健康检查 |
| [`user/configuration.md`](user/configuration.md) | 配置字段、默认值、取值、适用平台、常见修改入口 |
| [`user/commands.md`](user/commands.md) | CLI 命令、参数、退出码、锁行为 |
| [`user/daily-use.md`](user/daily-use.md) | 日常同步流程、快速跳过、缓存、日志、卸载、并发与失败重试 |
| [`user/notifications.md`](user/notifications.md) | 声音（含 Linux 蜂鸣器系统准备）、桌面通知、平台降级、开关 |
| [`user/ledger-and-recovery.md`](user/ledger-and-recovery.md) | 账本、缓存、恢复、对账、审计、定时维护 |
| [`user/supported-cards.md`](user/supported-cards.md) | 会识别/会拒绝的设备、识别策略、RAW 现状 |
| [`user/troubleshooting.md`](user/troubleshooting.md) | 按症状排障 |

以上用户文档都有英文镜像，与中文文件同目录、采用 `.en.md` 后缀（例如[`user/README.en.md`](user/README.en.md)）；英文读者从[`../README.en.md`](../README.en.md) 或文档站点英文入口进入。

---

## 4. 开发文档地图

| 文档 | 权威范围 |
|---|---|
| [`dev/README.md`](dev/README.md) | 开发入口、任务索引、文档地图、代码改动时的文档同步与维护约定 |
| [`dev/development.md`](dev/development.md) | 开发环境、常用命令（质量门禁唯一权威）、代码结构、扩展、构建、约定 |
| [`dev/architecture.md`](dev/architecture.md) | 包结构、依赖方向、运行时装配 |
| [`dev/testing.md`](dev/testing.md) | 测试分层、目录命名、依赖注入/替身、质量门禁入口、脚本与实机验收入口 |
| [`dev/windows-compat.md`](dev/windows-compat.md) | Windows 编码实现约定、测试与 CI 兼容规则、本地静态检查 |
| [`dev/roadmap.md`](dev/roadmap.md) | 当前状态、已完成、待完成、候选/待评估、暂缓与非目标 |
| [`dev/security-hardening.md`](dev/security-hardening.md) | SEC-01～SEC-14 安全加固完成基线、最终实现与安全边界 |
| [`dev/release.md`](dev/release.md) | 日常发布流程、门禁、版本与 tag、TestPyPI/PyPI 步骤、回滚 |
| [`dev/release-setup.md`](dev/release-setup.md) | 首次发布账号/Trusted Publisher/GitHub Environment、仓库保护与供应链基线配置 |
| [`dev/design/project-positioning.md`](dev/design/project-positioning.md) | 定位、目标用户、核心不变量、范围与非目标、相册集成边界 |
| [`dev/design/platform-support.md`](dev/design/platform-support.md) | 平台矩阵、源卡/NAS 挂载策略、macOS 兼容策略 |
| [`dev/design/media-support.md`](dev/design/media-support.md) | 照片/RAW/HEIF/视频范围、时间来源、卡识别影响 |
| [`dev/design/command-hooks-design.md`](dev/design/command-hooks-design.md) | `hooks.commands` 外部命令钩子、事件契约与无头通知接入 |
| [`dev/design/ledger-design.md`](dev/design/ledger-design.md) | 账本数据模型与恢复语义 |
| [`dev/design/fast-skip-design.md`](dev/design/fast-skip-design.md) | 快速跳过算法与边界 |
| [`dev/design/verify-card-design.md`](dev/design/verify-card-design.md) | `verify-card` 只读备份核验、判定模型、输出与验收 |
| [`dev/design/preview-design.md`](dev/design/preview-design.md) | 本地 `preview` 只读预览、离线 dry-run 语义与文档同步清单 |
| [`dev/design/card-detection-design.md`](dev/design/card-detection-design.md) | 相机卡识别、udev、`--automount` 自动挂载/卸载、卷枚举、`inspect` |
| [`dev/design/watch-mode-design.md`](dev/design/watch-mode-design.md) | `watch` 生命周期、锁、卸载、平台差异 |
| [`dev/design/audio-notification-design.md`](dev/design/audio-notification-design.md) | 声音与通知后端、降级链、文案 |
| [`dev/design/upload-safety-design.md`](dev/design/upload-safety-design.md) | 本地落盘、不覆盖改名、上传后校验、超时、临时文件与中断恢复 |
| [`dev/design/backend-architecture.md`](dev/design/backend-architecture.md) | 目标后端契约、local/SFTP/WebDAV 实现、能力模型与扩展方式 |
| [`dev/design/webdav-backend-design.md`](dev/design/webdav-backend-design.md) | 原生 WebDAV 后端：可选依赖、配置、能力、协议语义、探测与实机验收记录 |
| [`dev/design/docker-deployment-design.md`](dev/design/docker-deployment-design.md) | 容器镜像结构、运行时挂载与权限、卡片标识、分发与升级 |
| [`dev/design/pypi-distribution-design.md`](dev/design/pypi-distribution-design.md) | PyPI 包名、Python 下限、产物、trusted publishing、系统集成命令 |
| [`dev/design/photo-layout-design.md`](dev/design/photo-layout-design.md) | 平铺/月度目录、时间来源、账本相对路径与旧文件混存 |
| [`dev/test-plans/README.md`](dev/test-plans/README.md) | 实机验收入口与计划索引 |
| [`dev/test-plans/windows-test-plan.md`](dev/test-plans/windows-test-plan.md) | Windows 回归清单、步骤、结果 |
| [`dev/test-plans/nas-docker-test-plan.md`](dev/test-plans/nas-docker-test-plan.md) | NAS Docker 实机验收清单、结果、未覆盖项 |
| [`dev/test-plans/fnos-webdav-test-plan.md`](dev/test-plans/fnos-webdav-test-plan.md) | fnOS WebDAV 实机验收清单、隔离约束、结果记录 |
| [`dev/test-plans/functional-smoke-test-plan.md`](dev/test-plans/functional-smoke-test-plan.md) | 跨平台功能冒烟脚本、流程覆盖与隔离约束 |

以上开发文档同样维护英文镜像，与中文文件同目录、采用 `.en.md` 后缀（例如 [`dev/README.en.md`](dev/README.en.md)）；文档站点英文入口为 <https://nas-photosync.muzing.top/en/>。

---

## 5. 单一事实来源

| 事实 | 唯一权威来源 |
|---|---|
| 首次安装、交互式配置与首次同步流程 | [`user/quickstart.md`](user/quickstart.md) |
| 安装步骤、平台前置条件、平台差异 | [`user/install-*.md`](user/README.md) |
| 配置字段、默认值、适用平台 | [`user/configuration.md`](user/configuration.md) |
| 用户命令、参数、退出码 | [`user/commands.md`](user/commands.md) |
| 日常同步、快速跳过、缓存、卸载 | [`user/daily-use.md`](user/daily-use.md) |
| 声音与桌面通知的用户行为、Linux 蜂鸣器准备 | [`user/notifications.md`](user/notifications.md) |
| 账本的用户语义与恢复操作 | [`user/ledger-and-recovery.md`](user/ledger-and-recovery.md) |
| 设备识别规则与拒绝原因 | [`user/supported-cards.md`](user/supported-cards.md) |
| 按症状排障 | [`user/troubleshooting.md`](user/troubleshooting.md) |
| 开发环境、命令、构建、开发约定 | [`dev/development.md`](dev/development.md) |
| 测试分层、替身、实机验收工具入口 | [`dev/testing.md`](dev/testing.md) |
| Windows 编码实现与测试/CI 兼容规则 | [`dev/windows-compat.md`](dev/windows-compat.md) |
| 包结构与依赖方向 | [`dev/architecture.md`](dev/architecture.md) |
| 当前进度、已完成、待完成、候选/待评估、暂缓与非目标 | [`dev/roadmap.md`](dev/roadmap.md) |
| 安全加固完成基线、阶段与适用安全边界 | [`dev/security-hardening.md`](dev/security-hardening.md) |
| 项目定位、目标用户、核心不变量、非目标、相册集成边界 | [`dev/design/project-positioning.md`](dev/design/project-positioning.md) |
| 平台支持矩阵、挂载策略、macOS 策略 | [`dev/design/platform-support.md`](dev/design/platform-support.md) |
| 照片/HEIF/视频范围与时间来源 | [`dev/design/media-support.md`](dev/design/media-support.md) |
| 外部命令钩子配置、事件与载荷契约 | [`dev/design/command-hooks-design.md`](dev/design/command-hooks-design.md) |
| 账本事件、状态、审计内部语义 | [`dev/design/ledger-design.md`](dev/design/ledger-design.md) |
| 快速跳过判定与校验策略 | [`dev/design/fast-skip-design.md`](dev/design/fast-skip-design.md) |
| `verify-card` 判定、输出与验收 | [`dev/design/verify-card-design.md`](dev/design/verify-card-design.md) |
| `preview` 本地预览、离线 dry-run 与相关文档同步要求 | [`dev/design/preview-design.md`](dev/design/preview-design.md) |
| 相机卡识别规则、udev、自动挂载/卸载、卷枚举 | [`dev/design/card-detection-design.md`](dev/design/card-detection-design.md) |
| `watch` 等待、锁、卸载、平台差异 | [`dev/design/watch-mode-design.md`](dev/design/watch-mode-design.md) |
| 声音/通知后端选择、降级链与文案 | [`dev/design/audio-notification-design.md`](dev/design/audio-notification-design.md) |
| 本地落盘、不覆盖、上传后校验、超时与中断恢复 | [`dev/design/upload-safety-design.md`](dev/design/upload-safety-design.md) |
| 目标目录布局、月度目录、账本相对路径 | [`dev/design/photo-layout-design.md`](dev/design/photo-layout-design.md) |
| 原生 WebDAV 后端配置、能力、上传与账本语义 | [`dev/design/webdav-backend-design.md`](dev/design/webdav-backend-design.md) |
| 容器镜像结构、挂载契约、权限、分发与升级 | [`dev/design/docker-deployment-design.md`](dev/design/docker-deployment-design.md) |
| PyPI 包名、Python 下限、产物内容、发布通道 | [`dev/design/pypi-distribution-design.md`](dev/design/pypi-distribution-design.md) |
| 日常发布门禁、版本 bump、TestPyPI/PyPI 操作、回滚 | [`dev/release.md`](dev/release.md) |
| 首次发布账号、Trusted Publisher、GitHub Environment 与供应链基线配置 | [`dev/release-setup.md`](dev/release-setup.md) |
| NAS Docker 验收步骤与结果 | [`dev/test-plans/nas-docker-test-plan.md`](dev/test-plans/nas-docker-test-plan.md) |
| 实机验收步骤与结果 | [`dev/test-plans/README.md`](dev/test-plans/README.md)；设计文档只保留边界摘要并链接测试计划 |
| Windows 回归结果 | [`dev/test-plans/windows-test-plan.md`](dev/test-plans/windows-test-plan.md) |
| 功能冒烟脚本与流程（Linux / Windows） | [`dev/test-plans/functional-smoke-test-plan.md`](dev/test-plans/functional-smoke-test-plan.md) |

设计文档只解释「为什么」和「数据格式」，不重复用户文档的完整配置示例和命令清单；需要时使用相对链接。

---

## 6. 文档状态

| 文档 | 状态 | 说明 |
|---|---|---|
| `user/*` | 当前 | 与当前实现一致，面向用户 |
| `user/*.en.md` | 当前（翻译） | 与中文逐篇对应的英文镜像，中文为事实来源 |
| `dev/**/*.en.md` | 当前（翻译） | 与中文逐篇对应的英文镜像，中文为事实来源 |
| [`dev/development.md`](dev/development.md) | 当前 | 开发流程、命令与质量门禁、代码结构、构建、开发约定 |
| [`dev/architecture.md`](dev/architecture.md) | 当前 | 包结构、依赖规则、运行时装配 |
| [`dev/testing.md`](dev/testing.md) | 当前 | 测试分层、替身、质量门禁入口与实机验收工具索引 |
| [`dev/windows-compat.md`](dev/windows-compat.md) | 当前 | Windows 编码实现约定与测试/CI 兼容规则 |
| [`dev/roadmap.md`](dev/roadmap.md) | 当前（方向性） | 当前进度、待完成、候选、暂缓与非目标；不承诺版本时间 |
| [`dev/security-hardening.md`](dev/security-hardening.md) | 已完成 | SEC-01～SEC-14 最终实现摘要、阶段状态与安全边界 |
| [`dev/design/project-positioning.md`](dev/design/project-positioning.md) | 当前 | 定位、范围、非目标、相册集成边界 |
| [`dev/design/platform-support.md`](dev/design/platform-support.md) | 当前 | 平台矩阵与 macOS 策略 |
| [`dev/design/media-support.md`](dev/design/media-support.md) | 已实现 | HEIF 与 DCIM 内视频、时间来源、识别范围 |
| [`dev/design/command-hooks-design.md`](dev/design/command-hooks-design.md) | 已实现 | `hooks.commands` 外部命令钩子与事件契约 |
| [`dev/design/ledger-design.md`](dev/design/ledger-design.md) | 已实现 | 账本数据模型与恢复语义 |
| [`dev/design/fast-skip-design.md`](dev/design/fast-skip-design.md) | 已实现 | 快速跳过算法与边界 |
| [`dev/design/verify-card-design.md`](dev/design/verify-card-design.md) | 已实现 | 只读核验卡片是否已安全备份 |
| [`dev/design/preview-design.md`](dev/design/preview-design.md) | 已实现 | 本地 `preview` 命令、离线 dry-run 语义 |
| [`dev/design/card-detection-design.md`](dev/design/card-detection-design.md) | 已实现 | 相机卡识别、自动触发与自动挂载/卸载 |
| [`dev/design/watch-mode-design.md`](dev/design/watch-mode-design.md) | 当前 | `watch` 生命周期与平台差异 |
| [`dev/design/audio-notification-design.md`](dev/design/audio-notification-design.md) | 当前 | 声音与桌面通知设计 |
| [`dev/design/upload-safety-design.md`](dev/design/upload-safety-design.md) | 已实现 | 本地落盘、不覆盖、上传后校验、超时、临时文件与中断恢复 |
| [`dev/design/photo-layout-design.md`](dev/design/photo-layout-design.md) | 已实现 | 平铺/月度目录、时间来源、相对路径与混存 |
| [`dev/design/backend-architecture.md`](dev/design/backend-architecture.md) | 当前 | 目标后端契约与扩展方式 |
| [`dev/design/webdav-backend-design.md`](dev/design/webdav-backend-design.md) | 已实现 | 原生 WebDAV 后端设计与已知限制 |
| [`dev/design/docker-deployment-design.md`](dev/design/docker-deployment-design.md) | 当前 | 镜像结构、挂载与权限、分发、升级回滚 |
| [`dev/design/pypi-distribution-design.md`](dev/design/pypi-distribution-design.md) | 已发布（0.10.0，2026-12-24） | PyPI 发布前置工作、产物、发布通道与系统集成 |
| [`dev/release.md`](dev/release.md) | 当前 | 日常发布检查清单与操作步骤 |
| [`dev/release-setup.md`](dev/release-setup.md) | 当前 | 首次发布一次性配置与供应链基线 |
| [`dev/test-plans/windows-test-plan.md`](dev/test-plans/windows-test-plan.md) | 已执行 | Windows 回归清单、步骤、结果与 BLOCKED 项 |
| [`dev/test-plans/nas-docker-test-plan.md`](dev/test-plans/nas-docker-test-plan.md) | 已执行 | NAS Docker 验收清单、结果、未覆盖项 |
| [`dev/test-plans/fnos-webdav-test-plan.md`](dev/test-plans/fnos-webdav-test-plan.md) | 已执行 | fnOS WebDAV 验收清单、隔离约束、结果记录 |
| [`dev/test-plans/functional-smoke-test-plan.md`](dev/test-plans/functional-smoke-test-plan.md) | 当前 | 跨平台功能冒烟脚本、流程覆盖与隔离约束 |
| `dev/archive/*`（本地） | 已归档（不入库） | 本地过程记录与日志；被 `.gitignore` 与 sdist 排除，不作为当前实现依据 |

---

## 7. 文档状态约定

- **当前 / 当前实现**：与当前代码一致，可作为实现依据；
- **当前（含历史记录）**：主体为当前实现，明确标记的历史章节只用于追溯；
- **已实现 / 已完成 / 已发布（日期或范围）**：对应能力已交付并通过记录在案的测试或验收；验收版本、未覆盖项与边界以文档中的记录为准；
- **已执行（日期/范围）**：实机验收已完成，结果记录在对应`test-plans/` 或设计文档的验收章节；
- **草案**：尚未实现，不得据此判断当前行为；路线图中的“待完成/候选/暂缓”状态以 `roadmap.md` 为准；
- **参考快照**：外部竞品等会变化的信息，不作为承诺；
- **历史已验证，重构后待回归**：验收发生在重构之前，结论仍有参考价值，但需要在目标平台重新确认；
- **已归档 / 已归档并标注历史**：本地 `docs/dev/archive/` 下的过程记录，不纳入版本控制与 sdist，不作为当前实现依据。

---

## 8. 文档维护

- 用户文档和开发文档分开维护：用户可见行为写 `user/`，实现细节和设计写 `dev/`；
- 新增配置字段时同时更新 `config_defaults.py` 和 `user/configuration.md`；
- 新增命令或参数时同时更新 `cli/parsers/`、`cli/parser.py` 和 `user/commands.md`；
- 修改或新增用户文档与开发文档时同步维护英文镜像（同目录 `.en.md`），规则见第 9 节；开发文档英文镜像通过 `devtools/i18n/translate_docs.py --all` 增量生成或更新；
- 文档链接由 `tests/test_docs_links.py` 检查，文档元数据（文档类型/状态/最后更新）、围栏代码块语言标记、用户文档与开发文档中英文镜像代码块语言一致性以及行内代码引用的仓库路径由 `devtools/checks/check-docs.py` 检查；开发文档英文镜像与翻译记忆的一致性由 `devtools/i18n/translate_docs.py --check --all` 检查（不联网）；站点内互相链接使用相对链接，但引用不进入文档站点的仓库文件（如本文件、`AGENTS.md`、`scripts/README.md`、`.github/workflows/*`）时使用 GitHub 仓库绝对 URL 并在文字中标注“GitHub 仓库文件”，避免 MkDocs 把未发布文件视为断链；
- 文档站点配置在 `mkdocs.yml`，公开部署地址为 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`；`site_url` 已设为该域名），本地预览用 `uv run mkdocs serve`，构建校验用`uv run mkdocs build --strict`（先 `uv sync --locked --group docs` 安装文档依赖）；`docs/README.md` 与 `docs/dev/archive/**` 不进入站点；
- 用户文档与开发文档英文镜像中的相对链接均指向对应的 `.en.md` 镜像；中文文档保持中文链接；
- 历史设计、迁移记录和历史验收必须就地标注为历史，不与当前实现混写；
- 开发文档的维护细则见 [`dev/README.md`](dev/README.md) 第 4、5 节；
- 平台安装文档只保留本平台特有步骤，通用 SSH、配置、命令、日志与排障引用单一事实来源文档，避免复制后漂移。

---

## 9. 语言与双语约定

- **中文是唯一事实来源**：所有文档先写中文，英文版是它的翻译镜像；
- **双语范围**：项目入口 `README.md`、`docs/user/` 下的用户文档与 `docs/dev/` 下的开发文档（含架构、设计与测试计划）提供中英双语；
- **英文位置**：根目录 `README.en.md`；用户文档与开发文档英文镜像放在中文同目录下，以 `.en.md` 结尾，文件名主体与中文一一对应（如 `docs/user/install-nas.en.md`、`docs/dev/development.en.md`）；
- **同步顺序**：中文文档变化时先改中文，再同步英文；开发文档可使用 `devtools/i18n/translate_docs.py --all` 依据术语表与标准 PO 翻译记忆增量更新初稿，人工审核后的 `reviewed` 条目不会被自动刷新覆盖；英文长期滞后视为待办缺陷，而不是可接受的漂移；
- **语言切换**：文档站点由 `mkdocs-static-i18n` 自动提供语言切换器（默认中文在根路径，英文在 `/en/`），源文件不再手写切换链接；中英文档均维护对应镜像；
- **自动检查**：`tests/test_docs_links.py` 同时检查断链和中英配对；`devtools/checks/check-docs.py` 检查双语镜像结构与元数据；`devtools/i18n/translate_docs.py --check --all` 通过 `docs/i18n/tm/zh-en.po` 离线检查开发文档英文镜像是否与翻译记忆渲染结果一致，并由 pre-commit/CI 执行；尚未翻译的用户文档登记在 `PENDING_EN_TRANSLATIONS` 中，每完成一篇就删除对应条目；
- **不改的东西**：代码注释和 docstring 仍只使用中文；CLI 帮助、状态输出与通知文案中英双语，且永不翻译 `--json` 输出、配置键、退出码与账本格式；
- **日志以英文为主**：日志用于排障和检索，核心流程日志不随界面语言切换，新增日志应使用英文；少数组件或后端错误细节可能保留中文或系统原文；用户可见文案才走 `tr()`；
- **Shell 脚本同样双语**：安装/诊断脚本使用 `scripts/i18n/` 下的消息目录，优先级与 CLI 基本一致但无 `--lang`：`NASPHOTOSYNC_LANG` >
  `LC_ALL`/`LC_MESSAGES`/`LANGUAGE`/`LANG` > `SUDO_USER` 配置中的 `language` >
  `/etc/default/locale` > 英文；环境变量被 `sudo` 重置时会回落读取`SUDO_USER` 的 NAS PhotoSync 配置（细节见 `scripts/_i18n.sh`）。
