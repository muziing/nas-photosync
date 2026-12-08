# SnapSync

相机SD卡照片自动同步到NAS的工具。

> 账本、恢复与定时维护的设计说明见
> [`docs/ledger-design.md`](docs/ledger-design.md)。
>
> 已知照片快速跳过的设计说明见
> [`docs/fast-skip-design.md`](docs/fast-skip-design.md)。

## 功能特性

- **自动触发**：通过 udev 规则检测候选存储卷，程序内根据卡内容识别相机卡
- **SHA-256 内容识别**：通过文件内容哈希精确识别新增照片，避免重复上传
- **已知照片快速跳过**：基于本地卡片清单和账本元数据跳过已上传照片，避免重复完整读取 SD 卡
- **NAS 只追加账本**：在 NAS 上记录“已处理”的内容哈希，删除 NAS 文件不会导致下次重传
- **可重建缓存**：本地 SQLite 只是缓存，可随时从 NAS 账本重建
- **任意读卡器识别**：不依赖 USB 读卡器型号，内置 SD 卡槽与任意 USB 读卡器均可
- **动态挂载点检测**：自动枚举真实挂载卷，无需配置固定挂载点
- **EXIF 时间提取**：从照片 EXIF 数据中读取真实拍摄时间，而非文件修改时间
- **GPS 时区推断**：根据照片 GPS 坐标自动推断拍摄时区，支持"同一天同一时区"推断规则（GPS 只在内存中使用，不写入账本和日志）
- **本地缓存加速**：先将 SD 卡照片批量复制到本地 SSD，再并行上传到 NAS，显著提升速度
- **自动重命名**：根据拍摄时间生成唯一文件名（格式：`YYYYMMDD_HHMMSS_mmm_原文件名`）
- **安全上传**：使用临时文件策略，避免上传途中断导致文件损坏
- **断点续传**：支持上传中断后继续
- **音频提示**：通过蜂鸣器播放不同音调提示上传状态
- **定时维护**：每日对账、每周全量哈希审计，与插卡同步通过本地锁串行化
- **日志记录**：完整的操作日志，支持日志轮转

## 验证状态

当前验证截至 2026-12-08：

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
| Windows 内置/USB 读卡器 | ⏳ 待实机验证 |
| 真实 RAW-only 卡 | ⏳ 待实机验证 |
| 多张相机卡同时插入告警 | ⏳ 待实机验证 |
| 多卡队列 | ⏳ 下一阶段 |

> 详细验收记录见
> [`docs/card-detection-design.md`](docs/card-detection-design.md) 第 18 节。

## 安装

### 依赖要求

- Python 3.11+
- uv（Python包管理工具）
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
  manifest_path: "~/.local/share/snapsync/manifest.db"  # 本地卡片清单

# 日志配置
logging:
  level: "INFO"                                  # 日志级别
  file: "~/.local/share/snapsync/logs/snapsync.log"  # 日志文件路径
  max_size_mb: 10                                # 单个日志文件最大大小
  backup_count: 5                                # 保留的历史日志文件数

# 音频配置
audio:
  use_pc_speaker: true                           # 是否使用主板蜂鸣器
  success_pattern: "rising"                      # 成功提示音模式
  failure_pattern: "falling"                     # 失败提示音模式

# 时区配置
timezone: "Asia/Shanghai"                        # 默认时区（当无法从GPS推断时使用）

# 性能配置
performance:
  use_local_cache: true                          # 是否使用本地缓存加速上传
  cache_dir: "~/.cache/snapsync"                 # 本地缓存目录
  max_cache_size_gb: 20                          # 本地缓存上限
  parallel_uploads: 4                            # 并行上传数量
  cleanup_on_success: true                       # 上传成功后自动清理缓存
  fast_skip_known: "auto"                        # 已知照片快速跳过：auto / off
  verify_sample: 50                              # 每次滚动校验的 trusted 照片数量
  full_hash_interval_days: 0                     # 超过多少天未全量时提示，0 表示关闭

# 审计配置
audit:
  nice: 19                                      # NAS 端哈希的 nice 值
  ionice_class: 3                               # NAS 端哈希的 ionice 等级
```

### 时区处理说明

SnapSync 支持智能时区处理，确保照片重命名使用正确的"拍摄时当地时间"：

1. **GPS 时区推断**：如果照片包含 GPS 坐标，程序会根据坐标自动推断拍摄时区
2. **同一天推断**：如果同一天的其他照片有 GPS 信息，没有 GPS 的照片会继承该时区
3. **默认时区**：如果无法推断，使用配置文件中的 `timezone` 设置

这意味着即使你在不同时区旅行（如从北京到东京），每张照片都会使用正确的当地时间重命名。

### 性能优化说明

SnapSync 采用多项优化技术，显著提升照片同步速度：

#### 核心优化：先筛选，再缓存

**设计理念**：大多数情况下，SD 卡中的照片已经上传过，只有少量新照片需要上传。因此采用"先筛选，再缓存"策略，避免无效的 SSD I/O。

**工作流程**：
1. **扫描阶段**：仅读取 SD 卡文件列表（不读取文件内容）
2. **筛选阶段**：在 SD 卡上计算 SHA-256，检查本地账本缓存，筛选出新照片
3. **缓存阶段**：仅将新照片批量复制到本地 SSD（一次读取完成）
4. **处理阶段**：在 SSD 上读取 EXIF 信息（快速、不损耗 SD 卡）
5. **上传阶段**：使用 SFTP 批量传输 + SSH 连接复用（减少网络开销）

**性能提升**：
- **0 张新照片**：避免 13.9GB 的无效 SSD 写入 + 读取 + 删除，节省约 50 秒
- **少量新照片**：仅复制新照片，SSD I/O 减少 99%
- **全量上传**：多花约 1 分钟（可接受的代价）
- **SD 卡读取**：已处理照片 0 次内容读取；新照片 2 次（哈希 + 批量复制）

**对比旧方案**：
- 旧方案：先缓存全部照片到 SSD，再筛选 → 0 张新照片时浪费 41.7GB SSD I/O
- 新方案：先筛选新照片，再仅缓存新照片 → 0 张新照片时 SSD I/O 为 0

> **已知照片快速跳过**：基于本地卡片清单和账本元数据，已处理照片可以跳过
> 完整 SHA-256 读取，只对候选文件计算哈希。Linux 实卡上 559 张已处理照片、
> 0 张新照片时，分类 + 50 张滚动校验约 3 秒；此前哈希阶段约 63 秒（两次
> 测试的页缓存状态不同，数值仅作量级参考）。设计说明见
> [`docs/fast-skip-design.md`](docs/fast-skip-design.md)。

#### 网络传输优化

**SFTP 批量传输**：
- 单个连接传输多个文件（减少连接建立开销）
- 失败时自动回退到 SCP 逐个上传（保证可靠性）

**SSH 连接复用**：
- 首次连接后保持 60 秒
- 后续命令复用同一连接（减少握手时间）

#### 智能缓存管理

**配置选项**：
- `use_local_cache`: 是否启用本地缓存（默认开启）
- `max_cache_size_gb`: 缓存目录最大使用空间（默认 20GB）
  - 如果 SD 卡照片总量超过此限制，会自动分批处理
  - 实际可用空间取此值与分区剩余空间的较小值，避免磁盘空间耗尽
- `parallel_uploads`: 并行上传数量（默认 4，可根据网络调整 2-8）
- `cache_dir`: 缓存目录位置（默认 `~/.cache/snapsync`）
- `cleanup_on_success`: 上传成功后自动清理缓存（默认开启）

**智能检测**：
- **SSD 检测**：自动检测缓存目录是否位于 SSD，如果位于 HDD 会给出警告
- **空间检测**：自动检测分区剩余空间，如果小于配置值会自动调整缓存大小
- **分批处理**：当照片总量超过缓存限制时，自动分批处理，每批独立缓存和上传

**注意事项**：
- 建议将 `cache_dir` 配置为 SSD 路径以获得最佳性能
- 如果上传失败，缓存会保留以便重试
- 对于少量照片（<10张），性能提升不明显

### 2. 配置 udev 自动触发

安装 udev 规则和 systemd 服务，实现插入读卡器时自动运行：

```bash
# 安装 udev 规则和 systemd 服务
sudo scripts/install-udev.sh

# 验证安装
sudo scripts/quick-test.sh
```

**当前 udev 规则配置**：
- 宽匹配内置 mmc/SD、USB 存储和 `ID_DRIVE_FLASH_SD` 卷；
- 不再依赖特定 USB 读卡器的 VID/PID；
- 普通 U 盘也会触发服务，但程序内识别会静默拒绝，不响铃、不访问 NAS；
- 已有 SnapSync 任务运行时，新进程输出 WARNING 后退出，不排队。

**查看设备信息**：
```bash
udevadm info --query=property --name=/dev/mmcblk0p1
udevadm info --query=property --name=/dev/sda1
```

#### udev 设计决策

**为什么使用动态挂载点检测？**

Ubuntu 桌面版使用 udisks2 自动挂载，挂载点名称是 UUID 格式（如 `/media/user/DA0C-005E`），每次插入设备可能不同。配置固定挂载点需要修改 fstab 或 udisks 规则，增加系统配置复杂度。因此采用动态检测方案：systemd 服务传递设备名称给程序，程序通过 `findmnt` 命令自动查找实际挂载点。

**为什么不再匹配特定读卡器？**

内置读卡器通常是 mmc 设备，没有 `idVendor` / `idProduct`；不同 USB 读卡器的
VID/PID 也各不相同。当前方案改为“udev 宽匹配候选卷，程序内根据 DCF
结构、JPG/RAW 和 EXIF 识别相机卡”。普通 U 盘会被内容识别拒绝，不会上传。

## 使用方法

### 自动模式（推荐）

配置好 udev 规则后，只需：
1. 插入 USB 读卡器（含相机 SD 卡）
2. 程序自动运行，完成照片上传
3. 听到提示音表示完成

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

#### 识别诊断

```bash
# 只读检查当前候选卷，不访问 NAS、不上传
snapsync inspect

# 检查指定挂载点/盘符
snapsync inspect /media/user/ABCD-1234
snapsync inspect E:\

# 机器可读输出
snapsync inspect --json
```

#### 快速跳过与全量校验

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
- 同时插入多张有效卡时，按路径顺序识别并处理第一张相机卡，其余记录警告后忽略；
- 空闲等待不持有操作锁，因此不会阻塞 `snapsync status`；
- 真正同步时使用与 udev 模式相同的本地操作锁；若锁被其他任务占用，
  当前版本不支持并发，`watch` 会输出警告并退出；
- 卸载策略由 `storage.eject_after_sync` 控制，`--no-eject` 可强制本次不卸载：
  - `auto`：Linux 只尝试 `udisksctl unmount`，Windows 不操作；
  - `always`：按平台能力尝试，Linux 可回退到 `sudo umount`；
  - `never`：不卸载。

#### Windows 安装步骤

1. 安装 Python 3.11 或更高版本：从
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
- 支持含空格的本地路径与配置路径；
- 不支持 PTP/MTP 相机协议，仅支持以磁盘形式挂载的读卡器；
- `watch` 是单次模式，不会常驻，也不会开机自启。

`watch` 模式的功能设计、平台差异、失败处理与验收记录见
[`docs/watch-mode-design.md`](docs/watch-mode-design.md)。

Windows 实机验收的完整步骤、测试配置模板与逐项判定标准见
[`docs/windows-test-plan.md`](docs/windows-test-plan.md)。

#### 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败（NAS 不可达、认证失败、上传失败等） |
| 2 | 参数、配置错误，或缺少 OpenSSH 命令 |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户按下 Ctrl+C 中断 |

### 工作流程

1. 插入相机 SD 卡（内置读卡器或任意 USB 读卡器）
2. udev 检测到候选存储卷
3. systemd 触发 SnapSync 服务
4. 程序本地识别相机卡（DCIM、DCF 目录、JPG/RAW、EXIF）
5. 不是相机卡则静默退出，不访问 NAS
6. 相机卡则查找挂载点并从 NAS 拉取账本，合并到本地缓存
7. 扫描 DCIM 中的 JPG/RAW（仅读取文件列表，不读取内容）
8. 使用本地清单/账本元数据分类，仅对候选照片计算 SHA-256
9. 检查账本缓存，筛选新照片
10. 仅将新照片批量复制到本地 SSD（第二次读取 SD 卡，仅新照片）
11. 在 SSD 上读取 EXIF 信息（拍摄时间、GPS 等）
12. 根据 GPS 坐标推断时区，支持"同一天同一时区"推断规则（GPS 不落盘）
13. 使用 SFTP 批量上传到 NAS（SSH 连接复用）
14. 为每张成功照片生成 `uploaded` 账本事件，推送回 NAS
15. 清理本地缓存
16. 使用 udisksctl 卸载 SD 卡（无需 sudo）
17. 播放提示音

### 账本、缓存与恢复

- NAS 上的 `/.snapsync/ledger` 是唯一真相；本地 `~/.local/share/snapsync/cache.db` 只是缓存，可删除重建。
- 在 NAS 照片应用里删除照片不会导致下次插卡重传；需要恢复时使用 `snapsync restore <hash>`。
- 账本使用 SHA-256 记录已处理内容；EXIF 时间/时区会写入账本，GPS 不会落盘。
- 常用命令：

```bash
snapsync status                 # 查看缓存状态
snapsync ledger pull            # 拉取 NAS 账本
snapsync rebuild                # 从本地账本镜像重建缓存
snapsync reconcile              # 扫描 NAS 目录，更新 present
snapsync audit --hash           # 在 NAS 上做全量 SHA-256 校验
snapsync restore <hash>         # 允许某张照片重新上传
snapsync ignore --path FILE     # 忽略某张照片
snapsync ledger import --from-nas  # 从 NAS 已有照片初始化账本
```

详细设计见 [`docs/ledger-design.md`](docs/ledger-design.md)。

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

### 音频提示

- **成功**：上升音调（800Hz → 1000Hz → 1200Hz → 1500Hz）
- **失败**：下降音调（1200Hz → 1000Hz → 800Hz → 600Hz）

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

### 程序内部验证

1. 根目录存在 `DCIM`；
2. `DCIM` 下存在 DCF 子目录（3 位数字 + 5 位字符）；
3. 子目录中存在 JPG/RAW 媒体文件；
4. `strict` 模式还要求媒体文件具备 `Make` / `Model` / `DateTimeOriginal`；
5. RAW EXIF 不可读时允许降级为 `balanced`；
6. 不再检查容量范围，不再依赖固定文件名模式。

### 单卡限制

当前版本不支持多卡队列或并发处理：

- 已有 SnapSync 任务运行时，新插入卡触发的进程输出 WARNING 后退出；
- `watch` 发现多张有效卡时只处理路径第一张，其余警告忽略；
- 多卡顺序队列设计见
  [`docs/multi-card-queue-design.md`](docs/multi-card-queue-design.md)，下一阶段实现。

## 项目结构

```
SnapSync/
├── src/
│   └── snapsync/
│       ├── __init__.py              # 包初始化
│       ├── main.py                  # 同步主流程
│       ├── watch.py                 # 本地 watch 单次流程
│       ├── results.py               # 同步结果与退出码
│       ├── cli.py                   # 命令行子命令
│       ├── runtime.py               # 运行时组件构建
│       ├── config.py                # 配置管理
│       ├── detector.py              # SD卡检测入口和挂载点查找
│       ├── cardcheck.py             # DCF/JPG/RAW/EXIF 内容识别
│       ├── mounts.py                # Linux/Windows 候选挂载点发现
│       ├── cardid.py                # SD 卡稳定标识（UUID/卷序列号）
│       ├── manifest.py              # 本地卡片清单与滚动校验状态
│       ├── fastskip.py              # 已知照片快速跳过分类器
│       ├── scanner.py               # 文件扫描和 SHA-256
│       ├── events.py                # 账本事件模型
│       ├── ledger.py                # 账本拉取/推送/迁移
│       ├── remote.py                # SSH/SFTP 远程后端
│       ├── database.py              # 本地 SQLite 缓存
│       ├── locking.py               # 本地操作锁（flock）
│       ├── renamer.py               # 文件重命名
│       ├── cache.py                 # 本地 SSD 缓存
│       ├── timezone_resolver.py     # GPS时区推断（不落盘）
│       ├── uploader.py              # NAS上传（逐文件结果）
│       └── audio.py                 # 音频提示
├── tests/                           # 测试代码
├── scripts/                         # 管理脚本
│   ├── 99-snapsync.rules            # udev 规则
│   ├── snapsync-trigger@.service    # udev 触发的 systemd 服务模板
│   ├── snapsync-reconcile.service   # 每日对账服务
│   ├── snapsync-reconcile.timer     # 每日对账定时器
│   ├── snapsync-audit.service       # 每周全量审计服务
│   ├── snapsync-audit.timer         # 每周全量审计定时器
│   ├── install-udev.sh              # udev 规则安装脚本
│   ├── uninstall-udev.sh            # udev 规则卸载脚本
│   ├── install-timers.sh            # 定时维护任务安装脚本
│   ├── uninstall-timers.sh          # 定时维护任务卸载脚本
│   ├── test-udev.sh                 # 测试脚本
│   ├── quick-test.sh                # 快速测试脚本
│   ├── e2e-test.sh                  # 端到端测试脚本
│   ├── snapsync-watch.sh            # Linux 桌面 watch 启动脚本
│   ├── snapsync-watch.cmd           # Windows watch 启动脚本
│   └── windows/                     # Windows 实机验收工具
│       ├── config.win-e2e.example.yaml  # 测试配置模板
│       ├── setup-win-e2e.ps1        # 创建隔离测试环境
│       └── run-win-smoke.ps1        # 运行 Windows 自动化冒烟检查
├── docs/
│   ├── ledger-design.md             # 账本、恢复与定时维护设计
│   ├── fast-skip-design.md          # 已知照片快速跳过设计
│   ├── watch-mode-design.md         # 本地 watch 模式功能设计
│   ├── watch-mode-tracking.md       # watch 模式实施跟踪与验收记录
│   ├── card-detection-design.md     # 相机卡识别与自动触发设计
│   ├── multi-card-queue-design.md   # 多卡队列下一阶段设计
│   └── windows-test-plan.md         # Windows 实机验收指南
├── pyproject.toml                   # 项目配置
└── README.md                        # 项目说明
```

## 开发

### 常用命令

```bash
# 激活虚拟环境
source .venv/bin/activate

# 运行测试
python -m pytest tests/ -v

# 运行测试并显示覆盖率
python -m pytest tests/ -v --cov=snapsync --cov-report=term-missing

# 运行类型检查
mypy src/

# 运行代码检查
ruff check src/ tests/

# 格式化代码
ruff format src/ tests/

# 运行所有 pre-commit 检查（需先 git add）
git add -A && pre-commit run --all-files

# 安装 udev 规则
sudo scripts/install-udev.sh

# 查看自动触发日志
sudo journalctl -u snapsync-trigger@* -f
```

### 开发计划

- [x] udev 规则自动触发
- [x] systemd 服务集成
- [x] 动态挂载点检测
- [x] 本地缓存加速
- [x] GPS 时区推断（GPS 不落盘）
- [x] SHA-256 内容识别
- [x] NAS 只追加账本
- [x] 本地缓存可重建
- [x] 删除 NAS 照片不会重传
- [x] 每日对账 / 每周全量哈希审计定时器
- [x] 已知照片快速跳过（本地清单 + 账本元数据）
- [x] 任意读卡器 / 内置 SD 卡槽识别（DCF + JPG/RAW + EXIF）
- [x] 支持 JPG + RAW 扫描上传
- [ ] 支持多张 SD 卡队列（当前单卡；见 docs/multi-card-queue-design.md）
- [ ] Web 界面查看上传历史

## 常见问题

### Q: 如何更换读卡器？

A: 不需要修改 udev 规则。当前规则不依赖读卡器型号；更换内置或 USB
读卡器后，插入相机卡即可。若新设备挂载位置特殊，可使用
`snapsync watch --mount-point PATH` 验证。

### Q: 挂载点名称每次都不同，怎么办？

A: 程序会通过真实卷枚举和 `findmnt` 自动查找挂载点，无需关心挂载点名称。若设备挂载位置特殊，可使用 `snapsync inspect` 或 `snapsync watch --mount-point PATH` 排查。

### Q: 如何查看运行日志？

A: 使用 journalctl 查看：

```bash
# 实时查看
sudo journalctl -u snapsync-trigger@* -f

# 查看最近 50 行
sudo journalctl -u snapsync-trigger@* -n 50
```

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

A: 日志显示 "无法找到设备 sda1 的挂载点"，说明设备未被自动挂载：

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

## 许可证

MIT License
