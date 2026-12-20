# NAS PhotoSync 开发文档

> 文档类型：开发文档入口
> 状态：当前
> 读者：维护者、贡献者、需要修改或调试 NAS PhotoSync 的开发者
> 最后更新：2026-12-20

> **读者提示**：本目录面向需要研究内部原理、修改代码或参与维护的开发者。
> 只想安装和使用 NAS PhotoSync，请先阅读 [`../user/README.md`](../user/README.md)。

---

## 1. 推荐阅读顺序

```text
项目根 README.md            知道工具做什么
  → development.md          能跑起来、找到代码、完成常用检查
  → architecture.md         理解分层、依赖方向和运行时装配
  → roadmap.md              知道当前优先级、计划和暂缓项
  → security-hardening.md   了解已完成安全基线与安全边界
  → design/*.md             按任务阅读对应设计
```

---

## 2. 文档范围与入口

完整的全仓库文档地图（用户文档、开发文档、设计文档）与单一事实来源表统一维护
在 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)
第 3～5 节，本页不再重复复制。开发文档中：

- [`development.md`](development.md)：开发环境、常用命令、配置/CLI 扩展步骤、
  测试与构建约定；
- [`architecture.md`](architecture.md)：包结构、依赖方向、运行时装配与测试结构；
- [`roadmap.md`](roadmap.md)：当前状态、已完成、待完成、候选/待评估与暂缓；
- [`security-hardening.md`](security-hardening.md)：SEC-01～SEC-14 安全加固完成
  基线与当前安全边界；
- [`release.md`](release.md)：发布前门禁、版本 bump、TestPyPI/PyPI 操作与回滚；
- `design/`：各功能的设计决策、数据格式与验收记录；
- `test-plans/`：Windows、NAS Docker 与 fnOS WebDAV 实机验收计划及结果。

验收记录和外部集成约定分别是：核心机制验收见对应 `design/*-design.md` 与
`test-plans/`；发布操作要求见 [`release.md`](release.md)。

---

## 3. 修改代码时的文档同步

| 改动类型 | 需要更新 |
|---|---|
| 新增 / 修改配置字段 | `src/nas_photosync/app/config_defaults.py`、`../user/configuration.md`；需要校验时更新 `config.py` / `config_parsers.py` / `config_models.py` |
| 改变必填项、默认模板或交互式配置向导 | `config_defaults.py`、`config_validation.py`、`config_wizard.py`、`../user/configuration.md`、`../user/commands.md`、`../user/quickstart.md` |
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
| 完成安全加固项或改变安全边界 | [`security-hardening.md`](security-hardening.md)、相关设计/用户文档、[`roadmap.md`](roadmap.md) §4.4 |
| 改变平台安装步骤或前置条件 | 对应的 `../user/install-*.md` |
| 改变用户可见的同步行为 | `../user/daily-use.md`、相关设计文档 |
| 改变账本/恢复语义 | `../user/ledger-and-recovery.md`、`design/ledger-design.md` |
| 改变识别规则 | `../user/supported-cards.md`、`design/card-detection-design.md` |
| 改变声音/通知行为 | `../user/notifications.md`、`design/audio-notification-design.md` |
| 新增/修改用户可见文案 | 走 `tr()`/`trn()`，英文原文即 msgid，中文补 `src/nas_photosync/locales/zh-Hans.json` |
| 新增/修改脚本提示 | `scripts/i18n/en.sh` 与 `scripts/i18n/zh-Hans.sh` 同时补齐 |
| 新增验收结果 | 对应设计文档的验收章节、`test-plans/` |

---

## 4. 文档维护约定

- `docs/` 下的中文文档（用户、开发、设计、验收计划）在标题下保留元数据：

  ```markdown
  > 文档类型：
  > 状态：
  > 最后更新：
  ```

  仓库根 `README.md`、`CONTRIBUTING.md`、`CHANGELOG.md` 等项目门面文件不强制
  使用该元数据；`docs/dev/archive/` 下的本地归档必须同时标明归档状态与
  历史性质；

- 用户文档不解释内部算法、数据模型和系统调用；需要时链接到 `design/`；
- 用户文档从用户任务出发组织内容：平台安装文档只保留本平台特有步骤，通用 SSH、
  配置、命令、日志和排障分别链接到权威文档，不复制完整命令表或配置参考；
- 开发文档不复制完整的用户配置表和命令清单；需要时链接到 `../user/`；
- 用户文档的英文镜像与中文同目录、以 `.en.md` 结尾，中文先行、英文同步；
  本目录开发文档只保留中文，语言规则见
  [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)
  第 9 节；
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如
  [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)、
  `scripts/README.md`、`.github/workflows/*`）时使用 GitHub 仓库绝对 URL，
  规则见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)
  第 8 节；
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

## 5. 文档状态约定

- **当前**：与当前代码一致，可作为实现依据；
- **当前（含历史记录）**：主体为当前实现，明确标记的历史章节只用于追溯；
- **草案**：尚未实现，不得据此判断当前行为；路线图中的“待完成/候选/暂缓”状态以 `roadmap.md` 为准；
- **参考快照**：外部竞品等会变化的信息，不作为承诺；
- **已执行/已验收**：记录日期与范围，验收结论以对应章节为准；
- **已归档/历史**：不再代表当前实现，不随当前文档维护；本地 `docs/dev/archive/`
  不纳入版本控制与 sdist。

实施跟踪、会话日志和临时进度快照不纳入仓库。
