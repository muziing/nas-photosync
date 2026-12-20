# NAS PhotoSync Windows 实机验收指南

> 文档类型：实机验收指南
> 状态：2026-12-11 Windows 全量回归完成（R-01–R-36）；2026-12-15 补充 Python 3.12/3.13/3.14 测试
> 最后更新：2026-12-20
>
> **验证状态说明：** 2026-12-11 已在 Windows 11（10.0.26300）+ Python 3.14.10
> 上按第 0 节完成 R-01–R-36 回归。`watch`、真实读卡器上传、账本、声音与
> 通知均已实机验证；R-06（固定盘读卡器）因缺少硬件标为 BLOCKED。
> 结果见第 8 节。2026-12-06 的历史验收仅作参考，不再代表当前版本。
>
> Linux 侧验证结果见
> [`card-detection-design.md`](../design/card-detection-design.md) 第 18 节。
>
> 适用范围：Windows 10/11，Python 3.12+，uv，系统 OpenSSH Client。
>
> 0.5.0 起支持 Python 3.12/3.13；2026-12-15 已在 Windows 11 上用
> Python 3.12.10 / 3.13.17 / 3.14.10 补充全量 `pytest`、TestPyPI 安装和
> `watch` 冒烟。R-06（固定盘读卡器）仍为 BLOCKED。详细记录保存在本地归档目录
> `docs/dev/archive/`（已被 `.gitignore` 排除，不随仓库与 sdist 分发）。
> 目标：在不影响生产照片和账本的前提下，完成 `nasphotosync watch` 的 Windows
> 实机回归，并把结果记录到本文第 8 节和
> [`watch-mode-design.md`](../design/watch-mode-design.md) 第 14.2.1 节。
> 相关模板：`devtools/windows/config.win-e2e.example.yaml`、
> `devtools/windows/setup-win-e2e.ps1`、`devtools/windows/run-win-smoke.ps1`。

---

## 0. 重构后回归清单（2026-12-11 制定并执行）

> 这是当前版本的**批量回归清单**，2026-12-11 已全部执行。第 8 节前半部分
> 保留 2026-12-06 模板（历史，仅参考），后半部分“2026-12-11 实机回归结果”
> 才是当前版本结果。
>
> 本轮重点：桌面通知（PowerShell Toast / 气泡回退）、`watch` 预检失败/超时
> 通知、`feedback.sound` / `feedback.notifications` 配置段；均已完成实机验证。

### 0.1 环境与启动

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-01 | Python 3.14 + `uv sync` | 独立 `.venv`，不复制 Linux 环境 | §2、§3 | [x] 通过（12-11）：Python 3.14.10，`uv sync` 成功 |
| R-02 | OpenSSH Client | `ssh` / `sftp` / `ssh-keygen` 均可用，`watch` 预检通过 | §4 | [x] 通过（12-11）：OpenSSH 9.5p2，`ssh echo ok`、`ssh-keygen -F` 正常 |
| R-03 | PowerShell 通知前置 | `powershell` 可执行；Toast 失败时能回退气泡 | §6.12 | [x] 通过（12-11）：AUMID 未注册时自动回退气泡，用户确认可见 |

### 0.2 盘符、识别与路径

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-04 | 内置读卡器 | BusType SD/MMC 可识别，真实上传成功 | §6.8 | [x] 通过（12-11）：SDXC / BusType SD，自动枚举 `E:\`，临时测试照片上传成功 |
| R-05 | USB 读卡器 | 盘符枚举与上传正常 | §6.8 | [x] 通过（12-11）：USB MassStorage，1790 张 / 15.9 GiB 全部上传 |
| R-06 | 固定盘读卡器 | BusType 不可用时 `--mount-point E:\` 可处理 | §6.8 | [!] BLOCKED：无固定盘读卡器硬件，未验证 BusType 失败场景 |
| R-07 | 普通 U 盘 | 忽略并继续等待，无声音/无通知、不访问 NAS | §6.7 | [x] 通过（12-11）：退出 3，日志 `no_dcim`，无上传 |
| R-08 | 卡片标识一致性 | 同一张卡在内置/USB 读卡器间标识一致 | §6.8 | [x] 通过（12-11）：两种读卡器均为 `win-volume:da0c005e:63958941696` |
| R-09 | 含空格路径 | 项目、配置、缓存路径含空格均可运行 | §6.10 | [x] 通过（12-11）：`D:\NAS PhotoSync\NAS PhotoSync Win Test` 上传 2 张成功 |

### 0.3 `watch` 生命周期

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-10 | 启动前已插卡 | 立即识别并同步一次，退出 0 | §6.8 | [x] 通过（12-11）：模拟卡与真实卡均在启动时识别并完成同步 |
| R-11 | 启动后插卡 | 轮询发现并同步，退出 0 | §6.8 | [x] 通过（12-11）：启动 6 秒后出现卡目录，识别并上传 2 张 |
| R-12 | 无卡超时 | 退出 3，收到“等待超时”通知 | §6.1、§6.12 | [x] 通过（12-11）：退出 3，超时通知用户确认可见 |
| R-13 | Ctrl+C | 退出 130，不发送通知 | §6.3 | [x] 通过（12-11）：用户手动按键，退出 130，日志“用户中断”，无通知 |
| R-14 | 操作锁冲突 | 非阻塞场景退出 1，输出 WARNING | §6.11 | [x] 通过（12-11）：WARNING + 退出 1 |
| R-15 | 不自动卸载 | 同步结束后盘符仍存在 | §6.8 | [x] 通过（12-11）：真实卡同步后 `E:` 仍存在，日志记录“配置禁止同步后卸载” |
| R-16 | 退出码 | 0/1/2/3/130 与 `docs/user/commands.md` 一致 | §7 | [x] 通过（12-11）：0/1/2/3/130 均实测 |

### 0.4 同步、账本与缓存

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-17 | 新照片上传 | 重命名、EXIF 时间、账本事件正确 | §6.5、§6.8 | [x] 通过（12-11）：1790 张按 EXIF 时间重命名，账本 1797 条 processed/present |
| R-18 | 无新照片/快速跳过 | 第二次运行不重传，滚动校验正常 | §6.9 | [x] 通过（12-11）：L0 trusted=1790，候选 0，滚动校验 50/50 一致 |
| R-19 | `--dry-run` | 只分类、不哈希、不上传 | §6.5 | [x] 通过（12-11）：日志“不计算哈希、不上传、不写清单”，NAS 文件数不变 |
| R-20 | 全量/校验参数 | `--full-hash`、`--no-fast-path`、`--verify-sample` 生效 | §6.5 | [x] 通过（12-11）：前两者候选 1790；`--verify-sample 1` 校验 1 张 |
| R-21 | NAS 失败 | 退出 1，失败音 + `critical` 通知含原因 | §6.12 | [x] 通过（12-11）：`nas_unreachable`，退出 1，失败通知用户确认可见 |
| R-22 | 本地缓存 | 缓存路径、清理、SSD 检测保守判断正常 | §6.5 | [x] 通过（12-11）：含空格缓存路径、创建/清理、Windows 保守假设 SSD |
| R-23 | `status` / 账本 | `status`、`ledger pull` 等只读命令正常 | §6.4、§6.5 | [x] 通过（12-11）：`status` 与 `ledger pull` 退出 0，1797 条记录 |

### 0.5 声音与通知（本轮新增重点）

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-24 | 成功/失败声音 | `winsound.Beep` 上升/下降音可听 | §6.12 | [x] 通过（12-11）：两声均由用户确认可听 |
| R-25 | 声音模式 | `auto`/`buzzer` 发声；`desktop`/`off` 静音；`volume` 被忽略 | §6.12 | [x] 通过（12-11）：探针记录 Beep 调用，`volume` 0.1/0.9 频率时长一致 |
| R-26 | 三类结果通知 | 开始、同步完成、无新照片、失败通知均出现 | §6.12 | [x] 通过（12-11）：开始/无新照片/失败由用户逐条确认可见 |
| R-27 | Toast 回退 | Toast 不可用时出现 `NotifyIcon` 气泡 | §6.12 | [x] 通过（12-11）：未注册 AUMID 检测失败后自动回退，气泡可见 |
| R-28 | 通知开关 | `mode`、`notify_started`、`notify_no_photos`、`show_mount_point` 生效 | §6.12 | [x] 通过（12-11）：探针显示开启 3 条 / 关闭 0 条，`mode=off` 不发命令 |
| R-29 | 预检失败通知 | 非法参数/缺少 OpenSSH 时退出 2 且收到错误通知 | §6.2、§6.12 | [x] 通过（12-11）：两种场景退出 2，错误通知用户确认可见 |
| R-30 | 中文、多行与特殊字符 | 标题/正文中文、换行、`&<>` 不乱码不破坏脚本 | §6.12 | [x] 通过（12-11）：截图中中文、三行正文、`&<>` 均正常 |
| R-31 | PowerShell 缺失 | 跳过通知、记录一次警告，同步不受影响 | §6.12 | [x] 通过（12-11）：两次通知仅 1 条警告；dry-run 同步仍退出 0 |
| R-32 | 卸载通知不出现 | Windows 不卸载，`notify_ejected` 不触发 | §6.12 | [x] 通过（12-11）：日志无“SD 卡已自动卸载”通知记录 |

### 0.6 自动化与回归

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-33 | `uv run pytest` | 无 POSIX 导入错误，Windows 专属分支执行 | §5 | [x] 通过（12-11）：778 passed，2 skipped；ruff/mypy 通过（修复 20 项 Windows 测试适配问题） |
| R-34 | 启动脚本 | `scripts\nas-photosync-watch.cmd` 参数透传正常 | §5 | [x] 通过（12-11）：`--help` 正常透传，退出 0 |
| R-35 | 测试配置模板 | `devtools/windows/config.win-e2e.example.yaml` 的 `feedback.sound`/`feedback.notifications` 生效 | §3 | [x] 通过（12-11）：配置被解析并驱动声音/通知行为 |
| R-36 | 日志干净 | 无 `Traceback`、`fcntl`、`os.uname`、`findmnt`、`udisksctl`、`sudo`、`beep` 相关错误 | §6.13 | [x] 通过（12-11）：全量日志扫描 0 命中 |

> 说明：Windows 不设计 udev 自动触发、自动卸载、MTP/PTP、开机自启；
> 这些是范围限制，不是回归失败项。

---

## 1. 推荐目录与交付物

| 用途 | Windows 路径 |
|---|---|
| 代码工作副本 | `D:\NAS PhotoSync\NAS PhotoSync-win-20261211` |
| 测试配置与测试数据 | `D:\NAS PhotoSync\nas-photosync-win-test` |
| 默认测试配置 | `D:\NAS PhotoSync\nas-photosync-win-test\config.yaml` |
| 测试日志 | `D:\NAS PhotoSync\nas-photosync-win-test\logs\nasphotosync.log` |
| 冒烟检查日志 | `D:\NAS PhotoSync\nas-photosync-win-test\logs\smoke-*.log` |
| NAS 隔离测试目录 | `/volume1/.nas-photosync/win-e2e` |

交付包位于共享盘 `D:\NAS PhotoSync`（Ubuntu 下为 `/mnt/data/NAS PhotoSync`）：

- `NAS PhotoSync-20261211-da1a09e.bundle`：完整 Git 历史，推荐用 `git clone`；
- `NAS PhotoSync-20261211-da1a09e.zip`：无 Git 历史的源码快照，适合直接解压；
- 两个文件旁的 `.sha256` 为校验值；
- 2026-12-11 回传包：`NAS PhotoSync-return-20261211.bundle` / `.zip` / `.sha256.txt`。

Windows 与 Linux 不要共用同一个 `.venv`。Windows 上必须重新执行
`uv sync`，不要从 Linux 复制 `.venv`、`__pycache__`、`.pytest_cache`、
`.mypy_cache`、`htmlcov` 或 `.coverage`。

---

## 2. 获取代码

### 方式 A：使用 bundle（推荐，保留 Git）

```powershell
cd D:\NAS PhotoSync
git clone D:\NAS PhotoSync\NAS PhotoSync-20261211-da1a09e.bundle NAS PhotoSync-win-20261211
cd D:\NAS PhotoSync\NAS PhotoSync-win-20261211
uv sync
```

如果 `D:\NAS PhotoSync\NAS PhotoSync-win-20261211` 已存在，先确认里面没有需要保留的修改，再改名或
删除后重新克隆。

### 方式 B：使用 zip（无 Git）

```powershell
cd D:\NAS PhotoSync
Expand-Archive -Path D:\NAS PhotoSync\NAS PhotoSync-20261211-da1a09e.zip -DestinationPath NAS PhotoSync-win-20261211
cd D:\NAS PhotoSync\NAS PhotoSync-win-20261211
uv sync
```

### 校验交付包（可选）

```powershell
Get-FileHash D:\NAS PhotoSync\NAS PhotoSync-20261211-da1a09e.bundle -Algorithm SHA256
Get-FileHash D:\NAS PhotoSync\NAS PhotoSync-20261211-da1a09e.zip -Algorithm SHA256
Get-Content D:\NAS PhotoSync\NAS PhotoSync-20261211-da1a09e.sha256
```

---

## 3. 创建隔离测试环境

在代码工作副本中执行：

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
powershell -ExecutionPolicy Bypass -File devtools\windows\setup-win-e2e.ps1 `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER
```

如需测试含空格路径：

```powershell
powershell -ExecutionPolicy Bypass -File devtools\windows\setup-win-e2e.ps1 `
    -TestRoot "D:\NAS PhotoSync\NAS PhotoSync Win Test" `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER `
    -Force
```

脚本会：

- 校验会写入配置或作为路径使用的参数：拒绝换行/控制字符（失败时不创建任何
  测试目录或配置），`-NasPort` 必须在 1–65535 之间；写入双引号 YAML 字符串前
  转义反斜杠与双引号，避免参数值改写配置结构；
- 从模板生成 `config.yaml`；
- 创建模拟卡 `SD_CARD`（3 张假 JPG）、空卡 `EMPTY_CARD`、普通 U 盘
  `USB_DRIVE`；
- 创建隔离的账本、数据库、日志和本地缓存目录；
- 不会写入 `%USERPROFILE%\.config\nas-photosync\config.yaml`。

生成后请检查：

```powershell
Get-Content D:\NAS PhotoSync\nas-photosync-win-test\config.yaml
```

确认 `destination.sftp.host`、`destination.sftp.username`、
`destination.sftp.key_path`、`destination.sftp.known_hosts` 和
`destination.photos_root` 正确。模板默认：

- 使用 `StrictHostKeyChecking=yes` 和 `BatchMode=yes`；
- 远程照片目录为 `/volume1/.nas-photosync/win-e2e/photos`；
- 远程账本目录为 `/volume1/.nas-photosync/win-e2e/ledger`；
- 本地测试数据全部位于 `D:\NAS PhotoSync\nas-photosync-win-test`；
- 本地缓存目录为 `D:\NAS PhotoSync\nas-photosync-win-test\local cache`，用于验证含空格路径。

---

## 4. 先确认 SSH 与主机密钥

在运行 NAS PhotoSync 之前，先用系统 OpenSSH 验证网络、密钥和主机密钥：

```powershell
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST echo ok
ssh-keygen -F "YOUR_NAS_HOST" -f C:\Users\YOUR_USER\.ssh\known_hosts
# 如果 NAS SSH 不是 22 端口，改用：ssh-keygen -F "[YOUR_NAS_HOST]:PORT" -f ...
```

通过标准：

- 第一条输出 `ok`，退出码 0；
- 第二条能列出已知主机记录。

> OpenSSH 对默认端口 22 使用纯主机名记录，非默认端口才使用
> `[host]:port`。NAS PhotoSync 已按同样规则查找。

如果失败，先解决 Windows 到 NAS 的网络、用户名、端口、私钥或
`known_hosts` 问题。NAS PhotoSync 不会使用 `StrictHostKeyChecking=no`，也不会
交互式询问密码。

---

## 5. 自动化冒烟检查

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
powershell -ExecutionPolicy Bypass -File devtools\windows\run-win-smoke.ps1
```

该脚本会执行：

1. `uv --version`；
2. `uv sync`；
3. `import nas_photosync.cli`；
4. `ZoneInfo("Asia/Shanghai")`；
5. `nasphotosync watch --help`；
6. `uv run pytest -q`。

需要同时检查代码风格和类型时可加 `-IncludeLint`：

```powershell
powershell -ExecutionPolicy Bypass -File devtools\windows\run-win-smoke.ps1 -IncludeLint
```

通过标准：

- 脚本最后输出“自动化冒烟检查全部通过”；
- `pytest` 没有 failed、没有 error；
- 允许 skipped，但要在本文第 8 节记录数量与原因；
- 日志保存在 `D:\NAS PhotoSync\nas-photosync-win-test\logs\smoke-*.log`。

> Windows 上部分 POSIX 专属测试会跳过，部分 Windows 专属测试会开始执行，
> 因此跳过数量与 Linux 不一定相同。以“无失败、无错误”为准。

---

## 6. 手工验收项目

以下命令默认在代码工作副本根目录执行，并使用测试配置：

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
$Cfg = "D:\NAS PhotoSync\nas-photosync-win-test\config.yaml"
$TestRoot = "D:\NAS PhotoSync\nas-photosync-win-test"
```

每条命令执行后都用 `$LASTEXITCODE` 查看退出码：

```powershell
uv run nasphotosync --config $Cfg watch ...
$LASTEXITCODE
```

### 6.1 无卡超时

确保没有插入任何相机卡或 U 盘，然后运行：

```powershell
uv run nasphotosync --config $Cfg watch --timeout 5
$LASTEXITCODE
```

通过标准：

- 约 5 秒后退出；
- 退出码为 `3`；
- 日志出现 `Waiting for an SD card...` 和 `Wait timed out; no valid camera SD card detected`；
- 没有 Python Traceback。

### 6.2 缺少 OpenSSH Client

只在当前 PowerShell 会话中临时移除 OpenSSH 路径：

```powershell
$env:PATH = (($env:PATH -split ';') | Where-Object { $_ -notmatch 'OpenSSH' }) -join ';'
where ssh
uv run nasphotosync --config $Cfg watch --timeout 5
$LASTEXITCODE
```

通过标准：

- `where ssh` 找不到 `ssh`；
- NAS PhotoSync 退出码为 `2`；
- 日志提示缺少 OpenSSH 命令并给出安装方向。

检查完成后重开一个 PowerShell 窗口恢复 PATH，或重新设置 `$env:PATH`。

### 6.3 Ctrl+C 中断

```powershell
uv run nasphotosync --config $Cfg watch
# 等待出现 `Waiting for an SD card...` 后按 Ctrl+C
$LASTEXITCODE
```

通过标准：

- 退出码为 `130`；
- 日志出现 `Interrupted by user; exiting watch`；
- 再次运行命令可以正常获取操作锁，没有残留锁导致的阻塞。

> 如果 PowerShell 把 Ctrl+C 显示成其他终端退出码，请在日志中确认
> `Interrupted by user; exiting watch`，并记录实际 `$LASTEXITCODE`，不要直接判定通过。

### 6.4 等待期间 `status` 不被阻塞

准备两个 PowerShell 窗口，都使用同一个 `$Cfg`。

窗口 A：

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
uv run nasphotosync --config D:\NAS PhotoSync\nas-photosync-win-test\config.yaml watch --timeout 60
```

窗口 B，在 A 仍在等待时执行：

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
uv run nasphotosync --config D:\NAS PhotoSync\nas-photosync-win-test\config.yaml status
$LASTEXITCODE
```

通过标准：

- 窗口 B 在几秒内返回，不会等到窗口 A 超时；
- 窗口 B 退出码为 `0`；
- 窗口 A 仍在等待，没有被 `status` 阻塞。

### 6.5 模拟 SD 卡：识别、上传、账本

使用 `setup-win-e2e.ps1` 创建的模拟卡，不需要真实读卡器：

```powershell
uv run nasphotosync --config $Cfg watch --mount-point "$TestRoot\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现 `Camera card detected:` 与 `Camera SD card detected:`；
- 日志出现 `Upload complete: 3 succeeded` 且 `0 failed`；
- NAS 测试目录 `/volume1/.nas-photosync/win-e2e/photos` 出现 3 个文件；
- NAS 测试账本目录出现新的 `.jsonl` 段；
- 本地 `status` 的 `processed` 数量增加。

### 6.6 空卡：无照片退出 0

```powershell
uv run nasphotosync --config $Cfg watch --mount-point "$TestRoot\EMPTY_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现 `No photos on the SD card`；
- 不产生上传，不新增账本事件。

### 6.7 普通 U 盘：忽略并继续等待

```powershell
uv run nasphotosync --config $Cfg watch --mount-point "$TestRoot\USB_DRIVE" --timeout 10
$LASTEXITCODE
```

通过标准：

- 退出码为 `3`；
- 日志不出现 `Camera card detected` / `Camera SD card detected`；
- 不上传任何文件。

### 6.8 真实 SD 卡：盘符识别与真实上传

插入相机 SD 卡，在资源管理器或 PowerShell 确认盘符：

```powershell
Get-Volume | Where-Object DriveType -eq 'Removable' | Format-Table DriveLetter, FileSystemLabel, Size
```

假设盘符为 `E:`，执行：

```powershell
uv run nasphotosync --config $Cfg watch --mount-point E:\ --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现 `Camera SD card detected`；
- 照片上传到 NAS 测试目录；
- 账本新增事件；
- 同步完成后 `E:` 仍然存在，Windows 不会自动卸载或弹出。

如果读卡器被 Windows 识别为固定盘，程序会尝试读取 BusType；BusType 为
SD/MMC/USB 时仍会进入候选。若 BusType 读取失败，使用
`--mount-point E:\` 显式指定盘符。

### 6.9 第二次运行：无新照片

保持同一张卡和同一个测试配置，再次运行：

```powershell
uv run nasphotosync --config $Cfg watch --mount-point E:\ --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现 `No new photos to upload`；
- NAS 照片数量不增加；
- 不重复生成上传事件。

### 6.10 含空格路径

使用带空格测试根目录重新生成配置：

```powershell
powershell -ExecutionPolicy Bypass -File devtools\windows\setup-win-e2e.ps1 `
    -TestRoot "D:\NAS PhotoSync\NAS PhotoSync Win Test" `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER `
    -Force

uv run nasphotosync --config "D:\NAS PhotoSync\NAS PhotoSync Win Test\config.yaml" `
    watch --mount-point "D:\NAS PhotoSync\NAS PhotoSync Win Test\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 配置路径、SD 卡路径、本地缓存路径和日志路径都包含空格时仍能完成上传；
- 日志中没有路径解析或引号错误。

### 6.11 操作锁冲突（当前单卡语义）

在窗口 A 中先持有锁 20 秒：

```powershell
cd D:\NAS PhotoSync\NAS PhotoSync-win
uv run python -c "import time; from nas_photosync.app.config import Config; from nas_photosync.platforms.locking import operation_lock; c=Config(r'D:\NAS PhotoSync\nas-photosync-win-test\config.yaml'); ctx=operation_lock(c.lock_path); ctx.__enter__(); print('locked'); time.sleep(20); ctx.__exit__(None,None,None)"
```

看到 `locked` 后，在窗口 B 中立即运行：

```powershell
uv run nasphotosync --config $Cfg watch --mount-point "$TestRoot\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 窗口 B 立即退出，退出码为 `1`（不等待、不排队）；
- 日志出现 `Another NAS PhotoSync job is running; multi-card/concurrency is not supported, skipping this insert`；
- 窗口 A 随后释放锁，后续再次运行 `watch` 可以正常同步；
- 没有因 `msvcrt` 锁语义抛出未处理异常。

### 6.12 提示音与桌面通知

测试配置默认 `feedback.sound.mode: "auto"`、`feedback.notifications.mode: "auto"`：

- 同步成功时听到上升音调，并看到“开始同步”与“同步完成”通知；
- 无新照片时看到“开始同步”与“没有新照片”通知；
- 同步失败时听到下降音调，并看到“开始同步”与“同步失败”通知；
- Toast 不可用时允许回退为 `NotifyIcon` 气泡通知；
- Windows 不自动卸载 SD 卡，因此不会出现“SD 卡已自动卸载”通知。

> **2026-12-11 实机补充：** Windows 11 对**未注册 AUMID** 的 Toast 会静默
> 丢弃——`Show()` 与 PowerShell 退出码都是成功，但横幅和通知中心都不出现。
> 因此 `notify.py` 在发送前先确认 `NAS PhotoSync` 已出现在开始菜单应用列表，
> 否则以非零退出触发 `NotifyIcon` 气泡回退。本机实测：气泡可见，且中文、
> 多行与 `&<>` 均正常；回退通知在系统里显示为“Windows PowerShell 5.1”。
> 判定通知是否可见时，请以屏幕/通知中心实际显示为准，不能只看退出码。
>
> PowerShell 7.7.1 下：Toast 的 WinRT 类型不可用，会自动回退气泡；
> `Get-StartApps`、WinForms 与 `watch` 均正常，退出码不受影响。

如果机器没有蜂鸣器或 `winsound.Beep` 不可用，允许静默降级，但**不得影响
同步退出码**。若不想反复听到提示音，可在测试配置中改成 `feedback.sound.mode: "off"`；
不需要通知时改为 `feedback.notifications.mode: "off"`，或单独关闭
`notify_started` / `notify_no_photos`。

`feedback.notifications.timeout_sec` 在 Windows 上只近似生效：Toast 使用短/长
持续时间，气泡通知按毫秒显示。记录中注明“通知未验证”时，应同时说明是找不到
PowerShell、Toast 失败还是系统通知被关闭。

另外验证：

- 运行 `uv run nasphotosync watch --timeout 5` 且不插卡：退出码 3，并收到
  “NAS PhotoSync：等待超时”通知；
- 人为让 OpenSSH 命令不可用或使用非法参数：退出码 2，并收到
  “NAS PhotoSync：watch …” 错误通知；
- Ctrl+C 退出时不发送通知。

### 6.13 日志检查

```powershell
Select-String -Path "$TestRoot\logs\nasphotosync.log" `
    -Pattern 'Traceback|fcntl|os\.uname|findmnt|udisksctl|\bsudo\b|\bbeep\b'
```

通过标准：

- 没有 `Traceback`；
- 没有因缺少 `fcntl`、`os.uname`、`findmnt`、`udisksctl`、`sudo`、`beep`
  导致的异常或失败日志；
- 允许出现“Windows 不支持自动卸载”等预期提示。

### 6.14 不传 `--mount-point`：自动盘符枚举

确保只有目标相机卡是可移动盘；如果还有其他可移动盘，先记录盘符，避免
误选。查看可移动盘：

```powershell
Get-Volume | Where-Object DriveType -eq 'Removable' |
    Format-Table DriveLetter, FileSystemLabel, Size
```

然后直接运行，不指定挂载点：

```powershell
uv run nasphotosync --config $Cfg watch --no-eject
$LASTEXITCODE
```

通过标准：

- 日志出现 `Camera card detected: <盘符>` 和 `Camera SD card detected: <盘符>`；
- 未指定 `--mount-point` 时也能通过 `ctypes` 自动枚举到真实盘符；
- 如果卡内照片已全部同步过，日志出现 `No new photos to upload`，退出码为 `0`；
- 如果同时存在多张有效卡，按路径排序只处理第一张，其余记录忽略；
- 同步结束后该盘符仍然存在（Windows 不自动卸载）。

> 首次对 1564 张真实照片执行本项时，需要扫描并计算全部 SHA-256，约 3 分钟；
> 之后再次运行仍会重新扫描，但不会重复上传。

如需验证固定盘读卡器，确认程序能读取 BusType；BusType 不可用时使用
`--mount-point E:\`。程序不会扫描所有固定盘。

---

## 7. 退出码速查

| 退出码 | 含义 | 典型场景 |
|---|---|---|
| 0 | 成功 | 上传完成、无新照片、空卡 |
| 1 | 同步失败 | NAS 不可达、认证失败、上传失败、卡被拔出 |
| 2 | 配置/环境错误 | 参数非法、缺少 OpenSSH 命令 |
| 3 | 等待超时 | `--timeout` 到期仍无有效卡 |
| 130 | 用户中断 | Ctrl+C |

---

## 8. 结果记录

### 8.1 历史结果模板（2026-12-06，历史记录，仅参考）

以下空白模板保留用于追溯早期记录，不再代表当前版本结果；当前结果见下方
8.2 节。

在本文逐项记录，并把结论同步到
[`watch-mode-design.md`](../design/watch-mode-design.md) 第 14.2.1 节：

| 编号 | 场景 | 实际命令 | 预期 | 实际结果 | 结论 |
|---|---|---|---|---|---|
| W-01 | 自动化冒烟 | `run-win-smoke.ps1` | 全通过 |  |  |
| W-02 | 无卡超时 | `watch --timeout 5` | 退出 3 |  |  |
| W-03 | 缺少 OpenSSH | 临时移除 PATH | 退出 2 |  |  |
| W-04 | Ctrl+C | 等待中 Ctrl+C | 退出 130 |  |  |
| W-05 | status 并发 | 两窗口 | status 不阻塞 |  |  |
| W-06 | 模拟卡上传 | `--mount-point SD_CARD` | 退出 0，上传 3 张 |  |  |
| W-07 | 空卡 | `--mount-point EMPTY_CARD` | 退出 0，无照片 |  |  |
| W-08 | 普通 U 盘 | `--mount-point USB_DRIVE` | 退出 3 |  |  |
| W-09 | 真实 SD 卡 | `--mount-point E:\` | 退出 0 |  |  |
| W-10 | 第二次运行 | 同一张卡 | 退出 0，无新照片 |  |  |
| W-11 | 含空格路径 | 空格测试根目录 | 退出 0 |  |  |
| W-12 | 锁冲突 | 两窗口持锁 | 输出警告并退出 1（当前单卡语义） |  |  |
| W-13 | 不自动卸载 | 成功后看盘符 | 卡仍挂载 |  |  |
| W-14 | 日志检查 | `Select-String` | 无平台异常 |  |  |
| W-15 | 自动盘符枚举 | 不传 `--mount-point` | 自动发现真实盘符，退出 0 |  |  |

同时记录：

- Windows 版本（`winver`）；
- Python 版本（`python --version`）；
- uv 版本（`uv --version`）；
- OpenSSH 版本（`ssh -V`）；
- 实际盘符与读卡器类型；
- `pytest` 的 passed / skipped / failed 数量；
- 失败项的完整 Traceback 或日志片段。

### 8.2 2026-12-11 实机回归结果（R-01–R-36）

环境：Windows 11 专业版 10.0.26300（1920×1080，125% 缩放）、Python 3.14.10、
uv 0.13.13、OpenSSH_for_Windows_9.5p2、PowerShell 5.1.26100.9818。
读卡器：内置 `SDXC`（BayHubTech，BusType SD）+ USB `Generic MassStorageClass`
（BusType USB）；SD 卡 64 GB exFAT，1790 个媒体文件 / 15.9 GiB。
NAS：`NAS_HOST:NAS_PORT`（局域网 SSH），隔离目录
`/volume1/.nas-photosync/win-e2e`。

| 编号 | 场景 | 实际命令 | 预期 | 实际结果 | 结论 |
|---|---|---|---|---|---|
| R-01 | 环境重建 | `uv sync` | 独立 `.venv` | 成功，Python 3.14.10 | 通过 |
| R-02 | OpenSSH | `ssh … echo ok`、`ssh-keygen -F` | 均可用 | 退出 0 | 通过 |
| R-03 | PowerShell 前置 | `notify_probe.py` | Toast 失败回退 | 自动回退气泡，用户确认可见 | 通过 |
| R-04 | 内置读卡器 | `watch --no-eject`（无 `--mount-point`） | 识别并上传 | SDXC/BusType SD，自动枚举 `E:\`，上传 1 张临时照片 | 通过 |
| R-05 | USB 读卡器 | `watch --mount-point E:\ --no-eject` | 上传正常 | 1790 张 / 15.9 GiB，退出 0，耗时 1126 s | 通过 |
| R-06 | 固定盘读卡器 | — | BusType 失败可用显式盘符 | 无硬件 | BLOCKED |
| R-07 | 普通 U 盘 | `--mount-point USB_DRIVE --timeout 10` | 退出 3 | 退出 3，`no_dcim`，无上传 | 通过 |
| R-08 | 卡标识一致性 | `identify_card` 两种读卡器 | 一致 | 均为 `win-volume:da0c005e:63958941696` | 通过 |
| R-09 | 含空格路径 | `config.yaml` 位于 `NAS PhotoSync Win Test` | 退出 0 | 上传 2 张，缓存/日志路径含空格 | 通过 |
| R-10 | 启动前已插卡 | `watch --mount-point SD_CARD` | 退出 0 | 立即识别并上传 3 张 | 通过 |
| R-11 | 启动后插卡 | 后台启动后创建卡目录 | 退出 0 | 6 秒后识别，上传 2 张 | 通过 |
| R-12 | 无卡超时 | `--mount-point USB_DRIVE --timeout 6` | 退出 3 + 通知 | 退出 3，“等待超时”通知可见 | 通过 |
| R-13 | Ctrl+C | 用户手动按键 | 退出 130 | 退出 130，日志 `Interrupted by user; exiting watch`，无通知 | 通过 |
| R-14 | 操作锁冲突 | 持锁 + 第二次 `watch` | 退出 1 + WARNING | 符合 | 通过 |
| R-15 | 不自动卸载 | 同步后检查 `E:` | 仍存在 | 存在，日志 `Configuration disables ejecting after sync` | 通过 |
| R-16 | 退出码 | 多场景 | 0/1/2/3/130 | 0/1/2/3/130 均实测 | 通过 |
| R-17 | 真实上传 | 真实卡 USB 读卡器 | 重命名/账本正确 | 1790 张按 EXIF 重命名，账本 1797 条 | 通过 |
| R-18 | 二次运行 | 同一张卡 | 不重传 | L0 trusted=1790，候选 0，滚动校验 50/50 | 通过 |
| R-19 | `--dry-run` | `FRESH_CARD` | 不哈希/上传 | 日志 `dry-run: no hashing, no upload, no manifest writes`，NAS 文件数不变 | 通过 |
| R-20 | 全量/校验参数 | `--full-hash`、`--no-fast-path`、`--verify-sample 1` | 生效 | 候选 1790 / 1790；校验 1 张 | 通过 |
| R-21 | NAS 失败 | `host: NAS_PUBLIC_HOST` | 退出 1 + 通知 | `nas_unreachable`，退出 1，通知可见 | 通过 |
| R-22 | 本地缓存 | 真实上传日志 | 创建/清理正常 | 含空格路径，SSD 保守假设，清理成功 | 通过 |
| R-23 | `status`/账本 | `status`、`ledger pull` | 退出 0 | total/processed/present 1797 | 通过 |
| R-24 | 成功/失败音 | `sound_probe.py` | 上升/下降可听 | 用户确认两声都听到 | 通过 |
| R-25 | 声音模式 | 探针记录 `winsound.Beep` | 门控正确 | `auto`/`buzzer` 发声，`desktop`/`off` 静音，`volume` 无影响 | 通过 |
| R-26 | 三类结果通知 | `feedback_probe.py` + 实际 watch | 均可见 | 开始/无新照片/失败逐条确认可见 | 通过 |
| R-27 | Toast 回退 | 未注册 AUMID | 气泡可见 | 自动回退，用户确认可见 | 通过 |
| R-28 | 通知开关 | `notify_switch_probe.py` | 门控正确 | 开启 3 条 / 关闭 0 条，`mode=off` 不执行命令 | 通过 |
| R-29 | 预检失败 | 缺 OpenSSH / 非法参数 | 退出 2 + 通知 | 两种场景退出 2，错误通知可见 | 通过 |
| R-30 | 中文/多行/特殊字符 | 三行正文 + `&<>` | 不乱码 | 截图中显示正常 | 通过 |
| R-31 | PowerShell 缺失 | PATH 过滤后 dry-run | 警告一次、同步不受影响 | 1 条警告，退出 0 | 通过 |
| R-32 | 卸载通知不出现 | 日志扫描 | 不触发 | 0 命中 | 通过 |
| R-33 | 自动化测试 | `uv run pytest -q` | 无失败 | 778 passed，2 skipped；ruff/mypy 通过 | 通过 |
| R-34 | 启动脚本 | `scripts\nas-photosync-watch.cmd --help` | 参数透传 | 退出 0 | 通过 |
| R-35 | 配置模板 | 生成配置 + 行为 | `feedback.sound`/`feedback.notifications` 生效 | 配置解析并驱动通知/声音 | 通过 |
| R-36 | 日志检查 | `Select-String` 平台关键字 | 0 命中 | 0 命中 | 通过 |

本轮同时修复：

- 20 项测试在 Windows 上未适配平台语义（`os.getuid`、`printf`、`tmp_path / "E:"`、
  清单相对路径大小写），已按平台条件修正，`pytest` 从 20 failed 变为全通过；
- `notify.py` 的 Windows Toast 在 AUMID 未注册时会被系统静默丢弃，现发送前
  通过开始菜单应用列表确认注册状态，否则回退 `NotifyIcon` 气泡；
- 清单键改为大小写不敏感查找（含 NOCASE 索引），Linux/Windows 共享
  `manifest.db` 时不再丢失 L0；Windows 上用全大写键清单实测 L0 1790、候选 0。

证据文件位于 `D:\NAS PhotoSync\nas-photosync-win-test\logs\`（`R-*.log`、`R-*.png`、
`R-05-real-card.out`）以及 `D:\NAS PhotoSync\NAS PhotoSync-return-20261211-RESULTS.md`。

### Linux 侧回传复核（2026-12-11）

回传提交 `34b0705` 已合入 Linux 主开发目录，并在 Ubuntu 24.04 +
Python 3.14.10 上复核：

| 项目 | 结果 |
|---|---|
| `uv sync` | 成功，复用独立 `.venv`，Python 3.14.10 |
| `pytest -q` | 786 passed，3 skipped（均为仅 Windows 的 `msvcrt` 锁定用例）；覆盖率 99.98% |
| `ruff check` / `ruff format --check` | 通过，118 个文件无需改动 |
| `mypy src` | 通过，52 个源文件无问题 |
| AUMID 检查单测 | `tests/platforms/test_notify.py` 已断言 `Get-StartApps` / `appId` / `exit 3`，Linux 上可执行 |
| 清单键大小写 | `COLLATE NOCASE` 仅覆盖 ASCII；非 ASCII 大小写差异按未命中回退重新哈希，安全 |

结论：无回归；R-06（固定盘读卡器）与真实 RAW-only 卡、多卡同时插入仍为
未验证项，保持 BLOCKED/待验证，不视为已通过。

---

## 9. 判定标准与 BLOCKED 条件

重构后回归可判定为 `DONE` 的最低条件：

1. `run-win-smoke.ps1` 全部通过，`pytest` 无失败；
2. 无卡超时、缺少 OpenSSH、Ctrl+C、status 并发、含空格路径全部符合预期；
3. 至少完成一次真实 SD 卡上传；
4. 第二次运行无新照片；
5. 空卡、普通 U 盘、锁冲突、不自动卸载、自动盘符枚举符合预期；
6. 日志无平台相关 Traceback；
7. 结果已写入本文第 8 节，并同步到
   [`watch-mode-design.md`](../design/watch-mode-design.md) 第 14.2.1 节。

2026-12-11 判定：1–7 项均满足（R-06 固定盘读卡器不在最低条件内，标为
BLOCKED）；本轮回归结论为 `DONE`。

如果 Windows 无法访问 NAS，则上传、账本、空卡完整同步、锁冲突等依赖 NAS 的
项目必须标记为 `BLOCKED`，不能把回归验收标成 `DONE`。可以先用模拟卡和
`pytest` 验证与 NAS 无关的 Windows 平台行为，并把结果记录在本文第 8 节。

---

## 10. 清理测试环境

确认测试完成后，只删除隔离测试目录：

```powershell
# 删除本地测试配置、缓存、日志和模拟卡
Remove-Item -Recurse -Force "D:\NAS PhotoSync\nas-photosync-win-test"

# 删除 NAS 上的隔离测试目录（请确认路径无误）
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST `
    "rm -rf /volume1/.nas-photosync/win-e2e"
```

不要删除生产照片目录、生产账本目录或 `D:\NAS PhotoSync\NAS PhotoSync-win` 代码仓库。

---

## 11. 安全与范围说明

- 不修改 `StrictHostKeyChecking=yes`，不使用 `StrictHostKeyChecking=no`；
- 不使用密码认证，不使用 `BatchMode=no`；
- Windows 不自动卸载/弹出 SD 卡；
- 不支持 PTP/MTP 相机，仅支持以磁盘形式挂载的读卡器；
- Windows 主用单次 `watch`，不做开机自启；`watch --loop` 存在但不是 Windows
  推荐部署方式；
- 测试配置只指向 NAS 隔离目录，不得把 `destination.photos_root` 改成生产照片目录。
