# SnapSync

相机 SD 卡照片自动同步到 NAS 的工具。

SnapSync 会在相机卡插入后自动识别卡内容、筛选新照片、上传到 NAS，并在
NAS 上维护一个只追加账本，避免重复上传。它不依赖特定读卡器型号，内置
SD 卡槽和任意 USB 读卡器都可以使用。

## 文档导航

| 文档 | 内容 |
|---|---|
| 本文件 | 安装、配置、使用、FAQ |
| [`docs/development.md`](docs/development.md) | 开发文档与技术手册：开发环境、流水线、扩展、测试、构建 |
| [`docs/progress.md`](docs/progress.md) | 当前开发进度、待验收/未实现清单与质量指标 |
| [`docs/README.md`](docs/README.md) | 文档索引与各文档的权威范围 |
| [`docs/ledger-design.md`](docs/ledger-design.md) | 账本、恢复与定时维护设计 |
| [`docs/fast-skip-design.md`](docs/fast-skip-design.md) | 已知照片快速跳过设计 |
| [`docs/card-detection-design.md`](docs/card-detection-design.md) | 相机卡识别与自动触发设计 |
| [`docs/watch-mode-design.md`](docs/watch-mode-design.md) | 本地 `watch` 模式设计 |
| [`docs/audio-notification-design.md`](docs/audio-notification-design.md) | 声音提示与桌面通知设计 |

## 功能特性

- **自动触发**：通过 udev 规则检测候选存储卷，程序内根据卡内容识别相机卡
- **本地 `watch` 模式**：不依赖 udev/systemd，启动后等待相机卡，同步一次后退出，适合桌面 Linux 与 Windows
- **SHA-256 内容识别**：通过文件内容哈希精确识别新增照片，避免重复上传
- **已知照片快速跳过**：基于本地卡片清单和账本元数据跳过已上传照片，避免重复完整读取 SD 卡
- **NAS 只追加账本**：在 NAS 上记录“已处理”的内容哈希，删除 NAS 文件不会导致下次重传
- **可重建缓存**：本地 SQLite 只是缓存，可随时从 NAS 账本重建
- **任意读卡器识别**：不依赖 USB 读卡器型号，内置 SD 卡槽与任意 USB 读卡器均可
- **动态挂载点检测**：自动枚举真实挂载卷，无需配置固定挂载点
- **EXIF 时间提取**：从照片 EXIF 数据中读取真实拍摄时间，而非文件修改时间
- **GPS 时区推断**：根据照片 GPS 坐标自动推断拍摄时区，支持“同一天同一时区”推断规则（GPS 只在内存中使用，不写入账本和日志）
- **本地缓存加速**：先将 SD 卡新照片批量复制到本地 SSD，再并行上传到 NAS，显著提升速度
- **自动重命名**：根据拍摄时间生成唯一文件名（格式：`YYYYMMDD_HHMMSS_mmm_原文件名`）
- **安全上传**：使用临时文件策略，避免上传途中断导致文件损坏
- **断点续传**：支持上传中断后继续
- **声音与通知**：桌面端播放提示音并发送系统通知；无桌面时回退主板蜂鸣器
- **定时维护**：每日对账、每周全量哈希审计，与插卡同步通过本地锁串行化
- **日志记录**：完整的操作日志，支持日志轮转

## 平台支持与验证状态

| 项目 | 状态 |
|---|---|
| Linux 内置 mmc 读卡器识别 | ✅ 已实机验证 |
| Linux USB 读卡器识别 | ✅ 已实机验证 |
| 同一张卡在内置/USB 读卡器之间保持一致标识 | ✅ 已实机验证 |
| 普通 U 盘拒绝 | ✅ 已实机验证（两个分区） |
| U 盘 udev 静默退出、不访问 NAS、不响铃 | ✅ 已实机验证 |
| 相机卡 udev 自动触发 | ✅ 已实机验证 |
| 快速跳过与滚动校验 | ✅ 已实机验证（559 张 trusted，0 新建） |
| 自动卸载 | ✅ 已实机验证（`udisksctl -b`） |
| 操作锁冲突警告 | ✅ 已实机验证 |
| Linux 桌面声音与系统通知 | ✅ 实机验证（watch 与 udev 登录态） |
| udev 服务下的声音与通知 | ✅ 已实机验证（用户登录状态） |
| Windows `watch` | ✅ 已实机验证（2026-12-11，Python 3.14；内置与 USB 读卡器，1790 张真实上传） |
| Windows 桌面通知 | ✅ 已实机验证（2026-12-11；未注册 AUMID 时自动回退气泡，中文/多行/特殊字符正常） |
| 真实 RAW-only 卡 | ⏳ 待实机验证（本轮真实卡含 18 个 NEF，随 JPG 一并上传成功） |
| 多张相机卡同时插入告警 | ⏳ 待实机验证 |
| 多卡队列 | ⏳ 下一阶段，未实现 |

Linux 识别验收明细见
[`docs/card-detection-design.md`](docs/card-detection-design.md) 第 18 节；
Windows `watch` 验收明细见
[`docs/watch-mode-design.md`](docs/watch-mode-design.md) 第 14.2 节；
开发侧的统一状态说明见
[`docs/development.md`](docs/development.md) 第 9.5 节。

## 安装

### 依赖要求

- Python 3.14+
- uv（Python 包管理工具）
- systemd（仅 udev 自动触发模式需要；`snapsync watch` 不需要）
- Windows 本地 `watch` 模式需要系统 OpenSSH Client（见下文）

### 安装步骤

```bash
# 克隆项目
cd /path/to/SnapSync

# 安装依赖
uv sync

# 激活虚拟环境
source .venv/bin/activate
```

## 配置

### 1. 基础配置

首次运行会自动生成配置文件到 `~/.config/snapsync/config.yaml`：

```yaml
# NAS配置
nas:
  host: "YOUR_NAS_HOST"        # NAS IP地址或主机名
  port: 22                      # SSH端口（建议使用非标准端口）
  username: "YOUR_NAS_USER"     # SSH用户名
  key_path: "~/.ssh/id_ed25519" # SSH密钥路径
  remote_path: "/volume1/Photos"  # 唯一上传目录
  known_hosts: "~/.ssh/known_hosts"  # 固定主机密钥
  strict_host_key_checking: true     # 主机密钥不匹配时直接失败
  batch_mode: true                   # 禁止交互式密码提示

# 存储/卸载配置
storage:
  eject_after_sync: "auto"      # 同步后卸载策略：auto / always / never

# 本地 watch 模式配置
watch:
  poll_interval_sec: 1.0        # 轮询间隔（秒）
  settle_sec: 2.0               # 识别后等待挂载稳定的时间（秒）
  timeout_sec: 0                # 等待有效卡的超时，0 表示无限

# 账本配置（NAS 上的只追加账本）
ledger:
  remote_path: "/volume1/.snapsync/ledger"     # NAS 账本根目录
  local_dir: "~/.local/share/snapsync/ledger"    # 本地账本镜像
  outbox_dir: "~/.local/share/snapsync/outbox"   # 待推送段
  host_id: ""                                    # 空则自动生成
  verify_segments: true                           # 校验段的 .sha256
  segment_max_events: 500                         # 单个段最大事件数

# 本地 SQLite 缓存（可删除重建，不是真相来源）
database:
  path: "~/.local/share/snapsync/cache.db"
  manifest_path: ""  # 空则使用 cache.db 同目录下的 manifest.db

# 日志配置
logging:
  level: "INFO"                                  # 日志级别
  file: "~/.local/share/snapsync/logs/snapsync.log"  # 日志文件路径
  max_size_mb: 10                                # 单个日志文件最大大小
  backup_count: 5                                # 保留的历史日志文件数

# 声音提示
sound:
  mode: "auto"                                   # auto / desktop / buzzer / off
  volume: 0.8                                    # 桌面音频音量 0.0–1.0
  success_pattern: "rising"                      # 成功提示音模式
  failure_pattern: "falling"                     # 失败提示音模式

# 桌面通知
notifications:
  mode: "auto"                                   # auto / always / off
  timeout_sec: 6                                 # 通知停留时间
  notify_started: true                           # 开始同步时通知
  notify_no_photos: true                         # 无新照片时是否通知
  notify_ejected: true                           # 自动卸载 SD 卡后通知
  show_mount_point: true                         # 通知正文是否显示挂载点

# 时区配置
timezone: "Asia/Shanghai"                        # 默认时区（当无法从GPS推断时使用）

# 性能配置
performance:
  use_local_cache: true                          # 是否使用本地缓存加速上传
  cache_dir: "~/.cache/snapsync"                 # 本地缓存目录
  max_cache_size_gb: 20                          # 本地缓存上限
  parallel_uploads: 4                            # 保留字段；当前 SFTP 批量模式忽略
  cleanup_on_success: true                       # 上传成功后自动清理缓存
  fast_skip_known: "auto"                        # 已知照片快速跳过：auto / off
  verify_sample: 50                              # 每次滚动校验的 trusted 照片数量
  full_hash_interval_days: 0                     # 超过多少天未全量时提示，0 表示关闭

# 审计配置
audit:
  nice: 19                                      # NAS 端哈希的 nice 值
  ionice_class: 3                               # NAS 端哈希的 ionice 等级
```

配置文件路径也可以通过 `--config` 指定，例如
`snapsync --config ~/snapsync.yaml watch`。配置会与默认值深度合并，
旧文件缺少的新字段会自动补齐。

### 2. 时区处理说明

SnapSync 支持智能时区处理，确保照片重命名使用正确的“拍摄时当地时间”：

1. **GPS 时区推断**：如果照片包含 GPS 坐标，程序会根据坐标自动推断拍摄时区
2. **同一天推断**：如果同一天的其他照片有 GPS 信息，没有 GPS 的照片会继承该时区
3. **默认时区**：如果无法推断，使用配置文件中的 `timezone` 设置

这意味着即使你在不同时区旅行（如从北京到东京），每张照片都会使用正确的
当地时间重命名。GPS 坐标只在内存中使用，不写入账本和日志。

### 3. 性能与缓存说明

SnapSync 采用“先筛选，再缓存”的策略：先扫描文件列表，用本地清单和账本
元数据跳过已处理照片，只把新照片复制到本地 SSD，再并行上传。

主要配置：

- `use_local_cache`：是否启用本地缓存（默认开启）
- `cache_dir`：缓存目录，建议放在 SSD
- `max_cache_size_gb`：缓存上限；超过时会自动分批
- `cleanup_on_success`：上传成功后清理缓存
- `fast_skip_known`：`auto` 使用快速跳过，`off` 关闭
- `verify_sample`：每次滚动校验的已信任照片数量
- `full_hash_interval_days`：超过多少天未全量哈希时提示，0 表示关闭

已知照片快速跳过的原理、漏传概率和边界见
[`docs/fast-skip-design.md`](docs/fast-skip-design.md)。

### 4. 配置 udev 自动触发

安装 udev 规则和 systemd 服务，实现插入读卡器时自动运行：

```bash
# 安装 udev 规则和 systemd 服务
sudo scripts/install-udev.sh

# 验证安装（非 root 可做静态检查；用 sudo 才能做完整规则匹配）
sudo scripts/diagnose-udev.sh
```

**当前 udev 规则配置**：

- 宽匹配内置 mmc/SD、USB 存储和 `ID_DRIVE_FLASH_SD` 卷；
- 不再依赖特定 USB 读卡器的 VID/PID；
- 普通 U 盘也会触发服务，但程序内识别会静默拒绝，不响铃、不访问 NAS；
- 已有 SnapSync 任务运行时，新进程输出 WARNING 后退出，不排队。

> **桌面端注意**：udev 服务只能在 SD 卡已被系统挂载时同步。Ubuntu 登录
> 界面不会自动挂载可移动介质，因此用户未登录时插卡，服务会等待约 10 秒后
> 良性退出，不上传、不响铃、不通知。桌面用户请在登录后插卡，或使用
> `snapsync watch`。无头服务器通过 `/etc/fstab`、systemd mount 等系统级
> 方式挂载时不受此限制。

**查看设备信息**：

```bash
udevadm info --query=property --name=/dev/mmcblk0p1
udevadm info --query=property --name=/dev/sda1
```

> udev 规则为什么宽匹配、为什么在程序内识别，见
> [`docs/card-detection-design.md`](docs/card-detection-design.md) 第 6 节。

## 使用方法

### 自动模式（推荐）

配置好 udev 规则后，只需：

1. 插入 USB 读卡器（含相机 SD 卡）
2. 程序自动运行，完成照片上传
3. 听到提示音或看到系统通知表示完成

> 桌面端需要用户已登录：Ubuntu 登录界面不会自动挂载 SD 卡，此时插卡
> 不会上传；请在登录后插卡，或使用 `snapsync watch`。

**查看运行日志**：

```bash
sudo journalctl -u snapsync-trigger@* -f
```

### 手动模式

```bash
# 激活虚拟环境
source .venv/bin/activate

# 运行程序（自动检测挂载点）
snapsync

# 或指定设备名称
snapsync sync sda1
```

### 识别诊断

```bash
# 只读检查当前候选卷，不访问 NAS、不上传
snapsync inspect

# 检查指定挂载点/盘符
snapsync inspect /media/user/ABCD-1234
snapsync inspect E:\

# 机器可读输出
snapsync inspect --json
snapsync inspect /media/user/ABCD-1234 --json --verbose
```

`inspect` 会输出 strict / balanced / manual 三种识别结果和拒绝原因，
适合排查“为什么这张卡没有被识别”。

### 快速跳过与全量校验

默认 `performance.fast_skip_known: auto` 会使用本地卡片清单跳过已处理照片。
需要更严格检查时：

```bash
# 强制对所有照片计算完整 SHA-256
snapsync sync --full-hash

# 等价别名
snapsync sync --no-fast-path

# 本次额外滚动校验 200 张 trusted 照片
snapsync sync --verify-sample 200

# 只分类，不哈希、不上传
snapsync sync --dry-run
```

`watch` 模式同样支持 `--full-hash`、`--no-fast-path`、`--verify-sample`
和 `--dry-run`。首次使用、换电脑或删除本地清单后，会全量哈希一次并建立
清单；之后同一张卡重复插入时走快速跳过。建议在同步后准备格式化 SD 卡前
运行一次全量模式。

### 本地 `watch` 模式（推荐桌面用户）

不依赖 udev / systemd，先在终端启动程序，再插入相机 SD 卡，同步完成后
程序自动退出。适合普通 Linux 桌面与 Windows 电脑。

#### Linux 桌面快速开始

Linux 桌面使用 udisks2 等机制自动挂载读卡器即可，程序会扫描
`/media/<当前用户>`、`/run/media/<当前用户>` 与 `/mnt` 的直接子目录。
普通用户直接运行，不需要 root，也不需要安装 udev 规则：

```bash
cd /path/to/SnapSync
uv sync

# 方式一：直接运行
uv run snapsync watch

# 方式二：使用启动脚本（参数会原样传给 snapsync watch）
./scripts/snapsync-watch.sh
./scripts/snapsync-watch.sh --timeout 600
./scripts/snapsync-watch.sh --mount-point /media/user/SD_CARD --no-eject
```

如果已经配置了 udev / systemd，可以继续使用原有自动触发方式，两者互不影响。

#### 常用命令

```bash
# 等待任意相机卡，同步一次后退出
snapsync watch

# 最多等待 600 秒；超时仍未插卡则退出码为 3
snapsync watch --timeout 600

# 只检查指定挂载点（不做平台枚举）
snapsync watch --mount-point /media/user/SD_CARD

# Windows 盘符
snapsync watch --mount-point E:\

# 本次运行不卸载 SD 卡
snapsync watch --no-eject

# 配置文件可放在子命令之前或之后
snapsync --config ~/snapsync.yaml watch
snapsync watch --config ~/snapsync.yaml
```

#### 行为说明

- **只同步一次**：等待 → 识别 → 同步 → 退出，不会常驻，也不会继续等待下一张卡；
- **不区分启动前后插卡**：启动时卡已插入会立即处理，启动后插入会轮询发现；
- 普通 U 盘会被忽略并继续等待；“有 DCF 子目录的空相机卡”会进入同步流程
  并报告“无照片”；
- 同时插入多张有效卡时，按路径顺序识别并处理第一张相机卡，其余记录日志后忽略；
- 空闲等待不持有操作锁，因此不会阻塞 `snapsync status`；
- 真正同步时使用与 udev 模式相同的本地操作锁；若锁被其他任务占用，
  当前版本不支持并发，`watch` 会输出警告并退出（退出码 1）；
- 卸载策略由 `storage.eject_after_sync` 控制，`--no-eject` 可强制本次不卸载：
  - `auto`：Linux 只尝试 `udisksctl unmount`，Windows 不操作；
  - `always`：按平台能力尝试，Linux 可回退到 `sudo umount`；
  - `never`：不卸载。

#### Windows 安装步骤

1. 安装 Python 3.14 或更高版本：从
   <https://www.python.org/downloads/windows/> 下载安装，安装时勾选
   “Add python.exe to PATH”，然后在 PowerShell 中确认：
   ```powershell
   python --version
   ```
2. 安装 uv。在 PowerShell 中执行官方安装命令，然后重新打开终端确认：
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   uv --version
   ```
3. 启用系统 OpenSSH Client：打开“设置 → 应用 → 可选功能 → 添加可选功能”，
   搜索并安装“OpenSSH Client”，然后确认三个命令都可用：
   ```powershell
   ssh -V
   where ssh sftp ssh-keygen
   ```
4. 准备 SSH 密钥与 `known_hosts`：
   ```powershell
   # 生成密钥（已有可跳过）
   ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"

   # 将生成的 .pub 文件内容加入 NAS 的 ~/.ssh/authorized_keys

   # 首次手动连接，核对 NAS 主机指纹后输入 yes，写入 known_hosts
   ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST

   # 确认主机密钥已写入（22 端口用纯主机名；非 22 端口用 [host]:port）
   ssh-keygen -F "YOUR_NAS_HOST"

   # 非默认端口示例：ssh-keygen -F "[YOUR_NAS_HOST]:2222"
   ```
   SnapSync 始终使用 `StrictHostKeyChecking=yes` 与 `BatchMode=yes`，
   不会关闭主机密钥校验，也不会交互式询问密码。
5. 配置文件位置：默认是
   `C:\Users\<用户名>\.config\snapsync\config.yaml`，首次运行会自动生成；
   也可以通过 `--config` 指定其他路径。YAML 中建议使用正斜杠或单引号路径：
   ```yaml
   nas:
     key_path: 'C:/Users/you/.ssh/id_ed25519'
     known_hosts: 'C:/Users/you/.ssh/known_hosts'

   # 若 Windows 内置读卡器被识别为固定盘，可显式指定盘符：
   # uv run snapsync watch --mount-point E:\
   ```
6. 在项目目录运行：
   ```powershell
   cd C:\path\to\SnapSync
   uv sync
   uv run snapsync watch

   # 只处理指定盘符
   uv run snapsync watch --mount-point E:\

   # 或使用 Windows 启动脚本（参数会原样传给 snapsync watch）
   scripts\snapsync-watch.cmd --timeout 600
   ```

#### Windows 平台行为

- Windows 下不启用 SSH 连接复用（`ControlMaster` / `ControlPath` /
  `ControlPersist`），单文件上传使用 `sftp put`，避免 `scp` 把 `C:\...` 的盘符
  误判为远程主机；
- Windows 下不会自动卸载或弹出 SD 卡，同步完成后卡仍保持挂载；
- `watch` 通过 PowerShell Toast 发送开始/结果通知，Toast 不可用时回退气泡；
  `notifications` 下的开关与 Linux 语义一致，但不会出现“自动卸载”通知；
- 支持含空格的本地路径与配置路径；
- 不支持 PTP/MTP 相机协议，仅支持以磁盘形式挂载的读卡器；
- `watch` 是单次模式，不会常驻，也不会开机自启。

`watch` 模式的功能设计、平台差异、失败处理与验收记录见
[`docs/watch-mode-design.md`](docs/watch-mode-design.md)。

Windows 实机验收的完整步骤、测试配置模板、逐项判定标准与**2026-12-11
回归结果**见 [`docs/windows-test-plan.md`](docs/windows-test-plan.md) 第 0、8 节。

#### 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败（NAS 不可达、认证失败、上传失败等） |
| 2 | 参数、配置错误，或缺少 OpenSSH 命令 |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户按下 Ctrl+C 中断 |

### 工作流程

从用户视角，一次同步只有三步：

1. 插入相机 SD 卡（内置读卡器或任意 USB 读卡器）；
2. SnapSync 识别卡内容，筛选新照片并上传到 NAS；
3. 听到提示音或看到系统通知，卡片按配置卸载。

内部的挂载点解析、相机卡识别、账本拉取、快速跳过、缓存、上传和账本事件
写入流程见 [`docs/development.md`](docs/development.md) 第 4 节。

### 账本、缓存与恢复

- NAS 上的 `/.snapsync/ledger` 是唯一真相；本地
  `~/.local/share/snapsync/cache.db` 只是缓存，可删除重建。
- 在 NAS 照片应用里删除照片不会导致下次插卡重传；需要恢复时使用
  `snapsync restore <hash>`。
- 账本使用 SHA-256 记录已处理内容；EXIF 时间/时区会写入账本，GPS 不会落盘。
- 常用命令：

```bash
snapsync status                    # 查看缓存状态
snapsync ledger pull               # 拉取 NAS 账本
snapsync rebuild                   # 从本地账本镜像重建缓存
snapsync reconcile                 # 扫描 NAS 目录，更新 present
snapsync audit --hash              # 在 NAS 上做全量 SHA-256 校验
snapsync restore <hash>            # 允许某张照片重新上传
snapsync ignore --path FILE        # 忽略某张照片
snapsync ledger import --from-nas  # 从 NAS 已有照片初始化账本
```

完整的数据模型、删除/恢复语义和多机说明见
[`docs/ledger-design.md`](docs/ledger-design.md)。

### 定时维护（每日对账 / 每周审计）

Ubuntu Server 上可以安装两个 systemd timer：

- `snapsync-reconcile.timer`：每天 03:00 扫描 NAS 照片目录，更新 `present`
  状态，不读取文件内容；
- `snapsync-audit.timer`：每周一 04:00 在 NAS 上计算全部照片的 SHA-256，
  检查缺失、内容变化和未登记文件。

安装并启用：

```bash
sudo scripts/install-timers.sh
```

查看定时器和最近运行结果：

```bash
systemctl list-timers --all 'snapsync-*'
sudo journalctl -u snapsync-reconcile -n 100 --no-pager
sudo journalctl -u snapsync-audit -n 100 --no-pager
```

手动触发一次（不等待定时器）：

```bash
sudo systemctl start snapsync-reconcile.service
sudo systemctl start snapsync-audit.service
```

定时任务与插卡同步共用本地 `flock`：

- 插卡同步遇到其他任务正在运行时，立即退出并记录日志，避免 udev 任务堆积；
- 对账、审计等维护任务会等待同步结束后再执行，避免与上传争抢 I/O；
- 机器关机错过执行时间时，`Persistent=true` 会在下次开机后补跑。

卸载定时器（不会删除账本、照片、缓存或日志）：

```bash
sudo scripts/uninstall-timers.sh
```

### 声音与桌面通知

默认 `sound.mode: auto` 与 `notifications.mode: auto`：

- 有桌面会话时，优先播放合成提示音（`pw-play` / `paplay` / `aplay`），
  并发送系统通知；
- 无桌面、音频服务不可用或通知守护缺失时自动降级，不影响同步结果；
- 最后回退到主板蜂鸣器（`beep` / `/dev/console`），适合无头服务器。

声音：

- **成功**：上升音调（800Hz → 1000Hz → 1200Hz → 1500Hz）
- **失败**：下降音调（1200Hz → 1000Hz → 800Hz → 600Hz）
- `sound.mode`：`auto`（桌面优先、蜂鸣器兜底）、`desktop`（只用桌面音频）、
  `buzzer`（只用蜂鸣器）、`off`（静音）；
- `success_pattern` / `failure_pattern`：`rising`、`falling`、`double`、
  `none`，可用于只保留成功音或只保留失败音。

通知：

- `notifications.mode`：`auto`（有会话才发）、`always`（强制尝试）、`off`；
- `notify_started`：识别到相机卡、开始同步时通知；
- 成功、失败、无新照片会显示不同文案；失败使用 `critical` 紧急度并带原因；
- `notify_ejected`：同步结束且实际卸载 SD 卡后通知，并提示可通过
  `storage.eject_after_sync: "never"` 或 `--no-eject` 保留卡片；
- Windows `watch` 同样使用这些开关，通过 PowerShell Toast 发送；若 SnapSync
  的 AUMID 未注册（未创建开始菜单快捷方式），Windows 11 会静默丢弃 Toast，
  程序会自动回退为气泡通知（系统里显示为“Windows PowerShell 5.1”），
  不依赖 Linux 的 D-Bus；Windows 不会自动卸载卡片，因此不会出现卸载通知；
- `watch` 预检失败（缺少 OpenSSH、配置/参数错误）和等待超时会额外发送
  通知，同样受 `notifications.mode` 控制；Ctrl+C 不发送。
- 普通 U 盘等良性跳过不会发送通知。

如果不想每次插卡看到三条通知，可关闭其中任意一项：

```yaml
notifications:
  notify_started: false
  notify_ejected: false
```

> YAML 会把未加引号的 `off` 解析为布尔值。配置中建议写成 `"off"`；
> SnapSync 也会把解析出的 `false` 按 `off` 处理。

## 触发条件

### 会识别的设备

- 内置 mmc/SD 读卡器中的相机卡；
- 任意 USB 读卡器中的相机卡；
- 满足 DCF 结构、JPG/RAW 媒体文件和 EXIF 条件的相机卡。

### 不会识别的设备

- 普通 U 盘（没有 `DCIM` 或没有 DCF 子目录）；
- 只有空 `DCIM` 的 U 盘；
- DCF 目录中只有 `notes.txt` 等非媒体文件的 U 盘；
- 移动硬盘、网络盘、系统盘；
- 手机 `DCIM/Camera` 等非 DCF 结构目录。

相机卡在程序内部的判定规则（DCF 硬门槛、JPG/RAW 扩展名、EXIF 证据、
strict/balanced/manual 策略）见
[`docs/card-detection-design.md`](docs/card-detection-design.md) 第 4 节。

### 单卡限制

当前版本不支持多卡队列或并发处理：

- 已有 SnapSync 任务运行时，新插入卡触发的进程输出 WARNING 后退出；
- `watch` 发现多张有效卡时只处理路径第一张，其余记录日志后忽略；
- 多卡顺序队列设计见
  [`docs/multi-card-queue-design.md`](docs/multi-card-queue-design.md)，
  下一阶段实现。

## 常见问题

### Q: 如何更换读卡器？

A: 不需要修改 udev 规则。当前规则不依赖读卡器型号；更换内置或 USB
读卡器后，插入相机卡即可。若新设备挂载位置特殊，可使用
`snapsync watch --mount-point PATH` 验证。

### Q: 挂载点名称每次都不同，怎么办？

A: 程序会通过真实卷枚举和 `findmnt` 自动查找挂载点，无需关心挂载点名称。
若设备挂载位置特殊，可使用 `snapsync inspect` 或
`snapsync watch --mount-point PATH` 排查。

### Q: 如何查看运行日志？

A: 使用 journalctl 查看：

```bash
# 实时查看
sudo journalctl -u snapsync-trigger@* -f

# 查看最近 50 行
sudo journalctl -u snapsync-trigger@* -n 50
```

`watch` 模式的日志同时写入配置文件中的
`logging.file`，默认是 `~/.local/share/snapsync/logs/snapsync.log`。

### Q: 服务没有触发怎么办？

A: 按以下步骤排查：

1. 确认 udev 规则已安装：
   ```bash
   ls -l /etc/udev/rules.d/99-snapsync.rules
   ```

2. 确认候选卷被 udev 看到：
   ```bash
   udevadm info --query=property --name=/dev/sda1
   udevadm info --query=property --name=/dev/mmcblk0p1
   ```

3. 重新加载 udev 规则：
   ```bash
   sudo udevadm control --reload-rules
   ```

4. 手动测试 udev 规则：
   ```bash
   sudo udevadm test /sys/block/sda/sda1 2>&1 | grep -A5 "99-snapsync"
   ```

### Q: 挂载点查找失败？

A: 日志显示“无法找到设备 sda1 的挂载点”，说明设备未被自动挂载：

1. 检查 udisks2 是否正常运行：
   ```bash
   systemctl status udisks2
   ```

2. 手动挂载测试：
   ```bash
   udisksctl mount -b /dev/sda1
   ```

### Q: 插入普通 U 盘会触发吗？

A: udev 可能启动一次服务，但程序内的内容识别会拒绝普通 U 盘，
不响铃、不访问 NAS，并立即退出。若同时已有同步任务在运行，新进程会输出
WARNING 后退出，不会排队。

### Q: 同步后为什么 SD 卡被自动卸载？

A: 这是 `storage.eject_after_sync: auto` 的默认行为，便于同步完成后直接
拔卡。如果希望保留挂载以便手动操作文件，可改为：

```yaml
storage:
  eject_after_sync: "never"
```

或本次运行加 `--no-eject`。实际卸载时 SnapSync 会发送一条通知说明该行为
和修改方法；不需要时可将 `notifications.notify_ejected` 设为 `false`。

### Q: 桌面端为什么听不到提示音？

A: 先确认配置与运行环境：

1. `sound.mode` 是否为 `auto` 或 `desktop`，是否误设成了 `buzzer` / `off`；
2. `notifications.mode` 是否为 `auto`，桌面通知守护是否运行；
3. 桌面音频命令是否存在：`command -v pw-play paplay aplay`；
4. 如果是 udev 自动触发，确认 SD 卡已被系统挂载；Ubuntu 登录界面不会
   自动挂载可移动介质，未登录时插卡不会被同步，只会在等待后良性退出。

查看日志确认实际结果：

```bash
tail -f ~/.local/share/snapsync/logs/snapsync.log
```

完整的声音与通知设计见
[`docs/audio-notification-design.md`](docs/audio-notification-design.md)。

### Q: 如何参与开发或查看内部实现？

A: 先阅读 [`docs/development.md`](docs/development.md)，再按
[`docs/README.md`](docs/README.md) 的文档地图进入架构或设计文档。

## 许可证

MIT License
