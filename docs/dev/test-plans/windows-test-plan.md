# NAS PhotoSync Windows 实机验收指南

> 文档类型：实机验收指南
> 状态：已执行（2026-12-11 全量回归；2026-12-15 补充 Python 3.12/3.13/3.14；2026-12-22 编码专项自动化回归与 R-09/R-30 隔离实机复测通过；R-06 硬件阻塞）
> 最后更新：2027-01-01
> 读者：执行 Windows 实机回归的维护者
>
> 相关文档：
> [`../design/watch-mode-design.md`](../design/watch-mode-design.md)（watch 设计）、
> [`../design/card-detection-design.md`](../design/card-detection-design.md)（识别与卷枚举）、
> [`../design/audio-notification-design.md`](../design/audio-notification-design.md)（声音与通知设计）、
> [`../../user/commands.md`](../../user/commands.md)（命令与退出码）、
> [`../roadmap.md`](../roadmap.md)（未覆盖缺口）
>
> 适用范围：Windows 10/11，Python 3.12+，uv，系统 OpenSSH Client（SFTP 后端）。
> 目标：在不影响生产照片和账本的前提下，完成 `nasphotosync watch` 的 Windows 实机回归。
> 工具：`devtools/smoke/windows/config.win-e2e.example.yaml`、`devtools/smoke/windows/setup-win-e2e.ps1`、`devtools/smoke/windows/run-win-smoke.ps1`、`devtools/smoke/windows/run-win-functional-smoke.ps1`。

---

## 1. 当前结论摘要

2026-12-11 已在 Windows 11 + Python 3.14 上按本计划完成 R-01～R-36 回归：`watch`、真实读卡器上传、账本、声音与通知均已实机验证；R-06（固定盘读卡器，BusType 失败场景）因缺少硬件标为 BLOCKED。2026-12-15 已用 Python 3.12/3.13/3.14 补充全量测试、TestPyPI 安装和 `watch` 冒烟。2026-12-22 完成编码专项自动化回归及 R-09/R-30 隔离实机复测：使用真实 SFTP 与 WebDAV 配置衍生的隔离测试配置，仅写入临时创建的远程测试目录并在结束后清理，未触碰真实照片与账本目录；R-06 仍为 BLOCKED。详细原始证据保存在本地归档目录，不随仓库与 sdist 分发；本文只保留可复现步骤、判定标准和当前结果摘要。

Windows 不设计 udev 自动触发、自动卸载、MTP/PTP、开机自启；这些是范围限制，不是回归失败项。Linux 侧识别与 udev 验收见 [`../design/card-detection-design.md`](../design/card-detection-design.md) 与 [`../test-plans/`](../test-plans/README.md)。

---

## 2. 回归清单与判定标准

| ID | 项目 | 判定标准 | 当前结果 |
|---|---|---|---|
| R-01 | Python + `uv sync` | 独立 `.venv`，不复制 Linux 环境 | 通过 |
| R-02 | OpenSSH Client | `ssh` / `sftp` / `ssh-keygen` 均可用，watch 预检通过 | 通过 |
| R-03 | PowerShell 通知前置 | PowerShell 可执行；Toast 失败时能回退气泡 | 通过 |
| R-04 | 内置读卡器 | BusType SD/MMC 可识别，真实上传成功 | 通过 |
| R-05 | USB 读卡器 | 盘符枚举与上传正常 | 通过 |
| R-06 | 固定盘读卡器 | BusType 不可用时 `--mount-point` 可处理 | BLOCKED：无硬件 |
| R-07 | 普通 U 盘 | 忽略并继续等待，无声音/无通知、不访问 NAS | 通过 |
| R-08 | 卡片标识一致性 | 同一张卡在内置/USB 读卡器间标识一致 | 通过 |
| R-09 | 含空格与非 ASCII 路径 | 项目、配置、缓存、日志、挂载点路径含空格或中文均可运行，配置保持 UTF-8 无 BOM | 通过（2026-12-22 使用真实 SFTP/WebDAV 隔离目录复验中文/空格路径与非法编码配置） |
| R-10 | 启动前已插卡 | 立即识别并同步一次，退出 0 | 通过 |
| R-11 | 启动后插卡 | 轮询发现并同步，退出 0 | 通过 |
| R-12 | 无卡超时 | 退出 3，收到等待超时通知 | 通过 |
| R-13 | Ctrl+C | 退出 130，不发送通知 | 通过 |
| R-14 | 操作锁冲突 | 非阻塞场景退出 1，输出 WARNING | 通过 |
| R-15 | 不自动卸载 | 同步结束后盘符仍存在 | 通过 |
| R-16 | 退出码 | 0/1/2/3/130 与用户命令文档一致 | 通过 |
| R-17 | 新照片上传 | 重命名、媒体时间、账本事件正确 | 通过 |
| R-18 | 无新照片/快速跳过 | 第二次运行不重传，滚动校验正常 | 通过 |
| R-19 | `--dry-run` | 只分类、不哈希、不上传、不向 NAS 写入 | 通过 |
| R-20 | 全量/校验参数 | `--full-hash`、`--no-fast-path`、`--verify-sample` 生效 | 通过 |
| R-21 | NAS 失败 | 退出 1，失败音 + critical 通知含原因 | 通过 |
| R-22 | 本地缓存 | 缓存路径、清理、SSD 检测保守判断正常 | 通过 |
| R-23 | status / 账本 | status、ledger pull 等命令正常 | 通过 |
| R-24 | 成功/失败声音 | 上升/下降音可听 | 通过 |
| R-25 | 声音模式 | auto/buzzer 发声；desktop/off 静音；volume 被忽略 | 通过 |
| R-26 | 结果通知 | 开始、同步完成、无新照片、失败通知均出现 | 通过 |
| R-27 | Toast 回退 | Toast 不可用时出现气泡通知 | 通过 |
| R-28 | 通知开关 | mode、notify_started、notify_no_photos、show_mount_point 生效 | 通过 |
| R-29 | 预检失败通知 | 非法参数/缺少 OpenSSH 时退出 2 且收到错误通知 | 通过 |
| R-30 | 中文、多行与特殊字符 | 标题/正文中文、多行、emoji、`&<>` 与控制字符/孤立代理项不乱码不破坏脚本，Toast XML 可严格解析 | 通过（2026-12-22 实机通知后端验证 emoji/控制字符/孤立代理项；Toast 不可用时回退气泡） |
| R-31 | PowerShell 缺失 | 跳过通知、记录一次警告，同步不受影响 | 通过 |
| R-32 | 卸载通知不出现 | Windows 不卸载，notify_ejected 不触发 | 通过 |
| R-33 | 自动化测试 | 无 POSIX 导入错误，Windows 专属分支执行，无失败/错误 | 通过 |
| R-34 | 启动脚本 | `scripts\nas-photosync-watch.cmd` 参数透传正常；脚本为纯 ASCII、不修改会话代码页 | 通过 |
| R-35 | 测试配置模板 | feedback.sound / feedback.notifications 生效 | 通过 |
| R-36 | 日志干净 | 无 Traceback 与 POSIX 专属命令导致的异常 | 通过 |

### 2.1 2026-12-22 编码专项隔离实机复测

本轮测试仅使用临时创建的本地中文/空格测试根目录，以及真实 SFTP 与 WebDAV 配置衍生的隔离测试配置；远程照片与账本目录均指向临时创建的隔离目录，测试结束后已删除，不读写真实照片目录与真实账本目录。

- **R-09**：SFTP 与 WebDAV 两种后端均完成模拟卡 `watch` 上传（退出 0，`status` 显示 3 张照片已处理），配置、卡片、缓存、日志、挂载点路径均包含中文与空格；生成的配置为 UTF-8 无 BOM 且中文路径值可被 `Config` 正确读回；日志可严格按 UTF-8 解码、无 NUL、LF 行尾、无 Traceback 或 POSIX 专属命令痕迹。将同一配置另存为 GBK 与 UTF-16 后运行 `status`，均返回退出码 2、输出 UTF-8 提示、无 Traceback、不创建状态/缓存目录且原文件字节不变。
- **R-30**：`feedback-test --notification --json` 实机调用返回 `status=ok`；由于未注册 AUMID，Toast 按预期回退为 `windows-balloon`。随后使用真实通知后端分别发送中文/多行/emoji/`&<>` 文本与含 `\x01`、`\x1b`、`\x7f`、孤立代理项的文本，两次均返回 `status=ok`、`backend=windows-balloon`，未出现崩溃或通知失败。Toast XML 严格解析由自动化单元测试覆盖。

---

## 3. 环境与隔离测试准备

推荐目录：代码工作副本、测试配置与测试数据、测试日志、NAS 隔离测试目录彼此分离。Windows 与 Linux 不要共用同一个 `.venv`；Windows 上必须重新执行 `uv sync`，不要从 Linux 复制虚拟环境、缓存或覆盖率产物。

获取代码可用 Git bundle（保留历史）或 zip 快照；交付包旁可附 SHA-256 校验值。创建隔离环境：

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\setup-win-e2e.ps1 `
    -NasHost YOUR_NAS_HOST -NasPort 22 -NasUser YOUR_NAS_USER
```

如需测试含空格路径，使用带空格的 `-TestRoot` 并加 `-Force`。脚本会校验写入配置或作为路径使用的参数（拒绝换行/控制字符，端口范围校验，YAML 字符串转义），从模板生成配置，创建模拟卡、空卡、普通 U 盘目录，创建隔离账本/数据库/日志/缓存目录，不写入用户默认配置。生成后检查配置中的 SSH 主机、用户名、私钥、known_hosts 与照片根是否正确；模板默认启用严格主机密钥校验与批处理模式，远程照片/账本目录指向 NAS 隔离测试目录。

先确认 SSH 与主机密钥：

```powershell
ssh -p 22 -i C:\Users\YOUR_USER\.ssh\id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST echo ok
ssh-keygen -F "YOUR_NAS_HOST" -f C:\Users\YOUR_USER\.ssh\known_hosts
# 非默认端口使用：ssh-keygen -F "[YOUR_NAS_HOST]:PORT" -f ...
```

OpenSSH 对默认端口 22 使用纯主机名记录，非默认端口才使用 `[host]:port`；NAS PhotoSync 按同样规则查找。NAS PhotoSync 不会关闭主机密钥校验，也不会交互式询问密码。

---

## 4. 自动化冒烟

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1
# 需要同时检查代码风格和类型时：
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1 -IncludeLint
```

脚本检查 uv、依赖同步、CLI 导入、时区数据、watch 帮助与全量测试。Windows 跳过大量 POSIX 用例，因此全量测试固定使用 `--no-cov`，覆盖率门禁只在 Linux 覆盖率作业执行。通过标准：脚本输出全部通过；测试无 failed/error；允许 skipped，但需记录原因（Windows 与 Linux 跳过集合不同，以“无失败、无错误”为准）。脚本在开始前把本进程 `[Console]::OutputEncoding`、`[Console]::InputEncoding` 与 `$OutputEncoding` 统一为 UTF-8 无 BOM，日志使用单一 UTF-8 无 BOM、LF 行尾写入函数；日志保存在测试目录 logs 下，可用 `Get-Content -Encoding UTF8` 查看，冒烟后确认日志可严格按 UTF-8 解码、无 NUL 且中文 `watch --help` 可读：

与 Linux 对称的功能冒烟使用共享 Python 核心，不访问真实 NAS/真实读卡器，隔离目录默认自动清理：

```powershell
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1
# 可选真实卡只读检查与三后端隔离目录：
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1 `
    -Backends local,sftp,webdav -RealCard E:\
```

流程、隔离约束、与 pytest 的分工及覆盖边界统一见 [`functional-smoke-test-plan.md`](functional-smoke-test-plan.md)。本计划的 R-04/R-05/R-24～R-31 等真实读卡器、声音与通知项未纳入自动功能冒烟，变更后仍需按本计划手工复验。

功能冒烟在 Windows 上自动覆盖含空格/中文路径、盘符绝对路径形式、`scripts\nas-photosync-watch.cmd --help` 参数透传与非法配置编码；真实盘符自动枚举、固定盘读卡器、Toast/气泡与通知显示仍按本计划手工验证。

```powershell
$log = Get-ChildItem "$TestRoot\logs\smoke-*.log" | Sort-Object LastWriteTime | Select-Object -Last 1
Get-Content -LiteralPath $log.FullName -Encoding UTF8 -TotalCount 20
```

另需在**清除 `PYTHONUTF8` / `PYTHONIOENCODING`** 的普通 PowerShell 会话中运行编码子集，验证测试自洽而非依赖全局 UTF-8 环境；CI 的 `test-windows` 作业整体在 `PYTHONUTF8=0` 下运行完整测试套件，并在 Linux/Windows runner 上确保 `openssl` 在 `PATH` 中，避免自签证书 TLS 探测用例被跳过。`run-win-smoke.ps1` 默认会为子进程设置 `PYTHONUTF8=1`，验证非 UTF-8 环境时需显式加 `-KeepPythonEnv` 保留当前未设置状态：

```powershell
Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1 -TestRoot $TestRoot -KeepPythonEnv
uv run pytest tests/integration/test_webdav_probe.py tests/integration/test_scripts.py --no-cov
```

`tests/integration/test_scripts.py` 会自动在 Windows PowerShell 5.1 与 pwsh 7（如已安装）之间覆盖 PowerShell 中文输出与脚本运行时校验；`test_webdav_probe.py` 的中文断言也不依赖 `PYTHONUTF8`。本文不记录具体 passed/skipped 数量，避免随测试套件变化漂移。

TLS 自签证书探测用例补充记录（2026-12-22）：`openssl` 需在 `PATH` 中（缺失时相关用例会自动跳过）：

```powershell
uv run pytest tests/integration/test_webdav_probe.py -v --no-cov
```

- `test_probe_self_signed_certificate_with_and_without_ca_file`：实际执行并通过；
- `test_probe_tls_server_name_overrides_certificate_hostname`：实际执行并通过，验证 `--tls-server-name`；
- `test_probe_insecure_flag_allows_self_signed_with_warning`：实际执行并通过；
- 其余 `world-readable password`、`symlink`、父目录符号链接与 FIFO 用例属于 POSIX 专属场景，在 Windows 按预期跳过。

---

## 5. 手工验收关键步骤

以下命令默认在代码工作副本根目录执行，并使用测试配置 `$Cfg` 与测试根 `$TestRoot`。每条命令执行后查看 `$LASTEXITCODE`。

- **无卡超时（R-12）**：不插卡运行 `watch --timeout 5`，约 5 秒后退出 3，日志出现等待与超时信息，无 Traceback。
- **缺少 OpenSSH（R-29）**：临时从当前会话 PATH 移除 OpenSSH，确认找不到 ssh，运行 watch 退出 2，日志提示缺少 OpenSSH；检查后恢复 PATH。
- **Ctrl+C（R-13）**：等待阶段按 Ctrl+C，退出 130，日志记录用户中断，再次运行可正常获取锁。若终端显示其他退出码，以日志和实际 `$LASTEXITCODE` 为准。
- **等待期间 status 不阻塞（R-23）**：窗口 A 运行 `watch --timeout 60`，窗口 B 运行 `status`，B 几秒内返回 0，A 仍在等待。
- **模拟卡上传（R-10/R-17）**：`watch --mount-point "$TestRoot\SD_CARD" --no-eject`，退出 0，日志识别相机卡并上传模拟照片，NAS 隔离目录出现文件与账本段，本地 status 计数增加。
- **空卡（R-18 相关）**：`watch --mount-point "$TestRoot\EMPTY_CARD" --no-eject`，退出 0，报告无照片，不上传、不新增账本事件。
- **普通 U 盘（R-07）**：`watch --mount-point "$TestRoot\USB_DRIVE" --timeout 10`，退出 3，不识别为相机卡，不上传。
- **真实 SD 卡（R-04/R-05/R-15）**：确认盘符后运行 `watch --mount-point E:\ --no-eject` 或不带 `--mount-point` 自动枚举；退出 0，照片上传到 NAS 隔离目录，账本新增事件，同步完成后盘符仍存在。读卡器被识别为固定盘时程序尝试读取 BusType；BusType 失败时使用显式盘符。
- **第二次运行（R-18）**：同一张卡再次运行，退出 0，无新照片，NAS 照片数量不增加，不重复生成上传事件。
- **含空格与非 ASCII 路径（R-09）**：分别用含空格、含中文的 `-TestRoot` 重新生成配置并运行模拟卡上传，配置/卡/缓存/日志/挂载点路径仍成功，无路径解析或引号错误；生成的 `config.yaml` 为 UTF-8 无 BOM，中文值可被 `Config` 正确读回。手工把配置另存为 GBK/ANSI 或 UTF-16 后运行 `nasphotosync --config <path> status`，应返回 2、提示另存为 UTF-8 且无 Traceback/SQLite 数据库写入。
- **操作锁冲突（R-14）**：窗口 A 用 Python 持有操作锁一段时间，窗口 B 立即运行 watch；B 退出 1，日志提示已有任务运行、不支持多卡/并发；A 释放后可正常同步，无未处理锁异常。
- **dry-run 与全量参数（R-19/R-20）**：dry-run 只分类不哈希/上传/写清单，NAS 文件数不变；`--full-hash` / `--no-fast-path` 使全部媒体成为候选；`--verify-sample 1` 只校验少量样本。
- **NAS 失败（R-21）**：临时指向不可达主机，退出 1，失败音与 critical 通知含原因。
- **自动盘符枚举（R-04/R-05）**：确保目标卡是唯一有效候选后不带 `--mount-point` 运行 watch，能自动枚举真实盘符；多张有效卡时只处理路径第一张，其余记录忽略。

- **特殊字符通知（R-30）**：确认标题/正文含中文、多行、emoji 时显示正常；含 `\x01`、`\x1b`、孤立代理项等异常文本时通知不崩溃且 Toast XML 可解析（自动化单测覆盖，实机用通知测试或构造异常文件名触发失败通知确认无丢失）。Windows 终端中文乱码与通知显示属于不同编码边界，不要据此判定通知失败。

日志检查（R-36）：

```powershell
Select-String -Path "$TestRoot\logs\nasphotosync.log" `
    -Pattern 'Traceback|fcntl|os\.uname|findmnt|udisksctl|\bsudo\b|\bbeep\b'
Get-Content -Encoding UTF8 -Tail 100 "$TestRoot\logs\nasphotosync.log"
```

通过标准：没有 Traceback，没有因缺少 POSIX 专属能力导致的异常，日志可严格按 UTF-8 解码且中文可读；允许出现“Windows 不支持自动卸载”等预期提示。

---

## 6. 声音与通知验收要点

测试配置默认声音与通知为 auto。同步成功应听到上升音并看到开始/完成通知；无新照片看到开始/无新照片通知；失败听到下降音并看到开始/失败通知。Toast 不可用时允许回退气泡。Windows 不自动卸载，因此不会出现卸载通知。

关键发现：Windows 11 对未注册 AUMID 的 Toast 会静默丢弃，调用成功但横幅和通知中心都不出现。因此通知后端发送前先确认应用是否出现在开始菜单应用列表，否则触发气泡回退。判定通知是否可见时，以屏幕/通知中心实际显示为准，不能只看退出码。PowerShell 7 下 WinRT Toast 类型可能不可用，会自动回退气泡；开始菜单枚举、WinForms 与 watch 退出码不受影响。

如果机器没有蜂鸣器或系统蜂鸣 API 不可用，允许静默降级，但不得影响同步退出码。不想反复听到提示音时可关闭声音；不需要通知时关闭通知模式或单独关闭开始/无新照片通知。通知停留时间在 Windows 上只近似生效。另需验证：无卡超时退出 3 并收到等待超时通知；缺少 OpenSSH 或非法参数退出 2 并收到错误通知；Ctrl+C 不发送通知；PowerShell 缺失时只警告一次且同步不受影响。

---

## 7. 退出码速查

| 退出码 | 含义 | 典型场景 |
|---|---|---|
| 0 | 成功 | 上传完成、无新照片、空卡 |
| 1 | 同步失败 | NAS 不可达、认证失败、上传失败、卡被拔出、锁冲突 |
| 2 | 配置/环境错误 | 参数非法、缺少 OpenSSH、缺少 WebDAV extra |
| 3 | 等待超时 | timeout 到期仍无有效卡 |
| 130 | 用户中断 | Ctrl+C |

完整命令与退出码以 [`../../user/commands.md`](../../user/commands.md) 为准。

---

## 8. 判定标准与 BLOCKED 条件

回归可判定为 DONE 的最低条件：自动化冒烟全部通过且测试无失败；无卡超时、缺少 OpenSSH、Ctrl+C、status 并发、含空格路径符合预期；至少完成一次真实 SD 卡上传；第二次运行无新照片；空卡、普通 U 盘、锁冲突、不自动卸载、自动盘符枚举符合预期；日志无平台相关 Traceback；结果写入本文并同步到路线图缺口。

2026-12-11 判定：最低条件满足，R-06 固定盘读卡器不在最低条件内，标为 BLOCKED；本轮回归结论为 DONE。如果 Windows 无法访问 NAS，则上传、账本、空卡完整同步、锁冲突等依赖 NAS 的项目必须标记为 BLOCKED，不能把回归验收标成 DONE；可以先用模拟卡和自动化测试验证与 NAS 无关的 Windows 平台行为。

当前未覆盖项：R-06 固定盘读卡器/BusType 失败；真实 RAW-only 卡；多张物理卡同时插入。后续硬件缺口统一见 [`../roadmap.md`](../roadmap.md)。

---

## 9. 清理测试环境

确认测试完成后，只删除隔离测试目录与 NAS 隔离测试目录（删除前确认路径无误）。不要删除生产照片目录、生产账本目录或代码仓库。

---

## 10. 安全与范围说明

不关闭 SSH 主机密钥校验，不使用密码认证；Windows 不自动卸载/弹出 SD 卡；不支持 PTP/MTP，仅支持磁盘形式挂载的读卡器；Windows 主用单次 watch，不做开机自启，`watch --loop` 存在但不是 Windows 推荐部署方式；测试配置只指向 NAS 隔离目录，不得把照片根改成生产照片目录。
