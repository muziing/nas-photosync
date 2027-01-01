# NAS PhotoSync 开发手册

> 文档类型：开发文档 / 技术手册
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01
> 读者：维护者、贡献者、需要在本地调试或扩展 NAS PhotoSync 的开发者
>
> 相关文档：
> [`docs/user/README.md`](../user/README.md)（用户文档）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引与单一事实来源，GitHub 仓库文件）、
> [`architecture.md`](architecture.md)（包结构、依赖方向与运行时装配）、
> [`testing.md`](testing.md)（测试分层、替身与实机验收入口）、
> [`windows-compat.md`](windows-compat.md)（Windows 编码与 CI 兼容规则）、
> [`roadmap.md`](roadmap.md)（当前状态与待办）、
> [`security-hardening.md`](security-hardening.md)（安全基线）、
> [`release.md`](release.md)（日常发布操作）、
> [`release-setup.md`](release-setup.md)（首次发布配置）

---

## 1. 文档定位

本文回答“怎么开发、代码在哪、改哪里、怎么验证”。它不重复用户安装步骤、配置字段参考、完整命令清单或深度设计原理：

- 安装、配置字段、日常命令、退出码、JSON 输出：看 [`docs/user/README.md`](../user/README.md)。
- 包结构、依赖方向、运行时装配：看 [`architecture.md`](architecture.md)。
- 测试分层、替身、实机验收工具与验收状态：看 [`testing.md`](testing.md) 与 [`test-plans/README.md`](test-plans/README.md)。
- Windows 编码实现与测试兼容规则：看 [`windows-compat.md`](windows-compat.md)。
- 账本、快速跳过、相机卡识别、核验、钩子等原理：看对应 `design/*-design.md`。
- 当前进度、候选和暂缓：看 [`roadmap.md`](roadmap.md)。

推荐阅读顺序：根 README → 本文 → `architecture.md` → 按任务阅读对应设计文档。

---

## 2. 开发环境与常用命令

### 2.1 环境要求

- Python 3.12+（`requires-python = ">=3.12"`）；本地开发推荐 3.14。CI：Linux 与 Windows 均覆盖 3.12/3.13/3.14。
- 使用 [uv](https://docs.astral.sh/uv/) 管理虚拟环境和依赖；推荐 0.13.14（与 CI/setup-uv 固定版本一致），过旧版本可能与锁定的 `uv_build` 不兼容并导致 `uv build --no-build-isolation` 构建 sdist 失败。
- `shellcheck` 用于 pre-commit 与 `tests/integration/test_scripts.py` 的 shell 脚本静态检查；它不在 `uv` 管理的 Python 依赖中，需要单独通过系统包管理器安装（如 Debian/Ubuntu：`sudo apt install shellcheck`，Fedora/RHEL：`sudo dnf install shellcheck`，Arch：`sudo pacman -S shellcheck`，macOS：`brew install shellcheck`）。未安装时相关 hook 与测试会提示并跳过（Windows 同样跳过）；如需完整本地质量门禁，请先安装。
- Linux 开发 udev 自动触发需要 systemd；只开发 `watch` 不需要 root。
- Windows 开发 SFTP 后端需要系统 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）；`local` 不需要 SSH；`webdav` 需要可选依赖 `httpx`（dev 组已包含，也可 `uv sync --extra webdav`）；`[timezone]` 可选扩展提供 `timezonefinder`（dev 组已包含，也可 `uv sync --extra timezone`），未安装时使用内置后备偏移来源。

### 2.2 初始化

```bash
uv sync
pre-commit install
```

`uv sync` 按 `uv.lock` 安装运行与开发依赖。项目固定使用官方 PyPI，配置见根目录 `uv.toml`；需要镜像或代理时可用 `UV_DEFAULT_INDEX`、`HTTPS_PROXY` / `ALL_PROXY` 等环境变量覆盖。

> `uv sync` / `uv sync --locked` 默认只装 `dev` 组，不装 `docs` 组；运行 `mkdocs serve` / `mkdocs build --strict` 前先执行 `uv sync --locked --group docs`，否则可能报 `Unrecognised theme name: 'material'`。

### 2.3 常用命令

```bash
# 测试（pyproject 默认开启行/分支 coverage）
uv run pytest
uv run pytest tests/sync/test_pipeline.py -q
uv run pytest -n auto
uv run pytest --testmon

# 文档链接、元数据、翻译镜像与站点
uv run pytest tests/test_docs_links.py -q --no-cov
uv run python devtools/checks/check-docs.py
uv run python devtools/i18n/translate_docs.py --check --all
uv run mkdocs serve
uv run mkdocs build --strict

# 静态检查与门禁
uv run python devtools/checks/check-docstrings.py
uv run mypy src
uv run ruff check .
uv run ruff format --check .
uv run ruff check --fix .
uv run ruff format .
uv run python devtools/checks/check-version.py
uv run python devtools/checks/check-coverage.py
uv run python devtools/checks/check-windows-compat.py
uv run pre-commit run --all-files

# 构建（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
```

本节是仓库命令、测试入口与质量门禁的唯一权威清单；`AGENTS.md`、`CONTRIBUTING.md` 与 [`release.md`](release.md) 只引用本节，不重复维护命令列表。公开文档站点部署在 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），`mkdocs.yml` 的 `site_url` 与此地址一致；本地预览用 `uv run mkdocs serve`，发布前校验用 `uv run mkdocs build --strict`。

质量门禁：

- `pytest` 默认带行/分支覆盖率；`pyproject.toml` 中 `fail_under = 99`，`devtools/checks/check-coverage.py` 分别检查行/分支覆盖率，任一低于 99% 即失败。
- `mypy` 使用 `strict = true`；测试代码通过 overrides 放宽。
- `devtools/checks/check-docstrings.py` 要求模块、类、函数（含 dunder 与嵌套函数）中文 docstring 覆盖 100%。
- `devtools/checks/check-version.py` 校验 `pyproject.toml` 与 `core/version.py` 版本一致。
- 本地 pre-commit hooks 统一通过 `uv run --locked` 调用项目环境，兼容 Linux 与 Windows；`pytest` 由 `devtools/checks/run-precommit-pytest.py` 调用（使用 `-n auto --dist loadfile` 多核并行，设置 `PYTHONUTF8=1`，Windows 按 CI 策略使用 `--no-cov` 并跳过覆盖率门禁），`shellcheck` 在 Windows 或未安装时由 `devtools/checks/run-shellcheck.py` 提示跳过（安装方式见 §2.1）。
- Ruff 负责 import 排序、检查与格式化，行宽 88、双引号；本项目不使用 black/flake8/isort 独立命令。
- 文档链接、站点导航和架构约束由 `tests/test_docs_links.py`、`tests/test_docs_site.py`、`tests/test_architecture.py` 检查。
- `translate_docs.py --check --all` 不访问网络，校验 `docs/dev/` 中文文档对应英文镜像存在且与 `docs/i18n/tm/zh-en.po` 渲染结果一致；该命令与 `check-docs.py`、链接检查共同接入 pre-commit 与 CI。

### 2.4 本地运行与调试

```bash
uv run nasphotosync                         # 无子命令等价于 sync，会枚举候选卷
uv run nasphotosync sync sda1
uv run nasphotosync sync --mount-point /media/user/SD_CARD
uv run nasphotosync watch
uv run nasphotosync watch --timeout 600
uv run nasphotosync watch --mount-point /media/user/SD_CARD --no-eject
uv run nasphotosync inspect
uv run nasphotosync inspect /media/user/SD_CARD --json --verbose
uv run nasphotosync preview                 # 完全离线本地预览
uv run nasphotosync sync --dry-run          # 在线只读预演，不向 NAS 写入
uv run nasphotosync verify-card
uv run nasphotosync doctor
```

日志默认写入 `~/.local/share/nas-photosync/logs/nasphotosync.log`，同时输出到 stderr（以英文为主）。排查 udev 触发问题：

```bash
sudo journalctl -u nas-photosync-trigger@* -f
```

锁行为摘要：`sync` 使用非阻塞锁；`status`、`ledger pull/import`、`rebuild`、`reconcile`、`audit`、`restore`、`ignore`、`verify-card`、`preview` 等维护/诊断命令使用阻塞锁；`watch` 空闲等待不持锁，只在真正同步时获取非阻塞锁；`watch --loop` 遇锁冲突等待下一轮。完整命令与退出码见 [`../user/commands.md`](../user/commands.md)。

---

## 3. 代码结构与扩展入口

完整包结构、模块职责与依赖方向以 [`architecture.md`](architecture.md) 为准；本节只列常见任务入口。

| 要改什么 | 主要位置 |
|---|---|
| 同步阶段与结果汇总 | `sync/pipeline.py`、`sync/planning.py` 及 `sync/` 阶段模块 |
| 配置加载、默认值、校验 | `app/config.py`、`config_defaults.py`、`config_parsers.py`、`config_models.py` |
| 运行时装配与 CLI 门面 | `app/runtime.py`、`app/runner.py`、`app/services.py`、`app/hooks.py` |
| 参数解析与命令实现 | `cli/parser.py`、`cli/parser_common.py`、`cli/argparse_localization.py`、`cli/program_info.py`、`cli/parsers/*.py`、`cli/commands/*.py`、`cli/context.py`、`cli/decorators.py` |
| 相机卡识别、挂载与卸载 | `source/cardcheck.py`、`detector.py`、`cardid.py`、`mounts.py`、`lifecycle.py` |
| udev 自动挂载/卸载 helper | `platforms/mounting.py`、`app/udev_mount.py`、`app/system.py`、包内 `systemd/` drop-in |
| 媒体格式、元数据、命名与时区 | `media/`（扩展名常量在 `core/media.py`，安全哈希原语在 `media/hashing.py`） |
| 本地 SQLite、清单与 journal | `storage/sqlite.py`、`ledger_format.py`、`ledger_store.py`、`manifest.py`、`journal.py` |
| NAS 账本与导入 | `ledger/client.py`、`sync/import_nas.py`、`sync/remote_scan.py` |
| 目标后端与上传引擎 | `target/contracts.py`、`local.py`、`sftp.py`、`webdav.py`、`uploader.py` |
| 系统集成模板与安装 | `app/system.py`、`platforms/systemd.py`、包内 `systemd/`、`udev/`、`scripts/_install-common.sh` |
| `watch` 单次/常驻与反馈 | `app/watch.py`、`app/watch_loop.py`、`platforms/feedback.py`、`sound.py`、`notify.py` |
| 只读预览/核验 | `core/preview.py`、`core/verify.py`、`sync/preview.py`、`sync/card_verify.py`、`cli/commands/preview.py`、`cli/commands/verify.py` |

开发时重点记住：`core/` 无内部依赖；`cli/` 只依赖 `app/`、`core/`；`target/`、`ledger/` 不依赖 `media/`；`media/` 不依赖 `source/`；`sync/` 不依赖 `app/`；只有 `app/runtime.py` 装配真实组件；平台差异优先放 `platforms/`，现有平台分支白名单与例外以 [`architecture.md`](architecture.md) 第 3 节为准，不在业务层新增平台判断；新增 EXIF/GPS 解析放 `media/exif.py`；新增 SQLite 存储统一用 `storage/sqlite.connect()`。

---

## 4. 运行时装配与同步流水线

调用入口、运行时装配、同步阶段与关键设计决策统一见 [`architecture.md`](architecture.md) 第 4 节。修改同步流程时先确认分层约束：`cli/` 不直接依赖业务实现，`sync/` 不依赖 `app/`，只有 `app/runtime.py` 装配真实组件。

`core/results.py` 定义 `SyncStatus` 与 `SyncResult`；状态取值、JSON 字段与退出码映射以 [`../user/commands.md`](../user/commands.md) 为准。开发时记住：`SyncResult.benign=True` 时退出码强制为 0，用于 udev 非相机卡、挂载点消失等良性跳过；`watch` 另有 2（配置/环境错误）、3（等待超时）、130（Ctrl+C），见 [`design/watch-mode-design.md`](design/watch-mode-design.md)。在线 `sync --dry-run` / `watch --dry-run` 是远端零写入的在线预演；完全离线预览由 `preview` 提供，见 [`design/preview-design.md`](design/preview-design.md)。

---

## 5. 配置系统

### 5.1 加载与合并

`app/config.py` 的 `Config`：默认路径 `~/.config/nas-photosync/config.yaml`，也可 `--config` 指定；文件不存在时写入完整默认配置（默认值在 `app/config_defaults.py::default_config()`）；文件存在时与默认配置深度合并，缺少的新字段自动补齐；非字典 YAML 按空配置处理；检测到旧版顶层键时在内存中迁移为 v2 并记录告警，`config migrate` 可写回备份后的 v2 文件。字段完整示例、默认值、迁移映射和用户说明以 [`../user/configuration.md`](../user/configuration.md) 为准，本文不复制第二份配置清单。

### 5.2 关键派生与校验

开发时需要知道的派生规则：

- `state.database` 缺省为 `state.dir/cache.db`；`manifest_path` 缺省为 `state.database` 同目录下的 `manifest.db`。
- `state.ledger_dir` / `state.outbox_dir` 缺省为 `state.dir` 下的 `ledger/` 与 `outbox/`；`journal_dir` 与 `lock_path` 缺省跟随 `state.ledger_dir` 的上级目录（`journal/` 与 `nas-photosync.lock`），均可用 `state.*` 覆盖。
- `photo_root` / `ledger_root`：`backend: local` 时优先取 `destination.local.photos_dir` / `ledger_dir`，否则取 `destination.photos_root` / `ledger_root`。
- 数值与枚举解析集中在 `app/config_parsers.py` / `config_models.py`：非法值通常告警并回退默认值；`watch_settings()` 的非法数值会使 `watch` 返回 2；`source.eject` 只接受 `auto`/`always`/`never`；`destination.backend` 只支持 `sftp`/`local`/`webdav`；`transfer.verify.mode: auto` 已废弃，会告警并回退 `size`。
- 历史 `source.policy`、`audit.hash_mode`、`destination.smb` / `destination.ftp` 占位已废弃：加载时告警并忽略，`config migrate` 可清理。

### 5.3 新增配置项

1. 在 `app/config_defaults.py::default_config()` 增加默认值。
2. 需要校验时在 `app/config.py` / `config_parsers.py` / `config_models.py` 增加 property 或解析函数，明确非法值回退/异常策略。
3. 在 `app/runtime.py` 或 `sync/pipeline.py` 消费配置；不要在业务模块直接读 YAML。
4. 更新 [`../user/configuration.md`](../user/configuration.md) 的字段说明、默认值与适用平台，并同步英文镜像。
5. 在 `tests/app/test_config.py` 增加默认值、非法值、配置合并与迁移测试。

---

## 6. CLI 与扩展

完整参数、输出与退出码以 [`../user/commands.md`](../user/commands.md) 为准。开发视角的命令域：`sync`/`watch`/`inspect` 在 `cli/commands/sync.py`，`preview` 在 `preview.py`，账本命令在 `ledger.py`，维护命令在 `maintenance.py`，`verify-card` 在 `verify.py`，配置在 `config.py`，预检在 `doctor.py`，系统集成在 `system.py`。`inspect` 人类输出在 `cli/commands/inspect_output.py`，`audit` 输入解析与过滤在 `cli/commands/audit_filters.py`，部分命令域的输出构造与渲染拆分为对应的 `cli/commands/*_output.py`，其余仍在各命令模块中。

代码分工：

- `cli/parser.py` 只组装顶层解析器并注入命令函数，不做 I/O。
- `cli/parsers/` 按业务域注册子命令和参数；共享参数校验与帮助页脚在 `cli/parser_common.py`，帮助与错误文案本地化在 `cli/argparse_localization.py`。
- `cli/commands/` 按业务域实现命令；不要在 `cli/__init__.py` 堆业务逻辑。
- `cli/context.py` 按参数缓存 `Config`，并在配置加载后重新归并界面语言。
- `cli/output.py` 提供跨命令共享的 JSON/状态辅助；命令专属 JSON 与人类输出按需拆分到对应的 `cli/commands/*_output.py`，未拆分的留在命令模块。
- `cli/decorators.py` 提供维护命令的阻塞锁装饰器；`cmd_sync` 自己管理非阻塞锁，因为 udev 锁冲突要按良性跳过返回 0。

新增子命令：

1. 在 `cli/parsers/` 对应业务域模块注册子命令和参数，设置 `func`，并在 `cli/parser.py` 注入命令函数。
2. 在 `cli/commands/` 对应域模块实现 `cmd_xxx(args)`，返回整数退出码。
3. 需要串行化时使用 `@_locked(blocking=True/False)` 或显式 `operation_lock`。
4. 需要配置时通过 `cli.context.get_config(args)` 获取，再调用 `app.runtime` 构建函数或 `app/services.py` 门面；不要在命令里手工拼装 SSH/账本对象。
5. 在 `tests/cli/` 增加参数、退出码与 JSON 输出测试；必要时加集成测试。
6. 更新 [`../user/commands.md`](../user/commands.md) 并同步英文镜像。

---

## 7. 数据与持久化入口

- **NAS 账本**：唯一真相来源，事件模型、恢复语义见 [`design/ledger-design.md`](design/ledger-design.md)。
- **本地镜像与 outbox**：`state.ledger_dir` 保存已推送段镜像，`state.outbox_dir` 保存尚未推送段；不要删除 outbox。
- **SQLite 缓存**：`storage/ledger_store.py` 是可删除重建的缓存；损坏时由 `storage/sqlite.py` 备份并重建。
- **卡片清单**：`storage/manifest.py` 用于 L0 快速跳过；必须与账本 `processed` 集合交叉验证后才可信，见 [`design/fast-skip-design.md`](design/fast-skip-design.md)。
- **上传安全与缓存**：staging、不覆盖、校验、超时、journal 与清理规则见 [`design/upload-safety-design.md`](design/upload-safety-design.md)。

---

## 8. 设备与平台适配入口

相机卡识别、DCF/EXIF/容器头证据、三种策略、卷枚举、udev 宽匹配与 `--automount` 设计见 [`design/card-detection-design.md`](design/card-detection-design.md)；`watch` 生命周期、锁、卸载和平台差异见 [`design/watch-mode-design.md`](design/watch-mode-design.md)；声音/通知后端与降级链见 [`design/audio-notification-design.md`](design/audio-notification-design.md)；平台矩阵与挂载策略见 [`design/platform-support.md`](design/platform-support.md)。用户可见识别规则见 [`../user/supported-cards.md`](../user/supported-cards.md)。

开发落点：识别在 `source/cardcheck.py`，卷枚举在 `source/mounts.py`，卡片标识在 `source/cardid.py`，挂载/卸载在 `source/detector.py` / `source/lifecycle.py` / `platforms/mounting.py`，平台锁在 `platforms/locking.py`，反馈在 `platforms/feedback.py`。不要在 `sync/` 中直接判断 `sys.platform`。

### 8.1 Windows 编码与兼容

Windows 实现编码约定（标准流、配置文件、外部钩子、通知文本清洗、换行一致）与测试/CI 兼容规则统一见 [`windows-compat.md`](windows-compat.md)；修改平台相关代码或测试前先阅读该文档。

---

## 9. 测试与质量

测试目录与命名、依赖注入与替身、质量门禁规则、测试分层与实机验收工具入口统一见 [`testing.md`](testing.md)。要点：

- 质量门禁命令以本文 §2.3 为唯一权威；提交前运行完整 pre-commit（包含 pytest 与覆盖率门禁）；
- 行覆盖率与分支覆盖率均不得低于 99%，由 `devtools/checks/check-coverage.py` 检查；不要用无意义测试堆覆盖率；
- 修改测试或平台相关代码后运行 `devtools/checks/check-windows-compat.py`，并遵守 [`windows-compat.md`](windows-compat.md)；
- 实机验收步骤与结果以 [`test-plans/`](test-plans/README.md) 为唯一权威，开发手册与设计文档只保留入口链接，不复制验收表或操作命令。

---

## 10. 构建、发布与部署

### 10.1 构建

```bash
uv sync --locked
uv build --no-build-isolation
uv run python devtools/release/check-wheel.py dist/*.whl
uv run python devtools/release/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
```

wheel 只包含运行所需内容：`nas_photosync/**`、`locales/**`、`py.typed`、`systemd/**`（含 automount drop-in）与 `udev/**`。sdist 额外包含源码审查、用户脚本、测试、Docker 示例和文档站点所需文件；`devtools/**` 与本地过程文档 `docs/dev/archive/**` 被排除。完整清单以 `pyproject.toml` 与 `devtools/release/check-sdist.py` 为准。

构建后端 `uv_build` 在 `[build-system]` 精确固定，并由 dev 组与 `uv.lock` 记录哈希；PEP 517 隔离构建不读取 `uv.lock`，因此先 `uv sync --locked` 再 `uv build --no-build-isolation`。`twine` 也在 dev 组锁定，发布/CI 使用 `uv run --locked twine check`，不使用 `uvx` 临时解析。供应链固定与最小权限的设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)，安全基线见 [`security-hardening.md`](security-hardening.md)。

### 10.2 版本号

版本号在 `pyproject.toml` 与 `src/nas_photosync/core/version.py` 双处同步；推荐 `uv version --bump ...` 更新 `pyproject.toml` 和 `uv.lock`，再同步 `core/version.py`；手动改 `pyproject.toml` 后必须 `uv lock`。Git tag 使用 `v<version>`；`devtools/checks/check-version.py` 校验一致性。日常发布流程见 [`release.md`](release.md)，首次发布配置见 [`release-setup.md`](release-setup.md)。

### 10.3 部署脚本与系统集成

系统集成模板唯一来源是包内 `src/nas_photosync/udev/` 与 `src/nas_photosync/systemd/`。`nasphotosync system` 通过 `importlib.resources` 读取模板并渲染安装后的可执行文件路径；源码安装脚本从仓库或 sdist 的同一模板渲染项目 `.venv` 命令。两条路径共享占位符契约：

| 占位符 | `nasphotosync system` | 源码安装脚本 |
|---|---|---|
| `@CLI_COMMAND@` | 安装后的 `nasphotosync` 绝对路径 | `<项目>/.venv/bin/python -m nas_photosync` |
| `@CLI_BIN_DIR@` | 可执行文件所在目录 | `<项目>/.venv/bin` |
| `@RUN_USER@` / `@RUN_GROUP@` | 运行用户/主组 | `SUDO_USER` 的用户/主组 |
| `@RUN_HOME@` | 运行用户主目录 | `SUDO_USER` 主目录 |
| `@UDEV_HELPER@` | `/usr/libexec/nas-photosync/nas-photosync-udev-helper` | 同左 |

渲染后不得残留未知占位符；占位符取值中的控制字符会被拒绝，`%` 转义为 `%%`。`scripts/` 不保留模板副本；新增占位符必须同时更新 `app/system.py`、`scripts/_install-common.sh` 与契约测试。源码脚本在 `source` 前校验脚本目录及父目录链、公共文件、消息目录与模板的属主/权限，特权命令使用绝对路径与干净环境。PyPI 安装用户应使用 `nasphotosync system install-udev` / `install-timers`；`--automount` 安装 root 所有 helper 与 drop-in，设计见 [`design/card-detection-design.md`](design/card-detection-design.md)。

### 10.4 容器镜像

镜像结构与运行时契约见 [`design/docker-deployment-design.md`](design/docker-deployment-design.md)；实机验收见 [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)。

```bash
# 本地构建（网络受限时加 --network host 与代理 build-arg）
docker build -t nas-photosync:<version>-local .
docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .
docker build --build-arg WITH_TIMEZONE=1 -t nas-photosync:<version>-local-timezone .
python3 devtools/release/check-docker-image.py --variant default nas-photosync:<version>-local
python3 devtools/release/check-docker-image.py --variant webdav nas-photosync:<version>-local-webdav
python3 devtools/release/check-docker-image.py --variant timezone nas-photosync:<version>-local-timezone

# 离线导出 / 目标机导入
scripts/export-image.sh -t nas-photosync:<version>-local
gunzip -c nas-photosync-<version>-local.tar.gz | docker load
```

约定：官方 GHCR 发布默认基础镜像与 `-timezone` 变体（`docker.yml`），不发布官方 `-webdav` tag；本地补丁镜像使用 `-local` / `-local-webdav` / `-local-timezone` 后缀（同时启用两个 extra 可用 `-local-webdav-timezone`），不覆盖发布 tag；默认镜像不含 WebDAV extra 与 timezone extra；基础镜像固定 `tag@sha256:`，升级时核实并同步更新 `Dockerfile` 与测试；构建需要网络，运行期不联网；修改 Dockerfile、compose 或权限模型后重跑 NAS Docker 验收。

---

## 11. 开发约定

### 11.1 代码

- 注释和 docstring 使用中文；所有模块、类、函数（含 dunder 和内部嵌套函数）必须有 docstring。
- 使用 Ruff 格式化与检查，行宽 88、双引号；类型注解按 `mypy --strict` 编写。
- 异常在流水线边界转换为 `SyncResult`，不让未预期异常冒泡到 systemd/udev。
- 平台差异集中在 `platforms/`；路径处理统一用 `pathlib`，远端路径使用 POSIX 风格。
- 日志以英文为主、信息可操作，不调用 `tr()`；用户可见文案使用 `tr()`/`trn()`。不记录 GPS、照片内容或完整 EXIF 字典；人类输出与日志统一转义控制字符。
- Shell 脚本用户可见消息放 `scripts/i18n/en.sh` 与 `zh-Hans.sh`，新增消息必须同时补两份。
- 新增同步阶段优先在 `SyncPipeline` 增加私有方法，不在 `app/runner.py` 写业务逻辑。

### 11.2 测试

- 修改模块位置时同步更新 `tests/` 镜像路径与 patch 目标。
- 新增分支要有对应测试；异常路径和平台分支不能只靠手工验证。
- 行/分支覆盖率均不得低于 99%；不要用无意义测试堆覆盖率。
- 涉及真实硬件的测试放手工验收文档，不放进单元测试。

### 11.3 文档

- 用户可见行为变化更新 `docs/user/` 对应中文文档与同目录 `.en.md` 英文镜像；开发文档变化同步更新 `docs/dev/` 中文文档与同目录 `.en.md` 英文镜像。
- 开发文档英文镜像通过 `uv run python devtools/i18n/translate_docs.py --all` 增量更新：术语表在 `docs/i18n/glossary.zh-en.yaml`，翻译记忆为标准 PO 文件 `docs/i18n/tm/zh-en.po`；人工审校条目保留 `reviewed` 标记，机器译文在 `--refresh` 时才会重译。
- 开发流程、模块职责、扩展方式变化更新本文；包结构与依赖方向变化更新 `architecture.md`；测试与兼容规则变化更新 `testing.md` / `windows-compat.md`；当前进度/待办变化更新 `roadmap.md`；安全基线变化更新 `security-hardening.md`。
- 数据格式、算法、恢复语义变化更新对应设计文档；验收结论变化更新测试计划或设计文档边界说明，其他文档只链接，不复制。
- 历史决策/迁移过程就地标注“历史”或移出主干；本地过程报告放 `docs/dev/archive/`，不纳入版本控制。
- 修改文档后运行 `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run python devtools/checks/check-docs.py` 与 `uv run python devtools/i18n/translate_docs.py --check --all`（后两者同时检查元数据、围栏代码块语言标记以及用户文档与开发文档中英文镜像的代码块语言一致性）；涉及导航/站点结构或文档后运行 `uv run mkdocs build --strict`。站点内引用不进入站点的仓库文件时，在链接文字中标注“GitHub 仓库文件”或“仓库文件”。

### 11.4 分支与 Pull Request

分支模型是单主干：`master` 是唯一长期分支，始终可发布。**严禁直接向 `master` 推送提交**（包括本地 rebase 后直接推送），所有改动必须通过 Pull Request 合入；`master` 也不得 force push 或改写已发布历史。分支前缀与提交类型一致（`feat/`、`fix/`、`docs/`、`refactor/`、`test/`、`ci/`、`chore/`），从最新 `master` 切出，1～3 天内合并，合并后删除分支。一个主题一个分支一个 PR；diff 超过约 800 行或需要分阶段审阅时拆分；同一主题的代码 + 测试 + 文档不拆。依赖关系强时可堆叠，但不超过 3～4 层。

合并流程：推分支后开 Draft PR，等 CI 全绿；自审 Files changed，确认没有密钥、真实 NAS 地址、日志、数据库或生成物；PR 标题即最终提交标题，使用中文约定式提交；优先使用 Merge commit（GitHub 页面的 Create a merge commit 或 `gh pr merge --merge --delete-branch`）合入，以保留 PR 分支中本地签名提交的 Verified 标记，并由 GitHub 为合并提交签名；除非确需线性历史且明确接受签名丢失，不默认使用 Rebase and merge。合并后删除分支并 `git switch master && git pull --ff-only`。不要在 CI 红时合并。推送、打 tag、合并 PR 需要用户当次明确授权。

---

## 12. 参考文档

完整文档地图与单一事实来源见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）。开发常用入口：[`architecture.md`](architecture.md)、[`testing.md`](testing.md)、[`windows-compat.md`](windows-compat.md)、[`roadmap.md`](roadmap.md)、[`security-hardening.md`](security-hardening.md)、[`release.md`](release.md)、[`release-setup.md`](release-setup.md)、`design/*-design.md`、[`test-plans/`](test-plans/README.md)。
