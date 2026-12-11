# SnapSync Windows 实机验收指南

> 文档类型：实机验收指南
> 状态：2026-12-06 历史验收（W-01–W-15）；2026-12-11 重构与通知功能待回归（见第 0 节）
> 最后更新：2026-12-11
>
> **验证状态说明：** Windows `watch` 在 2026-12-06 完成过一轮实机验收，
> 结果见 [`docs/watch-mode-design.md`](watch-mode-design.md) 第 14.2 节。
> 2026-12-09 的大规模重构、以及 2026-12-11 新增的声音/通知功能，之后尚未在
> Windows 实机回归，因此当前版本不能直接沿用旧结论。第 0 节是当前批量回归
> 清单，本指南其余章节提供具体操作步骤。
>
> Linux 侧验证结果见
> [`docs/card-detection-design.md`](card-detection-design.md) 第 18 节。
>
> 适用范围：Windows 10/11，Python 3.14+，uv，系统 OpenSSH Client。
> 目标：在不影响生产照片和账本的前提下，完成 `snapsync watch` 的 Windows
> 实机回归，并把结果记录到本文第 8 节和
> [`docs/watch-mode-design.md`](watch-mode-design.md) 第 14.2 节。
> 历史实施过程见
> [`docs/archive/watch-mode-tracking.md`](archive/watch-mode-tracking.md)。
> 相关模板：`scripts/windows/config.win-e2e.example.yaml`、
> `scripts/windows/setup-win-e2e.ps1`、`scripts/windows/run-win-smoke.ps1`。

---

## 0. 重构后待回归清单（2026-12-11）

> 这是当前版本切换 Windows 后的**批量执行清单**。第 8 节的历史记录只作参考，
> 不能代替本节。完成一项后在“状态”列勾选，并记录日期与结论。
>
> 本轮新增且尚未在 Windows 实机验证的重点：
> 桌面通知（PowerShell Toast / 气泡回退）、`watch` 预检失败/超时通知、
> `sound` / `notifications` 新配置段。

### 0.1 环境与启动

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-01 | Python 3.14 + `uv sync` | 独立 `.venv`，不复制 Linux 环境 | §2、§3 | [ ] |
| R-02 | OpenSSH Client | `ssh` / `sftp` / `ssh-keygen` 均可用，`watch` 预检通过 | §4 | [ ] |
| R-03 | PowerShell 通知前置 | `powershell` 可执行；Toast 失败时能回退气泡 | §6.12 | [ ] |

### 0.2 盘符、识别与路径

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-04 | 内置读卡器 | BusType SD/MMC 可识别，真实上传成功 | §6.8 | [ ] |
| R-05 | USB 读卡器 | 盘符枚举与上传正常 | §6.8 | [ ] |
| R-06 | 固定盘读卡器 | BusType 不可用时 `--mount-point E:\` 可处理 | §6.8 | [ ] |
| R-07 | 普通 U 盘 | 忽略并继续等待，无声音/无通知、不访问 NAS | §6.7 | [ ] |
| R-08 | 卡片标识一致性 | 同一张卡在内置/USB 读卡器间标识一致 | §6.8 | [ ] |
| R-09 | 含空格路径 | 项目、配置、缓存路径含空格均可运行 | §6.10 | [ ] |

### 0.3 `watch` 生命周期

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-10 | 启动前已插卡 | 立即识别并同步一次，退出 0 | §6.8 | [ ] |
| R-11 | 启动后插卡 | 轮询发现并同步，退出 0 | §6.8 | [ ] |
| R-12 | 无卡超时 | 退出 3，收到“等待超时”通知 | §6.1、§6.12 | [ ] |
| R-13 | Ctrl+C | 退出 130，不发送通知 | §6.3 | [ ] |
| R-14 | 操作锁冲突 | 非阻塞场景退出 1，输出 WARNING | §6.11 | [ ] |
| R-15 | 不自动卸载 | 同步结束后盘符仍存在 | §6.8 | [ ] |
| R-16 | 退出码 | 0/1/2/3/130 与 README 一致 | §7 | [ ] |

### 0.4 同步、账本与缓存

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-17 | 新照片上传 | 重命名、EXIF 时间、账本事件正确 | §6.5、§6.8 | [ ] |
| R-18 | 无新照片/快速跳过 | 第二次运行不重传，滚动校验正常 | §6.9 | [ ] |
| R-19 | `--dry-run` | 只分类、不哈希、不上传 | §6.5 | [ ] |
| R-20 | 全量/校验参数 | `--full-hash`、`--no-fast-path`、`--verify-sample` 生效 | §6.5 | [ ] |
| R-21 | NAS 失败 | 退出 1，失败音 + `critical` 通知含原因 | §6.12 | [ ] |
| R-22 | 本地缓存 | 缓存路径、清理、SSD 检测保守判断正常 | §6.5 | [ ] |
| R-23 | `status` / 账本 | `status`、`ledger pull` 等只读命令正常 | §6.4、§6.5 | [ ] |

### 0.5 声音与通知（本轮新增重点）

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-24 | 成功/失败声音 | `winsound.Beep` 上升/下降音可听 | §6.12 | [ ] |
| R-25 | 声音模式 | `auto`/`buzzer` 发声；`desktop`/`off` 静音；`volume` 被忽略 | §6.12 | [ ] |
| R-26 | 三类结果通知 | 开始、同步完成、无新照片、失败通知均出现 | §6.12 | [ ] |
| R-27 | Toast 回退 | Toast 不可用时出现 `NotifyIcon` 气泡 | §6.12 | [ ] |
| R-28 | 通知开关 | `mode`、`notify_started`、`notify_no_photos`、`show_mount_point` 生效 | §6.12 | [ ] |
| R-29 | 预检失败通知 | 非法参数/缺少 OpenSSH 时退出 2 且收到错误通知 | §6.2、§6.12 | [ ] |
| R-30 | 中文、多行与特殊字符 | 标题/正文中文、换行、`&<>` 不乱码不破坏脚本 | §6.12 | [ ] |
| R-31 | PowerShell 缺失 | 跳过通知、记录一次警告，同步不受影响 | §6.12 | [ ] |
| R-32 | 卸载通知不出现 | Windows 不卸载，`notify_ejected` 不触发 | §6.12 | [ ] |

### 0.6 自动化与回归

| ID | 项目 | 判定标准 | 详细步骤 | 状态 |
|---|---|---|---|---|
| R-33 | `uv run pytest` | 无 POSIX 导入错误，Windows 专属分支执行 | §5 | [ ] |
| R-34 | 启动脚本 | `scripts\snapsync-watch.cmd` 参数透传正常 | §5 | [ ] |
| R-35 | 测试配置模板 | `scripts/windows/config.win-e2e.example.yaml` 的 `sound`/`notifications` 生效 | §3 | [ ] |
| R-36 | 日志干净 | 无 `Traceback`、`fcntl`、`os.uname`、`findmnt`、`udisksctl`、`sudo`、`beep` 相关错误 | §6.13 | [ ] |

> 说明：Windows 不设计 udev 自动触发、自动卸载、MTP/PTP、开机自启；
> 这些是范围限制，不是回归失败项。

---

## 1. 推荐目录与交付物

| 用途 | Windows 路径 |
|---|---|
| 代码工作副本 | `D:\SnapSync\SnapSync-win` |
| 测试配置与测试数据 | `D:\SnapSync\snapsync-win-test` |
| 默认测试配置 | `D:\SnapSync\snapsync-win-test\config.yaml` |
| 测试日志 | `D:\SnapSync\snapsync-win-test\logs\snapsync.log` |
| 冒烟检查日志 | `D:\SnapSync\snapsync-win-test\logs\smoke-*.log` |
| NAS 隔离测试目录 | `/volume1/.snapsync/win-e2e` |

交付包位于共享盘 `D:\SnapSync`（Ubuntu 下为 `/mnt/data/SnapSync`）：

- `SnapSync-win-phase8.bundle`：完整 Git 历史，推荐用 `git clone`；
- `SnapSync-win-phase8.zip`：无 Git 历史的源码快照，适合直接解压；
- 两个文件旁的 `.sha256` 为校验值。

Windows 与 Linux 不要共用同一个 `.venv`。Windows 上必须重新执行
`uv sync`，不要从 Linux 复制 `.venv`、`__pycache__`、`.pytest_cache`、
`.mypy_cache`、`htmlcov` 或 `.coverage`。

---

## 2. 获取代码

### 方式 A：使用 bundle（推荐，保留 Git）

```powershell
cd D:\SnapSync
git clone D:\SnapSync\SnapSync-win-phase8.bundle SnapSync-win
cd D:\SnapSync\SnapSync-win
uv sync
```

如果 `D:\SnapSync\SnapSync-win` 已存在，先确认里面没有需要保留的修改，再改名或
删除后重新克隆。

### 方式 B：使用 zip（无 Git）

```powershell
cd D:\SnapSync
Expand-Archive -Path D:\SnapSync\SnapSync-win-phase8.zip -DestinationPath SnapSync-win
cd D:\SnapSync\SnapSync-win
uv sync
```

### 校验交付包（可选）

```powershell
Get-FileHash D:\SnapSync\SnapSync-win-phase8.bundle -Algorithm SHA256
Get-FileHash D:\SnapSync\SnapSync-win-phase8.zip -Algorithm SHA256
Get-Content D:\SnapSync\SnapSync-win-phase8.bundle.sha256
Get-Content D:\SnapSync\SnapSync-win-phase8.zip.sha256
```

---

## 3. 创建隔离测试环境

在代码工作副本中执行：

```powershell
cd D:\SnapSync\SnapSync-win
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-win-e2e.ps1 `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER
```

如需测试含空格路径：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-win-e2e.ps1 `
    -TestRoot "D:\SnapSync\SnapSync Win Test" `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER `
    -Force
```

脚本会：

- 从模板生成 `config.yaml`；
- 创建模拟卡 `SD_CARD`（3 张假 JPG）、空卡 `EMPTY_CARD`、普通 U 盘
  `USB_DRIVE`；
- 创建隔离的账本、数据库、日志和本地缓存目录；
- 不会写入 `%USERPROFILE%\.config\snapsync\config.yaml`。

生成后请检查：

```powershell
Get-Content D:\SnapSync\snapsync-win-test\config.yaml
```

确认 `nas.host`、`nas.username`、`nas.key_path`、`nas.known_hosts` 和
`nas.remote_path` 正确。模板默认：

- 使用 `StrictHostKeyChecking=yes` 和 `BatchMode=yes`；
- 远程照片目录为 `/volume1/.snapsync/win-e2e/photos`；
- 远程账本目录为 `/volume1/.snapsync/win-e2e/ledger`；
- 本地测试数据全部位于 `D:\SnapSync\snapsync-win-test`；
- 本地缓存目录为 `D:\SnapSync\snapsync-win-test\local cache`，用于验证含空格路径。

---

## 4. 先确认 SSH 与主机密钥

在运行 SnapSync 之前，先用系统 OpenSSH 验证网络、密钥和主机密钥：

```powershell
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST echo ok
ssh-keygen -F "YOUR_NAS_HOST" -f C:\Users\YOUR_USER\.ssh\known_hosts
# 如果 NAS SSH 不是 22 端口，改用：ssh-keygen -F "[YOUR_NAS_HOST]:PORT" -f ...
```

通过标准：

- 第一条输出 `ok`，退出码 0；
- 第二条能列出已知主机记录。

> OpenSSH 对默认端口 22 使用纯主机名记录，非默认端口才使用
> `[host]:port`。SnapSync 已按同样规则查找。

如果失败，先解决 Windows 到 NAS 的网络、用户名、端口、私钥或
`known_hosts` 问题。SnapSync 不会使用 `StrictHostKeyChecking=no`，也不会
交互式询问密码。

---

## 5. 自动化冒烟检查

```powershell
cd D:\SnapSync\SnapSync-win
powershell -ExecutionPolicy Bypass -File scripts\windows\run-win-smoke.ps1
```

该脚本会执行：

1. `uv --version`；
2. `uv sync`；
3. `import snapsync.cli`；
4. `ZoneInfo("Asia/Shanghai")`；
5. `snapsync watch --help`；
6. `uv run pytest -q`。

需要同时检查代码风格和类型时可加 `-IncludeLint`：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\run-win-smoke.ps1 -IncludeLint
```

通过标准：

- 脚本最后输出“自动化冒烟检查全部通过”；
- `pytest` 没有 failed、没有 error；
- 允许 skipped，但要在本文第 8 节记录数量与原因；
- 日志保存在 `D:\SnapSync\snapsync-win-test\logs\smoke-*.log`。

> Windows 上部分 POSIX 专属测试会跳过，部分 Windows 专属测试会开始执行，
> 因此跳过数量与 Linux 的 `3 skipped` 不一定相同。以“无失败、无错误”为准。

---

## 6. 手工验收项目

以下命令默认在代码工作副本根目录执行，并使用测试配置：

```powershell
cd D:\SnapSync\SnapSync-win
$Cfg = "D:\SnapSync\snapsync-win-test\config.yaml"
$TestRoot = "D:\SnapSync\snapsync-win-test"
```

每条命令执行后都用 `$LASTEXITCODE` 查看退出码：

```powershell
uv run snapsync --config $Cfg watch ...
$LASTEXITCODE
```

### 6.1 无卡超时

确保没有插入任何相机卡或 U 盘，然后运行：

```powershell
uv run snapsync --config $Cfg watch --timeout 5
$LASTEXITCODE
```

通过标准：

- 约 5 秒后退出；
- 退出码为 `3`；
- 日志出现“等待 SD 卡插入”和“等待超时”；
- 没有 Python Traceback。

### 6.2 缺少 OpenSSH Client

只在当前 PowerShell 会话中临时移除 OpenSSH 路径：

```powershell
$env:PATH = (($env:PATH -split ';') | Where-Object { $_ -notmatch 'OpenSSH' }) -join ';'
where ssh
uv run snapsync --config $Cfg watch --timeout 5
$LASTEXITCODE
```

通过标准：

- `where ssh` 找不到 `ssh`；
- SnapSync 退出码为 `2`；
- 日志提示缺少 OpenSSH 命令并给出安装方向。

检查完成后重开一个 PowerShell 窗口恢复 PATH，或重新设置 `$env:PATH`。

### 6.3 Ctrl+C 中断

```powershell
uv run snapsync --config $Cfg watch
# 等待出现“等待 SD 卡插入”后按 Ctrl+C
$LASTEXITCODE
```

通过标准：

- 退出码为 `130`；
- 日志出现“用户中断”；
- 再次运行命令可以正常获取操作锁，没有残留锁导致的阻塞。

> 如果 PowerShell 把 Ctrl+C 显示成其他终端退出码，请在日志中确认
> “用户中断，退出 watch”，并记录实际 `$LASTEXITCODE`，不要直接判定通过。

### 6.4 等待期间 `status` 不被阻塞

准备两个 PowerShell 窗口，都使用同一个 `$Cfg`。

窗口 A：

```powershell
cd D:\SnapSync\SnapSync-win
uv run snapsync --config D:\SnapSync\snapsync-win-test\config.yaml watch --timeout 60
```

窗口 B，在 A 仍在等待时执行：

```powershell
cd D:\SnapSync\SnapSync-win
uv run snapsync --config D:\SnapSync\snapsync-win-test\config.yaml status
$LASTEXITCODE
```

通过标准：

- 窗口 B 在几秒内返回，不会等到窗口 A 超时；
- 窗口 B 退出码为 `0`；
- 窗口 A 仍在等待，没有被 `status` 阻塞。

### 6.5 模拟 SD 卡：识别、上传、账本

使用 `setup-win-e2e.ps1` 创建的模拟卡，不需要真实读卡器：

```powershell
uv run snapsync --config $Cfg watch --mount-point "$TestRoot\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现“检测到相机卡”；
- 日志出现“上传完成: 成功 3, 失败 0”；
- NAS 测试目录 `/volume1/.snapsync/win-e2e/photos` 出现 3 个文件；
- NAS 测试账本目录出现新的 `.jsonl` 段；
- 本地 `status` 的 `processed` 数量增加。

### 6.6 空卡：无照片退出 0

```powershell
uv run snapsync --config $Cfg watch --mount-point "$TestRoot\EMPTY_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现“SD 卡中没有照片”；
- 不产生上传，不新增账本事件。

### 6.7 普通 U 盘：忽略并继续等待

```powershell
uv run snapsync --config $Cfg watch --mount-point "$TestRoot\USB_DRIVE" --timeout 10
$LASTEXITCODE
```

通过标准：

- 退出码为 `3`；
- 日志不出现“检测到相机卡”；
- 不上传任何文件。

### 6.8 真实 SD 卡：盘符识别与真实上传

插入相机 SD 卡，在资源管理器或 PowerShell 确认盘符：

```powershell
Get-Volume | Where-Object DriveType -eq 'Removable' | Format-Table DriveLetter, FileSystemLabel, Size
```

假设盘符为 `E:`，执行：

```powershell
uv run snapsync --config $Cfg watch --mount-point E:\ --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现“检测到相机 SD 卡”；
- 照片上传到 NAS 测试目录；
- 账本新增事件；
- 同步完成后 `E:` 仍然存在，Windows 不会自动卸载或弹出。

如果读卡器被 Windows 识别为固定盘，程序会尝试读取 BusType；BusType 为
SD/MMC/USB 时仍会进入候选。若 BusType 读取失败，使用
`--mount-point E:\` 显式指定盘符。

### 6.9 第二次运行：无新照片

保持同一张卡和同一个测试配置，再次运行：

```powershell
uv run snapsync --config $Cfg watch --mount-point E:\ --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 日志出现“没有新照片需要上传”；
- NAS 照片数量不增加；
- 不重复生成上传事件。

### 6.10 含空格路径

使用带空格测试根目录重新生成配置：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-win-e2e.ps1 `
    -TestRoot "D:\SnapSync\SnapSync Win Test" `
    -NasHost 192.168.1.10 `
    -NasPort 22 `
    -NasUser YOUR_NAS_USER `
    -Force

uv run snapsync --config "D:\SnapSync\SnapSync Win Test\config.yaml" `
    watch --mount-point "D:\SnapSync\SnapSync Win Test\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 退出码为 `0`；
- 配置路径、SD 卡路径、本地缓存路径和日志路径都包含空格时仍能完成上传；
- 日志中没有路径解析或引号错误。

### 6.11 操作锁等待

在窗口 A 中先持有锁 20 秒：

```powershell
cd D:\SnapSync\SnapSync-win
uv run python -c "import time; from snapsync.app.config import Config; from snapsync.platforms.locking import operation_lock; c=Config(r'D:\SnapSync\snapsync-win-test\config.yaml'); ctx=operation_lock(c.lock_path); ctx.__enter__(); print('locked'); time.sleep(20); ctx.__exit__(None,None,None)"
```

看到 `locked` 后，在窗口 B 中立即运行：

```powershell
uv run snapsync --config $Cfg watch --mount-point "$TestRoot\SD_CARD" --no-eject
$LASTEXITCODE
```

通过标准：

- 窗口 B 日志出现“另一个 SnapSync 任务正在运行，等待其结束”；
- 窗口 A 释放锁后，窗口 B 继续同步；
- 最终退出码为 `0`；
- 没有因 `msvcrt` 锁语义直接失败。

### 6.12 提示音与桌面通知

测试配置默认 `sound.mode: "auto"`、`notifications.mode: "auto"`：

- 同步成功时听到上升音调，并看到“开始同步”与“同步完成”通知；
- 无新照片时看到“开始同步”与“没有新照片”通知；
- 同步失败时听到下降音调，并看到“开始同步”与“同步失败”通知；
- Toast 不可用时允许回退为 `NotifyIcon` 气泡通知；
- Windows 不自动卸载 SD 卡，因此不会出现“SD 卡已自动卸载”通知。

如果机器没有蜂鸣器或 `winsound.Beep` 不可用，允许静默降级，但**不得影响
同步退出码**。若不想反复听到提示音，可在测试配置中改成 `sound.mode: "off"`；
不需要通知时改为 `notifications.mode: "off"`，或单独关闭
`notify_started` / `notify_no_photos`。

`notifications.timeout_sec` 在 Windows 上只近似生效：Toast 使用短/长持续时间，
气泡通知按毫秒显示。记录中注明“通知未验证”时，应同时说明是找不到
PowerShell、Toast 失败还是系统通知被关闭。

另外验证：

- 运行 `uv run snapsync watch --timeout 5` 且不插卡：退出码 3，并收到
  “SnapSync：等待超时”通知；
- 人为让 OpenSSH 命令不可用或使用非法参数：退出码 2，并收到
  “SnapSync：watch …” 错误通知；
- Ctrl+C 退出时不发送通知。

### 6.13 日志检查

```powershell
Select-String -Path "$TestRoot\logs\snapsync.log" `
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
uv run snapsync --config $Cfg watch --no-eject
$LASTEXITCODE
```

通过标准：

- 日志出现“检测到相机 SD 卡: <盘符>”和“检测到相机卡: <盘符>”；
- 未指定 `--mount-point` 时也能通过 `ctypes` 自动枚举到真实盘符；
- 如果卡内照片已全部同步过，日志出现“没有新照片需要上传”，退出码为 `0`；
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

## 8. 结果记录模板

在本文逐项记录，并把结论同步到
[`docs/watch-mode-design.md`](watch-mode-design.md) 第 14.2 节：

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
   [`docs/watch-mode-design.md`](watch-mode-design.md) 第 14.2 节。

如果 Windows 无法访问 NAS，则上传、账本、空卡完整同步、锁冲突等依赖 NAS 的
项目必须标记为 `BLOCKED`，不能把回归验收标成 `DONE`。可以先用模拟卡和
`pytest` 验证与 NAS 无关的 Windows 平台行为，并把结果记录在本文第 8 节。

---

## 10. 清理测试环境

确认测试完成后，只删除隔离测试目录：

```powershell
# 删除本地测试配置、缓存、日志和模拟卡
Remove-Item -Recurse -Force "D:\SnapSync\snapsync-win-test"

# 删除 NAS 上的隔离测试目录（请确认路径无误）
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST `
    "rm -rf /volume1/.snapsync/win-e2e"
```

不要删除生产照片目录、生产账本目录或 `D:\SnapSync\SnapSync-win` 代码仓库。

---

## 11. 安全与范围说明

- 不修改 `StrictHostKeyChecking=yes`，不使用 `StrictHostKeyChecking=no`；
- 不使用密码认证，不使用 `BatchMode=no`；
- Windows 不自动卸载/弹出 SD 卡；
- 不支持 PTP/MTP 相机，仅支持以磁盘形式挂载的读卡器；
- `watch` 是单次模式，不会常驻或开机自启；
- 测试配置只指向 NAS 隔离目录，不得把 `remote_path` 改成生产照片目录。
