# PyPI 分发设计

> 文档类型：分发设计
> 状态：已发布（0.10.0，2026-12-24；含账本 V2 拍摄时间偏移模型、可选 timezone 扩展、Timezone Docker 镜像变体与镜像瘦身；0.11.0 发布准备中）
> 适用平台：Linux / Windows
> 最后更新：2027-01-01
> 读者：维护者、发布负责人
>
> 相关文档：
> [`../release.md`](../release.md)（日常发布操作手册）、
> [`../release-setup.md`](../release-setup.md)（首次发布配置与供应链基线）、
> [`../security-hardening.md`](../security-hardening.md)（安全加固基线）、
> [`../development.md`](../development.md)（开发门禁与构建命令）、
> [`webdav-backend-design.md`](webdav-backend-design.md)、
> [`docker-deployment-design.md`](docker-deployment-design.md)、
> [`../../user/commands.md`](../../user/commands.md)、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）

---

## 1. 目标

把 NAS PhotoSync 从「克隆源码后 `uv sync`」升级为「从 PyPI 安装的普通 Python 工具」，同时保留源码运行和容器镜像两条现有路径：

- `uv tool install nas-photosync`、`pipx install nas-photosync`、`uvx` 可用；
- wheel 自带运行所需数据（语言目录、系统集成模板），不依赖仓库目录；
- sdist 自带源码、文档、用户脚本和测试，能独立构建与审查；
- 通过 GitHub Actions + PyPI Trusted Publishing 发布，不在仓库保存 API token；
- 安装后不需要克隆仓库即可完成 udev/systemd 集成；
- Linux / Windows、Python 3.12–3.14 的安装与基本命令可验证。

本文只记录设计决策与理由：日常发布操作与回滚见 [`../release.md`](../release.md)，首次发布环境配置见 [`../release-setup.md`](../release-setup.md)，供应链与安全边界见 [`../security-hardening.md`](../security-hardening.md)，用户安装、配置与命令以 `docs/user/` 为权威。

---

## 2. 包名与入口

| 项目 | 取值 |
|---|---|
| PyPI 项目名 | `nas-photosync` |
| 导入包 | `nas_photosync` |
| 命令 | `nasphotosync` |
| 模块入口 | `python -m nas_photosync` |
| 许可证 | `GPL-3.0-or-later`（PEP 639 `license` + `license-files`） |

项目名、导入名、命令名保持现状，避免破坏已有脚本和使用习惯。根 README 是 PyPI 的唯一项目介绍：链接全部使用 GitHub 绝对 URL，避免 PyPI 项目页相对链接失效；不为 PyPI 单独维护 `README.pypi.md`，防止两份介绍漂移。

---

## 3. Python 版本下限

**决策：`requires-python = ">=3.12"`。**

理由：

- 3.12 是仍被广泛使用的稳定版本，Ubuntu 24.04、Debian 12/13 等可直接使用系统解释器；
- 运行时依赖（exifread、PyYAML、tzdata）均支持 3.12；`timezonefinder` 与 `httpx` 分别是 `[timezone]`、`[webdav]` 可选扩展，不进入基础安装；
- Linux CI 与 Windows CI 均覆盖 3.12/3.13/3.14；
- 继续以 3.14 作为主要开发解释器，兼顾新特性与用户面。

配套约束：代码兼容 Python 3.12 语法，不使用 PEP 758 不括号多异常等 3.13/3.14 专属语法；`ruff target-version = "py312"`、`mypy python_version = "3.12"`；classifiers 声明 3.12–3.14。

不承诺 3.11 及以下：3.11 已接近退役，且会增加测试矩阵成本。

---

## 4. 版本号策略

- 采用 `MAJOR.MINOR.PATCH`，0.x 阶段 MINOR 允许包含行为变化；
- 版本号在 `pyproject.toml` 的 `version` 与 `src/nas_photosync/core/version.py::__version__` 双处同步维护，不一致由测试和 `devtools/checks/check-version.py` 拦截；`__init__.py` 重新导出 `__version__` 并提供 `console_scripts` 入口 `main()`（延迟导入 CLI）；
- Git tag 固定为 `v<version>`，发布 workflow 校验 tag 与版本一致，且 tag 提交位于 `master` 历史；
- 不引入 `hatch-vcs` 或动态版本：`uv_build` 不支持 `dynamic = ["version"]`，为保持后端简单，继续使用静态版本 + 一致性检查，不做全自动版本号推导；
- 首个 PyPI 版本定为 0.5.1（Python 3.12 支持、打包完善、`system` 命令，足以区别于仅源码可用的 0.4.0），其后版本沿用同一流程发布，当前版本 0.11.0（发布准备中）。

---

## 5. 构建产物

### 5.1 wheel

- 纯 Python `py3-none-any`；
- 包含 `nas_photosync/**`、`locales/**`、`systemd/**`（含 automount drop-in）、`udev/**`、`py.typed`；
- 不包含测试、文档、脚本或仓库配置；
- 不发布 `-stubs` 包，类型信息由 `py.typed` 提供。

### 5.2 sdist

- 包含 `pyproject.toml`、`uv.lock`、`README.md`、`README.en.md`、`LICENSE`、`CHANGELOG.md`、`SECURITY.md`、`SECURITY.en.md`、`CONTRIBUTING.md`、`CONTRIBUTING.en.md`；
- 包含 `src/**`、`tests/**`、面向用户的 `scripts/**`、`docker/**`、`docs/**`、`hooks/**`、`overrides/**`、`mkdocs.yml`；
- 排除项目根目录 `devtools/**`（开发/CI/发布校验脚本，不对外分发）、缓存、构建产物、个人笔记与过程文档（`docs/dev/archive/**`、`docs/dev/progress.md`）、覆盖率与数据库；
- 实现方式为 `[tool.uv.build-backend] source-include` + `source-exclude` + 默认排除，完整清单以 `pyproject.toml` 与 `devtools/release/check-sdist.py` 为准；`devtools/release/check-wheel.py` 与 `devtools/release/check-sdist.py` 在 CI 与发布前校验必需内容与禁止内容；从 sdist 构建的 wheel 必须与直接构建的 wheel 文件集合一致。

### 5.3 可选 extra（WebDAV 与时区定位）

WebDAV 后端使用 `httpx`，基于 GPS 坐标的时区定位使用 `timezonefinder`，两者都作为可选依赖分发以保持基础安装精简：

```toml
[project.optional-dependencies]
timezone = ["timezonefinder>=9.0.0,<10"]
webdav = ["httpx>=0.29,<1"]
```

- 基础安装不安装 `httpx` 与 `timezonefinder` 及其传递依赖；相关功能源码仍随基础 wheel 分发，不拆独立发行包；
- `media/timezone.py` 只在需要按 GPS 坐标查询时区时延迟导入 `timezonefinder`；未安装时按 EXIF 偏移、GPS 时钟差、同相机会话和默认时区等内置来源继续工作，`doctor --offline` 报告 `timezone_extra` 状态；
- `target/webdav.py` 顶层不导入 httpx，只在构造后端时延迟导入；缺失时抛出带 `pip install 'nas-photosync[webdav]'` 提示的错误；`doctor --offline` 在 `backend: webdav` 时报告可选依赖缺失，`--help`、`config init` 与 `sftp`/`local` 流程不受影响；
- `devtools/release/check-wheel.py` 检查 `Provides-Extra: webdav` / `timezone`、带对应 `extra == ...` marker 的 `Requires-Dist`，并确认基础依赖不含 `httpx` 与 `timezonefinder`；CI 与发布 workflow 只冒烟基础安装，`[webdav]` 与 `[timezone]` 的干净环境安装验证按 [`../release.md`](../release.md) 发布前步骤由维护者手工执行；
- 默认 Docker 镜像保持基础安装，不自动增加镜像体积，也不预装 `timezone` extra（使用内置后备偏移来源）；官方同时发布带 `[timezone]` extra 的 Timezone 镜像变体（`WITH_TIMEZONE=1` 构建，tag 追加 `-timezone`；会引入 `timezonefinder`、`numpy` 等依赖，镜像体积更大）；容器内原生 WebDAV 通过 `WITH_WEBDAV=1` 自行构建，不发布官方 `-webdav` 镜像 tag，两者可组合本地构建。

协议语义、配置与实机验收见 [`webdav-backend-design.md`](webdav-backend-design.md) 与 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)。

---

## 6. 发布通道与供应链

### 6.1 通道与 Trusted Publishing

| 通道 | 触发 | 用途 |
|---|---|---|
| TestPyPI | `workflow_dispatch`，输入确认 | 发布演练、检查 metadata |
| PyPI | 推送 `v*` tag | 正式发布 |
| GHCR | 推送 `v*` tag（`docker.yml`） | 容器镜像，保持独立 |

设计要点：

- 使用 PyPI Trusted Publishing（OIDC）：GitHub Environment `pypi` / `testpypi`，PyPI 侧 pending publisher 绑定 owner `muziing`、repo `nas-photosync`、workflow `release.yml` 与对应 environment；workflow 只申请 `id-token: write`，不在仓库保存 API token；
- 使用 `pypa/gh-action-pypi-publish`，开启 attestations；
- 正式 PyPI 发布仅由 `push` `v*` tag 事件触发；`workflow_dispatch`（`target=testpypi`）只发布 TestPyPI，避免演练同时触发正式发布；
- PyPI 文件名不可覆盖、不可撤销：先 TestPyPI 演练，正式版只递增不覆盖，元数据问题用 `yank` 保留可安装性；操作步骤与失败回滚见 [`../release.md`](../release.md)。

### 6.2 发布前校验设计

发布 workflow 在上传前完成以下守卫（可执行命令见 [`../release.md`](../release.md) §3）：

1. tag 提交必须是受保护分支 `master` 的祖先，且 tag 与 `pyproject.toml` / `core/version.py` 版本一致；
2. `uv sync --locked` 后执行 `uv build --no-build-isolation`：`[build-system]` 精确固定 `uv_build==0.14.0`，dev 组同步固定并由 `uv.lock` 记录哈希；PEP 517 隔离构建不读取 `uv.lock`，非隔离构建复用锁文件安装的后端，避免按版本范围重新解析；
3. `uv run --locked twine check dist/*`：`twine` 位于锁定的 `dev` 依赖组，不用 `uvx` 临时解析发布工具；
4. 从 wheel 在干净虚拟环境安装，冒烟 `--version`、`--help`、`config init --profile client-local` 填写临时可写目录后 `doctor --offline` 通过（默认模板必填项为空，未填写时 `doctor --offline` 按预期报错）；检查 wheel 必需数据（语言文件、`py.typed`、system 模板），并验证 sdist 能构建出同样的 wheel；
5. 为 `dist/*.whl` 与 `dist/*.tar.gz` 生成独立 `SHA256SUMS` 制品，发布 job 上传前用 `sha256sum -c SHA256SUMS` 复核；校验和不放入 `dist/`，避免被发布 action 误上传。

### 6.3 供应链加固（SEC-04）设计影响

发布链是信任边界的一部分：所有 GitHub Actions `uses:` 固定完整 40 位 commit SHA 并保留版本注释，Dependabot 每周更新且必须人工审核；运行时依赖声明兼容上界，`uv.lock` 锁定已测试的精确版本与哈希；pre-commit hook `rev` 固定 SHA、`additional_dependencies` 与锁文件一致；构建与发布 job 分离最小权限，分别受 `pypi` / `testpypi` environment 约束，仓库侧配套 environment 人工审批、`master` 分支保护与 `v*` tag 保护，优先使用签名 tag。完整安全基线见 [`../security-hardening.md`](../security-hardening.md) SEC-04，操作配置见 [`../release-setup.md`](../release-setup.md) §3。

---

## 7. 系统集成命令设计

PyPI 用户没有仓库目录，源码脚本 `scripts/install-udev.sh` 依赖项目 `.venv/bin/python -m nas_photosync`，不能直接复用。**决策：新增 `nasphotosync system` 命令组，模板随 wheel 分发。**

| 命令 | 作用 |
|---|---|
| `system install-udev` | 安装 udev 规则与触发服务；`--automount` 同时生成只读自动挂载/卸载 drop-in |
| `system uninstall-udev` | 移除 udev 规则、触发服务与 automount drop-in |
| `system install-timers` | 安装每日 reconcile / 每周 audit timer |
| `system uninstall-timers` | 移除 timer 与服务 |
| `system status` | 显示平台、解析到的可执行文件路径与受管文件是否已安装 |

关键约束：

- 仅 Linux；其他平台返回 2 并说明不支持；写操作需要 root，非 root 提示 `sudo`；`system status` 与 `--dry-run` 不需要 root；
- 通过 `SUDO_USER` 解析运行用户，无法确定时要求显式 `--user`；可执行文件优先 `--executable`，其次 `shutil.which("nasphotosync")`，最后 `sys.argv[0]`；渲染后的 unit 使用绝对可执行文件路径，禁止写入相对路径，不再依赖仓库 `.venv`；
- 安装前目标文件存在且内容不同时先备份为 `.bak.<时间戳>`；卸载只删除本工具管理的固定路径，不删除配置、账本、照片；所有写操作支持 `--dry-run`；
- 命令失败返回 1，参数/平台/权限错误返回 2；用户可见文案走 `tr()`，日志保持英文。

`--automount` 信任边界设计：额外安装 root 所有的独立 helper `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（包内 `platforms/mounting.py` 副本，0755），drop-in 的 `ExecStartPre` / `ExecStopPost` 通过 `/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin` 调用 helper，不执行用户可写 venv/项目路径中的 Python；不带该参数重装会保留安全的自定义 drop-in 与 helper，检测到旧不安全路径时自动迁移并记录告警；模板渲染拒绝控制字符并转义 `%`，临时文件使用 `mkstemp`。挂载/卸载权限模型、已知边界与验收入口见 [`card-detection-design.md`](card-detection-design.md) 的 `--automount` 与验收入口章节。

模板唯一来源：包内 `src/nas_photosync/udev/` 与 `src/nas_photosync/systemd/`（含 automount drop-in）是唯一模板来源，`scripts/` 不保留模板副本。`nasphotosync system` 通过 `importlib.resources` 读取模板并渲染安装后的可执行文件路径；源码安装脚本从仓库或 sdist 读取同一模板，把 `@CLI_COMMAND@` / `@CLI_BIN_DIR@` 渲染为项目 `.venv` 的 Python 命令与目录，`@UDEV_HELPER@` 固定渲染为 root helper 路径。两条路径共享 `@RUN_USER@` / `@RUN_GROUP@` / `@RUN_HOME@` 等占位符契约，渲染文本因可执行文件位置不同而不同；契约测试禁止 `scripts/` 重新出现重复模板，并校验无占位符残留、拒绝控制字符与 `%` 转义。占位符契约与脚本信任边界的维护要求见 [`../development.md`](../development.md) 的「部署脚本与系统集成」章节。

---

## 8. 文档与安装体验

- README 首屏给出 PyPI 安装命令，源码安装移到「从源码运行」；Windows 文档不再要求 `git clone`；
- 文档在线站点为 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），PyPI 的 `Documentation` 链接指向该站点，仓库内文档仍是事实来源；
- 用户文档覆盖安装、升级、卸载、PATH、`pipx` 与 `uv tool` 差异，中英同步（英文入口 `README.en.md`）；
- 用户文档中的命令使用 `nasphotosync ...`，仅开发文档保留 `uv run` 形式；
- 发布操作统一收敛在 [`../release.md`](../release.md)。

---

## 9. 明确不做

- 不发布 Conda、Homebrew、Snap、AUR 或系统包，不做系统包仓库；
- 不做二进制单文件（PyInstaller 等），不做多架构 wheel / 二进制扩展；
- 不把 Docker 镜像改为唯一分发方式；
- 不改变同步、账本、上传语义；不在本设计内实现跨主机锁、多卡队列等业务功能；
- 不做自动更新器；
- 不做无 root 的 udev 安装；不做 Windows 服务/开机自启；
- 不做发布流程的全自动版本号推导（见 §4）。
