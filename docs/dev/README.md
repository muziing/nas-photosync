# NAS PhotoSync 开发文档

> 文档类型：开发文档入口
> 状态：当前
> 最后更新：2026-12-24
> 读者：维护者、贡献者、需要修改或调试 NAS PhotoSync 的开发者

> **读者提示**：本目录面向需要研究内部原理、修改代码或参与维护的开发者。只想安装和使用 NAS PhotoSync，请先阅读 [`../user/README.md`](../user/README.md)。

在线文档站点为 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），由 `mkdocs.yml` 构建部署。本页是开发者文档的在线入口；完整的全仓库文档地图与单一事实来源表维护在 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件，不进入文档站点）。

---

## 1. 推荐阅读顺序

```text
项目根 README.md            知道工具做什么
  → development.md          能跑起来、找到代码、完成常用检查
  → architecture.md         理解分层、依赖方向和运行时装配
  → testing.md              知道测试怎么写、如何执行回归与实机验收
  → roadmap.md              知道当前优先级、计划和暂缓项
  → security-hardening.md   了解已完成安全基线与安全边界
  → design/*.md             按任务阅读对应设计
  → test-plans/*.md         需要实机验收时阅读对应计划与结果
```

---

## 2. 按任务找文档

| 我要做的事 | 先看 |
|---|---|
| 搭建环境、运行程序、查质量门禁命令 | [`development.md`](development.md) §2（§2.3 是命令唯一权威） |
| 理解包结构、依赖方向与运行时装配 | [`architecture.md`](architecture.md) |
| 写测试、准备 fake/依赖注入、选择回归入口 | [`testing.md`](testing.md)、[`test-plans/README.md`](test-plans/README.md) |
| 修改平台相关代码、Windows 脚本或测试 | [`windows-compat.md`](windows-compat.md) |
| 新增配置字段、CLI 命令或扩展点 | [`development.md`](development.md) §3～§6 |
| 修改账本、恢复或审计语义 | [`design/ledger-design.md`](design/ledger-design.md) |
| 修改快速跳过与本地清单 | [`design/fast-skip-design.md`](design/fast-skip-design.md) |
| 修改相机卡识别、udev 或 `--automount` | [`design/card-detection-design.md`](design/card-detection-design.md) |
| 修改 `watch` 生命周期、锁或卸载 | [`design/watch-mode-design.md`](design/watch-mode-design.md) |
| 修改目标后端、上传安全或 WebDAV | [`design/backend-architecture.md`](design/backend-architecture.md)、[`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/webdav-backend-design.md`](design/webdav-backend-design.md) |
| 修改声音、通知或外部命令钩子 | [`design/audio-notification-design.md`](design/audio-notification-design.md)、[`design/command-hooks-design.md`](design/command-hooks-design.md) |
| 修改 Docker 镜像或 NAS 部署 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md) |
| 修改打包、PyPI 分发或系统集成 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) |
| 执行日常发布 | [`release.md`](release.md) |
| 首次配置发布环境、Trusted Publisher 或仓库保护 | [`release-setup.md`](release-setup.md) |
| 查看安全加固基线、威胁模型与可信边界 | [`security-hardening.md`](security-hardening.md) |
| 判断当前优先级、验收缺口与暂缓项 | [`roadmap.md`](roadmap.md) |
| 修改公开文档站点或文档约定 | [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）、[`development.md`](development.md) §11.3 |

---

## 3. 文档地图

### 3.1 开发流程与规范

- [`development.md`](development.md)：开发环境、常用命令与质量门禁（唯一权威）、代码结构、配置/CLI 扩展步骤、构建与开发约定；
- [`architecture.md`](architecture.md)：包结构、依赖方向、运行时装配与关键设计决策；
- [`testing.md`](testing.md)：测试目录与命名、依赖注入/替身、测试分层、质量门禁入口与实机验收工具索引；
- [`windows-compat.md`](windows-compat.md)：Windows 编码实现约定、测试/CI 兼容规则与本地静态检查；
- [`security-hardening.md`](security-hardening.md)：SEC-01～SEC-14 安全加固完成基线、最终实现与安全边界；
- [`release.md`](release.md)：日常发布门禁、版本 bump、TestPyPI/PyPI 操作与回滚；
- [`release-setup.md`](release-setup.md)：首次发布账号、Trusted Publisher、GitHub Environment、仓库保护与供应链基线；
- [`roadmap.md`](roadmap.md)：当前状态、待完成、候选/待评估与暂缓。

### 3.2 设计文档（`design/`）

- [`design/project-positioning.md`](design/project-positioning.md)：定位、范围、非目标与相册集成；
- [`design/platform-support.md`](design/platform-support.md)：平台支持矩阵、挂载策略与 macOS 策略；
- [`design/media-support.md`](design/media-support.md)：照片/HEIF/视频范围与时间来源；
- [`design/backend-architecture.md`](design/backend-architecture.md)：目标后端契约、能力模型与扩展方式；
- [`design/webdav-backend-design.md`](design/webdav-backend-design.md)：原生 WebDAV 后端、协议语义与验收边界；
- [`design/upload-safety-design.md`](design/upload-safety-design.md)：本地落盘、不覆盖、上传后校验、超时与中断恢复；
- [`design/photo-layout-design.md`](design/photo-layout-design.md)：平铺/月度目录、时间来源与混存；
- [`design/ledger-design.md`](design/ledger-design.md)：账本数据模型、恢复语义、对账/审计与多机扩展；
- [`design/fast-skip-design.md`](design/fast-skip-design.md)：快速跳过 L0/L1/L2、滚动校验与漏传边界；
- [`design/verify-card-design.md`](design/verify-card-design.md)：`verify-card` 只读备份核验与判定模型；
- [`design/preview-design.md`](design/preview-design.md)：本地 `preview` 只读预览与离线 dry-run 语义；
- [`design/card-detection-design.md`](design/card-detection-design.md)：相机卡识别、udev、`--automount`、卷枚举与 `inspect`；
- [`design/watch-mode-design.md`](design/watch-mode-design.md)：`watch` 生命周期、锁、卸载与平台差异；
- [`design/audio-notification-design.md`](design/audio-notification-design.md)：声音、通知与蜂鸣器降级链；
- [`design/command-hooks-design.md`](design/command-hooks-design.md)：外部命令钩子事件、载荷契约与安全边界；
- [`design/docker-deployment-design.md`](design/docker-deployment-design.md)：容器镜像结构、挂载、权限、分发与升级；
- [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)：PyPI 分发、产物、发布通道与系统集成。

### 3.3 实机验收（`test-plans/`）

- [`test-plans/README.md`](test-plans/README.md)：验收入口、状态摘要与重跑判定表；
- [`test-plans/functional-smoke-test-plan.md`](test-plans/functional-smoke-test-plan.md)：跨平台功能冒烟脚本、流程覆盖与隔离约束；
- [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md)：Windows 回归清单、步骤与结果；
- [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)：NAS Docker 实机验收清单、结果与未覆盖项；
- [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md)：fnOS 原生 WebDAV 验收清单、隔离约束与结果。

仓库级文档（不进入文档站点）见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)、[`AGENTS.md`](https://github.com/muziing/nas-photosync/blob/master/AGENTS.md)、[`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md) 与 [`scripts/README.md`](https://github.com/muziing/nas-photosync/blob/master/scripts/README.md)（均为 GitHub 仓库文件）。

---

## 4. 修改代码时的文档同步

按改动类型同步文档的固定动作见 [`AGENTS.md`](https://github.com/muziing/nas-photosync/blob/master/AGENTS.md)（GitHub 仓库文件）第 7 节；文档维护与单一事实来源规则见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）第 5、8 节。核心原则：

- 用户可见行为写 `docs/user/`（中文事实来源 + 同目录 `.en.md` 英文镜像）；开发文档写 `docs/dev/`（中文事实来源 + 同目录 `.en.md` 英文镜像）；
- 开发流程与质量门禁写 `development.md`；包结构与依赖写 `architecture.md`；测试与实机入口写 `testing.md`；Windows 兼容写 `windows-compat.md`；
- 设计思想、数据格式、不变量和边界写对应 `design/*-design.md`；
- 实机验收步骤与结果写 `test-plans/`；当前缺口与优先级写 `roadmap.md`；
- 安全边界写 `security-hardening.md`；日常发布写 `release.md`；首次发布配置写 `release-setup.md`；
- 其他文档只链接权威来源，不复制完整配置表、命令表、测试清单或验收日志。

---

## 5. 文档维护约定

- `docs/` 下中文文档在标题下保留元数据：文档类型、状态、最后更新；根门面文件与本地归档例外见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）；
- 用户文档不解释内部算法、数据模型和系统调用；开发文档不复制完整用户配置表和命令清单；设计文档着重设计思想与权衡，不罗列过多代码实现；
- 历史迁移、实施记录和评审结论不作为当前实现依据；需要保留时明确标注历史或移到本地 `docs/dev/archive/`（已被 `.gitignore` 与 sdist 排除，不提交跟踪）；
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如 `docs/README.md`、`AGENTS.md`、`scripts/README.md`、`devtools/README.md`、`.github/workflows/*`）时使用 GitHub 仓库绝对 URL，并在链接文字中标注“GitHub 仓库文件”；
- 开发文档英文镜像通过 `devtools/i18n/translate_docs.py --all` 结合 `docs/i18n/glossary.zh-en.yaml` 与标准 PO 翻译记忆 `docs/i18n/tm/zh-en.po` 增量维护，人工审校条目可在 PO 中加 `reviewed` 标记；
- 修改文档后运行 [`development.md`](development.md) §2.3 中的文档检查命令（文档链接、元数据/路径引用、开发文档翻译镜像离线检查、`mkdocs build --strict`）；
- 模块/类/函数 docstring 由 `devtools/checks/check-docstrings.py` 检查，pre-commit 自动执行。

---

## 6. 文档状态约定

状态类别统一见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）第 7 节：**当前**、**当前（含历史记录）**、**已实现/已完成/已发布**、**已执行/已验收**、**草案**、**参考快照**、**已归档/历史**。路线图中的“待完成/候选/暂缓”状态以 [`roadmap.md`](roadmap.md) 为准；实施跟踪、会话日志和临时进度快照不纳入仓库。
