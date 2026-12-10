# SnapSync 本地 `watch` 模式 — AI Agent 实施跟踪文档（归档）

> **历史文档，不代表当前实现。** 本文记录 2026-12-05 至 2026-12-06 的
> `watch` 模式实施过程、阶段任务和会话日志，仅用于追溯决策历史。
>
> 其中 `sd_card`、`watch.mount_roots`、`watch.include_fixed_drives`、
> `require_photos`、容量检查等内容已被
> [`docs/card-detection-design.md`](../card-detection-design.md) 取代；
> 当前 `watch` 行为以
> [`docs/watch-mode-design.md`](../watch-mode-design.md) 为准；
> 开发与测试入口见
> [`docs/development.md`](../development.md)。

> 文档类型：历史实施跟踪 / 任务清单
> 状态：Phase 1 至 Phase 8 已全部完成（重构前）；保留为历史记录
> 创建日期：2026-12-05
> 最后更新：2026-12-06
> 归档日期：2026-12-10
> 最终产物：[`docs/watch-mode-design.md`](../watch-mode-design.md)

---

## 0. 给 AI Agent 的使用说明（必读）

### 0.1 工作规则

1. **每个 session 只执行一个阶段。** 不要在同一 session 中跨阶段实现，避免上下文过长。
2. 开始工作前必须完整阅读本文件，尤其是“需求规格”“阶段详细任务”和“阶段状态”。
3. 只修改当前阶段“涉及文件”中列出的文件。若确实需要跨阶段修改，先在本文件“决策记录”中说明原因，再动手。
4. 不删除、不重写已完成阶段的历史记录，只追加和更新状态。
5. 保持现有 udev / systemd / 手动 `sync` 行为兼容；新增功能不得破坏既有流程。
6. 所有代码注释、文档、日志说明使用中文。
7. 代码风格遵循项目现有配置：`ruff`（格式化与检查）、`mypy --strict`、`pytest`。
8. 不允许使用 `StrictHostKeyChecking=no` 绕过主机密钥校验。
9. Windows 相关行为必须通过平台分支实现，不能在模块顶层直接导入 Windows 专属模块。
10. 没有真实 Windows 环境时，不得声称 Windows 功能“已验证”；只能标记为“单元测试已覆盖 / 实机待验证”。

### 0.2 每个 session 的开始流程

1. 阅读本文件。
2. 找到用户指定的阶段；若用户没有指定，默认执行“阶段状态”中第一个 `TODO` 且依赖已 `DONE` 的阶段。
3. 在“阶段状态”表中把该阶段改为 `IN_PROGRESS`，填写开始日期和执行者。
4. 在“会话日志”中新增一行，状态先写 `IN_PROGRESS`。
5. 只针对该阶段列出的任务开始实现。

### 0.3 每个 session 的结束流程

完成或阻塞后，必须执行以下操作：

1. 运行该阶段的验收命令：
   ```bash
   uv sync
   uv run pytest -q
   uv run ruff check src tests
   uv run ruff format --check src tests
   uv run mypy src
   ```
   如有针对性测试，也一并运行并在日志中记录。
2. 勾选已完成的任务。
3. 更新“阶段状态”表：
   - 全部完成且验收通过：`DONE`
   - 有未完成项或环境限制：`BLOCKED`
   - 仍在进行：`IN_PROGRESS`
4. 更新“会话日志”：填写完成内容、修改文件、测试结果、遗留问题、下一阶段。
5. 更新“文件变更索引”。
6. 更新文首的“最后更新”和“当前阶段”。
7. **停止工作，不要自动进入下一阶段。**

### 0.4 会话日志模板

在“会话日志”表中追加一行：

```text
| YYYY-MM-DD | Phase N | <agent/session> | DONE/BLOCKED/IN_PROGRESS | <一句话摘要> | <测试命令与结果> | <下一阶段或阻塞原因> |
```

如需补充细节，在该表下方追加：

```markdown
#### Session YYYY-MM-DD / Phase N

- 完成内容：
- 修改文件：
- 测试结果：
- 遗留问题：
- 下一阶段建议：
```

### 0.5 推荐给 Agent 的启动提示

```text
请阅读 docs/archive/watch-mode-tracking.md，只执行 Phase N。
开始前更新阶段状态为 IN_PROGRESS；
完成后运行该阶段验收命令，更新任务清单、阶段状态、会话日志和文件变更索引；
不要开始下一阶段。
```

### 0.6 基线状态

本文档创建时的项目基线：

- 日期：2026-12-05
- Python：3.12.3
- 测试：`242 passed`
- `uv run ruff check src tests`：通过
- `uv run ruff format --check src tests`：通过
- `uv run mypy src`：通过
- 当前代码尚未包含任何 `watch` 功能。

后续阶段若发现基线本身有问题，记录到“已知问题与风险”，不要静默忽略。

---

## 1. 目标与范围

### 1.1 背景

SnapSync 目前面向无头 Ubuntu 系统：

- 由 udev 规则监听特定 USB 读卡器；
- systemd 触发一次性同步服务；
- 程序通过设备名查找挂载点，同步完成后卸载 SD 卡。

这要求用户预先配置 udev 规则和 systemd 服务，不适合 Windows 电脑或普通桌面 Linux 电脑。

### 1.2 目标

新增一种**本地先启动、等待读卡器插入、同步一次、然后退出**的运行方式：

```bash
snapsync watch
```

要求：

- Linux 与 Windows 同一版本交付；
- Linux 普通用户无需 root；
- Windows 普通用户无需安装 Windows 服务；
- 复用现有同步、账本、扫描、缓存、上传逻辑；
- 不破坏现有 udev / systemd 模式。

### 1.3 非目标

- 不做常驻循环、托盘 GUI、开机自启；
- 不做 exe / 单文件打包；
- 不做多张 SD 卡并行同步；
- 不支持 PTP/MTP 相机协议，只支持挂载为磁盘的读卡器；
- 不改 NAS 端账本格式；
- 不做 NAS → 本地反向同步；
- 不因本功能引入密码认证或关闭 SSH 主机密钥校验。

### 1.4 已确认决策（需求基线 v1.0）

| 编号 | 决策 |
|---|---|
| D-01 | 平台范围：Linux 与 Windows 同版交付 |
| D-02 | 新入口：`snapsync watch` |
| D-03 | 生命周期：只做单次，等待 → 同步 → 退出 |
| D-04 | 启动时已插卡：默认立即处理 |
| D-05 | 触发判定：`DCIM` 存在 + 容量在配置范围内即可 |
| D-06 | 空卡：进入同步流程，报告“无照片”，退出 0 |
| D-07 | Windows NAS 访问：依赖系统 OpenSSH Client |
| D-08 | 操作锁被占用：阻塞等待释放后再同步 |
| D-09 | 同步失败：不自动重试，退出 1 |
| D-10 | 同步后卸载：`auto`（Linux 尝试，Windows 不操作） |
| D-11 | 多张有效卡：处理排序第一张，其余记录忽略 |
| D-12 | 超时：可选，默认无限等待 |
| D-13 | 不提供 `--continuous`、`--skip-existing` |
| D-14 | 不依赖 `psutil`、`pyudev`、`paramiko` 等新运行时依赖 |

---

## 2. 需求规格

### 2.1 用户场景

1. Linux 桌面用户打开终端，运行 `snapsync watch`，插入相机 SD 卡，程序同步后退出。
2. Windows 用户打开 PowerShell 或双击启动脚本，运行 `snapsync watch`，插入读卡器，程序同步后退出。
3. 用户启动程序时卡已经插好，程序立即处理。
4. 用户插入普通 U 盘，程序忽略并继续等待。
5. 用户插入空相机卡，程序识别为相机卡，报告无照片并退出 0。
6. 用户不希望程序永久等待，使用 `--timeout` 在指定时间后退出。
7. 用户已经有 udev/systemd 环境，继续使用原方式，不受影响。

### 2.2 CLI 规格

```bash
snapsync watch
snapsync watch --timeout 600
snapsync watch --mount-point /media/user/SD_CARD
snapsync watch --mount-point E:\
snapsync watch --no-eject
snapsync --config ~/snapsync.yaml watch
snapsync watch --config ~/snapsync.yaml
```

参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--timeout SECONDS` | `0` | 等待有效卡的超时；`0` 表示无限 |
| `--interval SECONDS` | 配置值 | 轮询间隔，覆盖 `watch.poll_interval_sec` |
| `--mount-point PATH` | 无 | 只检查指定路径，不做平台枚举 |
| `--no-eject` | 无 | 本次运行强制不卸载 |
| `--config PATH` | 默认配置 | 建议同时支持放在子命令前后 |

不提供 `--continuous`、`--skip-existing`、`--retry`。

### 2.3 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败 |
| 2 | 参数、配置或 OpenSSH 环境错误 |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户 Ctrl+C 中断 |

### 2.4 配置规格

新增/扩展配置：

```yaml
watch:
  poll_interval_sec: 1.0        # 轮询间隔
  settle_sec: 2.0               # 识别后等待挂载稳定的时间
  timeout_sec: 0                # 0 = 无限等待
  mount_roots: []               # 空 = 使用平台默认挂载根目录
  include_fixed_drives: false   # 仅 Windows：是否接受固定盘

sd_card:
  eject_after_sync: auto        # auto / always / never
```

约定：

- `watch.mount_roots` 为空时由平台代码计算默认根目录；
- `watch.include_fixed_drives` 只影响 Windows；
- `eject_after_sync: auto`：Linux 尝试 `udisksctl unmount`，Windows 不操作；
- 配置加载继续使用现有深度合并机制，旧配置自动补齐新字段。

### 2.5 行为规格

#### FR-01 启动预检

- 检查 `ssh`、`sftp`、`ssh-keygen` 是否存在；
- 检查配置的 SSH 私钥是否存在；
- 检查 `known_hosts` 是否存在；
- 命令缺失：退出 2，并给出安装提示；
- 私钥或 `known_hosts` 缺失：启动时警告，真正同步时失败退出 1；
- 预检不得访问网络，不得要求 NAS 在线。

#### FR-02 启动扫描

- 启动后立即扫描候选卷；
- 不区分“启动前已插卡”和“启动后插卡”；
- 发现有效卡后进入稳定等待，然后同步。

#### FR-03 轮询

- 未发现有效卡时，每隔 `poll_interval_sec` 重新扫描；
- 空闲时只记录一次“等待 SD 卡”日志，避免刷屏；
- 轮询实现不得依赖 systemd、udev、`findmnt` 或 Windows 服务。

#### FR-04 候选卷发现

Linux：

- 默认根目录：当前用户的 `/media/<user>`、`/run/media/<user>`、`/mnt`；
- 同时考虑 `watch.mount_roots`、`sd_card.mount_point`；
- 只检查根目录的直接子目录；
- 目录不存在或权限不足时跳过；
- 不执行 `mount` / `sudo`。

Windows：

- 使用 `ctypes` 调用 `GetLogicalDrives()` 和 `GetDriveTypeW()`；
- 默认只接受 `DRIVE_REMOVABLE`；
- `watch.include_fixed_drives: true` 时也接受固定盘；
- 盘符形式为 `E:\`；
- 不依赖 `findmnt`、`df`、`udisksctl`、`sudo`。

#### FR-05 触发判定

- 存在 `DCIM` 目录；
- 卷容量在 `sd_card.min_size_gb` 与 `sd_card.max_size_gb` 之间；
- **不要求**至少有一张匹配照片；
- 空卡进入同步流程，由扫描阶段报告“无照片”。

为兼容 udev 模式：

- `detect_camera_sd_card(mount_point, require_photos=True)` 保持默认行为；
- `watch` 使用 `require_photos=False`；
- 现有 udev 流程仍要求有照片。

#### FR-06 稳定等待

- 首次识别到有效卡后等待 `settle_sec`；
- 再次确认 `DCIM`、容量仍有效；
- 确认后开始同步；
- 若等待期间卡被拔出，回到轮询状态，不退出。

#### FR-07 单次同步

- 只处理一张卡；
- 多张有效卡时按路径排序取第一张；
- 其余卡记录 `info` 日志后忽略；
- 同步完成后退出，不继续等待下一张。

#### FR-08 操作锁

- 空闲等待时不持有操作锁；
- 同步期间使用现有 `operation_lock`；
- 锁被占用时阻塞等待，并记录“等待其他任务结束”；
- Ctrl+C 可中断等待；
- 锁机制必须跨平台。

#### FR-09 同步结果与退出

- 调用重构后的 `run()`，使用明确挂载点；
- `run()` 返回结构化结果；
- 上传全部成功、无新照片、空卡：退出 0；
- NAS 不可达、认证失败、上传失败、读卡失败：退出 1；
- 配置/参数/OpenSSH 命令缺失：退出 2；
- 超时无卡：退出 3。

#### FR-10 卸载策略

- `eject_after_sync: auto`：
  - Linux 尝试 `udisksctl unmount -p <mount_point>`；
  - 失败只记录日志，不调用 `sudo umount`；
  - Windows 不执行卸载/弹出。
- `always`：按平台能力尝试，失败记录日志。
- `never`：不卸载。
- CLI `--no-eject` 覆盖配置。

#### FR-11 日志与提示

- 启动、预检、等待、识别、稳定等待、同步、退出均有明确日志；
- 轮询未发现卡时不得每秒打印 INFO；
- 成功/失败提示音保持现有语义；
- Windows 使用 `winsound` 或静默降级；
- 音频失败不得影响同步结果。

#### FR-12 Ctrl+C

- 捕获 `KeyboardInterrupt`；
- 记录“用户中断”；
- 返回 130；
- 不留下损坏的锁文件或临时状态。

### 2.6 平台适配需求

#### Linux

- 无 root 运行；
- 不依赖 systemd/udev；
- 桌面自动挂载（udisks2）场景可直接工作；
- 保留现有 udev/systemd 脚本和行为。

#### Windows

- 不因 `fcntl`、`os.uname`、`df`、`findmnt`、`udisksctl`、`sudo`、`beep`、`/dev/console` 崩溃；
- `ZoneInfo` 必须有 IANA 时区数据；
- 文件锁可用；
- OpenSSH Client 可用时能完成 NAS 访问；
- 盘符路径、含空格路径正确传递；
- 不自动卸载/弹出 SD 卡。

### 2.7 兼容性需求

- `snapsync` 无参数仍默认 `sync`；
- `snapsync sync`、`snapsync sync sda1` 行为保持；
- udev 模板服务继续可安装、可运行；
- 现有账本、数据库、日志位置不变；
- 现有测试必须继续通过。

### 2.8 非功能需求

- 空闲轮询 CPU 占用低；
- 每次轮询不得完整遍历整张 SD 卡；
- 检测实现应短路；
- 日志中文、可读；
- 代码通过 `ruff`、`mypy --strict`、`pytest`；
- 不引入新的强制系统级依赖（Windows OpenSSH 是文档化前置条件）。

### 2.9 验收矩阵

| 编号 | 场景 | 期望 |
|---|---|---|
| AC-01 | 无卡启动，随后插入有效卡 | 检测、同步、退出 0 |
| AC-02 | 启动时卡已插入 | 直接同步，退出 0 |
| AC-03 | 插入普通 U 盘 | 忽略，继续等待 |
| AC-04 | 插入空相机卡 | 进入同步，报告无照片，退出 0 |
| AC-05 | 同时插入两张有效卡 | 处理第一张，记录忽略另一张 |
| AC-06 | NAS 不可达 | 退出 1，日志明确 |
| AC-07 | 同步中卡被拔出 | 退出 1，日志明确 |
| AC-08 | `--timeout` 到期无卡 | 退出 3 |
| AC-09 | 等待期间执行 `status` | 不被阻塞 |
| AC-10 | 锁被审计任务占用 | 等待释放后同步 |
| AC-11 | `--mount-point` 指定目录 | 只检查该目录 |
| AC-12 | Windows 盘符 `E:\` | 识别、同步正常 |
| AC-13 | Windows 含空格路径 | 上传命令路径正确 |
| AC-14 | Windows 无 OpenSSH | 启动退出 2，提示安装 |
| AC-15 | 现有 udev/systemd 流程 | 回归通过 |

---

## 3. 设计约束与模块规划

### 3.1 目标模块

新增：

- `src/snapsync/results.py`：同步结果与状态枚举；
- `src/snapsync/mounts.py`：Linux/Windows 候选卷发现；
- `src/snapsync/watch.py`：单次等待、稳定判断、锁等待、调用同步；
- `tests/test_results.py`、`tests/test_mounts.py`、`tests/test_watch.py`。

改造：

- `src/snapsync/locking.py`：跨平台文件锁；
- `src/snapsync/ledger.py`：跨平台主机 ID；
- `src/snapsync/detector.py`：容量检测、识别参数、平台卸载；
- `src/snapsync/audio.py`：跨平台提示音；
- `src/snapsync/cache.py`：SSD 检测平台化（低优先级）；
- `src/snapsync/main.py`：`run()` 参数、返回值、退出语义；
- `src/snapsync/cli.py`：`watch` 子命令、退出码；
- `src/snapsync/config.py`：`watch` 配置、`eject_after_sync`；
- `src/snapsync/remote.py`：Windows SSH 选项；
- `src/snapsync/uploader.py`：Windows 单文件回退；
- `pyproject.toml` / `uv.lock`：`tzdata`；
- `README.md`：用户文档；
- `scripts/`：可选 Windows 启动脚本。

### 3.2 关键接口草案

`results.py`：

```python
class SyncStatus(Enum):
    SUCCESS = "success"  # 上传成功或无新照片
    NO_PHOTOS = "no_photos"  # 卡内没有匹配照片
    NOT_CAMERA_CARD = "not_camera_card"
    MOUNT_NOT_FOUND = "mount_not_found"
    NAS_UNREACHABLE = "nas_unreachable"
    HOST_KEY_MISSING = "host_key_missing"
    UPLOAD_FAILED = "upload_failed"
    ERROR = "error"


@dataclass
class SyncResult:
    status: SyncStatus
    uploaded: int = 0
    failed: int = 0
    message: str = ""
    mount_point: Path | None = None

    @property
    def exit_code(self) -> int:
        """0 表示同步完成（含无照片），1 表示失败"""
```

`app.runner.run()` 草案：

```python
def run(
    device_name: str | None = None,
    config_path: str | None = None,
    *,
    mount_point: Path | None = None,
    require_photos: bool = True,
) -> SyncResult: ...
```

约束：

- 新增的 `mount_point` 与 `require_photos` 使用 keyword-only 参数，保持现有位置参数兼容；
- `device_name` 与 `mount_point` 互斥；
- 显式 `mount_point` 时不再调用 `find_mount_point()`；
- 现有调用方不传新参数时行为不变；
- `cmd_sync` 根据 `result.exit_code` 返回；
- `watch` 根据 `result.exit_code` 决定退出码。

`mounts.py` 草案：

```python
def list_candidate_mounts(config: Config) -> list[Path]:
    """返回当前平台的候选挂载点，已排序、去重。"""
```

`watch.py` 草案：

```python
def watch_once(
    config: Config,
    *,
    mount_point: Path | None = None,
    timeout: float | None = None,
    interval: float | None = None,
    eject: bool | None = None,
) -> int:
    """单次等待并同步，返回进程退出码。"""
```

### 3.3 识别语义拆分

- `detect_camera_sd_card(mount_point, require_photos=True)`：
  - `require_photos=True`：现有 udev 语义，必须至少有一张照片；
  - `require_photos=False`：watch 语义，只要求 `DCIM` + 容量；
  - 实现内部先检查 `DCIM` 和容量，再按需检查照片；
  - 检查照片时使用短路，不要完整 `list()` 全部文件。

### 3.4 锁策略

- 保留 `operation_lock(config, blocking=True/False)` API；
- POSIX 使用 `fcntl.flock`；
- Windows 使用 `msvcrt.locking`；
- Windows 阻塞模式由代码循环重试实现，避免依赖平台默认重试次数；
- 锁文件内容中的 PID 写入属于辅助信息，Windows 下失败可忽略；
- 锁文件权限测试在 Windows 上应跳过。

### 3.5 卸载策略

- `auto`、`always`、`never` 三值；
- 平台能力由 `detector` 提供；
- Windows 平台函数返回“不支持”，不抛异常；
- Linux 只尝试 `udisksctl`，watch 模式不使用 `sudo`；
- 原 udev 模式的卸载行为在 Phase 3 中明确并测试。

### 3.6 SSH 策略

- 继续使用系统 `ssh` / `sftp` / `ssh-keygen`；
- Windows 下关闭 `ControlMaster` / `ControlPath`；
- Windows 下单文件回退使用 `sftp put`，避免 `scp` 盘符冒号歧义；
- 远程路径始终使用 POSIX 风格；
- 本地路径在 sftp 命令中使用 `Path.as_posix()`；
- 保持 `StrictHostKeyChecking=yes` 和 `BatchMode=yes` 默认。

---

## 4. 阶段总览

| 阶段 | 名称 | 依赖 | 主要范围 | 预计规模 |
|---|---|---|---|---|
| Phase 1 | 跨平台基础：文件锁、主机 ID、时区数据 | 无 | `locking.py`、`ledger.py`、`pyproject.toml` | 小 |
| Phase 2 | 设备与提示适配：容量、卸载、音频、SSD 检测 | Phase 1 | `detector.py`、`audio.py`、`cache.py` | 中 |
| Phase 3 | 同步核心结果化：`run()` 返回结果、退出码、卸载策略 | Phase 2 | `results.py`、`main.py`、`cli.py`、`config.py` | 中 |
| Phase 4 | 挂载发现与识别拆分 | Phase 3 | `mounts.py`、`detector.py`、`config.py` | 中 |
| Phase 5 | `watch` 单次流程与 CLI | Phase 4 | `watch.py`、`cli.py`、`config.py`、`README.md` | 大 |
| Phase 6 | Windows SSH 加固 | Phase 5 | `remote.py`、`uploader.py` | 中 |
| Phase 7 | 集成测试、用户文档、启动脚本 | Phase 6 | `tests/`、`README.md`、`scripts/` | 中 |
| Phase 8 | Windows 实机验证与最终设计文档 | Phase 7 + Windows 环境 | `docs/watch-mode-design.md`、`README.md` | 文档为主 |

> 一个 session 只做一个阶段。Phase 8 若无 Windows 实机环境，应标记为 `BLOCKED`，不得伪造验证结果。

---

## 5. 阶段详细任务

### Phase 1 — 跨平台基础：文件锁、主机 ID、时区数据

**目标**：让 SnapSync 在 Windows 上至少能导入、启动，并具备可用的跨平台文件锁和时区数据。

**依赖**：无。

**任务清单**：

- [x] 重构 `src/snapsync/locking.py`：
  - [x] 保留 `lock_path()`、`operation_lock()`、`LockBusyError` 公共 API；
  - [x] POSIX 分支保持 `fcntl.flock` 行为；
  - [x] Windows 分支使用 `msvcrt.locking`；
  - [x] Windows 非阻塞冲突转为 `LockBusyError`；
  - [x] Windows 阻塞模式循环重试，允许 Ctrl+C；
  - [x] 锁文件权限调整失败时只记录 debug；
- [x] 修改 `src/snapsync/ledger.py`：
  - [x] `os.uname().nodename` 改为 `platform.node()`；
  - [x] 空主机名使用 `socket.gethostname()` 或 `"unknown"` 兜底；
- [x] 修改 `pyproject.toml`：
  - [x] 增加 `tzdata`（建议 marker：`sys_platform == 'win32'`）；
  - [x] 更新 `uv.lock`；
- [x] 测试：
  - [x] 保留并更新 `tests/test_locking.py`；
  - [x] Windows 专属测试使用 `pytest.mark.skipif`，非 Windows 跳过；
  - [x] 增加主机 ID 跨平台测试；
  - [x] 增加 `ZoneInfo("Asia/Shanghai")` 可用性测试或环境检查；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/locking.py`
- `src/snapsync/ledger.py`
- `pyproject.toml`
- `uv.lock`
- `tests/test_locking.py`
- `tests/test_ledger.py`
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 上 242+ 测试全部通过；
- `ruff`、`mypy` 通过；
- 现有锁行为不变；
- Windows 上 `python -c "import snapsync.cli"` 不因 `fcntl` 失败；
- Windows 文件锁测试在真实 Windows 或 Windows CI 上通过。

**本阶段不做**：

- 不改 `detector.py`、`audio.py`、`cache.py`；
- 不新增 `watch`；
- 不改 CLI。

---

### Phase 2 — 设备与提示适配：容量、卸载、音频、SSD 检测

**目标**：清除设备检测、卸载、提示音和 SSD 检测中的 POSIX 硬依赖。

**依赖**：Phase 1 `DONE`。

**任务清单**：

- [x] `src/snapsync/detector.py`：
  - [x] `_check_capacity()` 改用 `shutil.disk_usage(mount_point).total`；
  - [x] 保持 GB 计算和 `min_size_gb` / `max_size_gb` 语义；
  - [x] 保留异常兜底，失败返回 `(False, 0.0)`；
  - [x] `unmount_sd_card()` 平台化：
    - [x] POSIX 优先 `udisksctl`；
    - [x] 通过参数或独立平台函数保留 `sudo umount` 回退能力，具体策略在 Phase 3 接入；
    - [x] Windows 返回“不支持”，不抛异常；
    - [x] 任何命令不存在都不得产生未捕获异常；
  - [x] `mount_sd_card()` / `find_mount_point()` 在 Windows 上给出明确不支持信息，不崩溃；
- [x] `src/snapsync/audio.py`：
  - [x] Windows 使用 `winsound.Beep`；
  - [x] Windows 不可用时静默降级；
  - [x] Linux 保留 `beep` 和现有回退；
  - [x] 音频失败只记录一次 warning/debug，不影响主流程；
  - [x] 对外方法签名不变；
- [x] `src/snapsync/cache.py`：
  - [x] `_detect_ssd()` 平台化；
  - [x] Windows 无可检测信息时保守返回 `True`；
  - [x] 不因 `findmnt` 不存在产生误导性 warning；
- [x] 测试：
  - [x] 更新 `tests/test_detector.py` 中 `df` mock 为 `shutil.disk_usage` mock；
  - [x] 更新 `tests/test_edge_cases.py` 相关容量测试；
  - [x] 增加 Windows 平台分支 mock 测试；
  - [x] 更新 `tests/test_audio.py`；
  - [x] 更新 `tests/test_cache.py`；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/detector.py`
- `src/snapsync/audio.py`
- `src/snapsync/cache.py`
- `tests/test_detector.py`
- `tests/test_edge_cases.py`
- `tests/test_audio.py`
- `tests/test_cache.py`
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 全部测试通过；
- 容量检测不再调用 `df`；
- Windows 上卸载路径不抛未捕获异常；
- 音频模块在无 `beep` 环境下不导致同步失败；
- `ruff`、`mypy` 通过。

**本阶段不做**：

- 不实现 `eject_after_sync` 配置策略（Phase 3）；
- 不实现 watch 识别拆分（Phase 4）；
- 不新增 `mounts.py`。

---

### Phase 3 — 同步核心结果化：`run()` 返回结果、退出码、卸载策略

**目标**：让同步主流程可以被程序化调用，并向上返回明确结果；同时落地 `eject_after_sync` 配置。

**依赖**：Phase 2 `DONE`。

**任务清单**：

- [x] 新增 `src/snapsync/results.py`：
  - [x] `SyncStatus` 枚举；
  - [x] `SyncResult` dataclass；
  - [x] `exit_code` 属性；
  - [x] 单元测试；
- [x] 修改 `src/snapsync/main.py`：
  - [x] `run()` 增加 keyword-only 参数 `mount_point: Path | None = None`；
  - [x] `run()` 增加 keyword-only 参数 `require_photos: bool = True`；
  - [x] `device_name` 与 `mount_point` 互斥校验；
  - [x] 显式挂载点时跳过 `find_mount_point()`；
  - [x] 每个返回路径映射到 `SyncResult`；
  - [x] 保留日志、提示音、账本、缓存逻辑；
  - [x] 同步完成后按配置执行卸载；
  - [x] 卸载移入受控的 `finally` 或统一出口，避免早退跳过；
  - [x] 未预期异常记录日志并返回 `ERROR`；
- [x] 修改 `src/snapsync/detector.py`：
  - [x] `detect_camera_sd_card(mount_point, require_photos=True)`；
  - [x] `require_photos=False` 时只检查 `DCIM` + 容量；
  - [x] 保留 udev 默认语义；
- [x] 修改 `src/snapsync/cli.py`：
  - [x] `cmd_sync` 使用 `run()` 返回值决定退出码；
  - [x] 失败时返回值非 0；
- [x] 修改 `src/snapsync/config.py`：
  - [x] `sd_card.eject_after_sync` 默认 `auto`；
  - [x] 校验合法值 `auto/always/never`；
- [x] 测试：
  - [x] 新增 `tests/test_results.py`；
  - [x] 更新 `tests/test_main.py`：成功、无新照片、无卡、NAS 失败、账本失败、上传失败、显式挂载点、卸载策略；
  - [x] 更新 `tests/test_cli.py`：`sync` 失败返回 1；
  - [x] 更新 `tests/test_detector.py`：`require_photos` 两种语义；
  - [x] 更新 `tests/test_config.py`：新配置默认值；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/results.py`（新增）
- `src/snapsync/main.py`
- `src/snapsync/detector.py`
- `src/snapsync/cli.py`
- `src/snapsync/config.py`
- `tests/test_results.py`（新增）
- `tests/test_main.py`
- `tests/test_cli.py`
- `tests/test_detector.py`
- `tests/test_config.py`
- `docs/watch-mode-tracking.md`

**验收标准**：

- `snapsync sync` 在 NAS 不可达、上传失败时返回 1；
- 无新照片、空卡返回 0；
- 显式 `mount_point` 不调用 `find_mount_point()`；
- udev 默认 `require_photos=True` 行为不变；
- `eject_after_sync` 三值行为有测试；
- Linux 全部测试通过；`ruff`、`mypy` 通过。

**本阶段不做**：

- 不新增 `watch` 子命令；
- 不新增 `mounts.py`；
- 不做 Windows SSH 加固。

---

### Phase 4 — 挂载发现与识别拆分

**目标**：实现 Linux/Windows 候选挂载点发现，并让 watch 使用“DCIM + 容量”识别语义。

**依赖**：Phase 3 `DONE`。

**任务清单**：

- [x] 新增 `src/snapsync/mounts.py`：
  - [x] `list_candidate_mounts(config) -> list[Path]`；
  - [x] Linux 默认根目录：
    - [x] `/media/<current_user>`；
    - [x] `/run/media/<current_user>`；
    - [x] `/mnt`；
  - [x] 合并 `watch.mount_roots`；
  - [x] 合并 `sd_card.mount_point`；
  - [x] 只扫描直接子目录；
  - [x] 去重、排序、忽略不存在/无权限目录；
  - [x] Windows 使用 `ctypes`：
    - [x] `GetLogicalDrives()`；
    - [x] `GetDriveTypeW()`；
    - [x] 默认 `DRIVE_REMOVABLE`；
    - [x] `include_fixed_drives` 时包含 `DRIVE_FIXED`；
    - [x] 返回 `Path("E:\\")` 形式；
  - [x] 平台分支不得在 Linux 导入 Windows 专属模块；
- [x] 修改 `src/snapsync/config.py`：
  - [x] 增加 `watch.poll_interval_sec`、`settle_sec`、`timeout_sec`、`mount_roots`、`include_fixed_drives` 默认值；
- [x] 修改 `src/snapsync/detector.py`：
  - [x] 确认 `require_photos=False` 可用于 watch；
  - [x] 照片检查短路，避免完整遍历；
- [x] 测试：
  - [x] 新增 `tests/test_mounts.py`；
  - [x] Linux 临时目录模拟挂载根；
  - [x] Windows 盘符枚举通过 monkeypatch `ctypes` 测试；
  - [x] 无权限/不存在目录；
  - [x] 多根目录去重排序；
  - [x] 更新 `tests/test_config.py`；
  - [x] 更新 `tests/test_detector.py` 的短路测试；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/mounts.py`（新增）
- `src/snapsync/detector.py`
- `src/snapsync/config.py`
- `tests/test_mounts.py`（新增）
- `tests/test_detector.py`
- `tests/test_config.py`
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 临时根目录能被发现并排序；
- Windows 枚举逻辑可在非 Windows 上用 mock 测试；
- watch 所需识别不要求照片；
- 现有 udev 识别不变；
- `ruff`、`mypy`、测试通过。

**本阶段不做**：

- 不实现 watch 主循环；
- 不新增 CLI；
- 不改 SSH。

---

### Phase 5 — `watch` 单次流程与 CLI

**目标**：交付可用的 `snapsync watch`：等待、识别、稳定、锁定、同步、退出。

**依赖**：Phase 4 `DONE`。

**任务清单**：

- [x] 新增 `src/snapsync/watch.py`：
  - [x] `watch_once(...) -> int`；
  - [x] 启动预检（OpenSSH 命令、密钥、known_hosts）；
  - [x] 启动立即扫描候选卷；
  - [x] `--mount-point` 模式只检查指定路径；
  - [x] 轮询间隔、超时、Ctrl+C；
  - [x] 首次识别后 `settle_sec` 二次确认；
  - [x] 多卡排序取第一张并记录忽略；
  - [x] 空闲等待不持锁；
  - [x] 同步期间 `operation_lock(blocking=True)`；
  - [x] 调用 `run(mount_point=..., require_photos=False)`；
  - [x] 根据 `SyncResult.exit_code` 返回；
  - [x] 按 `--no-eject` / 配置执行卸载；
  - [x] 不刷屏日志；
- [x] 修改 `src/snapsync/cli.py`：
  - [x] 增加 `watch` 子命令；
  - [x] `--timeout`、`--interval`、`--mount-point`、`--no-eject`；
  - [x] 支持 `snapsync watch --config ...` 或文档明确写法；
- [x] 修改 `src/snapsync/config.py`：
  - [x] `watch` 配置读取；
  - [x] 配置值校验与默认值；
- [x] 修改 `README.md`：
  - [x] 增加 `watch` 使用说明；
  - [x] 说明单次语义；
  - [x] 说明退出码；
- [x] 测试：
  - [x] 新增 `tests/test_watch.py`；
  - [x] 无卡 → 超时退出 3；
  - [x] 启动已有卡 → 同步一次退出 0；
  - [x] 插入后识别 → 同步；
  - [x] 普通 U 盘忽略；
  - [x] 空卡进入同步并退出 0；
  - [x] 多卡只处理第一张；
  - [x] 锁被占用 → 等待后同步；
  - [x] 同步失败 → 退出 1；
  - [x] `--mount-point` 只检查指定路径；
  - [x] Ctrl+C → 130；
  - [x] 不要真实 sleep，注入/ mock 时间与 sleep；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/watch.py`（新增）
- `src/snapsync/cli.py`
- `src/snapsync/config.py`
- `src/snapsync/main.py`（跨阶段：`run()` 支持传入已加载配置，见 D-11）
- `README.md`
- `tests/test_watch.py`（新增）
- `tests/test_cli.py`
- `tests/test_config.py`
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 上可使用 `snapsync watch --mount-point <临时DCIM目录>` 完成一次同步（NAS 可 mock 或用现有 e2e 环境）；
- 等待期间 `snapsync status` 不被阻塞；
- 单次退出码符合规格；
- 单元测试覆盖 AC-01、AC-02、AC-03、AC-04、AC-05、AC-06、AC-07、AC-08、AC-09、AC-10、AC-11、AC-15；
- `ruff`、`mypy`、测试通过。

**本阶段不做**：

- 不做 Windows SSH 加固；
- 不做真实 Windows 验证；
- 不做最终设计文档。

---

### Phase 6 — Windows SSH 加固

**目标**：让 Windows 上的 NAS 访问在 OpenSSH 可用时稳定工作，避免连接复用和盘符路径问题。

**依赖**：Phase 5 `DONE`。

**任务清单**：

- [x] `src/snapsync/remote.py`：
  - [x] Windows 下不添加 `ControlMaster` / `ControlPath` / `ControlPersist`；
  - [x] POSIX 保持现有连接复用；
  - [x] `ControlPath` 使用可移植临时目录或平台分支；
  - [x] `check_known_host()` 在 `ssh-keygen` 缺失时给出明确错误；
  - [x] 不影响远程 POSIX 路径；
- [x] `src/snapsync/uploader.py`：
  - [x] Windows 下单文件回退使用 `sftp put`；
  - [x] 避免 `scp` 将 `C:\...` 解释为远程主机；
  - [x] sftp 批处理中的本地路径使用 `Path.as_posix()`；
  - [x] 远程路径继续使用 POSIX 字符串；
  - [x] 批量 SFTP 逻辑保持；
- [x] 测试：
  - [x] `tests/test_remote.py` 增加 Windows 平台分支测试（mock `sys.platform`）；
  - [x] `tests/test_uploader.py` 增加 Windows 单文件回退测试；
  - [x] 路径含空格测试；
  - [x] Linux 现有 SSH 测试不回归；
- [x] 更新 Windows OpenSSH 文档（可与 Phase 7 合并，但本阶段至少写清前置条件）；
- [x] 更新本跟踪文档。

**涉及文件**：

- `src/snapsync/remote.py`
- `src/snapsync/uploader.py`
- `tests/test_remote.py`
- `tests/test_uploader.py`
- `README.md`
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 全部测试通过；
- Windows 平台分支测试覆盖连接复用禁用和 sftp 回退；
- 本地路径含空格、盘符时命令构造正确；
- 不改变 NAS 端命令和账本格式；
- `ruff`、`mypy` 通过。

**本阶段不做**：

- 不引入 paramiko；
- 不改账本协议；
- 不做最终设计文档。

---

### Phase 7 — 集成测试、用户文档、启动脚本

**目标**：把功能整理成普通用户可用的形态，并完成 Linux 侧集成验收。

**依赖**：Phase 6 `DONE`。

**任务清单**：

- [x] 集成测试：
  - [x] 增加 watch 的端到端/集成测试（可用临时挂载目录 + mock NAS 或现有 e2e 环境）；
  - [x] 验证 `--mount-point`、`--timeout`、`--no-eject`；
  - [x] 验证等待期间 `status` 不被阻塞；
  - [x] 验证退出码；
- [x] 用户文档：
  - [x] README 增加 Linux 桌面使用方式；
  - [x] README 增加 Windows 安装步骤：
    - [x] Python 3.11+；
    - [x] uv；
    - [x] OpenSSH Client 可选功能；
    - [x] SSH 密钥和 known_hosts；
    - [x] 配置文件位置与路径写法；
    - [x] `snapsync watch` 使用方式；
  - [x] 说明不支持 PTP/MTP；
  - [x] 说明单次模式，不会常驻；
  - [x] 说明退出码；
- [x] 启动脚本：
  - [x] 可选新增 `scripts/snapsync-watch.cmd`（Windows）；
  - [x] 可选新增 `scripts/snapsync-watch.sh`（Linux 桌面）；
  - [x] 脚本只做 `uv run snapsync watch` 和错误提示，不硬编码用户路径；
- [x] 更新本跟踪文档；
- [x] 准备 Phase 8 的 Windows 冒烟测试清单。

**涉及文件**：

- `tests/test_integration_watch.py`（新增）
- `README.md`
- `scripts/snapsync-watch.cmd`（新增）
- `scripts/snapsync-watch.sh`（新增）
- `docs/watch-mode-tracking.md`

**验收标准**：

- Linux 集成测试通过；
- 文档中的命令可直接执行；
- Windows 冒烟测试清单完整；
- 现有 udev/systemd 文档不回归；
- `ruff`、`mypy`、测试通过。

**本阶段不做**：

- 不做最终设计文档（Phase 8）；
- 不声称 Windows 已实机验证。

---

### Phase 8 — Windows 实机验证与最终设计文档

**目标**：完成真实 Windows 验证，并把所有阶段成果合并成最终功能设计文档。

**依赖**：Phase 7 `DONE` + 可用的 Windows 实机环境。

**任务清单**：

- [x] 准备 Windows 实机验证材料：
  - [x] 设计隔离测试配置模板 `scripts/windows/config.win-e2e.example.yaml`；
  - [x] 编写测试环境初始化脚本 `scripts/windows/setup-win-e2e.ps1`；
  - [x] 编写自动化冒烟脚本 `scripts/windows/run-win-smoke.ps1`；
  - [x] 编写逐项验收指南 `docs/windows-test-plan.md`；
  - [x] 生成 Windows 工作副本交付 bundle / zip。
- [x] 修复 Windows 测试基线并完成 W-01 自动化冒烟：
  - [x] 修复 Windows 字节范围锁读取冲突导致的 `PermissionError`；
  - [x] POSIX 专属测试显式切到 POSIX 分支，Windows 分支测试继续保留；
  - [x] `run-win-smoke.ps1 -IncludeLint` 全部通过。
- [x] Windows 实机冒烟测试（见附录 B）：
  - [x] 安装 Python、uv、OpenSSH Client；
  - [x] `uv sync`；
  - [x] 配置 NAS、SSH 密钥、known_hosts；
  - [x] `snapsync watch --mount-point E:\` 识别真实 SD 卡（首次 1562/1564，修复 `mv` 超时后重测 2/2，退出 0）；
  - [x] 完成一次真实上传（模拟卡 W-06 与真实卡 W-09 均已实际上传）；
  - [x] 验证退出码、日志、提示音；
  - [x] 验证空卡、普通 U 盘、超时；
  - [x] 验证含空格路径；
  - [x] 验证锁等待；
  - [x] 确认无 `fcntl`、`os.uname`、`df`、`findmnt`、`udisksctl`、`sudo`、`beep` 相关崩溃；
- [x] 修复实机发现的问题：
  - [x] Windows `msvcrt` 锁冲突读取 `PermissionError`；
  - [x] 22 端口 `known_hosts` 查找规则；
  - [x] 远端 `mv` 超时误报：延长超时并在超时后检查最终文件；
  - [x] 若修改代码，重新运行相关阶段验收；
  - [x] 在本文件追加会话记录；
- [x] 生成 `docs/watch-mode-design.md`：
  - [x] 背景与目标；
  - [x] 用户场景；
  - [x] CLI 与配置；
  - [x] 行为流程（单次状态机）；
  - [x] 模块架构；
  - [x] Linux/Windows 平台差异；
  - [x] 挂载发现与识别；
  - [x] 同步结果与退出码；
  - [x] 锁与并发；
  - [x] 卸载策略；
  - [x] SSH 安全策略与 Windows 前置条件；
  - [x] 失败处理与边界情况；
  - [x] 测试与验收记录；
  - [x] 已知限制与未来扩展；
- [x] 更新 `README.md` 链接到最终设计文档；
- [x] 将本文档状态改为 `DONE`，保留历史记录；
- [x] 更新本跟踪文档。

**涉及文件**：

- `docs/windows-test-plan.md`（新增）
- `scripts/windows/config.win-e2e.example.yaml`（新增）
- `scripts/windows/setup-win-e2e.ps1`（新增）
- `scripts/windows/run-win-smoke.ps1`（新增）
- `docs/watch-mode-design.md`（新增）
- `README.md`
- `docs/watch-mode-tracking.md`
- 可能回改前面阶段涉及的文件

**验收标准**：

- 附录 B 全部通过，或在最终文档中明确标注未验证项和原因；
- 最终设计文档可独立阅读，不依赖本跟踪文档；
- README 链接正确；
- 所有阶段状态为 `DONE` 或明确 `BLOCKED` 并附原因；
- `ruff`、`mypy`、测试通过。

**本阶段不做**：

- 不引入新功能；
- 不扩大到托盘 GUI、打包、常驻模式。

---

## 6. 当前进度

### 6.1 阶段状态

| 阶段 | 名称 | 状态 | 执行者 | 开始日期 | 完成日期 | 备注 |
|---|---|---|---|---|---|---|
| Phase 1 | 跨平台基础：文件锁、主机 ID、时区数据 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | Windows 实机待验证 |
| Phase 2 | 设备与提示适配 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | Windows 实机待验证 |
| Phase 3 | 同步核心结果化 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | 依赖 Phase 2 |
| Phase 4 | 挂载发现与识别拆分 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | 依赖 Phase 3 |
| Phase 5 | `watch` 单次流程与 CLI | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | 依赖 Phase 4 |
| Phase 6 | Windows SSH 加固 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | Windows 实机待验证 |
| Phase 7 | 集成测试、用户文档、启动脚本 | DONE | opencode-agent | 2026-12-05 | 2026-12-05 | Linux 集成测试通过；Windows 实机待 Phase 8 |
| Phase 8 | Windows 实机验证与最终设计文档 | DONE | opencode-agent | 2026-12-05 | 2026-12-06 | Windows W-01 至 W-15 全部通过；`docs/watch-mode-design.md` 已生成并更新 README 链接 |

状态取值：`TODO` / `IN_PROGRESS` / `DONE` / `BLOCKED` / `SKIPPED`。

### 6.2 会话日志

| 日期 | 阶段 | 执行者 | 状态 | 摘要 | 测试结果 | 下一阶段/阻塞 |
|---|---|---|---|---|---|---|
| 2026-12-05 | 规划 | - | DONE | 创建跟踪文档，完成需求细化与阶段划分 | 基线 242 passed；ruff/mypy 通过 | Phase 1 |
| 2026-12-05 | Phase 1 | opencode-agent | DONE | 完成跨平台文件锁、主机 ID 与时区数据基础改造 | 248 passed, 3 skipped；ruff/mypy 通过 | Phase 2 |
| 2026-12-05 | Phase 2 | opencode-agent | DONE | 完成容量检测、卸载/挂载、音频与 SSD 检测的平台化改造 | 257 passed, 3 skipped；ruff/mypy 通过 | Phase 3 |
| 2026-12-05 | Phase 3 | opencode-agent | DONE | 完成同步结果化、退出码、require_photos 拆分与 eject_after_sync 策略 | 287 passed, 3 skipped；ruff/mypy 通过 | Phase 4 |
| 2026-12-05 | Phase 4 | opencode-agent | DONE | 完成 Linux/Windows 候选挂载点发现、watch 配置与识别短路 | 301 passed, 3 skipped；ruff/mypy 通过 | Phase 5 |
| 2026-12-05 | Phase 5 | opencode-agent | DONE | 完成 watch 单次流程、CLI 参数、配置校验与 README 文档 | 336 passed, 3 skipped；ruff/mypy 通过 | Phase 6 |
| 2026-12-05 | 测试补强 | opencode-agent | DONE | 补充 watch、mounts、main、cli、detector、config 边界与异常分支测试 | 403 passed, 3 skipped；覆盖率 93%；ruff/mypy 通过 | Phase 6 |
| 2026-12-05 | Phase 6 | opencode-agent | DONE | 完成 Windows SSH 连接复用禁用、ControlPath 可移植化与 sftp 单文件回退 | 410 passed, 3 skipped；ruff/mypy 通过 | Phase 7 |
| 2026-12-05 | Phase 7 | opencode-agent | DONE | 完成 watch 集成测试、Linux/Windows 用户文档与桌面启动脚本 | 420 passed, 3 skipped；ruff/mypy 通过 | Phase 8（需 Windows 实机） |
| 2026-12-05 | Phase 8 | opencode-agent | IN_PROGRESS | 准备 Windows 测试配置模板、初始化/冒烟脚本、逐项验收指南与交付包 | Linux 验收 420 passed, 3 skipped；Windows 实机待执行 | Windows 实机验证 |
| 2026-12-06 | Phase 8 | opencode-agent | IN_PROGRESS | 修复 Windows 锁 PermissionError、known_hosts 22 端口查找与测试平台分支，完成 W-01 自动化冒烟 | Windows 423 passed, 1 skipped；ruff/mypy 通过；`run-win-smoke.ps1 -IncludeLint` 全部通过 | NAS 无关手工项 / 等待 NAS 凭据 |
| 2026-12-06 | Phase 8 | opencode-agent | IN_PROGRESS | 完成 Windows 可运行验收 W-01/02/03/05/06/07/08/10/11/12/13/14 与 Windows 启动脚本 | W-06/W-11 各上传 3 张；NAS 文件、账本与本地 status 已核验；日志无平台异常 | W-09 真实 SD 卡待人工；最终设计文档待生成 |
| 2026-12-06 | Phase 8 | 用户手工 | IN_PROGRESS | W-04 Ctrl+C 实机验证通过 | 退出码 130；日志“用户中断，退出 watch” | W-09 真实 SD 卡与最终设计文档 |
| 2026-12-06 | Phase 8 | 用户手工 | IN_PROGRESS | W-09 真实 SD 卡尝试：识别 E:\ 并上传 1564 张 | 1562 成功、2 失败（DSC_0351 / DSC_1091 的 ssh `mv` 超时，NAS 最终文件实际存在）；结果 upload_failed | 修复 `mv` 超时误报并重测；最终设计文档 |
| 2026-12-06 | Phase 8 | opencode-agent | IN_PROGRESS | 修复远端 `mv` 超时误报并补单元测试，修复集成测试真实盘符隔离 | 426 passed, 1 skipped；ruff/mypy 通过 | W-09 重测 / 最终设计文档 |
| 2026-12-06 | Phase 8 | opencode-agent | IN_PROGRESS | W-09 修复后重测：补传 2 张成功，退出 0 | 2 成功、0 失败；NAS 1567 张；status total=1567, processed=1567；日志无平台异常 | 生成最终设计文档并标记 DONE |
| 2026-12-06 | Phase 8 | opencode-agent | DONE | 完成 W-15 自动盘符枚举实机验证，生成最终设计文档并收尾 | Windows 426 passed, 1 skipped；W-15 自动发现 E:\、扫描 1564 张、退出 0；ruff/mypy 通过 | 全部阶段完成，返回 Linux 继续后续开发 |

#### Session 2026-12-05 / 规划

- 完成内容：确认 watch 单次模式、平台范围、触发条件、锁策略、卸载策略；拆分 8 个执行阶段；建立跟踪与更新规则。
- 修改文件：`docs/watch-mode-tracking.md`。
- 测试结果：未改代码；记录基线。
- 遗留问题：Phase 8 需要真实 Windows 环境。
- 下一阶段建议：Phase 1。

#### Session 2026-12-05 / Phase 1

- 完成内容：
  - `locking.py` 按平台拆分为 POSIX `fcntl.flock` 与 Windows `msvcrt.locking` 两套实现，公共 API 与 POSIX 行为保持不变；
  - Windows 非阻塞冲突转换为 `LockBusyError`，阻塞模式使用 0.1s 间隔循环重试并允许 Ctrl+C 中断；
  - 锁文件权限调整失败仅记录 debug，PID 写入失败同样降级；
  - `ledger.py` 的主机名获取从 `os.uname().nodename` 改为 `platform.node()`，并以 `socket.gethostname()`、`"unknown"` 逐级兜底；
  - `pyproject.toml` 增加 `tzdata>=2024.1`，marker 为 `sys_platform == 'win32'`，并更新 `uv.lock`；
  - 新增主机 ID 兜底、ZoneInfo 可用性与 Windows 专属文件锁测试。
- 修改文件：`src/snapsync/locking.py`、`src/snapsync/ledger.py`、`pyproject.toml`、`uv.lock`、`tests/test_locking.py`、`tests/test_ledger.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 248 passed, 3 skipped（Windows 专属测试在 Linux 跳过）；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：当前环境无 Windows 实机，`msvcrt` 锁实现仅由 Windows 专属单元测试覆盖，需在 Phase 8 实机验证；Windows 导入 `snapsync.cli` 不因 `fcntl` 失败亦待在实机/CI 确认。
- 下一阶段建议：Phase 2（设备与提示适配）。

#### Session 2026-12-05 / Phase 2

- 完成内容：
  - `detector.py` 的 `_check_capacity()` 改用 `shutil.disk_usage(mount_point).total`，保留 1024 进制 GB 换算，读取失败统一返回 `(False, 0.0)`，不再调用 `df`；
  - `unmount_sd_card()` POSIX 分支保持 `udisksctl` 优先、`sudo umount` 回退，并补充命令缺失（`FileNotFoundError` / `OSError`）处理；Windows 分支记录提示后返回 `False`；
  - `mount_sd_card()` 与 `find_mount_point()` 在 Windows 上记录明确“不支持”信息并返回 `False` / `None`，不再依赖 POSIX 命令；
  - `audio.py` 增加 Windows `winsound.Beep` 分支（延迟导入），失败时仅记录 debug 并静默降级；POSIX 保留 `beep` 与 `/dev/console` 回退，对外方法签名不变；
  - `cache.py` 的 `_detect_ssd()` 平台化：Windows 保守返回 `True`；`findmnt` 不存在时记录 debug 而非误导性警告；
  - 更新检测器、边缘情况、音频与缓存测试，增加 Windows 平台分支 mock 测试。
- 修改文件：`src/snapsync/detector.py`、`src/snapsync/audio.py`、`src/snapsync/cache.py`、`tests/test_detector.py`、`tests/test_edge_cases.py`、`tests/test_audio.py`、`tests/test_cache.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 257 passed, 3 skipped；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：当前环境无 Windows 实机，Windows 卸载 / 提示音 / SSD 检测分支仅由 mock 测试覆盖，实机行为待在 Phase 8 验证。
- 下一阶段建议：Phase 3（同步核心结果化）。

#### Session 2026-12-05 / Phase 3

- 完成内容：
  - 新增 `results.py`：`SyncStatus` 覆盖成功、无照片、非相机卡、挂载点缺失、NAS 不可达、主机密钥缺失、上传失败与未预期错误；`SyncResult` 保存上传/失败计数、消息与挂载点，`exit_code` 将 `SUCCESS` / `NO_PHOTOS` 映射为 0，其余映射为 1；
  - `app.runner.run()` 改为返回 `SyncResult`，新增 keyword-only 参数 `mount_point` 与 `require_photos`，并校验 `device_name` 与 `mount_point` 互斥；显式挂载点不再调用 `find_mount_point()`；
  - 同步主流程所有返回路径（主机密钥缺失、账本拉取失败、挂载点缺失、非相机卡、空卡、无新照片、NAS 不可达、上传失败、成功）均映射为明确状态；未预期异常记录日志并返回 `ERROR`；
  - 卸载改为统一在 `finally` 中执行，只要已识别为相机卡就按 `sd_card.eject_after_sync` 策略处理，避免早退跳过；新增 `_maybe_eject_card()`，`auto` 仅尝试 udisksctl，`always` 允许 `sudo umount` 回退，`never` 不操作；
  - `detector.detect_camera_sd_card()` 增加 `require_photos` 参数，默认保持 udev 语义；`False` 时只检查 `DCIM` 与容量，空卡可进入后续流程；
  - `detector.unmount_sd_card()` 增加 keyword-only `allow_sudo` 参数，使卸载策略可由调用方控制；
  - `cli.cmd_sync` 使用 `run()` 返回值决定退出码，失败时返回 1；
  - `config` 增加 `sd_card.eject_after_sync` 默认值 `auto`，并新增 `eject_after_sync` 属性做合法值校验，非法值回退 `auto` 并告警。
- 修改文件：`src/snapsync/results.py`（新增）、`src/snapsync/main.py`、`src/snapsync/detector.py`、`src/snapsync/cli.py`、`src/snapsync/config.py`、`tests/test_results.py`（新增）、`tests/test_main.py`、`tests/test_cli.py`、`tests/test_detector.py`、`tests/test_config.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 287 passed, 3 skipped；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：卸载策略的 Windows 分支仍由 mock 测试覆盖，需在 Phase 8 实机确认；`auto` 策略不再回退 `sudo umount`，与原 udev 同步行为存在差异，已按需求 FR-10 明确。
- 下一阶段建议：Phase 4（挂载发现与识别拆分）。

#### Session 2026-12-05 / Phase 4

- 完成内容：
  - 新增 `mounts.py`：`list_candidate_mounts(config)` 统一返回当前平台候选挂载点，结果去重并按字符串排序；
  - Linux 默认根目录为 `/media/<current_user>`、`/run/media/<current_user>` 与 `/mnt`，用户名通过 `getpass.getuser()` 获取，失败时回退环境变量；
  - Linux 合并 `watch.mount_roots` 的直接子目录，并把存在的 `sd_card.mount_point` 直接加入候选；只扫描一层，不递归；
  - 使用 `os.scandir` 遍历，根目录不存在、不是目录或权限不足时跳过并记录 debug，单个目录项失败不影响其他候选；
  - Windows 分支通过 `ctypes` 调用 `GetLogicalDrives()` 与 `GetDriveTypeW()`，默认只接受 `DRIVE_REMOVABLE`，`watch.include_fixed_drives=true` 时加入 `DRIVE_FIXED`，返回 `Path("E:\\")` 形式；`windll` 缺失或枚举异常时安全返回空列表；
  - Windows 专属调用通过 `getattr(ctypes, "windll", None)` 延迟访问，Linux 上不导入 Windows 专属模块；
  - `config.py` 增加 `watch` 配置节默认值：`poll_interval_sec=1.0`、`settle_sec=2.0`、`timeout_sec=0`、`mount_roots=[]`、`include_fixed_drives=False`，并新增 `watch` 属性；
  - `detector.py` 照片检查改为 `next(dcim_dir.rglob("DSC_*.JPG"), None)` 短路，找到第一张即返回，避免完整遍历整张卡。
- 修改文件：`src/snapsync/mounts.py`（新增）、`src/snapsync/config.py`、`src/snapsync/detector.py`、`tests/test_mounts.py`（新增）、`tests/test_config.py`、`tests/test_detector.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 301 passed, 3 skipped；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：Windows 盘符枚举仅通过 monkeypatch `ctypes` 的单元测试覆盖，真实盘符与固定盘语义待在 Phase 8 实机确认。
- 下一阶段建议：Phase 5（`watch` 单次流程与 CLI）。

#### Session 2026-12-05 / Phase 5

- 完成内容：
  - 新增 `watch.py`：`watch_once()` 实现“启动预检 → 立即扫描 → 轮询 → 稳定确认 → 取第一张卡 → 持锁同步 → 返回退出码”的单次流程；
  - 启动预检检查 `ssh` / `sftp` / `ssh-keygen` 是否存在，缺失时退出 2；私钥或 `known_hosts` 缺失只告警，真正同步时由 `run()` 返回失败；
  - 空闲等待不持有操作锁，同步阶段先非阻塞试锁，锁被占用时记录“等待其结束”并切换为阻塞等待；等待与同步均支持 Ctrl+C 返回 130；
  - 首次识别后按 `watch.settle_sec` 等待并二次确认，卡被拔出时回到轮询；多张有效卡只处理排序第一张，其余记录忽略日志；
  - 轮询未发现卡时只记录一次“等待 SD 卡插入...”，避免刷屏；时间通过 `_monotonic()` / `_sleep()` 封装，便于测试注入假时钟；
  - `cli.py` 增加 `watch` 子命令与 `--timeout`、`--interval`、`--mount-point`、`--no-eject`，并支持 `--config` 放在子命令前后；
  - `config.py` 增加 `WatchSettings` 与 `watch_settings()`，校验轮询间隔、稳定等待、超时和 `mount_roots`；新增 `override_eject_after_sync()` 供 `--no-eject` 使用；
  - `app.runner.run()` 增加 keyword-only 参数 `config: Config | None`，使 watch 传入已加载配置，避免重新读取文件导致内存内的卸载覆盖丢失（见决策 D-11）；
  - `README.md` 增加 watch 模式配置、命令示例、单次语义与退出码表，并更新项目结构。
- 修改文件：`src/snapsync/watch.py`（新增）、`src/snapsync/cli.py`、`src/snapsync/config.py`、`src/snapsync/main.py`、`README.md`、`tests/test_watch.py`（新增）、`tests/test_cli.py`、`tests/test_config.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 336 passed, 3 skipped；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：watch 的端到端实机同步与等待期间 `status` 并发验证留在 Phase 7；Windows 实机行为仍待 Phase 8。
- 下一阶段建议：Phase 6（Windows SSH 加固）。

#### Session 2026-12-05 / 测试补强

- 完成内容：
  - 为 `run(config=...)`、`config` / `config_path` 互斥、设备名挂载点查找补直接单元测试；
  - 补 `_events_from_results` 缺哈希/远程名/时区/拍摄时间、EXIF 带时区、账本推送失败、卸载失败告警、本地缓存分批与清理等分支；
  - 补 `watch` 时钟封装、OpenSSH 命令检查、文件检查异常、watch 语义识别、无效挂载点、known_hosts 缺失与卸载覆盖失败等分支；
  - 补 `mounts` 默认根目录、用户名回退、权限/目录项异常、非法配置与 Windows 盘符类型异常分支；
  - 补 `config` 默认路径、`mount_roots=None`、非映射配置与点号路径兜底；
  - 补 `detector` 容量异常、挂载/查找命令缺失、无 sudo 卸载分支；
  - 补 CLI 的 status、ledger pull/import/export、rebuild、reconcile、audit、restore、ignore 等命令的成功与失败分支。
- 修改文件：`tests/test_main.py`、`tests/test_cli.py`、`tests/test_config.py`、`tests/test_detector.py`、`tests/test_mounts.py`、`tests/test_watch.py`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv run pytest -q` 为 403 passed, 3 skipped，总覆盖率 93%；`config`、`detector`、`mounts`、`results`、`watch` 覆盖率 100%，`main` 与 `cli` 为 99%（仅剩 `__main__` 入口）；`ruff check`、`ruff format --check`、`mypy` 均通过。
- 遗留问题：无新增功能问题；Windows 实机验证仍按计划留待 Phase 8。
- 下一阶段建议：完成提交准备后进入 Phase 6。

#### Session 2026-12-05 / Phase 6

- 完成内容：
  - `remote.py` 增加模块级 `IS_WINDOWS = sys.platform == "win32"`，`_common_options()` 仅在非 Windows 平台追加 `ControlMaster=auto`、`ControlPath=...`、`ControlPersist=...`，Windows 下保留 `StrictHostKeyChecking`、`UserKnownHostsFile`、`ConnectTimeout` 与 `BatchMode`；
  - `ControlPath` 默认值改为 `field(default_factory=...)`，由 `_default_control_path()` 基于 `tempfile.gettempdir()` 生成，不再硬编码 `/tmp`；显式传入 `control_path` 仍可覆盖；
  - `check_known_host()` 单独捕获 `FileNotFoundError`，记录包含“ssh-keygen / OpenSSH Client / 可选功能”的错误提示后返回 `False`，其他异常仍保持警告并返回 `False`；
  - `uploader.py` 增加模块级 `IS_WINDOWS`；Windows 下 `_upload_one()` 改走新的 `_upload_one_sftp()`，使用 `sftp put` 上传到 `.temp` 后再远程 `mv`，避免 `scp` 把 `C:\...` 的盘符冒号当作远程主机分隔符；
  - 新增 `_run_sftp_batch()` 统一封装临时批处理文件的创建、执行与清理，批量上传与单文件回退共用；所有 sftp 批处理中的本地路径统一使用 `Path.as_posix()`，远程路径保持 POSIX 字符串；
  - `tests/test_remote.py` 增加 Windows 禁用连接复用、`ControlPath` 临时目录、`ssh-keygen` 缺失提示测试；`tests/test_uploader.py` 增加 Windows 单文件 sftp 回退、失败 stderr、含空格路径、超时测试；
  - `README.md` 增加 Windows OpenSSH Client 前置条件、`sftp put` 回退原因与不自动卸载说明。
- 修改文件：`src/snapsync/remote.py`、`src/snapsync/uploader.py`、`tests/test_remote.py`、`tests/test_uploader.py`、`README.md`、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 410 passed, 3 skipped；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：当前环境无 Windows 实机，Windows 下“无 Control 选项”的 ssh/scp/sftp 命令与 sftp 单文件上传仅由 monkeypatch 平台标记的单元测试覆盖，真实 OpenSSH Client 行为待 Phase 8 实机验证。
- 下一阶段建议：Phase 7（集成测试、用户文档、启动脚本）。

#### Session 2026-12-05 / Phase 7

- 完成内容：
  - 新增 `tests/test_integration_watch.py`，使用真实临时目录模拟 SD 卡（真实 `DCIM`、照片文件、容量检测、扫描、SHA-256 与 EXIF 读取）和本地模拟 NAS；
  - 集成测试通过 `LocalBackend` 替代 `SSHBackend`，并在上传边界把文件复制到临时 NAS 目录，既保留真实扫描、重命名、时区与账本流程，又不访问网络；
  - 覆盖 `--mount-point` 指定路径同步、`--mount-point` 不枚举其他候选卡、`--timeout` 无卡退出 3、`--no-eject` 不调用卸载、`auto` 策略调用平台卸载且不允许 sudo、上传失败退出 1、缺少 OpenSSH 命令退出 2；
  - 新增等待期间 `status` 并发测试：watch 线程空闲轮询时，主线程执行真实 `cmd_status`（真实操作锁 + 替代运行时），确认不被阻塞，并可正常中断 watch 返回 130；
  - CLI 集成测试直接调用 `snapsync.cli.main`，验证 `watch --mount-point ... --no-eject` 返回 0、`watch --timeout` 无卡返回 3；
  - `README.md` 增加 Linux 桌面快速开始、常用命令、行为说明、Windows 完整安装步骤（Python、uv、OpenSSH Client、密钥与 known_hosts、配置位置与路径写法）、Windows 平台行为与退出码，并补充项目结构中的启动脚本；
  - 新增 `scripts/snapsync-watch.sh`（Linux 桌面）与 `scripts/snapsync-watch.cmd`（Windows），只负责定位项目根目录、检查 `uv`、执行 `uv run snapsync watch "$@"` 并透传退出码，不硬编码用户路径；
  - 更新附录 B 的 Windows 实机冒烟测试清单，补充 OpenSSH 命令检查、含空格配置文件、Windows 启动脚本、缺少 OpenSSH 退出 2 等检查项。
- 修改文件：`tests/test_integration_watch.py`（新增）、`README.md`、`scripts/snapsync-watch.sh`（新增）、`scripts/snapsync-watch.cmd`（新增）、`docs/watch-mode-tracking.md`。
- 测试结果：`uv sync` 通过；`uv run pytest -q` 为 420 passed, 3 skipped（总数 423，覆盖率 93%）；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过。
- 遗留问题：Windows 启动脚本、盘符路径、真实 OpenSSH 与自动挂载行为仍无实机验证，统一留待 Phase 8；集成测试中的 NAS 为本地模拟，真实 NAS 端到端仍以 `scripts/e2e-test.sh` 为准。
- 下一阶段建议：Phase 8（Windows 实机验证与最终设计文档；无 Windows 环境时标记 `BLOCKED`）。

#### Session 2026-12-05 / Phase 8（准备）

- 完成内容：
  - 设计 `scripts/windows/config.win-e2e.example.yaml`：使用隔离的 NAS 测试目录、独立本地状态目录、含空格的本地缓存路径，默认关闭自动卸载并启用严格主机密钥校验；
  - 编写 `scripts/windows/setup-win-e2e.ps1`：按参数替换模板占位符，创建模拟相机卡、空卡、普通 U 盘和隔离日志/账本/缓存目录，不写入生产配置；
  - 编写 `scripts/windows/run-win-smoke.ps1`：执行 `uv sync`、导入检查、ZoneInfo、CLI 帮助与 Windows `pytest`，可选运行 ruff/mypy，并统一写入日志；
  - 编写 `docs/windows-test-plan.md`：覆盖代码获取、bundle/zip 校验、测试环境创建、SSH/known_hosts 预检、自动化冒烟、逐项手工验收、退出码、结果记录模板、判定标准与清理步骤；
  - 约定 Windows 工作副本为 `D:\SnapSync\SnapSync-win`，测试数据为 `D:\SnapSync\snapsync-win-test`，交付包为 `D:\SnapSync\SnapSync-win-phase8.bundle` 与 `.zip`；
  - README 增加 Windows 实机验收指南入口与项目结构说明。
- 修改文件：`docs/windows-test-plan.md`（新增）、`scripts/windows/config.win-e2e.example.yaml`（新增）、`scripts/windows/setup-win-e2e.ps1`（新增）、`scripts/windows/run-win-smoke.ps1`（新增）、`README.md`、`docs/watch-mode-tracking.md`。
- 测试结果：Linux 侧 `uv sync`、`uv run pytest -q`（420 passed, 3 skipped）、`ruff`、`ruff format --check`、`mypy` 均通过；Windows 脚本与实机行为尚未在 Windows 上执行。
- 遗留问题：PowerShell 脚本、真实盘符、Windows OpenSSH、含空格路径与 `msvcrt` 锁等待仍需在 Windows 实机验证；Phase 8 不得在实机通过前标记 `DONE`。
- 下一阶段建议：在 Windows 上按 `docs/windows-test-plan.md` 执行实机验收，并回填本会话日志。

#### Session 2026-12-06 / Phase 8（Windows 测试基线修复）

- 完成内容：
  - 在 Windows 实机复现 30 个 pytest 失败，并将其区分为 1 个真实产品缺陷与 26 个平台假设测试问题；
  - 修复 `locking.py` Windows 分支：第二个句柄读取已被 `msvcrt.locking` 锁定的字节时会抛出 `PermissionError`，改为使用 `os.fstat(...).st_size` 判断是否需要初始化锁文件，避免读取被锁定字节；初始化失败只记录 debug；
  - `test_audio.py`、`test_cache.py`、`test_detector.py`、`test_edge_cases.py`、`test_mounts.py` 的 POSIX 分支测试增加 `IS_WINDOWS=False` 的 autouse fixture，使 POSIX 分支在 Windows 上也能被显式覆盖；Windows 专属测试继续将平台标记置为 `True`；
  - `test_remote.py`、`test_uploader.py` 默认显式测试 POSIX 连接复用与 scp 回退分支，Windows 用例继续验证无 `ControlMaster` 与 `sftp put` 回退；`ControlPath` 断言改为跨平台路径比较；
  - `remote.LocalBackend.list_files()` 返回的相对路径统一使用 `as_posix()`，保持“远程路径始终 POSIX 风格”的约定；
  - 修正 `remote.SSHConfig.check_known_host()`：默认端口 22 使用 OpenSSH 的纯主机名记录，非 22 端口才使用 `[host]:port`；避免 `ssh` 能连接但 SnapSync 误报主机密钥缺失；
  - 同步更新 README、Windows 验收指南与 `setup-win-e2e.ps1` 的主机密钥检查命令；
  - 执行 `run-win-smoke.ps1 -IncludeLint`，`uv sync`、`snapsync.cli` 导入、`ZoneInfo`、`watch --help`、Windows pytest、ruff 与 mypy 全部通过；
  - `run-win-smoke.ps1` 的 `uv sync` 改为 `--quiet`，避免 PowerShell 5.1 把正常 stderr 渲染成 `NativeCommandError`。
- 修改文件：`src/snapsync/locking.py`、`src/snapsync/remote.py`、`tests/test_audio.py`、`tests/test_cache.py`、`tests/test_detector.py`、`tests/test_edge_cases.py`、`tests/test_mounts.py`、`tests/test_remote.py`、`tests/test_uploader.py`、`scripts/windows/run-win-smoke.ps1`、`scripts/windows/setup-win-e2e.ps1`、`README.md`、`docs/windows-test-plan.md`、`docs/watch-mode-tracking.md`。
- 测试结果：Windows 上 `uv run pytest -q` 为 423 passed, 1 skipped（跳过项为 Windows 不适用的锁文件 POSIX 权限位测试）；`uv run ruff check src tests` 通过；`uv run ruff format --check src tests` 通过；`uv run mypy src` 通过；`run-win-smoke.ps1 -IncludeLint` 全部通过。
- 遗留问题：`~/.ssh` 下只有 `known_hosts`，没有私钥；`%USERPROFILE%\.config\snapsync\config.yaml` 不存在，`D:\SnapSync\snapsync-win-test` 尚未初始化。W-06、W-07、W-09、W-10、W-11、W-12、W-13 等依赖 NAS 的项目仍需私钥、配置与可达 NAS。
- 下一阶段建议：先执行 `setup-win-e2e.ps1` 创建隔离环境，再完成 W-02、W-03、W-04、W-05、W-08 等不依赖 NAS 的手工项；提供 NAS 私钥与配置后执行上传类验收。

#### Session 2026-12-06 / Phase 8（Windows 实机验收）

- 环境：
  - Windows 实机通过 `NAS_USER@NAS_HOST:NAS_PORT` 连接 NAS；公网 `NAS_PUBLIC_HOST:22` 当前不可达；
  - 私钥 `C:\Users\admin\.ssh\id_ed25519` 已生成，`BatchMode=yes` 登录与 SFTP 均成功；
  - `known_hosts` 存在 `[NAS_HOST]:NAS_PORT`，`check_known_host()` 返回 `True`；
  - 创建 NAS 隔离目录 `/volume1/.snapsync/win-e2e/{photos,ledger}` 与 `/volume1/.snapsync/win-e2e-spaces/{photos,ledger}`；
  - 生成 `D:\SnapSync\snapsync-win-test\config.yaml` 与 `D:\SnapSync\SnapSync Win Test\config.yaml`，未修改生产目录。
- 验收结果：
  | 编号 | 场景 | 实际结果 | 结论 |
  |---|---|---|---|
  | W-01 | 自动化冒烟 | 423 passed, 1 skipped；ruff/mypy 通过 | 通过 |
  | W-02 | 无卡超时 | 约 5 秒退出 3 | 通过 |
  | W-03 | 缺少 OpenSSH | 退出 2，提示安装 OpenSSH Client | 通过 |
  | W-04 | Ctrl+C | 退出码 130，日志“用户中断，退出 watch” | 通过 |
  | W-05 | status 并发 | status 约 1.2 秒返回 0，watch 继续等待后退出 3 | 通过 |
  | W-06 | 模拟卡上传 | 退出 0，成功 3 / 失败 0；NAS 出现 3 张照片与 1 个账本段 | 通过 |
  | W-07 | 空卡 | 退出 0，日志“SD 卡中没有照片”，无新增上传 | 通过 |
  | W-08 | 普通 U 盘 | 退出 3，未识别为相机卡 | 通过 |
  | W-09 | 真实 SD 卡 | 首次 1562/1564（2 张 `mv` 超时误报）；修复后重测补传 2 张成功，退出 0 | 通过（重测） |
  | W-10 | 第二次运行 | 退出 0，日志“没有新照片需要上传” | 通过 |
  | W-11 | 含空格路径 | 配置、卡路径、缓存路径含空格，退出 0，上传 3 张 | 通过 |
  | W-12 | 操作锁等待 | 等待约 17 秒后获取锁并退出 0 | 通过 |
  | W-13 | 不自动卸载 | 同步后 `SD_CARD` 仍存在 | 通过 |
  | W-14 | 日志检查 | 两份日志均无 `Traceback|fcntl|os.uname|findmnt|udisksctl|sudo|beep` | 通过 |
  | 启动脚本 | `scripts\snapsync-watch.cmd` | 用模拟卡运行退出 0，退出码透传正常 | 通过 |
- W-04 用户手工补充验证（2026-12-06 11:34）：
  - 命令：`uv run snapsync --config D:\SnapSync\snapsync-win-test\config.yaml watch`；
  - 日志：`等待 SD 卡插入...`，随后 `用户中断，退出 watch`；
  - PowerShell `$LASTEXITCODE` 为 `130`；
  - 结论：通过。
- W-09 用户手工补充验证（2026-12-06 11:36–11:53）：
  - 真实 SD 卡 `E:\`，容量 59.6GB，扫描 1564 张、13.9GB，分 4 批处理；
  - 上传结果：成功 1562、失败 2，`watch` 结果为 `upload_failed`（按结果映射退出码 1）；
  - 失败文件：`20261123_182521_000_DSC_0351.JPG`、`20261201_132424_000_DSC_1091.JPG`；
  - 失败原因：两个文件的远端 `ssh mv` 均超过 10 秒超时；但 NAS 最终路径文件实际存在（分别为 7,442,986 与 14,281,880 字节）；
  - NAS 当前 photos 为 1567 个文件（3 张模拟卡 + 1564 张真实卡）；本地 `status` 为 total=1565、processed=1565（3 张模拟 + 1562 张真实），2 张真实照片未写入账本；
  - 结论：W-09 首次运行**未通过**；真实卡识别、扫描、哈希、分批与上传路径已验证，失败属于 `mv` 超时误报。
- W-09 修复后重测（2026-12-06 12:04–12:07）：
  - 重新扫描 `E:\` 的 1564 张照片，发现 2 张未入账照片：`DSC_0351.JPG`、`DSC_1091.JPG`；
  - 上传结果：成功 2、失败 0，`watch` 结果 `success`，退出码 0；
  - 本地 `status`：total=1567、processed=1567、present=1567；
  - NAS photos 为 1567 个文件，账本新增 `20261206T040743Z-52240c39.jsonl`（2 个事件）；
  - 同步后 `E:\` 仍存在，日志无平台相关异常；
  - 结论：W-09 **通过（重测）**。
- `mv` 超时修复（2026-12-06）：
  - `uploader.py` 新增 `REMOTE_MOVE_TIMEOUT_SECONDS = 60`，将远端 `mv` 超时从 10 秒延长到 60 秒；
  - 新增 `_remote_file_exists()`，通过 `ssh test -e` 检查最终文件是否存在；
  - `TimeoutExpired` 后若最终文件已存在，记录 warning 并按上传成功处理，避免文件已到 NAS 却计失败；
  - 新增 3 个单元测试：超时但最终文件存在、超时且最终文件不存在、存在性检查超时；
  - `test_integration_watch.py` 在测试环境中固定 `mounts.IS_WINDOWS=False`，避免真实 `E:\` 卡插入时混入候选卷；
  - 测试结果：426 passed, 1 skipped；ruff、ruff format、mypy 均通过。
- 修改文件：`docs/watch-mode-tracking.md`（验收记录与任务状态）。
- 测试结果：主测试配置最终 `status` 为 `total=3, processed=3, present=3`，无残留 `snapsync` 进程；NAS 照片文件和账本段均已核验；两份 `snapsync.log` 平台错误匹配数均为 0。
- 遗留问题：W-09 已通过重测；`docs/watch-mode-design.md` 尚未生成。
- 下一阶段建议：生成最终设计文档 `docs/watch-mode-design.md`，更新 README 链接，并将 Phase 8 标记为 `DONE`。

#### Session 2026-12-06 / Phase 8（收尾）

- 完成内容：
  - 补做 W-15 Windows 自动盘符枚举实机验证：不传 `--mount-point` 时 `list_candidate_mounts()` 返回 `['E:\\']`，`include_fixed_drives=true` 时返回 `['C:\\', 'D:\\', 'E:\\']`；
  - 真实 SD 卡 `E:\`（59.6GB，1564 张）通过 `watch --no-eject` 自动发现，等待 1 秒稳定确认后开始同步；账本已处理 1567 个哈希，扫描 1564 张、计算全部 SHA-256，确认 0 张新照片，退出 0；
  - 运行约 3 分钟，同步后 `E:` 仍挂载，日志无 `Traceback` 与平台命令缺失错误；该结果关闭 Phase 4 遗留的“Windows 盘符枚举仅 mock 覆盖”；
  - 生成 `docs/watch-mode-design.md`，覆盖背景、目标、非目标、用户场景、CLI/配置、单次状态机、模块架构、平台差异、挂载发现、结果与退出码、锁、卸载、SSH、失败处理、测试验收与已知限制；
  - README 增加设计文档入口，并在项目结构中加入设计文档与实施跟踪文档；
  - `docs/windows-test-plan.md` 增加 6.14 自动盘符枚举步骤与 W-15 记录项；
  - 将 Phase 8 与本文档状态标记为 `DONE`。
- 修改文件：`docs/watch-mode-design.md`（新增）、`README.md`、`docs/windows-test-plan.md`、`docs/watch-mode-tracking.md`。
- 测试结果：Windows `uv run pytest -q` 为 426 passed, 1 skipped；`uv run ruff check src tests`、`uv run ruff format --check src tests`、`uv run mypy src` 均通过；W-15 实机运行退出 0；W-02 至 W-14 结果沿用前次实机验收。
- 遗留问题：无阻塞项。已知限制（Windows 不自动卸载、22 端口 `known_hosts` 规则仅单元测试、长路径、不支持 PTP/MTP、单卡模式）已写入设计文档第 15 节。
- 下一阶段建议：回到 Linux 后运行一次 `uv sync`、`uv run pytest -q`、`ruff` 与 `mypy`，确认 Windows 专属改动未影响 Linux 分支，然后继续后续功能开发。

### 6.3 决策记录

| 编号 | 日期 | 决策 | 原因 |
|---|---|---|---|
| D-01 | 2026-12-05 | Linux + Windows 同版交付 | 避免先做 Linux 后返工跨平台基础 |
| D-02 | 2026-12-05 | 只做单次 watch | 用户明确要求同步完成后退出 |
| D-03 | 2026-12-05 | 启动时已插卡立即处理 | 支持程序重启后补跑，避免必须重新插拔 |
| D-04 | 2026-12-05 | 触发判定用 `DCIM` + 容量 | 空卡也能进入流程并正常退出，避免永久等待 |
| D-05 | 2026-12-05 | Windows 依赖系统 OpenSSH | 最小改动，避免引入 paramiko |
| D-06 | 2026-12-05 | 锁被占用时阻塞等待 | 单次模式更符合用户预期 |
| D-07 | 2026-12-05 | 同步失败不自动重试 | 保持单次语义清晰 |
| D-08 | 2026-12-05 | 卸载策略 `auto` | Linux 保持原有体验，Windows 避免不安全弹出 |
| D-09 | 2026-12-05 | 暂不引入 psutil/pyudev | 控制依赖，使用 stdlib + 平台命令 |
| D-10 | 2026-12-05 | 不做常驻、GUI、打包 | 控制首版范围 |
| D-11 | 2026-12-05 | `run()` 增加 keyword-only 参数 `config: Config \| None`，允许直接传入已加载配置 | watch 需要在内存中应用 `--no-eject` 覆盖；若 `run()` 重新读取配置文件，覆盖会丢失。该改动保持原有 `config_path` 调用兼容 |
| D-12 | 2026-12-05 | Windows 实机验证使用 `D:\SnapSync\SnapSync-win` 工作副本，测试数据放 `D:\SnapSync\snapsync-win-test`，Ubuntu 侧通过 bundle/zip 交付 | 双系统不能共用 Linux `.venv` 与测试缓存；独立目录避免 Windows/Linux 环境互相覆盖，bundle 保留历史，zip 便于无 Git 环境使用 |
| D-13 | 2026-12-06 | Phase 8 回改 `locking.py` 与多个早期阶段测试文件 | Windows 实机发现 `msvcrt` 锁冲突被 `PermissionError` 掩盖，属于真实跨平台缺陷；POSIX 测试需显式切换平台标记而不是跳过，以同时保留 POSIX 与 Windows 分支覆盖 |
| D-14 | 2026-12-06 | `check_known_host()` 对 22 端口查纯主机名，非 22 端口查 `[host]:port` | OpenSSH 默认端口使用纯主机名记录；原实现固定查 bracket 形式，会出现 `ssh` 可连接但 SnapSync 报 known_hosts 缺失 |
| D-15 | 2026-12-06 | Phase 8 增加 W-15：不传 `--mount-point` 的 Windows 自动盘符枚举实机验证 | W-09 使用显式 `E:\`，只覆盖了路径传递；FR-04 的 `ctypes` 盘符枚举此前仅有 mock 测试。W-15 已验证自动发现、识别、扫描、无新照片退出 0 |

### 6.4 已知问题与风险

| 编号 | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R-01 | Windows OpenSSH 的 `scp` 盘符路径解析 | 上传失败 | 已改为 sftp 单文件回退；W-06/W-09/W-11/W-15 实机验证通过 |
| R-02 | `msvcrt.locking` 语义与 POSIX 不同 | 锁行为不一致 | 2026-12-06 Windows 实机发现读取锁定字节会抛 `PermissionError`，已改用 `os.fstat` 判断文件大小并重新验证 |
| R-03 | Windows 缺少 IANA 时区数据 | `ZoneInfo` 异常 | Phase 1 增加 `tzdata` |
| R-04 | 空卡语义变化影响 udev | 回归 | `require_photos` 默认保持 True |
| R-05 | 轮询完整遍历 SD 卡 | I/O 浪费 | 检测短路、只检查 DCIM |
| R-06 | W-09 真实 SD 卡首次未通过 | `mv` 超时误报导致首次退出 1 | 已关闭：修复后重测 2/2，退出 0 |
| R-09 | 远端 `mv` 使用固定 10 秒超时 | 慢 NAS 上重命名实际成功却报失败，导致退出 1 与账本缺事件 | 已改为 60 秒并在超时后检查最终文件；单元测试覆盖，W-09 重测确认 |
| R-07 | Windows 长路径限制 | 极端路径失败 | 文档说明；必要时后续处理 |
| R-08 | OpenSSH Client 未安装 | 无法上传 | 启动预检 + Phase 6 `ssh-keygen` 明确提示 |
| R-10 | 默认 22 端口的 `known_hosts` 查找规则未在实机 NAS 上验证 | 22 端口环境可能误报主机密钥缺失 | 规则与 OpenSSH 一致，且已有 22/非 22 端口单元测试；实机验收环境为 2222 端口 |

### 6.5 文件变更索引

| 阶段 | 文件 | 变更摘要 |
|---|---|---|
| 规划 | `docs/watch-mode-tracking.md` | 新建跟踪文档 |
| Phase 1 | `src/snapsync/locking.py` | 按平台拆分文件锁：POSIX `flock` / Windows `msvcrt.locking`，保留公共 API |
| Phase 1 | `src/snapsync/ledger.py` | 主机名改用 `platform.node()` 并增加 `socket.gethostname()` / `"unknown"` 兜底 |
| Phase 1 | `pyproject.toml` | 增加 Windows 平台 `tzdata` 依赖 |
| Phase 1 | `uv.lock` | 锁定 `tzdata` 包 |
| Phase 1 | `tests/test_locking.py` | 增加跨平台锁测试与 Windows 专属测试（非 Windows 跳过） |
| Phase 1 | `tests/test_ledger.py` | 增加主机 ID 兜底与 `ZoneInfo("Asia/Shanghai")` 测试 |
| Phase 1 | `docs/watch-mode-tracking.md` | 更新 Phase 1 任务、状态、日志与文件索引 |
| Phase 2 | `src/snapsync/detector.py` | 容量改用 `shutil.disk_usage`；挂载/卸载/查找挂载点平台化与异常兜底 |
| Phase 2 | `src/snapsync/audio.py` | Windows 使用 `winsound.Beep`，失败静默降级；POSIX 行为保留 |
| Phase 2 | `src/snapsync/cache.py` | SSD 检测平台化，Windows 保守返回 True，命令缺失不告警 |
| Phase 2 | `tests/test_detector.py` | 容量测试改用 `shutil.disk_usage` mock，增加 Windows 平台分支与命令缺失测试 |
| Phase 2 | `tests/test_edge_cases.py` | 容量异常测试改用 `shutil.disk_usage` |
| Phase 2 | `tests/test_audio.py` | 增加 Windows `winsound` 分支与静默降级测试 |
| Phase 2 | `tests/test_cache.py` | 增加 Windows 与 `findmnt` 缺失测试 |
| Phase 2 | `docs/watch-mode-tracking.md` | 更新 Phase 2 任务、状态、日志与文件索引 |
| Phase 3 | `src/snapsync/results.py` | 新增 `SyncStatus` 枚举与 `SyncResult` 结果对象，提供退出码映射 |
| Phase 3 | `src/snapsync/main.py` | `run()` 返回 `SyncResult`，支持显式挂载点与 `require_photos`，统一卸载出口与异常兜底 |
| Phase 3 | `src/snapsync/detector.py` | `detect_camera_sd_card` 增加 `require_photos` 语义；`unmount_sd_card` 增加 `allow_sudo` 控制 |
| Phase 3 | `src/snapsync/cli.py` | `cmd_sync` 按 `run()` 结果返回退出码 |
| Phase 3 | `src/snapsync/config.py` | 增加 `sd_card.eject_after_sync` 默认值与合法值校验 |
| Phase 3 | `tests/test_results.py` | 新增结果对象与退出码测试 |
| Phase 3 | `tests/test_main.py` | 覆盖成功、空卡、无新照片、NAS/账本失败、显式挂载点、异常与卸载策略 |
| Phase 3 | `tests/test_cli.py` | 覆盖 `sync` 成功返回 0、失败返回 1 |
| Phase 3 | `tests/test_detector.py` | 覆盖 `require_photos` 两种识别语义 |
| Phase 3 | `tests/test_config.py` | 覆盖 `eject_after_sync` 默认值与非法值回退 |
| Phase 3 | `docs/watch-mode-tracking.md` | 更新 Phase 3 任务、状态、日志与文件索引 |
| Phase 4 | `src/snapsync/mounts.py` | 新增 Linux/Windows 候选挂载点发现，去重排序并安全跳过不可访问目录 |
| Phase 4 | `src/snapsync/config.py` | 增加 `watch` 配置节默认值与 `watch` 属性 |
| Phase 4 | `src/snapsync/detector.py` | 照片检查改为短路，找到第一张匹配照片即返回 |
| Phase 4 | `tests/test_mounts.py` | 新增 Linux 根目录发现、去重排序及 Windows ctypes 盘符枚举测试 |
| Phase 4 | `tests/test_config.py` | 覆盖 `watch` 默认配置与旧配置补齐 |
| Phase 4 | `tests/test_detector.py` | 覆盖照片检查短路与 `require_photos=False` 不扫描照片 |
| Phase 4 | `docs/watch-mode-tracking.md` | 更新 Phase 4 任务、状态、日志与文件索引 |
| Phase 5 | `src/snapsync/watch.py` | 新增 watch 单次流程：预检、轮询、稳定确认、持锁同步与退出码 |
| Phase 5 | `src/snapsync/cli.py` | 增加 `watch` 子命令及 `--timeout` / `--interval` / `--mount-point` / `--no-eject` |
| Phase 5 | `src/snapsync/config.py` | 增加 `WatchSettings`、`watch_settings()` 校验与卸载策略覆盖方法 |
| Phase 5 | `src/snapsync/main.py` | `run()` 支持传入已加载配置对象，保留 watch 的临时覆盖（D-11） |
| Phase 5 | `README.md` | 增加 watch 模式配置、命令、单次语义与退出码文档 |
| Phase 5 | `tests/test_watch.py` | 新增超时、插卡、U 盘、空卡、多卡、锁等待、失败、Ctrl+C、挂载点与卸载覆盖测试 |
| Phase 5 | `tests/test_cli.py` | 覆盖 watch 参数解析、子命令前后 `--config` 与退出码透传 |
| Phase 5 | `tests/test_config.py` | 覆盖 watch 配置默认值、非法值与卸载策略覆盖 |
| Phase 5 | `docs/watch-mode-tracking.md` | 更新 Phase 5 任务、状态、日志、决策与文件索引 |
| 测试补强 | `tests/test_main.py` | 补充结果映射、异常、设备名、配置对象、日志与本地缓存分支测试 |
| 测试补强 | `tests/test_cli.py` | 补充 status、ledger、rebuild、reconcile、audit、restore、ignore 命令测试 |
| 测试补强 | `tests/test_config.py` | 补充默认路径、配置类型兜底与 `watch_settings` 边界测试 |
| 测试补强 | `tests/test_detector.py` | 补充容量异常、命令缺失与无 sudo 卸载分支测试 |
| 测试补强 | `tests/test_mounts.py` | 补充用户回退、权限异常、非法配置与 Windows 盘符异常测试 |
| 测试补强 | `tests/test_watch.py` | 补充辅助函数、无效挂载点、known_hosts 缺失与卸载覆盖失败测试 |
| 测试补强 | `docs/watch-mode-tracking.md` | 追加测试补强会话记录与文件索引 |
| Phase 6 | `src/snapsync/remote.py` | Windows 禁用 SSH 连接复用、`ControlPath` 改用临时目录、`ssh-keygen` 缺失明确报错 |
| Phase 6 | `src/snapsync/uploader.py` | Windows 单文件改用 `sftp put`，本地路径统一 `Path.as_posix()`，批量 SFTP 逻辑复用批处理封装 |
| Phase 6 | `tests/test_remote.py` | 增加 Windows 连接复用禁用、可移植 ControlPath 与 ssh-keygen 缺失测试 |
| Phase 6 | `tests/test_uploader.py` | 增加 Windows sftp 单文件回退、失败/超时与含空格路径测试 |
| Phase 6 | `README.md` | 增加 Windows OpenSSH Client 前置条件与 sftp 回退说明 |
| Phase 6 | `docs/watch-mode-tracking.md` | 更新 Phase 6 任务、状态、日志与文件索引 |
| Phase 7 | `tests/test_integration_watch.py` | 新增真实临时 SD 卡 + 本地模拟 NAS 的 watch 集成测试，覆盖挂载点、超时、卸载、失败退出码与 status 并发 |
| Phase 7 | `README.md` | 增加 Linux 桌面快速开始、Windows 安装步骤、平台行为与启动脚本说明 |
| Phase 7 | `scripts/snapsync-watch.sh` | 新增 Linux 桌面 watch 启动脚本，检查 uv 并透传参数与退出码 |
| Phase 7 | `scripts/snapsync-watch.cmd` | 新增 Windows watch 启动脚本，检查 uv、透传参数与退出码 |
| Phase 7 | `docs/watch-mode-tracking.md` | 更新 Phase 7 任务、状态、日志、冒烟清单与文件索引 |
| Phase 8 | `docs/windows-test-plan.md` | 新增 Windows 实机验收指南：环境、配置、逐项命令、通过标准与记录模板 |
| Phase 8 | `scripts/windows/config.win-e2e.example.yaml` | 新增隔离测试配置模板，覆盖 NAS、账本、本地缓存与日志路径 |
| Phase 8 | `scripts/windows/setup-win-e2e.ps1` | 新增测试环境初始化脚本，生成配置、模拟卡与隔离目录 |
| Phase 8 | `scripts/windows/run-win-smoke.ps1` | 新增 Windows 自动化冒烟脚本，运行导入、ZoneInfo、CLI 与 pytest |
| Phase 8 | `README.md` | 增加 Windows 实机验收指南入口与 Windows 工具目录说明 |
| Phase 8 | `docs/watch-mode-tracking.md` | 更新 Phase 8 准备任务、状态、会话日志、决策与文件索引 |
| Phase 8 | `src/snapsync/locking.py` | 修复 Windows 字节范围锁冲突时读取锁定字节抛 `PermissionError` 的问题，改用 `os.fstat` 判断文件大小 |
| Phase 8 | `src/snapsync/remote.py` | `LocalBackend.list_files()` 相对路径统一使用 POSIX 风格，保持远程路径约定 |
| Phase 8 | `tests/test_audio.py` | POSIX beep 分支测试显式设置 `IS_WINDOWS=False`，Windows 分支测试保留 |
| Phase 8 | `tests/test_cache.py` | POSIX findmnt/sysfs 分支测试显式设置 `IS_WINDOWS=False` |
| Phase 8 | `tests/test_detector.py` | POSIX mount/umount/findmnt 分支测试显式设置 `IS_WINDOWS=False`，挂载点断言改为跨平台比较 |
| Phase 8 | `tests/test_edge_cases.py` | POSIX mount 分支测试显式设置 `IS_WINDOWS=False` |
| Phase 8 | `tests/test_mounts.py` | Linux 候选卷扫描测试显式设置 `IS_WINDOWS=False` |
| Phase 8 | `tests/test_remote.py` | POSIX 连接复用分支显式测试，Windows 分支保留；ControlPath 断言跨平台化 |
| Phase 8 | `tests/test_uploader.py` | POSIX scp 回退分支显式测试，Windows sftp 分支测试保留 |
| Phase 8 | `scripts/windows/run-win-smoke.ps1` | `uv sync` 改为 `--quiet`，避免 PowerShell 5.1 将正常 stderr 显示为 `NativeCommandError` |
| Phase 8 | `src/snapsync/remote.py` | `check_known_host()` 按 OpenSSH 规则处理 22 端口纯主机名与非默认端口 `[host]:port` |
| Phase 8 | `tests/test_remote.py` | 增加 22 端口使用纯主机名、非默认端口使用 `[host]:port` 的断言 |
| Phase 8 | `scripts/windows/setup-win-e2e.ps1` | 根据端口生成正确的主机密钥检查命令 |
| Phase 8 | `README.md` | Windows SSH 准备步骤改为 22 端口使用纯主机名检查 |
| Phase 8 | `docs/windows-test-plan.md` | 主机密钥检查命令按默认/非默认端口区分 |
| Phase 8 | `docs/watch-mode-tracking.md` | 记录 Windows 测试基线修复、W-01 通过、决策 D-13/D-14 与风险更新 |
| Phase 8 | `docs/watch-mode-tracking.md` | 回填 Windows 实机验收 W-01/02/03/05/06/07/08/10/11/12/13/14、NAS 上传与启动脚本结果 |
| Phase 8 | `docs/watch-mode-tracking.md` | 回填 W-04 Ctrl+C 实测结果：退出 130，日志“用户中断，退出 watch” |
| Phase 8 | `docs/watch-mode-tracking.md` | 回填 W-09 真实 SD 卡结果：1562/1564 成功，2 张 `mv` 超时误报，W-09 未通过 |
| Phase 8 | `docs/watch-mode-tracking.md` | 回填 W-09 修复后重测：补传 2/2 成功，退出 0，status processed=1567 |
| Phase 8 | `src/snapsync/uploader.py` | 远端 `mv` 超时延长到 60 秒；超时后检查最终文件，已存在则按成功处理 |
| Phase 8 | `tests/test_uploader.py` | 增加 `mv` 超时但文件存在、超时且文件缺失、存在性检查超时 3 个测试 |
| Phase 8 | `tests/test_integration_watch.py` | 集成测试固定 `mounts.IS_WINDOWS=False`，避免真实盘符混入候选卷 |
| Phase 8 | `docs/watch-mode-design.md` | 新增最终功能设计文档，覆盖 CLI/配置、状态机、模块架构、平台差异、测试验收与限制 |
| Phase 8 | `README.md` | 增加最终设计文档入口与项目结构条目 |
| Phase 8 | `docs/windows-test-plan.md` | 增加 6.14 自动盘符枚举步骤与 W-15 记录项 |
| Phase 8 | `docs/watch-mode-tracking.md` | 回填 W-15 自动枚举结果，标记 Phase 8 DONE |

后续每个阶段完成后，在此表追加文件与摘要。

---

## 7. 最终设计文档合并要求

所有阶段完成后，Phase 8 必须生成 `docs/watch-mode-design.md`。该文档面向使用者和维护者，不应包含“当前进行到第几阶段”这类过程信息。

建议章节：

1. 背景与目标
2. 非目标与限制
3. 用户场景
4. CLI 与配置
5. 单次 watch 行为流程
6. 模块架构
7. Linux/Windows 平台适配
8. 挂载发现与相机卡识别
9. 同步结果与退出码
10. 锁、并发与维护任务
11. 卸载策略
12. SSH 安全与 Windows 前置条件
13. 失败处理与边界情况
14. 测试与验收
15. 已知限制与未来扩展

跟踪文档保留为实施历史，不删除。

---

## 8. 附录

### 附录 A：常用命令

```bash
# 安装依赖
uv sync

# 全量测试
uv run pytest -q

# 代码检查
uv run ruff check src tests
uv run ruff format --check src tests

# 类型检查
uv run mypy src

# 针对性测试示例
uv run pytest tests/test_locking.py -q
uv run pytest tests/test_watch.py -q

# 手动运行
uv run snapsync watch
uv run snapsync watch --mount-point /media/user/SD_CARD
uv run snapsync watch --timeout 600
```

Windows PowerShell 使用同样的 `uv run ...` 命令。

### 附录 B：Windows 实机冒烟测试清单

> 仅在真实 Windows 环境执行；结果记录到“会话日志”。
> 详细命令、测试配置模板、通过标准与结果记录表见
> [`docs/windows-test-plan.md`](../windows-test-plan.md)。

- [x] 安装 Python 3.11+（实机为 3.12.10）；
- [x] 安装 uv（实机为 0.13.13）；
- [x] 启用 OpenSSH Client（实机为 OpenSSH_for_Windows_9.5p2）；
- [x] 确认 `ssh`、`sftp`、`ssh-keygen` 均在 `PATH` 中；
- [x] `uv sync` 成功；
- [x] `uv run python -c "import snapsync.cli"` 成功；
- [x] `uv run python -c "from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')"` 成功；
- [x] `run-win-smoke.ps1 -IncludeLint` 全部通过（W-01）；
- [x] Windows 全量 pytest：423 passed, 1 skipped；ruff 与 mypy 通过；
- [x] 配置测试配置 `D:\SnapSync\snapsync-win-test\config.yaml`：NAS、密钥、known_hosts；
- [x] 使用 `--config` 指向包含空格的配置文件路径时仍能启动（W-11）；
- [x] `uv run snapsync status` 成功；
- [x] 插入真实 SD 卡，确认盘符 `E:\`（59.6GB，1564 张）；
- [x] `uv run snapsync watch --mount-point E:\` 识别并同步（首次 1562/1564；修复 `mv` 超时后重测补传 2/2，退出 0）；
- [x] `scripts\snapsync-watch.cmd` 可启动并透传退出码（用模拟卡 `SD_CARD` 验证，退出 0）；
- [x] 上传后 NAS 文件存在且账本新增事件（W-06；W-09 的 1564 张均已入账）；
- [x] 退出码为 0（W-06 / W-10 / W-11；W-09 重测为 0）；
- [x] 再次运行同一张卡：无新照片，退出 0（W-10）；
- [x] 空卡：报告无照片，退出 0（W-07）；
- [x] 普通 U 盘：忽略并等待（W-08，退出 3）；
- [x] `--timeout` 无卡：退出 3（W-02）；
- [x] 缺少 OpenSSH 或命令不在 `PATH`：启动退出 2，并有安装提示（W-03）；
- [x] 含空格路径的本地缓存/临时目录：上传成功（W-11）；
- [x] 等待期间运行 `snapsync status`：不被阻塞（W-05，约 1.2 秒）；
- [x] 另一任务持锁时：等待后同步（W-12，约 17 秒后退出 0）；
- [x] 日志无 `fcntl`、`os.uname`、`df`、`findmnt`、`udisksctl`、`sudo`、`beep` 崩溃（W-14）；
- [x] 同步完成后卡仍挂载（Windows 不自动卸载，W-13）；
- [x] Ctrl+C 返回 130（W-04，实测日志“用户中断，退出 watch”，`$LASTEXITCODE=130`）。
- [x] 不传 `--mount-point` 时自动枚举真实盘符：`E:\` 被发现，扫描 1564 张、无新照片、退出 0（W-15）；
- [x] `include_fixed_drives=true` 时固定盘进入候选（只做只读枚举验证，未对系统盘执行同步）。

### 附录 C：需求追踪矩阵

| 需求 | 阶段 |
|---|---|
| FR-01 启动预检 | Phase 5 |
| FR-02 启动扫描 | Phase 5 |
| FR-03 轮询 | Phase 4、Phase 5 |
| FR-04 候选卷发现 | Phase 4 |
| FR-05 触发判定 | Phase 3、Phase 4 |
| FR-06 稳定等待 | Phase 5 |
| FR-07 单次同步 | Phase 5 |
| FR-08 操作锁 | Phase 1、Phase 5 |
| FR-09 同步结果与退出 | Phase 3、Phase 5 |
| FR-10 卸载策略 | Phase 2、Phase 3 |
| FR-11 日志与提示 | Phase 2、Phase 5 |
| FR-12 Ctrl+C | Phase 5 |
| 平台适配 | Phase 1、Phase 2、Phase 4、Phase 6 |
| 兼容性 | 全部阶段 |
| 验收矩阵 | Phase 5、Phase 7、Phase 8 |

---

## 9. 文档维护约定

- 本文档是实施期间唯一任务清单；
- 阶段完成后只追加记录，不删除历史；
- 需求变化必须更新“需求规格”和“决策记录”；
- 最终设计文档生成后，本文档保留为实施审计记录；
- 如果某阶段被跳过，必须在“阶段状态”和“决策记录”中说明原因。
