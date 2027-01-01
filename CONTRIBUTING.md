# 贡献指南

[English](CONTRIBUTING.en.md) | **简体中文**

感谢你关注 NAS PhotoSync。本文说明如何搭建开发环境、修改代码、运行测试和提交变更。

> 在开始修改前，请先阅读 [`AGENTS.md`](AGENTS.md)、[`docs/dev/development.md`](docs/dev/development.md) 和 [`docs/dev/architecture.md`](docs/dev/architecture.md)。项目使用中文文档和中文注释；代码风格统一由 Ruff 处理，不使用 black、flake8 或 isort 独立命令。

---

## 1. 环境要求

- Python 3.12+（本地开发推荐 3.14）
- [uv](https://docs.astral.sh/uv/)
- `shellcheck`（Linux/macOS，用于 shell 脚本静态检查；不在 `uv` 依赖中，需单独安装，未安装时相关检查会提示跳过，安装方式见 [`docs/dev/development.md`](docs/dev/development.md) §2.1）
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`；仅 `backend: sftp` / SFTP 相关测试需要）
- Linux 开发 udev 功能时需要 systemd；只开发 `watch` 模式不需要 root
- Windows 开发 `watch` 模式需要系统 OpenSSH Client

---

## 2. 初始化

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
pre-commit install
```

`uv sync` 会按 `uv.lock` 安装运行和开发依赖。项目固定使用官方 PyPI；如需镜像或代理，可通过 `UV_DEFAULT_INDEX`、`HTTPS_PROXY`、`ALL_PROXY` 等环境变量覆盖。

---

## 3. 常用命令

环境初始化、运行、测试、文档检查、构建与发布命令统一维护在 [`docs/dev/development.md`](docs/dev/development.md) §2，其中 §2.3 是命令与质量门禁的唯一权威；提交前请运行：

```bash
uv run pre-commit run --all-files
```

---

## 4. 代码结构

包结构、依赖方向、运行时装配与扩展入口见 [`docs/dev/architecture.md`](docs/dev/architecture.md)，测试目录与替身约定见 [`docs/dev/testing.md`](docs/dev/testing.md)。核心约束摘要：

- `core/` 不导入任何 `nas_photosync.*`；`cli/` 只依赖 `app/` 和 `core/`；`sync/` 不导入 `app/`；
- 平台差异放在 `platforms/`，不要在业务层直接判断 `sys.platform`；
- 只有 `app/runtime.py` 可以同时依赖所有组件并装配真实实现；
- `tests/test_architecture.py` 会检查依赖方向和循环依赖。

---

## 5. 测试与质量门禁

- 测试分层、目录命名、依赖注入、fake/替身与实机验收入口见 [`docs/dev/testing.md`](docs/dev/testing.md)；
- Windows 编码实现与测试/CI 兼容规则见 [`docs/dev/windows-compat.md`](docs/dev/windows-compat.md)；
- 修改同步流水线、配置解析或 CLI 时，按对应测试计划覆盖成功、失败、跳过、回退与退出码路径；
- 质量门禁命令见 [`docs/dev/development.md`](docs/dev/development.md) §2.3；行覆盖率和分支覆盖率均不得低于 99%；
- CI 在 Linux 上运行静态检查、完整测试、覆盖率门禁与默认 `local` 后端功能冒烟，在 Windows 上以 Python 3.12/3.13/3.14 运行完整 pytest，并构建 wheel 与 sdist。

---

## 6. 文档要求

- 用户文档放 `docs/user/`，开发文档放 `docs/dev/`；
- 文档站点部署在 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），站点配置见 `mkdocs.yml`；
- 新文档必须加入 `docs/README.md` 对应地图；
- 用户文档与开发文档均必须中英双语：中文为准，英文镜像放中文文件同目录、以 `.en.md` 结尾；根贡献与安全文档同样提供英文版本（`CONTRIBUTING.en.md`、`SECURITY.en.md`），根 README 英文版为 `README.en.md`；开发文档英文镜像通过 `devtools/i18n/translate_docs.py` 维护；
- 文档标题下保留“文档类型 / 状态 / 最后更新”等元数据；
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如`docs/README.md`、`scripts/README.md`）时使用 GitHub 仓库绝对 URL，并在文字中标注“GitHub 仓库文件”（规则见`docs/README.md` 第 8 节）；
- 文档元数据、围栏代码块语言标记、用户文档中英文镜像示例一致性与仓库路径引用由 `devtools/checks/check-docs.py` 检查，文档链接由 `tests/test_docs_links.py` 检查，命令见 [`docs/dev/development.md`](docs/dev/development.md) §2.3；
- 实施跟踪、会话日志和临时进度快照不纳入仓库；
- 用户可见行为变化必须同步更新对应用户文档。

---

## 7. 安全与隐私红线

- 不提交真实 NAS 地址、端口、用户名、SSH 私钥、`known_hosts`、照片、账本或日志；
- 不把密码写进配置，不关闭 `StrictHostKeyChecking`；
- 测试中不要访问真实 NAS、真实 SD 卡或真实用户照片；
- 修改 udev/systemd 脚本前先说明风险和验证方式；
- 安全问题不要开公开 issue，按 [`SECURITY.md`](SECURITY.md) 私下报告。

---

## 8. 提交与 Pull Request

使用约定式提交：

```text
type(scope): 中文摘要
```

常用 type：`feat`、`fix`、`refactor`、`test`、`docs`、`perf`、`chore`。

提交前检查：

- [ ] 按 [`docs/dev/development.md`](docs/dev/development.md) §2.3 通过完整质量门禁（静态检查、docstring、测试、覆盖率、文档检查与 pre-commit）；
- [ ] 文档已同步，链接检查与元数据/路径引用检查通过；
- [ ] 没有提交密钥、个人配置、日志、数据库或构建产物。

Pull Request 请说明：

1. 修改了什么、为什么修改；
2. 在哪些平台验证过（Linux 桌面 / Linux 无头 / Windows）；
3. 运行的测试命令和结果；
4. 是否涉及用户配置、账本或安装脚本变更。

项目 Git 规则：严禁直接向 `master` 分支推送提交，所有变更必须通过 Pull Request 合入；PR 合并优先使用 Merge commit（GitHub 页面的 Create a merge commit 或 `gh pr merge --merge`），以保留分支上已签名提交的 Verified 标记，非必要不使用 Rebase and merge。

贡献代码默认按项目的 GPL-3.0-or-later 许可证发布。
