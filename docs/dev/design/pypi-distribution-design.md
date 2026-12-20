# PyPI 分发设计

> 文档类型：分发设计
> 状态：已发布（0.8.0，2026-12-20；含 SEC-01～SEC-14 安全加固、Windows 与错误处理修复、容器与发布供应链加固，自动化测试与 CI 全矩阵验证已完成）
> 适用平台：Linux / Windows
> 最后更新：2026-12-20
> 读者：维护者、发布负责人
>
> 相关文档：
> [`../development.md`](../development.md)、
> [`../../user/install-linux-desktop.md`](../../user/install-linux-desktop.md)、
> [`../../user/install-windows.md`](../../user/install-windows.md)、
> [`../../user/commands.md`](../../user/commands.md)、
> [`docker-deployment-design.md`](docker-deployment-design.md)、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)

---

## 1. 目标

把 NAS PhotoSync 从「克隆源码后 `uv sync`」升级为「从 PyPI 安装的普通 Python
工具」，同时保留源码运行和容器镜像两条现有路径。

具体目标：

- `uv tool install nas-photosync`、`pipx install nas-photosync`、`uvx` 可用；
- wheel 自带运行所需数据（语言目录、系统集成模板），不依赖仓库目录；
- sdist 自带源码、文档、脚本和测试，能独立构建与审查；
- 通过 GitHub Actions + PyPI Trusted Publishing 发布，不在仓库保存 token；
- 安装后不需要克隆仓库即可完成 udev/systemd 集成；
- Linux / Windows、Python 3.12–3.14 的安装与基本命令可验证。

非目标：

- 不发布 Conda、Homebrew、Snap、AUR 或系统包；
- 不做二进制单文件（PyInstaller 等）；
- 不把 Docker 镜像改为唯一分发方式；
- 不改变同步、账本、上传语义；
- 不在本设计内实现跨主机锁、多卡队列等业务功能。

---

## 2. 现状与差距

> 本节是 0.5.1 实现前的差距记录，保留作为设计背景；当前实现状态以第 4、5 节
> 与 [`../roadmap.md`](../roadmap.md) 为准。

### 2.1 已经具备

- `uv_build` 构建后端，`uv build` 能产出 wheel + sdist；
- `[project.scripts]` 已注册 `nasphotosync`；
- 包内 `locales/zh-Hans.json` 通过 `importlib.resources` 读取，wheel 已包含；
- 中英双语 CLI、`config init/migrate`、`doctor`；
- CI 已有 Linux/Windows 测试、构建产物；
- Docker 发布 workflow 已有 tag 触发与 GHCR 推送经验；
- 准备阶段查询时 PyPI 名称 `nas-photosync` 未被占用；0.5.1 已按本设计首次发布，0.5.2、0.6.0、0.7.0、0.8.0 沿用同一流程发布。

### 2.2 阻塞发布的问题

| 问题 | 影响 | 处理 |
|---|---|---|
| `requires-python = ">=3.14"` | 3.12/3.13 用户无法安装；Ubuntu 24.04、Debian 13 等仍常见 | 降到 `>=3.12`，代码去掉 3.14 专属语法 |
| 使用了 PEP 758 `except A, B:` 语法 | 3.12/3.13 直接 SyntaxError | 改成括号形式，机械替换 |
| 没有 `--version` | 用户和脚本无法确认安装版本 | 增加全局参数 |
| 版本号分散在 `pyproject.toml` 与 `__init__.py` | 发布时容易漂移 | 增加一致性测试与发布前检查 |
| sdist 只含 `src/` | 源码包缺少脚本、文档、Docker 示例 | `source-include` 补齐 |
| wheel 不含 udev/systemd 模板 | PyPI 用户无法安装自动触发 | 模板放进包内，新增 `system` 命令 |
| README 使用仓库相对链接 | PyPI 项目页链接失效 | 改用绝对 URL |
| 没有 PyPI 发布 workflow | 只能手工上传 | 增加 tag 触发的 trusted publishing |
| 没有 release checklist | 版本、tag、产物、文档容易漏 | 新增 `docs/dev/release.md` |
| 文档只描述源码安装 | 用户不知道 PyPI 安装/升级/卸载 | 用户文档与 README 双语更新 |
| CI 只测 3.14 | 声称支持低版本却没有证据 | 增加 3.12/3.13 矩阵 |

### 2.3 刻意不做的「发布优化」

- 不引入 `hatch-vcs` 或动态版本：`uv_build` 不支持 `dynamic = ["version"]`，
  为保持后端简单，继续使用静态版本 + 一致性检查；
- 不把 `packaging`、`twine` 作为运行时依赖；`twine` 放入锁定 `dev` 依赖组，
  CI/发布统一使用 `uv run --locked twine check`，不再用 `uvx` 临时解析；
- 不为 PyPI 单独维护一份 `README.pypi.md`：直接修正根 README 的链接，
  避免两份介绍漂移；
- 不发布 `-stubs` 包，只增加 `py.typed`。

---

## 3. 关键决策

### 3.1 包名与入口

| 项目 | 取值 |
|---|---|
| PyPI 项目名 | `nas-photosync` |
| 导入包 | `nas_photosync` |
| 命令 | `nasphotosync` |
| 模块入口 | `python -m nas_photosync` |
| 许可证 | `GPL-3.0-or-later`（PEP 639 `license` + `license-files`） |

项目名、导入名、命令名保持现状，避免破坏已有脚本和账本 `host_id` 之外的
使用习惯。

### 3.2 Python 版本下限

**决策：`requires-python = ">=3.12"`。**

理由：

- 3.12 是当前仍被广泛使用的稳定版本，Ubuntu 24.04、Debian 12/13 等可直接
  使用系统解释器；
- 依赖（exifread、PyYAML、timezonefinder 9、watchdog）均支持 3.12；
- 0.5.1 发布前已完成 3.12/3.13 兼容；当前 Linux CI 覆盖 3.12/3.13/3.14，
  Windows CI 覆盖 3.12/3.14，Windows 实机已补充 3.12/3.13/3.14 验证
  （2026-12-15）；
- 继续以 3.14 作为主要开发解释器，兼顾新特性与用户面。

配套修改：

- 去掉所有 PEP 758 多异常不括号语法；
- `ruff target-version = "py312"`、`mypy python_version = "3.12"`；
- classifiers 增加 3.12、3.13；
- README、用户安装文档、AGENTS 同步更新。

不承诺 3.11 及以下：`tomllib`、`datetime.UTC`、`enum.StrEnum` 等虽可用，
但 3.11 已接近退役，且会增加测试矩阵成本。

### 3.3 版本号

- 采用 `MAJOR.MINOR.PATCH`，0.x 阶段 MINOR 允许包含行为变化；
- 版本号在 `pyproject.toml` 的 `version` 与
  `src/nas_photosync/core/version.py::__version__` 双处同步维护；两者不一致会由
  测试和 `devtools/check-version.py` 拦截，`__init__.py` 只做 re-export；
- Git tag 固定为 `v<version>`，发布 workflow 校验 tag 与版本一致；
- 首个 PyPI 版本定为 `0.5.1`：包含 Python 3.12 支持、打包完善、
  `system` 命令，足以区别于仅源码可用的 0.4.0。

### 3.4 构建产物

**wheel**

- 纯 Python `py3-none-any`；
- 包含 `nas_photosync/**`、`locales/**`、`systemd/**`、`udev/**`、
  `py.typed`；
- 不包含测试、文档、脚本或仓库配置。

**sdist**

- 包含 `pyproject.toml`、`uv.lock`、`README.md`、`README.en.md`、
  `LICENSE`、`CHANGELOG.md`、`SECURITY.md`、`CONTRIBUTING.md`；
- 包含 `src/**`、`tests/**`、面向用户的 `scripts/**`、`docker/**`、`docs/**`；
- 排除项目根目录 `devtools/**`（本地开发/CI/发布验证脚本，不对外分发）；
- 排除缓存、构建产物、个人笔记、过程文档（如 `docs/dev/archive/**`）、
  覆盖率与数据库。

实现方式：`[tool.uv.build-backend] source-include` + `source-exclude` +
默认排除；`devtools/check-sdist.py` 在 CI 与发布前校验必需用户脚本存在
且 `devtools/` 不得进入 sdist。

### 3.4.1 可选依赖（`webdav` extra）

WebDAV 后端使用 `httpx`，作为可选依赖分发以保持基础安装精简：

```toml
[project.optional-dependencies]
webdav = ["httpx>=0.29,<1"]
```

- 基础安装不安装 httpx 及其传递依赖；WebDAV 源码仍随基础 wheel 分发
  （只占几十 KB），不拆独立发行包；
- `target/webdav.py` 顶层不导入 httpx，只在构造 WebDAV 后端时通过加载函数
  延迟导入；缺失时抛出带 `pip install 'nas-photosync[webdav]'` 提示的错误；
- `doctor --offline` 在 `backend: webdav` 时报告可选依赖缺失，但 `--help`、
  `config init`、`sftp`/`local` 流程不受影响；
- `devtools/check-wheel.py` 检查 `Provides-Extra: webdav` 与带
  `extra == 'webdav'` marker 的 `Requires-Dist`，并确认基础依赖不含 httpx；
- CI/发布阶段分别验证基础安装与 `nas-photosync[webdav]` 安装；
- 默认 Docker 镜像保持基础安装，不自动增加镜像体积；容器内使用原生 WebDAV
  通过 `WITH_WEBDAV=1` 构建参数自行构建，不发布官方 `-webdav` 镜像 tag；
- WebDAV 协议层、上传/账本语义与可选依赖错误路径已在 Phase 2–4 实现，本地
  fake WebDAV 服务端测试覆盖；fnOS 实机验收已于 2026-12-16 完成，结果与
  少量条件性未覆盖项见
  [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)
  第 5 节。

### 3.5 发布通道

| 通道 | 触发 | 用途 |
|---|---|---|
| TestPyPI | `workflow_dispatch`，输入确认 | 首次发布演练、检查 metadata |
| PyPI | 推送 `v*` tag | 正式发布 |
| GHCR | 推送 `v*` tag（现有 `docker.yml`） | 容器镜像，保持独立 |

Trusted Publishing：

- GitHub Environment：`pypi`、`testpypi`；
- PyPI 项目配置 pending publisher：owner `muziing`、repo `nas-photosync`、
  workflow `release.yml`、environment `pypi`；
- workflow 只申请 `id-token: write`，不保存 API token；
- 使用 `pypa/gh-action-pypi-publish`，开启 attestations。

发布前在 CI 内完成：

1. 先校验 tag 提交是受保护分支 `master` 的祖先，且 tag 与
   `pyproject.toml`/`core/version.py` 版本一致；
2. `uv sync --locked` 后执行 `uv build --no-build-isolation`（`uv_build==0.13.16`
   在 `[build-system]` 精确固定，并由 `dev` 组 `uv-build==0.13.16` +
   `uv.lock` 记录哈希；PEP 517 隔离构建不读取 `uv.lock`，非隔离构建复用
   锁文件安装的后端，避免按版本范围重新解析）；
3. `uv run --locked twine check dist/*`；
4. 从 wheel 在干净虚拟环境安装，运行 `nasphotosync --version`、
   `--help`、`config init` + `doctor --offline`；
5. 检查 wheel 内 `locales/zh-Hans.json`、`py.typed`、system 模板存在；
6. 检查 sdist 能构建出同样的 wheel；
7. 冒烟完成后再为 `dist/*.whl` 与 `dist/*.tar.gz` 生成 `SHA256SUMS`
   独立制品，发布 job 下载制品后先用 `sha256sum -c SHA256SUMS` 复核再上传；
8. 正式 PyPI 发布仅在 `push` `v*` tag 事件触发；`workflow_dispatch`
   （`target=testpypi`）只发布 TestPyPI，避免演练同时触发正式发布。

### 3.5.1 发布供应链与最小权限（SEC-04）

- `.github/workflows/ci.yml`、`docker.yml`、`release.yml` 中所有 `uses:` 固定
  完整 40 位 commit SHA，注释保留版本号；`.github/dependabot.yml` 每周检查
  `github-actions` 与 `uv` 更新，PR 必须人工审核后合并；
- `twine` 在 `dev` 组由 `uv.lock` 锁定；CI/发布禁止 `uvx twine`；
- 运行时依赖统一声明兼容上界（`exifread<4`、`pyyaml<7`、`timezonefinder<10`、
  `watchdog<8`、`tzdata<2027`，WebDAV extra `httpx<1`），`uv.lock` 锁定
  已测试的精确版本与哈希；
- `[build-system]` 精确固定 `uv_build==0.13.16`，dev 组同步固定并锁定；
  CI/发布用 `uv build --no-build-isolation` 复用 `uv sync --locked` 安装的
  锁文件后端（隔离构建不读取 `uv.lock`）；CI 的 `setup-uv` 固定
  `version: "0.13.14"`；Python 3.12–3.14 由 uv 安装托管构建（uv 按内置清单
  校验下载哈希），正式构建使用 3.14；
- `.pre-commit-config.yaml` 的 hook `rev` 固定 commit SHA，
  `additional_dependencies` 使用与 `uv.lock` 一致的精确版本；
- 发布工作流限制权限：`build` 只有 `contents: read`，`publish-*` 仅申请
  `id-token: write`，分别受 `pypi` / `testpypi` environment 约束；仓库侧还需
  配置 environment 人工审批、`master` 分支保护与 `v*` tag 保护，并优先使用
  签名 tag（操作要求固化在 [`../release.md`](../release.md)）。workflow 侧强制
  校验 tag 提交位于 `master` 历史、tag 与版本一致，并在发布前复核制品
  `SHA256SUMS`。

### 3.6 系统集成

PyPI 用户没有仓库目录，源码脚本 `scripts/install-udev.sh` 依赖项目
`.venv/bin/python -m nas_photosync`，不能直接复用。

**决策：新增 `nasphotosync system` 命令组，模板随 wheel 分发。**

第一版命令：

| 命令 | 作用 |
|---|---|
| `system install-udev` | 安装 udev 规则与触发服务；`--automount` 同时生成只读自动挂载/卸载 drop-in |
| `system uninstall-udev` | 移除 udev 规则、触发服务与 automount drop-in |
| `system install-timers` | 安装每日 reconcile / 每周 audit timer |
| `system uninstall-timers` | 移除 timer 与服务 |
| `system status` | 显示平台、解析到的可执行文件路径与受管文件是否已安装 |

约束：

- 仅 Linux；其他平台返回 2 并说明不支持；
- 需要 root；非 root 时提示用 `sudo`，`--dry-run` 允许非 root 预览；
- 通过 `SUDO_USER` 解析运行用户；无法确定时要求显式 `--user`；
- 可执行文件优先 `--executable`，其次 `shutil.which("nasphotosync")`，
  最后 `sys.argv[0]`；禁止写入相对路径；
- 渲染后的 unit 使用绝对可执行文件路径，不再依赖仓库 `.venv`；
- 安装前若目标文件存在且内容不同，先备份为 `.bak.<时间戳>`；
- 卸载只删除本工具管理的固定路径，不删除配置、账本、照片；
- 所有写操作支持 `--dry-run`，输出将执行的命令与目标路径；
- `install-udev --automount` 额外安装 root 所有的独立 helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（包内
  `platforms/mounting.py` 副本，0755，属主 root）并写入
  `nas-photosync-trigger@.service.d/50-automount.conf`；drop-in 的
  `ExecStartPre`/`ExecStopPost` 使用 `/usr/bin/env -i
  PATH=/usr/sbin:/usr/bin:/sbin:/bin` 调用 helper，不执行用户可写 venv/项目
  路径中的 Python；不带该参数重装会保留安全的自定义 drop-in 与 helper，若检测
  到旧 `system udev-mount`/用户 CLI 路径则自动迁移并记录告警；`uninstall-udev`
  清理它们；模板渲染拒绝控制字符并转义 `%`，临时文件使用 `mkstemp`；
- 命令失败返回 1，参数/平台/权限错误返回 2；
- 用户可见文案走 `tr()`，日志保持英文。

模板来源：

- `src/nas_photosync/udev/99-nas-photosync.rules`
- `src/nas_photosync/systemd/nas-photosync-trigger@.service`
- `src/nas_photosync/systemd/nas-photosync-trigger@.service.d/50-automount.conf`
  （可选 `--automount` drop-in）
- `src/nas_photosync/systemd/nas-photosync-reconcile.service|.timer`
- `src/nas_photosync/systemd/nas-photosync-audit.service|.timer`

上述包内模板是唯一来源，`scripts/` 不再保留模板副本：
`nasphotosync system` 通过 `importlib.resources` 读取模板并渲染安装后的可执行
文件路径；源码安装脚本从仓库或 sdist 的 `src/nas_photosync/` 直接读取同一模板，
把 `@CLI_COMMAND@` / `@CLI_BIN_DIR@` 渲染为项目 `.venv` 下的 Python 命令与目录；
`@UDEV_HELPER@` 固定渲染为 `/usr/libexec/nas-photosync/nas-photosync-udev-helper`。
两条路径不生成完全相同的 unit 文本（已安装可执行文件路径 vs 项目虚拟环境命令），
但共享 `@RUN_USER@`、`@RUN_GROUP@`、`@RUN_HOME@` 等占位符契约，分别由
`tests/integration/test_scripts.py` 与 `tests/app/test_system.py` 覆盖；模板契约
测试还会禁止 `scripts/` 重新出现重复模板，并校验两种渲染器都不残留占位符、
拒绝 ASCII/C1 控制字符并正确转义 `%`。源码脚本在 `source` 前校验脚本/模板
属主与权限、父目录链到 `/`，显式检查 C1 控制字符并用 trap 清理失败临时文件，
特权命令使用绝对路径与干净环境。

### 3.7 文档与安装体验

- README 首屏给出 PyPI 安装命令，源码安装移到「从源码运行」；
- 用户文档新增/改写：安装、升级、卸载、PATH、`pipx` 与 `uv tool` 差异；
- Windows 文档不再要求 `git clone`；
- 新增 `docs/dev/release.md`：发布前检查、手动步骤、回滚；
- 中英文用户文档同步，英文入口 `README.en.md` 同样更新；
- 文档中的命令从 `uv run nasphotosync ...` 切换为 `nasphotosync ...`，
  仅开发文档保留 `uv run` 形式。

---

## 4. 实施阶段

### 阶段 A：代码与元数据（P0，已完成）

1. 兼容 Python 3.12：语法替换、测试辅助代码修正、pyproject/CI 矩阵；
2. 增加 `--version`、`py.typed`、版本一致性检查；
3. 完善 `source-include`、CHANGELOG、PyPI 友好的 README 链接；
4. 重新锁定依赖并跑全量门禁。

### 阶段 B：发布自动化（P0，已完成）

1. 新增 `release.yml`：build → verify → TestPyPI/PyPI；
2. CI 增加 `package` job：构建、`twine check`、干净安装冒烟；
3. 新增发布检查文档与 GitHub Environment/PyPI 配置说明；
4. tag 与版本一致性守卫。

### 阶段 C：系统集成命令（P0，已完成）

1. 模板放入包内并通过 `importlib.resources` 读取；
2. 实现 `system install/uninstall/status`；
3. 覆盖 root、非 root、`SUDO_USER`、dry-run、备份、幂等、平台分支；
4. 更新 Linux 桌面/无头文档和命令参考；
5. 保留 shell 脚本兼容路径，与包内共用同一模板并分别覆盖两条安装路径的测试。

### 阶段 D：发布执行（0.8.0 已发布）

1. [x] 在 PyPI/TestPyPI 配置 trusted publisher 与 GitHub Environment；
2. [x] 本地全量门禁、版本校验、tag `v0.5.1` / `v0.5.2` / `v0.6.0` / `v0.7.0` / `v0.8.0` 与发布 workflow；
3. [x] 0.5.1 已发布到 PyPI（2026-12-15）；0.5.2 已发布到 PyPI（2026-12-16）；0.6.0 与 0.7.0 已发布到 PyPI（2026-12-18）；0.8.0 已发布到 PyPI（2026-12-20），TestPyPI 演练、GitHub Release 与 GHCR 镜像同步完成；
4. [x] 发布后验收已收尾（2026-12-16）：补充了 Linux `pipx` 安装/升级/卸载、
   正式 PyPI 元数据、Linux Python 3.12/3.13 真实卡同步，并在正式 PyPI 安装
   环境中以 root 完成 `system install-udev` / `install-timers` 的真实安装、
   启用、触发、锁串行与卸载验收；测试后已恢复测试前的系统集成状态。后续
   硬件相关缺口仍统一跟踪在 [`../roadmap.md`](../roadmap.md) 第 4 节。

---

## 5. 验收标准

标记说明：`[x]` 表示已在本机/CI 验证；`[ ]` 表示需要发布、实机或目标平台确认。

### 5.1 产物

- [x] `uv sync --locked` 后 `uv build --no-build-isolation` 成功，wheel/sdist 名称与版本正确；
- [x] `twine check` 通过；
- [x] wheel 含 `locales/zh-Hans.json`、`py.typed`、7 个 udev/systemd 模板
  （含 automount drop-in）；
- [x] wheel 不含 `tests/`、`docs/`、`scripts/`、缓存或数据库；
- [x] sdist 含 `docs/`、面向用户的 `scripts/`、`tests/`、`docker/`，不含
  `devtools/`，且能独立构建；
- [x] 从 sdist 构建的 wheel 与直接构建的 wheel 文件集合一致。

### 5.2 安装

- [x] 干净环境 `uv tool install dist/nas_photosync-<ver>-py3-none-any.whl` 可用；
- [x] `pipx install` 在 Windows TestPyPI 演练中可用（2026-12-15）；
- [x] Linux `pipx install` 从正式 PyPI 安装验证通过（2026-12-16，临时
  `HOME`/`PIPX_HOME`，Python 3.14.10，`nas-photosync==0.5.1`）：`pipx install`、
  `pipx upgrade`（已是最新）、强制重装与 `pipx uninstall` 均正常，卸载后
  配置与状态目录保留、可执行文件移除；
- [x] Linux Python 3.12.16 / 3.13.18 从正式 PyPI 安装 0.5.1 后对真实相机卡与
  NAS 完成 `inspect` + `watch` 同步（2026-12-16，1790 个媒体文件快速跳过、
  滚动校验 10 张通过、无新增上传，退出码 0）；
- [x] `nasphotosync --version` 与包版本一致；
- [x] `nasphotosync --lang zh-Hans --help` 正常显示中文；
- [x] `config init --profile client-sftp` + `doctor --offline` 在临时 HOME 下通过；
- [x] Windows PowerShell 中安装、`watch --timeout 1`、`--help` 正常
  （2026-12-15 Windows 3.12/3.13/3.14 实机验证）。

### 5.3 系统集成

- [x] `sudo nasphotosync system install-udev` 生成规则与服务，路径指向已安装命令
  （2026-12-16 在正式 PyPI 的 pipx 安装环境中以 root 实测）：更新原有源码版
  规则与服务前生成 `.bak.<时间戳>` 备份，渲染路径指向已安装的 pipx 可执行
  文件；重复安装输出未变化；通过 `udevadm trigger --action=add` 模拟插卡触发
  `nas-photosync-trigger@mmcblk0p1.service`，完成 1790 个媒体文件快速跳过、
  100 张滚动校验和自动卸载，服务 `Result=success`；`uninstall-udev` 只删除
  受管规则与服务。测试后已恢复原源码版文件并清理测试备份，SHA-256 与测试前
  一致。渲染产物同时通过 `udevadm verify` 与 `systemd-analyze verify`。实体
  普通 U 盘（Samsung Flash Drive，NTFS + vfat 双分区）插入后 udev 自动触发
  两个服务，均 `Result=success`、`ExecMainStatus=0`，检测为非相机卡静默退出，
  无 NAS/上传/账本/反馈/卸载日志且 U 盘保持挂载；正式 PyPI 0.5.1 的
  `sync --udev sda1/sda2 --json` 均返回 `not_camera_card`、`exit_code=0`；
- [x] `system install-udev --automount` / `uninstall-udev` 的 drop-in 与 root
  所有独立 helper 生成、幂等保留、移除空目录与 helper 挂载/卸载校验有自动化
  测试覆盖（`tests/app/test_system.py`、`tests/platforms/test_mounting.py`、
  `tests/app/test_udev_mount.py`、`tests/integration/test_scripts.py`）；
  SEC-03（2026-12-19）后自动化验证 root 前缀干净 PATH/固定 helper、渲染转义、
  helper 属主权限与卸载清理，实机主链路复验建议见
  `design/card-detection-design.md` 18.7；
- [x] `--automount` 在无头 Ubuntu 26.04 实机上以 root 真实安装 drop-in 并验证
  主链路（2026-12-18，本地构建 wheel + 测试 venv，Python 3.14.4）：停用逐卡
  fstab 后经 `udevadm trigger` 触发，helper 只读挂载 `/dev/sdb1` 至
  `/run/nas-photosync/mnt/sdb1`，同步主体以普通用户完成 strict 识别、
  1790 张 trusted 快速跳过与 50 张滚动校验（无新照片上传），服务退出时 helper
  自动卸载并正常结束；测试后恢复系统集成与配置原状。换不同 UUID 卡、普通 U
  盘清理和同步失败卸载由自动化测试覆盖，具备硬件时可补实机；正式发布后按
  `release.md` 常规复核；
- [x] `sudo nasphotosync system install-timers` 真实启用两个 timer（2026-12-16
  在正式 PyPI 的 pipx 安装环境中以 root 实测）：两个 timer 均为 `enabled` /
  `active`，`systemctl list-timers` 显示每日 03 点与每周一 04 点计划；真实
  `reconcile.service` 运行成功（2573 个文件）；持有操作锁时服务保持
  `ActiveState=activating`，释放锁后完成且 `Result=success`、`ExecMainStatus=0`；
  `uninstall-timers` 移除 4 个单元，卸载前后账本文件数与配置 SHA-256 不变；
  模板同时通过 `systemd-analyze verify` 与 `systemd-analyze calendar`；
- [x] `system status` 能报告已安装/未安装；
- [x] 重复安装幂等，不产生重复行或损坏；
- [x] 目标文件被手工修改时先备份再覆盖；
- [x] `system uninstall-udev` 只删除规则与 unit；
- [x] 非 Linux、非 root、缺少 `SUDO_USER` 时给出明确错误和退出码；
- [x] `--dry-run` 不写任何文件。

### 5.4 发布流程

> 0.5.1 已于 2026-12-15、0.5.2 已于 2026-12-16、0.6.0 与 0.7.0 已于
> 2026-12-18、0.8.0 已于 2026-12-20 发布到 PyPI；以下保留为发布流程验收基线，
> 未勾选项的收尾与后续验证统一见 [`../roadmap.md`](../roadmap.md) 第 4 节。

- [ ] tag `vX.Y.Z` 与版本不一致时 workflow 失败（实现已具备，待专门用例/演练确认）；
- [x] 发布供应链固定与最小权限（SEC-04，2026-12-19）：Actions 固定 commit SHA
  并启用 Dependabot、`twine` 与 `uv_build` 锁定、pre-commit rev 固定 SHA、
  release 校验 tag 祖先/版本并生成复核 `SHA256SUMS`；`tests/test_supply_chain.py`
  与 workflow 静态检查覆盖；仓库侧 environment 审批/分支与 tag 保护需按
  [`../release.md`](../release.md) 配置；
- [x] 发布前 CI 检查通过，TestPyPI 演练通过后发布 0.5.1（2026-12-15）、0.5.2（2026-12-16）、0.6.0 与 0.7.0（2026-12-18）、0.8.0（2026-12-20）；
- [x] 发布后 PyPI 元数据复核通过（2026-12-16：通过 PyPI JSON API 核对
  `0.5.1` 与 `0.5.2`、`requires-python >=3.12`、`GPL-3.0-or-later`、Python
  3.12–3.14 分类、项目链接与 README 全部绝对链接；wheel/sdist 大小与 SHA-256
  和 PyPI 元数据一致。PyPI HTML 页面本次请求被反爬挑战拦截，改用官方 JSON API）；
- [x] 0.5.2 发布后验证通过（2026-12-16）：TestPyPI 与正式 PyPI 的
  `uv tool` / `pipx` 安装和升级检查通过，GitHub Release 与 GHCR 镜像发布成功，
  Linux 真实相机卡 + NAS 的 `watch` 同步通过（1790 个文件快速跳过、100 张
  滚动校验通过、退出码 0）；
- [x] 0.6.0 发布后验证通过（2026-12-18）：TestPyPI 演练与正式 PyPI 发布成功，
  `uv tool` / `pipx` 基础安装与 `uv tool` 的 `[webdav]` extra 安装、版本与
  配置模板验证通过，GitHub Release 与 GHCR 镜像发布成功；PyPI 元数据确认
  `0.6.0`、`requires-python >=3.12`、`GPL-3.0-or-later` 与 `webdav` extra；
- [x] 0.7.0 发布后验证通过（2026-12-18）：TestPyPI 演练与正式 PyPI 发布成功，
  `uv tool` / `pipx` 安装与版本验证通过（发布前另以本地 wheel 完成基础与
  `[webdav]` extra 干净环境冒烟），GitHub Release 与 GHCR 镜像
  （`0.7.0` / `0.7` / `latest`）发布成功；PyPI 元数据确认 `0.7.0`、
  `requires-python >=3.12`、`GPL-3.0-or-later` 与 `webdav` extra；
- [x] 0.8.0 发布后验证通过（2026-12-20）：TestPyPI 演练与正式 PyPI 发布成功，
  `uv tool` / `pipx` 从正式 PyPI 安装与版本验证通过，GitHub Release 与 GHCR
  镜像（`0.8.0` / `0.8` / `latest`）发布成功；SSH 签名 tag `v0.8.0` 经 GitHub
  验证为 verified；PyPI 元数据确认 `0.8.0`、`requires-python >=3.12`、
  `GPL-3.0-or-later`、Python 3.12–3.14 分类与 `webdav` extra，PyPI 与构建
  产物 SHA-256 一致；
- [x] 仓库不包含 PyPI token 或私钥。

---

## 6. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 低版本 Python 平台差异未覆盖 | Linux 3.12–3.14 已测试，3.12/3.13 已完成真实卡 + NAS 同步（2026-12-16）；Windows 3.12–3.14 实机补充测试通过（2026-12-15） |
| 系统命令误删系统文件 | 固定白名单路径、dry-run、先备份、卸载只删已知文件 |
| `sudo` 下找不到 `nasphotosync` | 文档给出 `sudo "$(command -v nasphotosync)" ...`；命令支持 `--executable` |
| PyPI 名称/版本无法撤销 | 先 TestPyPI；正式版发布后只递增 patch，不覆盖 |
| 发布 workflow 权限过大 | 只给 `id-token: write`，发布 job 与构建 job 分离，使用 environment |
| 上游 Action/发布工具被篡改或移动 | Actions 固定 40 位 commit SHA + Dependabot 人工审核；`twine`/`uv_build` 精确锁定；pre-commit hook 固定 SHA 与精确依赖；发布前复核 `SHA256SUMS` |
| 任意 `v*` tag 触发自动发布 | `pypi` environment 人工审批 + `master` 分支保护 + `v*` tag 保护与签名策略；workflow 校验 tag 提交位于 `master` 历史并与版本一致 |
| README 链接在 PyPI 失效 | 全部改为 GitHub 绝对 URL，CI 检查根 README 不含相对 docs 链接 |

回滚：

- 代码问题：发布新的 patch 版本，不删除已发布文件；
- PyPI 元数据问题：使用 `yank`，保留可安装性；
- workflow 问题：回滚 workflow 提交，不影响已上传产物；
- 系统命令问题：`system uninstall-*` 提供安全卸载，文档说明手工删除路径。

---

## 7. 明确不在本设计内

- 多架构 wheel / 二进制扩展；
- 自动更新器；
- 系统包仓库；
- 无 root 的 udev 安装；
- Windows 服务/开机自启；
- 发布流程的全自动版本号推导。
