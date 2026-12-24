# 开发工具目录说明

本目录位于项目根目录，存放仅本地开发、CI、发布校验、冒烟测试与实机验收使用的工具脚本。`devtools/**` 不随 sdist、wheel 或容器镜像分发；面向用户的脚本在 [`../scripts/`](../scripts/README.md)。

按职责分为六个子目录，`devtools/README.md` 保留在根目录作为统一索引：

| 目录 | 职责 |
|---|---|
| `devtools/checks/` | 本地与 CI 质量门禁：docstring、文档、版本、覆盖率、Windows 兼容性、shellcheck 与 pre-commit pytest |
| `devtools/i18n/` | 文档增量翻译 POC：术语表、翻译记忆缓存、Markdown 片段保护与 Qwen-MT（默认）/DeepL（备选）客户端 |
| `devtools/release/` | 构建产物校验：wheel、sdist 与 Docker 镜像内容 |
| `devtools/smoke/` | 跨平台功能冒烟入口、共享 Python 核心包 `smoke/` 与 Windows PowerShell 脚本 |
| `devtools/probes/` | 面向真实服务的只读/隔离探测工具 |
| `devtools/ops/` | 维护者本地运维脚本（文档站点部署） |

```text
devtools/
├── README.md
├── checks/
├── i18n/
├── release/
├── smoke/
│   ├── <共享 Python 核心模块>
│   └── windows/
├── probes/
└── ops/
```

---

## 1. 工具清单

### 1.1 质量门禁（`devtools/checks/`）

| 文件 | 作用 |
|---|---|
| `devtools/checks/check-docstrings.py` | 检查 `src/nas_photosync` 模块/类/函数 docstring 覆盖率 |
| `devtools/checks/check-docs.py` | 检查 `docs/` 文档头部的文档类型/状态/最后更新元数据与日期格式，并核对行内代码引用的仓库路径是否存在 |
| `devtools/checks/check-version.py` | 校验 `pyproject.toml`、`core/version.py` 与期望 tag 版本一致 |
| `devtools/checks/check-coverage.py` | 读取 `.coverage`，分别检查行/分支覆盖率门禁 |
| `devtools/checks/check-windows-compat.py` | 静态检查测试与脚本中的 Windows 不兼容模式（非法 UTF-8 `os.fsdecode`、未保护的符号链接/FIFO、控制字符路径、POSIX 根路径字面量、直接调用 PowerShell/cmd、Python 子进程缺少 `-X utf8`、PowerShell 日志混写、`.cmd` 编码约定） |
| `devtools/checks/run-precommit-pytest.py` | pre-commit 跨平台 pytest 入口：使用 `-n auto --dist loadfile` 多核并行，设置 `PYTHONUTF8=1`，Windows 使用 `--no-cov`，POSIX 收集覆盖率 |
| `devtools/checks/run-shellcheck.py` | pre-commit 跨平台 shellcheck 包装：POSIX 已安装时检查脚本，Windows 或未安装时提示跳过 |

### 1.2 发布与镜像校验（`devtools/release/`）

| 文件 | 作用 |
|---|---|
| `devtools/release/check-wheel.py` | 检查 wheel 必需运行数据、禁止内容与 metadata（含 `webdav` extra 与基础依赖隔离） |
| `devtools/release/check-sdist.py` | 检查 sdist 必需用户脚本，拒绝个人笔记、过程文档与 `devtools/` |
| `devtools/release/check-docker-image.py` | 在无网络、丢弃全部 capability、只读根文件系统与 `no-new-privileges` 的隔离容器中校验默认镜像不含 httpx、`WITH_WEBDAV=1` 镜像可导入 httpx |

### 1.3 冒烟测试（`devtools/smoke/`）

| 文件 | 作用 |
|---|---|
| `devtools/smoke/functional_smoke.py` | 跨平台半自动化功能冒烟入口（Linux / Windows）：隔离配置下覆盖 `local`/`sftp`/`webdav` 三后端同步、快速跳过、审计、对账、账本、缓存重建、钩子、空卡/U 盘、去重与不覆盖冲突，可选真实 SD 卡只读检查；默认清理临时目录 |
| `devtools/smoke/linux_smoke.py` | Linux 兼容入口薄包装，要求 Linux 平台并调用共享 `smoke/` 核心 |
| `devtools/smoke/` 共享核心 | `__init__`、`cli`、`flows`、`isolation`、`models`、`platform`、`remotes`、`runner` 模块；入口脚本将 `devtools/` 加入 `sys.path` 后以 `smoke.*` 导入，不含平台专属业务流程副本 |
| `devtools/smoke/windows/setup-win-e2e.ps1` | 创建 Windows 实机验收的隔离目录与测试配置 |
| `devtools/smoke/windows/run-win-smoke.ps1` | Windows 自动化冒烟检查（不访问真实 NAS/读卡器；`-KeepPythonEnv` 保留外部 `PYTHONUTF8` 状态） |
| `devtools/smoke/windows/run-win-functional-smoke.ps1` | Windows 功能冒烟薄包装：统一控制台 UTF-8 编码并调用共享 `devtools/smoke/functional_smoke.py`，支持 `-Backends`、`-RealCard` 等参数 |
| `devtools/smoke/windows/config.win-e2e.example.yaml` | Windows 实机验收配置模板 |

### 1.4 探测工具（`devtools/probes/`）

| 文件 | 作用 |
|---|---|
| `devtools/probes/webdav_probe.py` | 原生 WebDAV 实机探测：TLS/认证/PROPFIND/MOVE 语义与上传限制，只操作指定测试根目录；TLS 校验失败即标 FAIL 停止发送凭据（仅 `--insecure` 跳过校验），明文 HTTP 需显式 `--allow-insecure-http`；URL 用 IP 而证书 SAN 为主机名时可用 `--tls-server-name` |

### 1.5 运维脚本（`devtools/ops/`）

| 文件 | 作用 |
|---|---|
| `devtools/ops/deploy-docs.sh` | 维护者本地部署文档站点：`uv run --locked mkdocs build --strict` 构建后通过 rsync-over-SSH（`--delete`）同步 `site/` 到远端静态目录；目标主机/用户/路径/私钥等通过环境变量或仓库外的 `~/.config/nas-photosync/deploy.env` 提供，支持 `--dry-run`；不写入任何个人信息、不随 sdist 分发 |

### 1.6 文档增量翻译（`devtools/i18n/`）

| 文件 | 作用 |
|---|---|
| `devtools/i18n/translate_docs.py` | 增量翻译入口：读取中文 Markdown，按片段查询翻译记忆缓存，仅把未命中片段交给 Qwen-MT（默认）或 DeepL（`--provider deepl`），生成同目录 `*.en.md` 并把存在英文镜像（含本批计划生成）的相对文档链接改写为 `*.en.md`；支持 `--dry-run`、`--check`、`--refresh`、`--max-chars`、`--model`、`--domain-hint` 与 `--min-interval` |
| `devtools/i18n/markdown_i18n.py` | Markdown 分段与模板还原，保留标题/列表/引用前缀、表格结构与换行；提取围栏代码块中的中文注释、`text` 围栏自然语言行与代码占位符中文短语，并在渲染后重写相对英文镜像链接 |
| `devtools/i18n/tokens.py` | 用占位标签保护 Markdown 结构、URL、XML 敏感字符与字面示例；链接标签与占位符式行内代码中的中文仍送翻译，返回后校验完整性；可选把术语表命中项也替换为占位标签（DeepL 路径） |
| `devtools/i18n/qwenmt_client.py` | 百炼 Qwen-MT `/chat/completions` 客户端（默认）：原生 `translation_options` 术语与领域提示、多行打包与逐条回退、最小请求间隔限流、429/5xx 退避重试 |
| `devtools/i18n/deepl_client.py` | DeepL `/v2/translate` 客户端（备选）：自动分批、429/5xx 退避重试、456 快速失败、按 Key 后缀选择 Free/Pro 端点 |
| `devtools/i18n/translation_memory.py` | `docs/i18n/tm/*.json` 翻译记忆缓存，带术语表指纹校验、provider 记录与原子写入 |
| `devtools/i18n/glossary.py` | YAML 术语表校验与指纹计算 |
| [`devtools/i18n/README.md`](i18n/README.md) | 使用方式、Qwen-MT/DeepL 免费额度与 Key 安全说明、POC 边界 |

这些脚本通过 `.pre-commit-config.yaml`、`.github/workflows/` 和 [`docs/dev/development.md`](../docs/dev/development.md) 中的命令统一调用。新增开发脚本时按职责放入对应子目录（共享模块放 `devtools/smoke/`），并在此表登记；不要放到 `scripts/` 用户脚本目录。

Windows 编码约定：`devtools/` 下带 shebang 的独立 Python 脚本入口直接调用标准流 `reconfigure(errors="replace")` 或使用 `smoke.platform.configure_stdio()`，避免非 UTF-8 控制台或管道下中文 `print` 抛 `UnicodeEncodeError`；`devtools/smoke/windows/*.ps1` 使用 UTF-8 带 BOM，`run-win-smoke.ps1` 将控制台/管道编码统一为 UTF-8 并用单一 UTF-8 无 BOM、LF 行尾函数写日志，`run-win-functional-smoke.ps1` 只负责编码与参数透传；`scripts/nas-photosync-watch.cmd` 为纯 ASCII，不修改调用者代码页。已具备保护的文件包括 `check-docstrings.py` 与 `webdav_probe.py`，其余独立脚本同样由测试静态检查。验证命令为 `uv run python devtools/checks/check-windows-compat.py` 与 `uv run pytest tests/integration/test_scripts.py --no-cov`。

---

## 2. 常用入口

```bash
# 本地质量门禁
uv run python devtools/checks/check-docstrings.py
uv run python devtools/checks/check-version.py
uv run python devtools/checks/check-windows-compat.py
uv run pytest
uv run python devtools/checks/check-coverage.py

# 构建产物校验（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
uv run --locked python devtools/release/check-wheel.py dist/*.whl
uv run --locked python devtools/release/check-sdist.py dist/*.tar.gz

# 本地镜像内容校验（需要 Docker）
python3 devtools/release/check-docker-image.py --variant default nas-photosync:local
python3 devtools/release/check-docker-image.py --variant webdav nas-photosync:local-webdav

# 跨平台功能冒烟（默认离线 local；远端与真实卡按需传入）
uv run python devtools/smoke/functional_smoke.py
uv run python devtools/smoke/functional_smoke.py --help

# 文档站点部署（需先在仓库外配置 ~/.config/nas-photosync/deploy.env，权限 600）
devtools/ops/deploy-docs.sh --dry-run   # 演练：只显示将要同步的变更
devtools/ops/deploy-docs.sh             # 严格构建并同步 site/ 到远端
```

文档站点部署脚本只包含通用逻辑，不在仓库中保存个人部署目标。默认从 `~/.config/nas-photosync/deploy.env` 读取配置（可用环境变量 `DOCS_DEPLOY_ENV_FILE` 指定其他路径），需要设置：`DOCS_DEPLOY_HOST`（目标主机）、`DOCS_DEPLOY_USER`（远端 SSH 用户）、`DOCS_DEPLOY_PATH`（远端站点目录绝对路径），可选 `DOCS_DEPLOY_PORT`（默认 22）、`DOCS_DEPLOY_SSH_KEY`（SSH 私钥路径）、`DOCS_DEPLOY_KNOWN_HOSTS`（known_hosts 路径）。脚本固定使用 `BatchMode=yes` 与 `StrictHostKeyChecking=yes`，部署前需已手动登录过目标主机；该配置文件与私钥必须留在仓库之外，不要提交。

`devtools/smoke/windows/setup-win-e2e.ps1` 会先校验会写入配置或作为路径使用的参数，拒绝换行与控制字符并校验 `-NasPort` 在 1–65535 之间；写入模板的双引号 YAML 字符串前会转义反斜杠与双引号，避免参数值改写配置结构。校验失败时不会创建测试目录或配置文件。

Windows 验收工具的使用步骤见 [`docs/dev/test-plans/windows-test-plan.md`](../docs/dev/test-plans/windows-test-plan.md)。
