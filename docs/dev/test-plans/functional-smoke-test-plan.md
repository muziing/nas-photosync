# 功能冒烟测试计划（Linux / Windows）

> 文档类型：实机验收测试计划 / 半自动化冒烟指南
> 状态：当前
> 最后更新：2026-12-27
> 读者：在 Linux 或 Windows 上修改代码后需要快速回归用户行为的维护者
>
> 相关文档：
> [`../testing.md`](../testing.md)（测试分层与质量门禁）、
> [`../design/backend-architecture.md`](../design/backend-architecture.md)（local/SFTP/WebDAV 能力差异）、
> [`../design/card-detection-design.md`](../design/card-detection-design.md)（相机卡与普通 U 盘识别）、
> [`../design/upload-safety-design.md`](../design/upload-safety-design.md)（不覆盖与冲突命名）、
> [`../../user/commands.md`](../../user/commands.md)（命令与退出码）、
> [`../roadmap.md`](../roadmap.md)（未覆盖缺口）

---

## 1. 目的与定位

本文是跨平台功能冒烟脚本 `devtools/smoke/functional_smoke.py` 的流程、隔离约束和
覆盖边界说明。脚本用隔离的配置、状态、缓存、日志与合成相机卡复用主要用户
行为，Linux 与 Windows 共用同一套 Python 流程核心 `devtools/smoke/`：

- `devtools/smoke/functional_smoke.py`：统一跨平台入口；
- `devtools/smoke/linux_smoke.py`：保留原有 Linux 命令形式的薄包装；
- `devtools/smoke/windows/run-win-functional-smoke.ps1`：Windows 薄包装，统一
  控制台/管道 UTF-8 编码后调用共享 Python 入口；
- `devtools/smoke/` 共享核心：`flows`、`isolation`、`remotes`、`runner`、
  `scenarios` 等模块，承载跨平台流程、混合媒体、负向路径与平台专项检查。

适合在以下场景执行：

- 修改同步流水线、账本、上传/校验、配置、CLI 或平台适配后，做一次端到端回归；
- 发布或较大重构前，用真实 NAS 的 `local` / `sftp` / `webdav` 三后端做隔离冒烟；
- 没有真实 SD 卡时验证核心同步、去重、核验、审计与恢复行为；
- 有真实 SD 卡时额外验证只读识别、预览与在线 dry-run。

本计划不替代单元测试、集成测试和专门的实机验收：

- 自动化质量门禁仍以 `pytest`、覆盖率、ruff、mypy、文档检查和脚本测试为准；
- Linux udev/systemd 实际安装、自动挂载/卸载、真实桌面声音与通知显示仍需按
  [`../design/card-detection-design.md`](../design/card-detection-design.md)、
  [`../design/audio-notification-design.md`](../design/audio-notification-design.md)
  与 `scripts/diagnose-udev.sh` 手工验收；
- Docker/NAS 容器、fnOS WebDAV 专项和 Windows 硬件回归分别见
  [`nas-docker-test-plan.md`](nas-docker-test-plan.md)、
  [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.md)、
  [`windows-test-plan.md`](windows-test-plan.md)；
- 不执行 `sudo`，不卸载真实 SD 卡，不修改系统挂载或 udev 配置。

### 1.1 与 pytest 的分工

功能冒烟与已有自动化测试存在少量用户行为重合，但目的不同：

| 行为 | 主要 pytest 覆盖 | 功能冒烟定位 |
|---|---|---|
| 配置解析、默认值、非法值、编码错误 | `tests/app/test_config.py`、`tests/app/test_config_parsers.py`、`tests/cli/commands/test_config.py` | 覆盖模板 profile、拒绝覆盖/`--force`、迁移、非 TTY 交互与非法编码端到端入口 |
| `inspect` / `preview` / 参数退出码 | `tests/cli/`、`tests/source/` | 验证合成相机卡、空卡、普通 U 盘、混合媒体与视频开关的真实目录行为 |
| `sync` / `watch` / 锁 / 钩子 | `tests/integration/test_local_backend.py`、`test_watch_flow.py`、`tests/app/test_hooks.py` | 通过真实 CLI 子进程和隔离文件系统串联首次同步、快速跳过、超时、`started`/`success`/`no_photos` 钩子、锁冲突与信号 |
| WebDAV 协议、MOVE、TLS、不覆盖 | `tests/target/test_webdav*.py`、`tests/integration/test_webdav_backend.py` | 验证真实 HTTP/WebDAV 服务端上的整条上传、核验与冲突路径 |
| 账本、审计、核验、重建、对账、恢复 | `tests/ledger/`、`tests/cli/`、`tests/sync/` | 验证多个真实命令之间的状态衔接、负向检测与恢复流程 |
| 脚本模板、打包、Windows 兼容性 | `tests/integration/test_scripts.py`、`test_packaging.py` | 验证包装脚本参数透传、编码与冒烟脚本自身清理/安全边界 |

因此不要删除或弱化 pytest 用例；smoke 的作用是验证真实入口与真实文件系统/
服务组合，而不是重复所有分支断言。

---

## 2. 安全与隔离约束

脚本默认创建临时根目录（POSIX 权限 `0700`），所有本地路径都限定在根目录内：

- 配置文件放在 `<root>/<backend>/config/config.yaml`（POSIX `0600`；Windows
  跳过 POSIX 权限位检查）；
- 全局检查使用名称含空格与中文（如 `aux local 中文 空格`）的隔离目录，覆盖
  含空格/非 ASCII 路径；
- `state.dir`、`cache.dir`、`logging.file`、钩子事件输出均指向根目录；
- 合成卡（相机卡、空卡、普通 U 盘、重复内容卡、混合媒体卡、DCIM 外媒体卡）
  都由脚本生成；
- 钩子与锁辅助进程使用独立 Python 助手，不依赖 `/bin/sh`，两端一致；
- 所有后端配置强制 `source.eject: never`、`feedback.sound.mode: off`、
  `feedback.notifications.mode: off`，并启用 `transfer.verify.mode: hash`；
- 真实 SD 卡只执行 `inspect`、`preview` 与 `sync --dry-run`，不写入、不卸载；
- 真实配置只以只读方式提取连接字段，不会使用其中的生产照片根或账本根。

使用远程后端时必须显式提供隔离根目录，并满足以下安全条件：

- 路径必须是绝对 POSIX 路径、不能是 `/`、不能包含 `.` 或 `..`；
- 路径中必须包含 `smoke` 字样，防止误指向生产照片目录或账本目录；
- 父目录必须已存在，隔离根目录本身必须**不存在**，脚本拒绝复用已有目录；
- 脚本创建隔离根目录后写入标记文件 `.nas-photosync-smoke-marker`，
  并预先创建空的 `photos/` 与 `ledger/` 子目录；
- 清理前再次确认标记文件存在，然后只删除脚本创建的隔离根目录；
  标记缺失时拒绝删除并报告失败；
- SFTP 清理通过严格主机密钥校验的 `ssh` 执行；WebDAV 清理复用
  `devtools/probes/webdav_probe.py` 的认证/TLS 客户端递归 `DELETE`；
- `sync --dry-run` 前后对比本地业务状态与远程目录树快照，验证零写入。

默认结束后清理本地和远程测试目录；失败时也会尝试清理。使用 `--keep` 可保留
本地根目录和远程隔离目录用于排障，排障后需自行按路径确认并删除。

---

## 3. 快速使用

脚本通过 `uv run` 在项目环境中运行，无需额外安装测试框架或浏览器组件。

### 3.1 Linux（离线默认）

只测试 `local` 后端，不需要 NAS 或真实 SD 卡：

```bash
uv run python devtools/smoke/functional_smoke.py
# 兼容原有入口
uv run python devtools/smoke/linux_smoke.py
```

CI 的 `Functional smoke (Linux local)` job 在 push `master` 与 pull request 时自动执行默认 `local` 后端冒烟；三后端与真实卡检查仍由维护者按需执行。

### 3.2 Linux 三后端 + 真实卡只读检查

先确认真实卡挂载点存在，并为 SFTP/WebDAV 提供全新的隔离根目录：

```bash
STAMP="$(date +%Y%m%d-%H%M%S)"
uv run python devtools/smoke/functional_smoke.py \
  --backends local,sftp,webdav \
  --real-card "/run/media/$USER/SD_CARD" \
  --sftp-config ~/.config/nas-photosync/config.yaml \
  --sftp-remote-root "/volume1/.nas-photosync-smoke-${STAMP}-sftp" \
  --webdav-config ~/.config/nas-photosync/config.yaml \
  --webdav-remote-root "/WebDAVTest/.nas-photosync-smoke-${STAMP}-webdav"
```

### 3.3 Windows

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1 `
  -Backends local,sftp,webdav -RealCard E:\
```

Windows 包装只设置控制台/管道 UTF-8 编码并透传参数到
`devtools/smoke/functional_smoke.py`；`-TestRoot`、`-SftpConfig`、`-SftpRemoteRoot`、
`-WebdavConfig`、`-WebdavRemoteRoot`、`-Keep`、`-VerboseOutput` 与
`-ExtraArgs` 对应共享入口参数。

### 3.4 通用参数与退出码

- `--sftp-config` / `--webdav-config` 只读取其中的连接字段，并在新隔离配置中
  覆盖所有照片、账本、状态、缓存和日志路径；
- 也可以不用现有配置，改用 `--sftp-host`、`--sftp-port`、`--sftp-user`、
  `--sftp-key`、`--sftp-known-hosts`、`--webdav-url`、`--webdav-user`、
  `--webdav-password-file`、`--webdav-ca-file`、`--webdav-server-name` 显式传入；
- `--test-root PATH` 可指定必须为空或不存在的本地测试根；
- `--verbose` 打印子命令完整输出；`--keep` 保留现场；`--command-timeout 秒`
  调整单条命令超时（默认 300 秒）。

退出码：`0` 全部通过；`1` 任一步骤或清理失败；`2` 参数或环境错误。

---

## 4. 自动化流程与判定标准

以下步骤每次运行都会执行；除明确标注“每后端”外，其余只执行一次。

### 4.1 全局命令、配置、错误路径与平台专项

| ID | 行为 | 判定标准 |
|---|---|---|
| L-01 | `config init --profile client-local` 模板生成 | 退出 0；文件生成；POSIX 下权限 `0600`（Windows 跳过权限位检查） |
| L-02 | 已有配置默认拒绝与 `--force` 覆盖 | 无 `--force` 退出 2 且原文件字节不变；`--force` 按 profile 更新并保留其它字段 |
| L-03 | 生成 `client-sftp` / `client-webdav` / `nas-docker` 模板 | 退出 0、权限 `0600`；后端与 `nas-docker` 容器路径/循环配置正确 |
| L-04 | 未配置模板执行 `doctor --offline --json` | 退出 1；`status=error`，`required_fields` 明确报告必填字段缺失 |
| L-05 | 非 TTY 执行 `config init --interactive` | 退出 2，不创建配置文件 |
| L-06 | `config migrate --dry-run` 与写回 | 退出 0；dry-run 不改文件；写回生成 `0600` 备份、迁移字段正确且重复执行幂等 |
| L-07 | 非法 UTF-16 配置与非法 CLI 参数 | 退出 2；输出 UTF-8 提示且无 Traceback；非法配置字节不变 |
| L-08 | `inspect` 读取相机卡 / 空 DCF 卡 / 普通 U 盘 | 相机卡 balanced/manual 为真、媒体 3；空卡 manual 为真且 balanced 为 `empty_dcf_card`；U 盘退出 1、原因 `no_dcim`；路径带尾分隔符 |
| L-09 | `inspect` 读取混合媒体卡与视频开关 | JPG/HEIF/视频/侧车计数正确；`media.include_videos: false` 时 `videos_enabled=false`、`media_total` 排除视频但保留 `video_count` |
| L-10 | `preview --json` 预览相机卡与混合卡 | 退出 0；总数/候选数正确；不创建 SQLite 缓存 |
| L-11 | `feedback-test --check-only --json` | 退出 0；schema 版本与 `check_only` 正确 |
| L-12 | `verify-card` 错误/不完整/超范围场景 | 普通 U 盘 `error` 退出 1；缺失路径 `error` 退出 2；未初始化清单 `--quick` 为 `incomplete` 退出 1；DCIM 外媒体 `not_safe` 且 `out_of_scope=1` |
| L-13 | `watch` 单次/`--loop` 对普通 U 盘超时 | 退出 3；不触发钩子、不产生本地业务写入 |
| L-14 | `sync` 未知设备 | 退出 1；`status=mount_not_found`、`uploaded=0`、`failed=0` |
| L-15 | `sync` 目标照片目录不可写 | 退出 1；`status=target_unwritable`、`uploaded=0`，不触发成功/无照片钩子 |
| L-16 | 独立子进程持有本地操作锁 | 手动 `sync --json` 退出 1、`status=lock_busy`；`sync --udev` 退出 0 且 `lock_busy`；不触发钩子 |
| L-17 | Linux 平台专项 | `system status` 与 install/uninstall `--dry-run` 退出 0 且报告零修改；`watch --loop` 收到 SIGTERM 返回 0、SIGINT 返回 130 |
| L-18 | Windows 平台专项 | 合成卡路径为盘符绝对路径；`scripts\nas-photosync-watch.cmd --help` 退出 0 并透传 `--timeout` |
| L-19 | 含空格/中文隔离路径 | 全局检查在含空格与非 ASCII 的隔离目录下全部通过 |

### 4.2 每个后端重复的核心同步、核验与恢复流程

对 `--backends` 中每个后端分别执行，使用独立配置、状态与合成卡：

| ID | 行为 | 判定标准 |
|---|---|---|
| L-20 | 准备远程隔离根（远程后端） | 父目录存在、根目录全新、写入标记并创建空 `photos`/`ledger` |
| L-21 | `doctor --json` 在线预检 | 退出 0；状态 `ok`；后端名称正确 |
| L-22 | `sync --dry-run --json` 零写入预演 | 退出 0；`uploaded=0`、`failed=0`；前后对比本地状态/缓存业务行与远程目录树无业务写入 |
| L-23 | 首次 `sync --json` 同步 3 个媒体 | 退出 0；`uploaded=3`、`verified=3`、`failed=0` |
| L-24 | 外部钩子事件 | JSONL 包含 `started` 与 `uploaded=3` 的 `success` |
| L-25 | `status --json` | 退出 0；`processed=3`、`present=3` |
| L-26 | `verify-card --json` | 退出 0；结论 `safe`，`backed_up=3` |
| L-27 | `verify-card --quick --json` | 退出 1；结论只允许 `likely_safe`/`incomplete`，禁止 `safe`；清单已使用 |
| L-28 | `verify-card --offline --json` | 退出 1；结论 `likely_safe`；`remote_checked=false` 且 `offline=true` |
| L-29 | `audit --hash` | 退出 0；NAS 文件与账本位置均为 3，缺失/变化/未登记均为 0 |
| L-30 | `reconcile` | 退出 0；发现 3 个文件，`present=3`、`missing=0` |
| L-31 | `ledger pull --force` 与 `ledger export` | 退出 0；导出文件权限 `0600`（Windows 跳过）；每行是合法 JSONL 且至少 3 条 `uploaded` |
| L-32 | `rebuild` 重建缓存 | 先删除 `cache.db`；重建退出 0 且报告本地镜像回放；重建后 `processed=3`、`present=3` |
| L-33 | 二次 `sync --json` | 退出 0；状态 `success`、`uploaded=0`、`failed=0` |
| L-34 | `watch --mount-point ... --no-eject` | 退出 0；新增钩子含 `started`/`no_photos`、`uploaded=0` 且无 `success` |
| L-35 | `sync --full-hash --json` | 退出 0；状态 `success`、不重新上传 |
| L-36 | 空 DCF 卡同步 | 退出 0；状态 `no_photos`；新增钩子含 `started`/`no_photos`、无 `success` |
| L-37 | 普通 U 盘同步 | 退出 1；`status=not_camera_card`、`uploaded=0`、不触发钩子 |
| L-38 | 重复内容卡同步 | 退出 0；状态 `success`、相同内容不重复上传 |
| L-39 | 同名不同内容冲突同步 | 状态 `success`；保留原文件不覆盖，新内容上传 1 张、`verified=1` 且触发 `uploaded=1` 的 `success` 钩子 |
| L-40 | 冲突后 `audit --hash`、`status` 与 `verify-card` | 文件与账本位置均为 4；`processed=4`、`present=4`；卡片核验仍为 `safe`（`backed_up=3`） |
| L-41 | 新增未上传照片后 `verify-card` | 退出 1；`status=not_safe`、`not_uploaded=1`、`backed_up=3` 且问题列表包含该文件 |
| L-42 | `ignore --path` 与 `verify-card --strict-ignored` | 默认核验放行 `ignored=1` 且 `safe`；严格模式退出 1、`not_safe`；后续同步不上传 ignored 文件 |
| L-43 | `restore HASH` 与重新上传 | `restore` 写入 1 条 forgotten 事件；核验变为 `not_safe`/`forgotten=1`；同步重新上传 1 张；核验恢复 `safe`/`backed_up=4`；`audit` 文件与账本位置均为 5、`processed=5`、`present=5` |

### 4.3 混合媒体与本地负向账本场景

以下场景使用独立的本地后端隔离环境，不访问真实 NAS：

| ID | 行为 | 判定标准 |
|---|---|---|
| L-50 | 混合媒体卡同步 JPG/HEIF/视频 | 3 个媒体上传并哈希核验；侧车 `XMP` 只统计不复制；`verify-card` 为 `safe`、侧车总数为 1；`audit --hash` 干净 3 项 |
| L-51 | `media.include_videos: false` 同步混合卡 | 只上传 JPG/HEIF 2 项；`verify-card` 退出 1、`not_safe`、视频 `not_uploaded=1`，警告含 `videos_disabled_by_config` |
| L-52 | 删除本地 NAS 文件后的核验/审计/对账/恢复 | `verify-card` 报 `missing_on_nas=1`；`audit` 报 `Missing: 1`；`reconcile` 报 `missing=1`；`restore --missing --yes` 后同步重新上传并恢复 `safe` |
| L-53 | 篡改本地 NAS 文件内容 | `verify-card` 报 `remote_size_mismatch=1`；`audit` 报 `Changed content: 1`；恢复原内容后审计干净 |
| L-54 | 在照片根加入未登记文件 | `audit --hash` 报 `Unregistered: 1`；删除后审计干净 |

### 4.4 可选真实 SD 卡只读检查

提供 `--real-card PATH`（Windows 可传盘符如 `E:\`）时额外执行：

| ID | 行为 | 判定标准 |
|---|---|---|
| L-60 | `inspect` 读取真实卡 | balanced 识别为相机卡且媒体数大于 0 |
| L-61 | `preview --json` 读取真实卡 | 状态 `success` 且总数大于 0 |
| L-62 | `sync --dry-run --json` 读取真实卡 | 状态 `success`、`uploaded=0`、`failed=0` |

真实卡检查只扫描与读取元数据，不上传、不写清单、不写账本、不卸载。

---

## 5. 覆盖边界与手工补充项

脚本刻意聚焦用户行为与隔离冒烟，不重复自动化单测中的所有分支，也不覆盖
需要系统特权或硬件观察力的项目：

| 未覆盖或仅部分覆盖 | 说明 / 补充方式 |
|---|---|
| Linux udev 规则/systemd 实际安装、触发与 `--automount` 挂载/卸载 | 需要 root、真实块设备与 systemd；脚本仅验证 `system ... --dry-run`，按安装文档和 `scripts/diagnose-udev.sh` 手工验收 |
| 声音实际可听、桌面通知实际可见 | 脚本关闭反馈并使用 `feedback-test --check-only`；真实桌面按通知文档手工验证 |
| Windows Toast/气泡、真实盘符自动枚举、固定盘读卡器、真实读卡器硬件 | 由 Windows 测试计划的 R-04/R-05/R-25～R-31 等手工项验证；功能冒烟自动覆盖含空格/中文路径、盘符绝对路径形式、`.cmd --help` 与非法配置编码 |
| `ledger import --from-nas` / `audit --adopt` | 依赖 `exiftool` 或大量下载流量，按专项测试与真实库验收 |
| 远程后端的破坏性负向场景（删除/篡改/新增 NAS 文件） | 自动负向审计/恢复只在本地后端执行；真实 SFTP/WebDAV 仅执行非破坏性流程，破坏性场景由专项测试覆盖 |
| 真实钥匙/主机的批量大文件（视频、长时传输） | 由上传安全单测、Docker/WebDAV 实机计划覆盖 |
| 真实 SD 卡上传与卸载 | 冒烟只做真实卡只读检查；上传/卸载按卡片检测与 Windows 测试计划实机验收 |
| Docker 镜像、Compose、NAS 容器 | 见 NAS Docker 测试计划与 Docker CI smoke |

如后续新增用户命令或配置行为，应优先在这里补充步骤或在对应设计测试计划中
明确归属，避免脚本与文档漂移。

---

## 6. 最近执行摘要

2026-12-25 在 Linux 开发机运行默认 `local` 后端（含新增配置/错误路径、混合媒体、
本地负向账本、Linux 平台专项）：全部 93 项检查通过，耗时约 29 秒。本次未连接
真实 NAS、未插入真实 SD 卡，因此 SFTP/WebDAV 与 L-60～L-62 未执行；Windows
实机项也未在本次执行，需按 [`windows-test-plan.md`](windows-test-plan.md) 复验。

2026-12-23 曾使用 `local,sftp,webdav` 三后端运行旧版流程：全部 78 项检查通过，
共享核心重构后三后端回归耗时约 37 秒，SFTP 与 WebDAV 隔离根目录均通过标记校验
清理。
