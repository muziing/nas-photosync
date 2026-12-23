# 贡献指南

感谢你关注 NAS PhotoSync。本文说明如何搭建开发环境、修改代码、运行测试和提交变更。

> 在开始修改前，请先阅读 [`AGENTS.md`](AGENTS.md)、[`docs/dev/development.md`](docs/dev/development.md) 和[`docs/dev/architecture.md`](docs/dev/architecture.md)。项目使用中文文档和中文注释；代码风格统一由 Ruff 处理，不使用 black、flake8 或 isort 独立命令。

---

## 1. 环境要求

- Python 3.12+（本地开发推荐 3.14）
- [uv](https://docs.astral.sh/uv/)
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

```bash
# 全部测试
uv run pytest

# 定向测试
uv run pytest tests/app/test_config.py -q
uv run pytest tests/sync/ -q
uv run pytest tests/integration/test_scripts.py -q

# 类型检查
uv run mypy src

# 代码检查与格式化
uv run ruff check .
uv run ruff format --check .
uv run ruff format .

# docstring 检查
uv run python devtools/check-docstrings.py

# 覆盖率门禁（先运行 pytest 生成 .coverage）
uv run python devtools/check-coverage.py

# 文档链接检查
uv run pytest tests/test_docs_links.py -q --no-cov

# 构建（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
```

提交前请至少运行：

```bash
uv run pre-commit run --all-files
```

---

## 4. 代码结构

```text
src/nas_photosync/
├── app/         组合根：配置、日志、运行时装配、watch 入口
├── cli/         参数解析、命令分发、输出、锁装饰器
├── core/        模型、常量与仅依赖标准库的跨层安全文件原语
├── source/      相机卡识别、挂载点查找、卸载生命周期
├── ledger/      NAS 账本客户端
├── media/       EXIF、扫描、哈希、时区、重命名
├── platforms/   操作系统差异
├── target/      目标端后端（local/SFTP/WebDAV）与上传引擎
├── storage/     本地 SQLite、账本缓存、卡片清单
└── sync/        同步流水线与各阶段
```

关键约束：

- `core/` 不导入任何 `nas_photosync.*`；
- `sync/` 不导入 `app/`；
- `cli/` 只依赖 `app/` 和 `core/`；
- `media/` 不导入 `source/`；
- `target/`、`ledger/` 不导入 `media/`；WebDAV 可选依赖 `httpx` 延迟加载，测试使用内存 fake 服务端，不访问真实 NAS；
- 平台差异放在 `platforms/`，不要在业务层直接判断 `sys.platform`；
- `tests/test_architecture.py` 会检查依赖方向和循环依赖；包结构完整清单见[`docs/dev/architecture.md`](docs/dev/architecture.md)。

---

## 5. 测试与质量门禁

- 测试目录镜像源码包：`tests/app/`、`tests/cli/`、`tests/sync/` 等；
- 单元测试使用依赖注入、fake 和 monkeypatch，不访问真实 SD 卡、真实 NAS 或真实桌面会话；
- 修改同步流水线时，至少覆盖成功、失败、良性跳过和锁冲突路径；
- 修改配置解析时，覆盖默认值、合法值、非法值回退和配置合并；
- 修改 CLI 时，覆盖参数解析、退出码和关键输出；
- 修改文档后运行文档链接检查；
- 行覆盖率和分支覆盖率均不得低于 99%。

CI 会在 Linux 上运行静态检查、完整测试和覆盖率门禁，在 Windows 上运行完整 pytest；构建任务生成 wheel 和 sdist。

---

## 6. 文档要求

- 用户文档放 `docs/user/`，开发文档放 `docs/dev/`；
- 文档站点部署在 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），站点配置见 `mkdocs.yml`；
- 新文档必须加入 `docs/README.md` 对应地图；
- 用户文档必须中英双语：中文为准，英文镜像放 `docs/user/` 同目录、以 `.en.md` 结尾，根入口英文为 `README.en.md`；开发文档只保留中文；
- 文档标题下保留“文档类型 / 状态 / 最后更新”等元数据；
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如`docs/README.md`、`scripts/README.md`）时使用 GitHub 仓库绝对 URL（规则见`docs/README.md` 第 8 节）；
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

- [ ] 定向测试和全量测试通过；
- [ ] 行/分支覆盖率均不低于 99%；
- [ ] `ruff check`、`ruff format --check`、`mypy src` 通过；
- [ ] `devtools/check-docstrings.py` 通过；
- [ ] 文档已同步，链接检查通过；
- [ ] 没有提交密钥、个人配置、日志、数据库或构建产物。

Pull Request 请说明：

1. 修改了什么、为什么修改；
2. 在哪些平台验证过（Linux 桌面 / Linux 无头 / Windows）；
3. 运行的测试命令和结果；
4. 是否涉及用户配置、账本或安装脚本变更。

贡献代码默认按项目的 GPL-3.0-or-later 许可证发布。
