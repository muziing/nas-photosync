# 功能冒烟测试计划（Linux / Windows）

> 文档类型：实机验收测试计划 / 半自动化冒烟指南
> 状态：当前
> 最后更新：2026-12-24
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
  控制台/管道 UTF-8 编码后调用共享 Python 入口。

适合在以下场景执行：

- 修改同步流水线、账本、上传/校验、配置、CLI 或平台适配后，做一次端到端回归；
- 发布或较大重构前，用真实 NAS 的 `local` / `sftp` / `webdav` 三后端做隔离冒烟；
- 没有真实 SD 卡时验证核心同步与去重行为；
- 有真实 SD 卡时额外验证只读识别、预览与在线 dry-run。

本计划不替代单元测试、集成测试和专门的实机验收：

- 自动化质量门禁仍以 `pytest`、覆盖率、ruff、mypy、文档检查和脚本测试为准；
- Linux udev/systemd 安装、自动挂载/卸载、真实桌面声音与通知显示仍需按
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
| 配置解析、默认值、非法值、编码错误 | `tests/app/test_config.py`、`tests/app/test_config_parsers.py`、`tests/cli/commands/test_config.py` | 只保留模板生成/未配置 doctor 等端到端入口检查 |
| `inspect` / `preview` / 参数退出码 | `tests/cli/`、`tests/source/` | 验证合成相机卡、空卡与普通 U 盘的真实目录行为 |
| `sync` / `watch` / 锁 / 钩子 | `tests/integration/test_local_backend.py`、`test_watch_flow.py`、`tests/app/test_hooks.py` | 通过真实 CLI 子进程和隔离文件系统串联首次同步、二次快速跳过、超时与钩子落盘 |
| WebDAV 协议、MOVE、TLS、不覆盖 | `tests/target/test_webdav*.py`、`tests/integration/test_webdav_backend.py` | 验证真实 HTTP/WebDAV 服务端上的整条上传、核验与冲突路径 |
| 账本、审计、核验、重建、对账 | `tests/ledger/`、`tests/cli/`、`tests/sync/` | 验证多个真实命令之间的状态衔接 |
| 脚本模板、打包、Windows 兼容性 | `tests/integration/test_scripts.py`、`test_packaging.py` | 不重复；由自动化测试负责 |

因此不要删除或弱化 pytest 用例；smoke 的作用是验证真实入口与真实文件系统/
服务组合，而不是重复所有分支断言。

---

## 2. 安全与隔离约束

脚本默认创建临时根目录（POSIX 权限 `0700`），所有本地路径都限定在根目录内：

- 配置文件放在 `<root>/<backend>/config/config.yaml`（POSIX `0600`；Windows
  跳过 POSIX 权限位检查）；
- `state.dir`、`cache.dir`、`logging.file`、钩子事件输出均指向根目录；
- 合成卡、重复内容卡、空卡和普通 U 盘目录都由脚本生成；
- 钩子使用独立 Python 助手捕获 stdin 字节，不依赖 `/bin/sh`，两端一致；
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
  `devtools/probes/webdav_probe.py` 的认证/TLS 客户端递归 `DELETE`。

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

### 4.1 全局命令与离线行为

| ID | 行为 | 判定标准 |
|---|---|---|
| L-01 | `config init --profile client-local` 模板生成 | 退出 0；文件生成；POSIX 下权限 `0600`（Windows 跳过权限位检查） |
| L-02 | 未配置模板执行 `doctor --offline --json` | 退出 1；`status=error`，明确报告必填字段缺失 |
| L-03 | `inspect` 读取模拟相机卡 | 退出 0；balanced/manual 均为相机卡，媒体数为 3 |
| L-04 | `inspect` 读取空 DCIM/DCF 卡 | 退出 0；manual 识别为相机卡，balanced 原因为 `empty_dcf_card` |
| L-05 | `inspect` 读取普通 U 盘目录 | 退出 1；不是相机卡，原因 `no_dcim` |
| L-06 | `preview --json` 离线预览 | 退出 0；总数/候选均为 3，且不创建 SQLite 缓存 |
| L-07 | `feedback-test --check-only --json` | 退出 0；schema 版本与 `check_only` 正确 |
| L-08 | `watch` 对普通 U 盘等待超时 | 退出 3；不触发同步、不上传、不产生钩子 |

### 4.2 每个后端重复的核心同步与账本流程

对 `--backends` 中每个后端分别执行，使用独立配置、状态与合成卡：

| ID | 行为 | 判定标准 |
|---|---|---|
| L-10 | 准备远程隔离根（远程后端） | 父目录存在、根目录全新、写入标记并创建空 `photos`/`ledger` |
| L-11 | `doctor --json` 在线预检 | 退出 0；状态 `ok`；后端名称正确 |
| L-12 | `sync --dry-run --json` | 退出 0；`uploaded=0`、`failed=0` |
| L-13 | 首次 `sync --json` 同步 3 个媒体 | 退出 0；`uploaded=3`、`verified=3`、`failed=0` |
| L-14 | 外部钩子事件 | Python 钩子助手捕获的 JSONL 包含 `started` 与 `success` |
| L-15 | `status --json` | 退出 0；`processed=3`、`present=3` |
| L-16 | `verify-card --json` | 退出 0；结论 `safe`，`backed_up=3` |
| L-17 | `verify-card --quick --json` | 清单被使用；合成卡无稳定卡标识时允许安全降级为 `incomplete` |
| L-18 | `verify-card --offline --json` | 不检查远端；结论为 `likely_safe` 等安全降级结果 |
| L-19 | `audit --hash` | 退出 0；NAS 文件与账本位置均为 3，缺失/变化/未登记均为 0 |
| L-20 | `reconcile` | 退出 0；发现 3 个文件，`present=3`、`missing=0` |
| L-21 | `ledger pull` 与 `ledger export` | 退出 0；导出文件非空；POSIX 下权限 `0600`（Windows 跳过） |
| L-22 | `rebuild` 重建缓存 | 退出 0；重建后 `status.processed=3` |
| L-23 | 二次 `sync --json` | 退出 0；`uploaded=0`、`failed=0`（快速跳过） |
| L-24 | `watch --mount-point ... --no-eject` | 退出 0；已有卡片单次同步无新上传，不卸载 |
| L-25 | `sync --full-hash --json` | 退出 0；已处理内容不重新上传 |
| L-26 | 空 DCF 卡同步 | 退出 0；`uploaded=0`、`failed=0` |
| L-27 | 普通 U 盘同步 | 退出 1；`status=not_camera_card`、`uploaded=0`、不触发钩子 |
| L-28 | 重复内容卡同步 | 退出 0；相同内容不重复上传 |
| L-29 | 同名不同内容冲突同步 | 保留原文件不覆盖，新内容上传 1 张，生成哈希后缀新文件 |
| L-30 | 冲突后 `audit --hash` | 退出 0；NAS 文件与账本位置均为 4，缺失/变化/未登记均为 0 |
| L-31 | 冲突后 `status` 与 `verify-card` | `processed=4`、`present=4`；卡片核验仍为 `safe` |

### 4.3 可选真实 SD 卡只读检查

提供 `--real-card PATH`（Windows 可传盘符如 `E:\`）时额外执行：

| ID | 行为 | 判定标准 |
|---|---|---|
| L-40 | `inspect` 读取真实卡 | balanced 识别为相机卡且媒体数大于 0 |
| L-41 | `preview --json` 读取真实卡 | 状态 `success` 且总数大于 0 |
| L-42 | `sync --dry-run --json` 读取真实卡 | 状态 `success`、`uploaded=0`、`failed=0` |

真实卡检查只扫描与读取元数据，不上传、不写清单、不写账本、不卸载。

---

## 5. 覆盖边界与手工补充项

脚本刻意聚焦用户行为与隔离冒烟，不重复自动化单测中的所有分支，也不覆盖
需要系统特权或硬件观察力的项目：

| 未覆盖或仅部分覆盖 | 说明 / 补充方式 |
|---|---|
| Linux udev 规则、systemd 服务/定时器安装 | 需要 root 与真实系统单元，按安装文档和 `scripts/diagnose-udev.sh` 手工验收 |
| `--automount` 只读挂载/卸载 | 需要 root、块设备与 systemd，按无头安装文档和卡片检测设计验证 |
| 声音实际可听、桌面通知实际可见 | 脚本关闭反馈并使用 `feedback-test --check-only`；真实桌面按通知文档手工验证 |
| Windows Toast/气泡、`.cmd` 启动器、真实盘符枚举 | 由 Windows 测试计划、`run-win-smoke.ps1` 与现有 pytest 覆盖；功能冒烟只覆盖共享 CLI/文件系统路径 |
| `ledger import --from-nas` / `audit --adopt` | 依赖 `exiftool` 或大量下载流量，按专项测试与真实库验收 |
| `ignore` / `restore` 维护命令 | 由自动化测试覆盖；脚本保留核心同步与账本用户路径 |
| 真实钥匙/主机的批量大文件（视频、长时传输） | 由上传安全单测、Docker/WebDAV 实机计划覆盖 |
| Docker 镜像、Compose、NAS 容器 | 见 NAS Docker 测试计划与 Docker CI smoke |

如后续新增用户命令或配置行为，应优先在这里补充步骤或在对应设计测试计划中
明确归属，避免脚本与文档漂移。

---

## 6. 最近执行摘要

2026-12-23 在 Linux 开发机使用 `local,sftp,webdav` 三后端运行脚本：全部 78 项
检查通过；共享核心重构后再次完成三后端回归，耗时约 37 秒，SFTP 与 WebDAV
隔离根目录均通过标记校验清理（远程目录已确认不存在）。当次未插入真实 SD 卡，
因此 L-40～L-42 的 `--real-card` 项未执行；该只读路径已在先前手工冒烟中单独
验证。
