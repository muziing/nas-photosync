# NAS PhotoSync 项目指南（AGENTS.md）

> 本文件面向在本仓库工作的 AI agent 和贡献者，说明项目背景、代码地图、
> 必须遵守的规则和常见坑。
>
> 最后更新：2026-12-22
>
> 如果本文件与全局 `~/.config/opencode/AGENTS.md` 冲突，以本文件为准。
> 特别注意：**本项目使用 Ruff，不使用 black / flake8 / isort 独立命令。**

---

## 1. 项目是什么

NAS PhotoSync 把相机 SD 卡中的照片和视频同步到 NAS：

- 识别插入的存储卷，根据卡内 `DCIM` / DCF / JPG/RAW/HEIF/视频 / EXIF 或容器头判断是否为相机卡；
- 用 SHA-256 识别媒体内容，避免重复上传；
- 通过本地卡片清单和 NAS 账本元数据实现快速跳过；
- 通过 SSH/SFTP、原生 WebDAV（可选 extra）或本地目录上传到 NAS；
- 在 NAS 上维护只追加账本，记录「哪些内容已经处理过」；
- 通过提示音、桌面通知、桌面卸载等反馈用户。

支持场景：

| 场景 | 触发方式 | 关键限制 |
|---|---|---|
| Linux 桌面 | udev 或手动 `watch` | udev 模式需要用户登录并自动挂载 |
| Linux 无头 | udev（可加 `--automount` 自动只读挂载/卸载） | 未启用 automount 时需要 `/etc/fstab` 或 systemd mount 系统级挂载 |
| Windows 桌面 | `watch` | 不自动触发、不自动卸载、不开机自启 |
| NAS 本机 / 容器 | 手动或容器内 `watch --loop` | 容器不跑 udev，卡需宿主挂载 |

当前明确不支持：多卡队列/并发、PTP/MTP、Windows 安装包、图形界面。多卡队列只是设计草案，不能当成已实现行为。

---

## 2. 先读什么：信息地图

| 想了解 | 去哪里看 |
|---|---|
| 用户安装、配置、命令、排障 | `docs/user/`，入口 `docs/user/README.md` |
| 开发环境、常用命令、代码结构、扩展步骤 | `docs/dev/development.md` |
| 安全加固完成基线、阶段与安全边界 | `docs/dev/security-hardening.md`、`docs/dev/roadmap.md` §4.4 |
| 包结构、依赖方向、运行时装配 | `docs/dev/architecture.md` |
| 账本数据模型、删除/恢复、对账/审计 | `docs/dev/design/ledger-design.md` |
| 快速跳过 L0/L1/L2、漏传边界 | `docs/dev/design/fast-skip-design.md` |
| 相机卡识别、udev、自动挂载/卸载（`--automount`）、卷枚举、`inspect` | `docs/dev/design/card-detection-design.md` |
| `watch` 生命周期、锁、卸载、平台差异 | `docs/dev/design/watch-mode-design.md` |
| 声音、通知、蜂鸣器降级链 | `docs/dev/design/audio-notification-design.md` |
| 目标后端契约、local/SFTP/WebDAV 能力差异 | `docs/dev/design/backend-architecture.md` |
| 原生 WebDAV 后端设计与验收 | `docs/dev/design/webdav-backend-design.md`、`docs/dev/test-plans/fnos-webdav-test-plan.md` |
| 容器镜像、挂载、权限、分发与升级 | `docs/dev/design/docker-deployment-design.md` |
| Windows 实机回归 | `docs/dev/test-plans/windows-test-plan.md` |
| NAS Docker 实机验收 | `docs/dev/test-plans/nas-docker-test-plan.md` |
| 文档总索引和单一事实来源 | `docs/README.md` |
| 在线文档站点（只读浏览） | <https://nas-photosync.muzing.top/>（英文 `/en/`；`mkdocs.yml` 的 `site_url`） |

推荐阅读顺序：

```text
AGENTS.md
  → docs/dev/development.md
  → docs/dev/architecture.md
  → 按任务阅读 docs/dev/design/ 下对应设计
  → 修改前先看 tests/ 中对应模块的测试
```

---

## 3. 环境与常用命令

- Python 3.12+（本地开发推荐 3.14；CI 中 Linux 覆盖 3.12/3.13/3.14，Windows 覆盖 3.12/3.14，Windows 3.13 已实机验证）；
- 使用 `uv` 管理虚拟环境和依赖；
- Linux 开发 udev 需要 systemd；只开发 `watch` 不需要 root；
- Windows 开发 `watch` 需要系统 OpenSSH Client。

```bash
# 初始化
uv sync
pre-commit install

# 运行
uv run nasphotosync --help
uv run nasphotosync config init --profile client-sftp
uv run nasphotosync doctor
uv run nasphotosync inspect
uv run nasphotosync watch
uv run nasphotosync watch --loop
uv run nasphotosync watch --dry-run

# 容器镜像（本地验证；tag 用 -local 之类后缀，不覆盖发布 tag）
docker build -t nas-photosync:local .
scripts/export-image.sh -t nas-photosync:local

# 测试
uv run pytest
uv run pytest tests/sync/test_pipeline.py -q
uv run pytest -n auto
uv run pytest --testmon

# 类型检查
uv run mypy src

# 代码检查与格式化
uv run ruff check .
uv run ruff format --check .
uv run ruff format .                # 自动格式化

# 覆盖率门禁（先跑 pytest 生成 .coverage）
uv run python devtools/check-coverage.py

# 全部 pre-commit 检查
uv run pre-commit run --all-files

# 文档链接检查
uv run pytest tests/test_docs_links.py -q --no-cov

# 文档站点本地预览 / 严格构建
uv run mkdocs serve
uv run mkdocs build --strict

# 构建（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
```

---

## 4. 代码结构与依赖规则

```text
src/nas_photosync/
├── app/             组合根：配置、日志、运行时装配、run/watch 入口
├── cli/             参数解析、命令分发、输出、锁装饰器
├── core/            模型、常量与仅依赖标准库的跨层安全文件原语（PhotoFile、事件、结果、退出码、fsutil/filenames）
├── source/          相机卡识别、挂载点查找、卸载生命周期
├── ledger/          NAS 账本客户端
├── media/           EXIF、扫描、哈希、时区、重命名
├── platforms/       操作系统差异（锁、声音、通知、会话、磁盘）
├── target/          目标端后端（local/SFTP/WebDAV）与上传引擎
├── storage/         本地 SQLite、账本缓存、卡片清单
└── sync/            同步流水线与各阶段
```

依赖方向：

```text
core
  ↑
platforms → core
storage   → core
target    → core
media     → core
source    → media
ledger    → core, target, storage
sync      → core, platforms, media, source, storage, target, ledger
app       → 以上全部（组合根）
cli       → app, core
```

硬约束：

- 面向用户的脚本放 `scripts/` 并随 sdist 分发（清单见 `scripts/README.md`）；开发、CI、发布校验脚本统一放项目根目录的 `devtools/`，不随 sdist 分发（清单见 `devtools/README.md`）；
- `core/` 不导入任何 `nas_photosync.*`；
- `sync/` 不导入 `app/`；
- `cli/` 只依赖 `app/` 和 `core/`，不直接依赖 `source/`、`ledger/`、`platforms/`、`sync/`；
- `media/` 不导入 `source/`；
- `target/`、`ledger/` 不导入 `media/`；WebDAV 通过可选 extra
  `nas-photosync[webdav]` 延迟加载 `httpx`，测试使用 `tests/target/webdav_fake.py`内存 fake 服务端，不访问真实 NAS；
- 只有 `app/runtime.py` 可以同时依赖所有组件并装配真实实现；
- `sync/pipeline.py` 不创建配置、不初始化日志、不装配真实组件；
- 包级不得有循环依赖。`tests/test_architecture.py` 会检查依赖方向和无环。

新增平台差异时：

- 放到 `platforms/`（或已有的 `source/mounts.py`、`cardid.py`）；
- 不要在 `sync/` 里直接判断 `sys.platform`；
- 不要在业务层直接 import `fcntl` / `msvcrt`，锁差异放 `platforms/locking.py`；
- 测试用依赖注入和 monkeypatch，避免真实硬件、真实 NAS。

---

## 5. 代码规范与静态检查

### 5.1 必须全部通过

提交前必须通过：

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run python devtools/check-docstrings.py
uv run pytest
uv run python devtools/check-coverage.py
uv run pre-commit run --all-files
```

其中 pre-commit 还包含：

- trailing whitespace、end-of-file、YAML、merge conflict、大小写冲突、私钥检测；
- `docstrings`（docstring 覆盖率）、`version`（版本一致性）、`windows-compat`（Windows 测试兼容性静态检查）；
- shellcheck（`scripts/*.sh`，`-S warning`）；
- pytest 和行/分支覆盖率检查。

完整 hook 列表与参数见 `.pre-commit-config.yaml`。

覆盖率门禁：

- 总体行覆盖率 ≥ 99%；
- 分支覆盖率 ≥ 99%；
- `pyproject.toml` 中 `fail_under = 99`；
- `devtools/check-coverage.py` 分别检查行/分支。

不要用无意义测试堆覆盖率；未覆盖分支要么补真实用例，要么在设计中说明原因。

### 5.2 格式与风格

- 行宽 88，双引号，空格缩进，兼容 Python 3.12 的语法（不要使用 PEP 758 等 3.13/3.14 专属语法）；
- import 排序由 Ruff 处理，`known-first-party = ["nas_photosync"]`；
- 不手工模拟 black/flake8/isort；统一使用 `ruff check` / `ruff format`；
- 命名遵循 PEP 8 / PEP 257；
- 新增运行时依赖前先确认标准库无法解决，并说明理由；
- 新依赖必须与项目 GPL-3.0-or-later 兼容，并同步更新 `uv.lock`。

### 5.3 类型注解

- `mypy` 使用 `strict = true`；
- 所有函数参数和返回值必须有类型注解；
- 不使用隐式 Optional；
- 避免无必要的 `# type: ignore`；确需使用时说明原因；
- 测试代码允许不写完整注解（`tests.*` override），但生产代码不允许。

### 5.4 docstrings 与注释

- **所有模块、类、函数和方法必须有中文 docstring**，包括 `__init__`、`__enter__/__exit__` 等 dunder 和内部嵌套函数；
- docstring 说明功能、参数、返回值、异常和复杂边界；
- 复杂逻辑必须有中文行内注释，解释「为什么」而不是重复代码；
- 覆盖率由 `devtools/check-docstrings.py` 按 AST 强制检查，当前为 100%；
- 修改 `src/nas_photosync/` 后必须运行：

  ```bash
  uv run python devtools/check-docstrings.py
  ```

### 5.5 日志、错误与反馈

- 日志以英文为主（新增日志必须使用英文），包含足够上下文（设备、挂载点、照片数、失败原因），便于跨语言排障与检索；用户可见文案才走 `tr()`，日志不要调用 `tr()`；
- 不记录 GPS 坐标、私钥、密码等敏感信息；
- 同步异常必须转换为 `SyncResult`，不能让异常穿透到 CLI；
- 声音/通知失败只记录日志，不得影响同步结果或退出码；
- 非相机卡、普通 U 盘按良性跳过处理：不访问 NAS、不响铃、不通知；
- 退出码约定见 `docs/user/commands.md`，不要随意改变。

---

## 6. 测试规则

- 测试目录镜像源码包：`tests/app/`、`tests/cli/`、`tests/sync/` 等；
- 测试文件命名 `test_*.py`，测试函数 `test_*`；
- 优先用依赖注入、工厂和 fake 替代真实硬件/NAS；
- 单元测试中不要访问真实 SD 卡、真实 NAS、真实桌面会话；
- 平台相关分支用 monkeypatch/参数注入覆盖，必要时 `pytest.skip`；
- 真实硬件验收放在 `docs/dev/test-plans/` 和对应设计文档的验收章节；
- 修改同步流水线时，至少覆盖成功、失败、良性跳过、锁冲突等路径；
- 修改配置解析时，覆盖默认值、合法值、非法值回退和配置合并；
- 修改 CLI 时，覆盖参数解析、退出码和关键输出。

### Windows CI 兼容性（同样适用于本地开发）

Linux 开发机通过不代表 Windows CI 通过；安全加固与文件名处理测试曾多次在 Windows 收集/运行阶段失败，修改 `tests/` 或平台相关代码时必须注意：

- **禁止用 `os.fsdecode`/`os.fsencode` 处理非法 UTF-8 字节**：Windows 不会产生 POSIX 的 surrogateescape 代理项，`os.fsdecode(b"bad\xff.JPG")` 在模块导入或 `parametrize` 收集阶段直接抛 `UnicodeDecodeError`。测试代理项直接使用 `"bad\udcff.JPG"` 字符串，或放在 `os.name == "posix"` 分支 /
  `@posix_only` 测试中；
- **Windows 文件系统不能创建非法文件名**：换行/ESC 等控制字符、`< > : " / \ | ? *`、尾随空格/点与保留设备名（`CON`、`NUL` 等）只能在纯函数测试或 fake 目录项中测试；确实需要在临时目录创建此类文件时，用`@pytest.mark.skipif(os.name != "posix", ...)` 跳过 Windows；
- **POSIX 特殊能力必须显式跳过**：`symlink_to`、`os.symlink`、`os.mkfifo`、`chmod`/`umask`/属主检查等测试必须带 `posix_only`/`skipif` 或运行时`pytest.skip`（Windows 普通会话通常没有创建符号链接的权限）；
- **不要假设路径分隔符与大小写**：优先 `Path` 比较或 `.as_posix()`，不要硬编码 `/` 拼接/断言；比较大小写不敏感路径时按平台处理；systemd/udev 等POSIX 文本路径在比较或渲染前使用 `.as_posix()`；
- **不要把 `/...` 当作本地绝对路径**：Windows 下 `Path("/x")` 或字符串 `"/x"` 不是绝对路径（缺少盘符），本地路径存在性/绝对性/可写性校验必须用 `tmp_path` 构造，或在 `posix_only`/`skipif` 保护下测试 POSIX 语义；远端 SFTP/WebDAV/账本 POSIX 路径不受此限；
- **文件身份快照**：Windows 的 `DirEntry.stat()` 可能返回`st_ino`/`st_dev` 为 0，与 `Path.lstat()`/`os.fstat()` 的真实值不一致；需要 inode/device 快照时必须回退 `lstat()` 或显式按平台处理，避免被误判为"扫描期间文件变化"；
- **编码与输出**：CI 设置 `PYTHONUTF8=1`，但测试不得依赖它：子进程与文件读写显式指定 `encoding="utf-8"` / `newline=""`，JSON/机器输出保持 ASCII 安全或显式转义，避免 cp1252/终端编码导致 `UnicodeEncodeError`；日志与断言不要直接输出原始代理项/控制字符；
- **PowerShell 子进程测试**：不要在测试中直接 `subprocess.run([powershell/pwsh/cmd...])`；统一用 `tests/integration/test_scripts.py` 的 `_run_powershell()`，在 `-Command` 前注入 `[Console]::OutputEncoding` / `[Console]::InputEncoding` / `$OutputEncoding = New-Object System.Text.UTF8Encoding($false)`，并按可用性同时覆盖 Windows PowerShell 5.1 与 pwsh 7；只设置 `PYTHONUTF8` 不影响 PowerShell 输出解码；
- **Python 子进程测试**：由 `sys.executable` 启动并读取输出的子进程统一加 `"-X", "utf8"`（或显式 UTF-8 环境），不依赖父进程 `PYTHONUTF8`；本地验证时清除 `PYTHONUTF8`/`PYTHONIOENCODING`，CI 的 Windows 测试作业整体在 `PYTHONUTF8=0` 下运行完整测试套件并确保 `openssl` 可用；
- **Windows 脚本与日志编码**：`devtools/windows/*.ps1` 必须 UTF-8 带 BOM；冒烟日志统一用单一 UTF-8 无 BOM、LF 行尾写入函数（`[System.IO.File]::AppendAllText` + `UTF8Encoding($false)`），不要混用 `Add-Content` 与 `Tee-Object -Append`；`scripts/*.cmd` 保持纯 ASCII 且不执行 `chcp` 改变调用者代码页；`devtools/*.py` 独立脚本入口做标准流 `reconfigure(errors="replace")`；
- 修改测试后本地运行静态检查：

  ```bash
  uv run python devtools/check-windows-compat.py
  ```

  该脚本已接入 pre-commit 与 CI quality job，可拦截非法 UTF-8 `fsdecode`、未保护的符号链接/FIFO 调用、控制字符路径拼接、把 POSIX 根路径字面量传给本地路径校验函数或 `is_absolute()`/`isabs()` 的写法，以及测试直接调用 PowerShell/cmd、Python 子进程缺少 `-X utf8`、PowerShell 混用日志写入和 `.cmd` 编码约定违规；最终仍以 Windows CI 实跑为准。

常用定向命令：

```bash
uv run python devtools/check-windows-compat.py
uv run pytest tests/app/test_config.py -q
uv run pytest tests/sync/ -q
uv run pytest tests/integration/test_scripts.py -q
```

---

## 7. 按改动类型的固定动作

### 7.1 新增/修改配置字段

1. `src/nas_photosync/app/config_defaults.py` 增加默认值；
2. 需要校验时更新 `app/config.py` / `config_parsers.py` / `config_models.py`；
3. 更新 `docs/user/configuration.md` 的字段说明、默认值和适用平台；
4. 在 `tests/app/test_config.py` 或 `test_config_edge.py` 增加测试；
5. 检查配置深度合并和非法值回退。

### 7.2 新增/修改 CLI 命令或参数

1. `src/nas_photosync/cli/parser.py` 注册子命令和参数；
2. 在 `cli/commands/` 对应域模块实现 `cmd_xxx(args)`；
3. 需要串行化时使用 `@_locked` 或 `operation_lock`；
4. 更新 `docs/user/commands.md`；
5. 在 `tests/cli/` 增加参数和退出码测试。

### 7.3 修改平台行为

- Linux udev / systemd / 挂载：同时检查包内 `src/nas_photosync/udev/`、`src/nas_photosync/systemd/`（含 `nas-photosync-trigger@.service.d/50-automount.conf`）、`app/system.py`、`app/udev_mount.py`、`platforms/mounting.py`、`scripts/` 安装脚本（读取包内模板并共用占位符契约）、`source/mounts.py`、`source/` 和`docs/user/install-linux-*.md`；
- Windows 行为：检查 `platforms/` 分支、`docs/user/install-windows.md` 和`docs/dev/test-plans/windows-test-plan.md`；
- 修改部署脚本后运行 `tests/integration/test_scripts.py`，确保 shellcheck、systemd/udev 语法和安装/卸载冒烟通过。

### 7.4 修改账本/恢复语义

- 先读 `docs/dev/design/ledger-design.md`；
- 保持核心不变量：NAS 账本是唯一真相，本地缓存可重建，删除照片不自动重传；
- 不删除或重写已有账本事件，只追加新事件；
- 不把 GPS 写入账本或日志；
- 同步更新 `docs/user/ledger-and-recovery.md` 和设计文档。

### 7.5 修改文档

- 用户可见文档放 `docs/user/`；
- 开发/设计文档放 `docs/dev/`；
- 设计放 `docs/dev/design/`，实机验收放 `docs/dev/test-plans/`；
- 实施跟踪、会话日志、临时进度快照等过程文档不纳入版本控制；本地归档统一放`docs/dev/archive/`（已被 `.gitignore` 与 sdist 排除），不得作为当前实现依据；
- 新文档必须加入 `docs/README.md` 对应地图，并在 `docs/user/README.md` 或`docs/dev/README.md` 中建立入口；
- `docs/` 下中文文档标题下保留元数据：文档类型、状态、最后更新（根门面文件与归档例外见 `docs/dev/README.md`）；
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如`docs/README.md`、`scripts/README.md`、`.github/workflows/*`）时使用 GitHub仓库绝对 URL，规则见 `docs/README.md` 第 8 节；
- **用户文档必须中英双语**：中文是事实来源，英文镜像与中文同目录、以`.en.md` 结尾（如 `docs/user/install-nas.en.md`），根入口英文为`README.en.md`；`docs/dev/` 及设计/测试文档只保留中文，不做翻译；翻译完成后从 `tests/test_docs_links.py` 的`PENDING_EN_TRANSLATIONS` 中删除对应条目；
- 修改后运行：

  ```bash
  uv run pytest tests/test_docs_links.py -q --no-cov
  uv run mkdocs build --strict
  ```

### 7.6 修改打包或发布

- 先读 [`docs/dev/design/pypi-distribution-design.md`](docs/dev/design/pypi-distribution-design.md)与 [`docs/dev/release.md`](docs/dev/release.md)；
- 版本号同时改 `pyproject.toml` 与 `src/nas_photosync/core/version.py`（推荐 `uv version --bump ...` 自动更新 `pyproject.toml` 与 `uv.lock`，再同步`version.py`；手动改 `pyproject.toml` 后必须运行 `uv lock`），然后运行`uv run python devtools/check-version.py`；
- 修改 wheel 内容、模板或 metadata 后运行 `uv sync --locked` 与`uv build --no-build-isolation`、`uv run python devtools/check-wheel.py dist/*.whl`、`uv run python devtools/check-sdist.py dist/*.tar.gz` 和`uv run --locked twine check dist/*`；
- 发布、打 tag、push 都需要用户当次明确授权；默认只提交到本地分支。

### 7.7 修改容器镜像或 Docker 部署

- 涉及 `Dockerfile`、`docker/compose.example.yaml`、`.github/workflows/docker.yml`；
- 先读 `docs/dev/design/docker-deployment-design.md`；
- 本地补丁镜像 tag 用 `-local` 之类后缀，**不要覆盖发布 tag**；
- 构建后至少跑：`doctor --offline` → `inspect` → 首次 `sync` → 二次同步去重；
- 改动镜像、挂载或权限模型后，重新执行`docs/dev/test-plans/nas-docker-test-plan.md`；
- 同步更新 `docs/user/install-nas-docker.md`（中英）与设计/验收文档的结论。

---

## 8. 文档组织与单一事实来源

- 根 `README.md` 只做项目门面、平台选择和入口，不放完整配置/FAQ；
- `docs/user/` 面向用户，不解释内部算法；
- `docs/dev/` 面向开发者，不复制完整用户配置表和命令清单；
- 每个事实只有一个权威来源，具体见 `docs/README.md` 第 5 节；
- 用户文档中文为准、英文为镜像，语言规则见 `docs/README.md` 第 9 节；
- 用户可见行为变化：更新 `docs/user/` 对应文档；
- 开发流程/扩展方式变化：更新 `docs/dev/development.md`；
- 数据格式/算法/恢复语义变化：更新对应设计文档；
- 验收结论变化：更新设计文档验收章节或 test plan。

---

## 9. Git 提交规则

- 使用约定式提交：`type(scope): 中文摘要`；
- 常用 type：`feat`、`fix`、`refactor`、`test`、`docs`、`perf`、`chore`；
- 摘要简洁，正文用中文列出关键变更和验证结果；
- 一次提交只做一个连贯主题，不把无关重构、文档、格式化混在一起；
- 完成较多修改并确认检查通过后，可以做一次 commit；
- **推送与合并默认不做**：`git push`、推送 tag、合并 PR 都属于对外可见操作，必须先取得用户**当次明确授权**（例如「把这个分支推送并合并」）；授权只对当次有效，不在后续任务中自动延续。执行前说明将运行的具体命令；
- 获得授权后可以正常推送分支、用 `gh pr merge --rebase --delete-branch` 合并、删除已合并分支，但同样不得 force push `master`、不得改写已发布的历史；
- 不要改写已有提交历史，不运行 `git reset --hard`、`git clean -fd` 等可能删除用户未提交改动的命令；
- 不要使用 `git commit --no-verify` 跳过 hooks；
- pre-commit 可能自动修复 EOF/格式问题，失败后重新 `git add` 再提交；
- 提交前检查 `git status`，不要提交 `.venv/`、`dist/`、`htmlcov/`、`.coverage`、日志、数据库、密钥、个人配置。

示例：

```text
docs: 重构用户与开发文档体系
fix: 修复 udev 挂载点重试超时
test: 补齐快速跳过边界用例
refactor: 收敛配置解析与运行时装配
```

---

## 10. 安全与数据红线

- 不关闭 `StrictHostKeyChecking`，不把密码写进配置；
- 不提交私钥、`known_hosts` 中的敏感内容、真实 NAS 地址或个人路径；
- 不删除 NAS 账本、本地 `outbox_dir` 或用户照片；
- 未经用户明确同意，不要运行 `sudo`、`scripts/install-udev.sh`、`scripts/install-timers.sh`、`scripts/uninstall-*.sh`，不要修改 `/etc/fstab`、udev/systemd 规则或挂载/卸载真实设备；
- 不在真实 SD 卡/NAS 上做破坏性实验；需要实机验证时先说明步骤和风险；
- 账本不记录 GPS；日志不输出 GPS 坐标；
- 普通 U 盘必须保持「不访问 NAS、不响铃、不通知」；
- 多卡并发未实现，不要擅自引入队列或并发上传；
- Windows 不自动卸载、不开机自启、不支持 PTP/MTP，不要写成已支持。

---

## 11. 常见坑

- 全局指南提到 black/flake8，但本项目统一用 Ruff；不要运行或新增 black/flake8 配置；
- `source.policy`、`audit.hash_mode` 与 `destination.smb` / `destination.ftp`占位已废弃；加载时会告警并忽略，`config migrate` 可清理；`transfer.verify.mode: auto` 已废弃，会告警并回退 `size`（不再按 `off`）；
- 原生 SMB/FTP 后端已明确不做：NAS 不开 SSH 时用 `backend: webdav`，SMB/NFS用操作系统挂载 + `backend: local`；不要在文档中把它们写成待实现功能；
- `state.database`、`state.manifest` 是缓存，不是真相来源；`state.outbox_dir` 不能随意删；
- `nasphotosync` 无子命令时等价于 `sync`，不是 `watch`；
- 默认 `watch` 是单次模式；udev 模式需要卡已挂载；常驻用 `watch --loop`（主要面向 Linux/NAS 容器，Windows 不作为推荐目标）；
- 容器内 fast-skip 依赖只读挂载 `/run/udev`；`source.card_id: "off"` 会主动放弃快速跳过，不是容器默认建议；
- fnOS 等 NAS 的外接存储可能需要 `group_add` 附加组与 `/vol00` 穿越位，不要用 `chmod 777` 解决；
- `system install-udev` 默认不自动挂载；无头自动挂载/卸载通过显式 `--automount`安装 drop-in，由 `system udev-mount` / `udev-unmount` 以 root 只读挂载到`/run/nas-photosync/mnt/<device>` 并在服务退出时清理；automount 模式建议`source.eject: never`，且卸载不触发 `notify_ejected`；
- compose 示例不含 `build:`；升级靠镜像 tag，NAS 上不要用 `up --build`；
- 修改文档后必须跑链接检查，移动文件后要修所有相对链接和 service/script 中的路径；
- `uv sync --locked` 默认只安装 dev 组，会移除 `docs` 组（mkdocs-material、mkdocs-static-i18n），导致 `mkdocs build --strict` 报“Unrecognised theme name: 'material'”；用 `uv sync --locked --group docs`或 `--all-groups` 恢复；
- pre-commit 的 end-of-file-fixer 会修改文件，提交失败时重新 add 即可；
- Windows CI 高频失败：`os.fsdecode` 非法 UTF-8 收集期报错、在 Windows创建控制字符/冒号/引号/换行文件名、未加 POSIX 跳过的符号链接/FIFO/chmod测试、硬编码 `/` 路径或依赖终端编码；检测与约定见 §6「Windows CI 兼容性」。

---

## 12. Agent 工作流建议

1. 先读本文件和相关设计/测试，不要直接改代码；
2. 用 `git status` / `git diff` 确认工作区，避免覆盖用户未提交的改动；
3. 先写测试或明确验证方式；
4. 按分层放置代码，保持依赖方向；
5. 跑定向测试，再跑全量门禁；
6. 同步文档；
7. 检查 diff，按约定式提交做一次 commit；
8. 推送与合并需要用户当次明确授权，默认只提交并等待确认。

---

## 13. 完成定义（DoD）

- [ ] 功能/修复符合现有设计和分层；
- [ ] 新增/修改代码有类型注解和中文 docstring；
- [ ] `devtools/check-docstrings.py` 通过（模块/类/函数 100%）；
- [ ] 定向测试和全量测试通过；
- [ ] 行/分支覆盖率均 ≥ 99%；
- [ ] ruff check / ruff format --check / mypy src 通过；
- [ ] pre-commit 全部通过；
- [ ] 用户文档和开发文档已同步；
- [ ] 文档链接检查通过；
- [ ] 没有提交密钥、日志、数据库或生成物；
- [ ] 提交信息符合约定式提交；未经用户当次明确授权，没有 push 或合并 PR。
