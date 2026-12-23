# NAS PhotoSync 本地 `watch` 模式设计

> 文档类型：功能设计
> 状态：当前
> 最后更新：2026-12-23
> 适用平台：Linux 桌面、Windows 10/11；`--loop` 主要面向 Linux/NAS 容器
> 读者：维护者、贡献者、需要理解 `watch` 生命周期与并发边界的开发者
>
> 相关文档：
> [`card-detection-design.md`](card-detection-design.md)（相机卡识别、卷枚举与 udev）、
> [`audio-notification-design.md`](audio-notification-design.md)（声音与通知设计）、
> [`platform-support.md`](platform-support.md)（平台矩阵）、
> [`upload-safety-design.md`](upload-safety-design.md)（上传安全与改名重试）、
> [`../security-hardening.md`](../security-hardening.md)（安全基线）、
> [`../../user/commands.md`](../../user/commands.md)（命令、参数与退出码）、
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段）、
> [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.md)（Windows 实机验收）

---

## 0. 速览

- **目标**：Linux/Windows 普通用户无需 root 或系统服务，先启动 `watch` 再插卡；发现有效相机卡后同步一次退出，`--loop` 用于 NAS/容器常驻等待。
- **主流程**：校验配置/参数 → 后端预检 → 等待并识别相机卡（含 settle 二次确认）→ 获取操作锁 → `run()`/`SyncPipeline` 同步（识别、计划、上传/校验、账本事件、反馈）→ 按 `source.eject` 卸载 → 退出或等待下一轮。
- **并发与锁**：空闲等待不持锁，`status` 不被阻塞；同步阶段只支持单卡，udev 非阻塞冲突良性跳过，单次 `watch` 锁冲突退出 1，`--loop` 等待下一轮。
- **边界**：Windows 不自动卸载、不开机自启、不设计自动触发；`--dry-run` 是在线只读预演，完全离线预览使用独立 `preview`；普通 U 盘忽略继续等待，空卡报告“无照片”并退出 0。
- **实现与验收**：入口与循环在 `app/watch.py` / `app/watch_loop.py` / `app/runner.py`；测试与 Windows 实机回归见 [`../testing.md`](../testing.md) 与 [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.md)。

---

## 1. 背景与目标

早期运行方式面向无头 Ubuntu：udev 监听读卡器，systemd 触发一次性同步服务，程序按设备名查找挂载点并在同步后卸载。这要求预先安装 udev/systemd，不适合普通 Linux 桌面，也无法直接用于 Windows。

`watch` 提供更简单的方式：用户先在终端启动程序，再插入相机 SD 卡；程序发现有效卡后同步一次，然后退出。核心目标：

- Linux 与 Windows 同版交付；
- Linux 普通用户无需 root，不依赖 udev/systemd；
- Windows 普通用户无需安装系统服务；SFTP 后端依赖系统 OpenSSH Client，`local` 不需要，`webdav` 需要可选 `[webdav]` extra；
- 复用现有扫描、哈希、缓存、上传、账本与数据库逻辑；
- 不破坏既有 udev/systemd/手动 `sync` 行为。

默认 `watch` 是单次模式：等待 → 识别 → 同步 → 退出，不会继续等待下一张卡。`watch --loop`（或 `source.watch.loop: true`）提供常驻等待，主要面向 NAS 本机与容器；Windows 上不作为推荐部署方式。

---

## 2. 非目标与限制

明确不做：托盘 GUI、开机自启、exe/单文件打包、多张 SD 卡并行同步、PTP/MTP、NAS → 本地反向同步、修改 NAS 账本格式、SSH 密码认证或关闭 SSH 主机密钥校验、引入 `psutil`/`pyudev`/`paramiko` 等新运行时依赖。WebDAV 使用 `password_file`，不属于 SSH 认证。

已知限制：Windows 不自动卸载/弹出 SD 卡；只处理一张卡，不做并行；默认单次运行，常驻需 `--loop`；Windows 长路径仍受系统策略限制；固定盘通过 BusType 判断，不再由用户开关扩大候选范围；提示音依赖硬件/系统能力，不可用时静默降级。

---

## 3. 用户场景

1. Linux 桌面用户运行 `watch`，插入相机 SD 卡，程序同步后退出。
2. Windows 用户运行 `watch`，插入读卡器，程序同步后退出。
3. 启动程序时卡已插好，程序立即处理，无需重新插拔。
4. 插入普通 U 盘，程序忽略并继续等待。
5. 插入空相机卡，程序识别为相机卡，报告“无照片”，退出码 0。
6. 使用 `--timeout`，超时仍无有效卡时退出码 3。
7. 已有 udev/systemd 环境继续使用原方式，不受影响。
8. 只关心某个固定盘符或目录时，使用 `--mount-point` 跳过自动枚举。

---

## 4. CLI 与配置边界

命令形式、完整参数、默认值和退出码以 [`../../user/commands.md`](../../user/commands.md) 与 [`../../user/configuration.md`](../../user/configuration.md) 为准。设计需要记住的约束：

- `--config` 既可放在子命令之前，也可放在 `watch` 之后。
- `--timeout` / `--interval` 必须是有限数值，上限 10 年；`--interval` 与配置 `poll_interval_sec` 必须大于 0；`--verify-sample` 必须是非负 32 位整数。非法值由参数解析直接报错，退出码 2。
- `watch` 配置在运行前统一校验；数值越界、非有限值、转换溢出或类型错误时退出码 2。
- `--no-eject` 只修改内存配置，不写回文件；因此 `watch` 必须把已加载的 `Config` 直接传给 `run()`，不能让它重新读取配置文件。
- `--dry-run` 是在线只读预演：读取 NAS 最新账本并检查目标可写性，不哈希、不上传、不写清单，也不向 NAS 写入。完全离线预览使用独立的 `preview` 命令，见 [`preview-design.md`](preview-design.md)。
- `--loop` 之外不提供 `--continuous`、`--skip-existing`、`--retry`。

`watch` 特有退出码：

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败，或同步阶段锁冲突 |
| 2 | 参数、配置或环境错误（如缺少 OpenSSH、缺少 WebDAV extra、WebDAV 离线配置非法） |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户 Ctrl+C 中断 |

退出码 2、3 时，如果 `feedback.notifications.mode` 开启，会发送对应的错误/超时桌面通知；Ctrl+C（130）不发送。同步结果状态与通用退出码映射见用户命令文档。

---

## 5. 单次 `watch` 行为流程

```text
启动
  ├─ 校验 watch 配置
  ├─ 应用 --no-eject 覆盖
  ├─ 启动预检（local 跳过；sftp 检查 OpenSSH/私钥/known_hosts；webdav 检查 extra/离线配置）
  ↓
扫描候选卷 ──发现有效卡──┐
  │                     │
  │ 未发现              ▼
  │                 等待 settle_sec
  │                     │
  │                二次确认有效
  │                     │
  ├─ 按 interval 轮询 ◄──┘（卡被拔出则回到轮询）
  │
  ├─ 超时 → 退出 3
  ↓
获取操作锁（被占用则退出 1）
  ↓
调用 run(mount_point=..., config=config, policy=...)
  │  └─ SyncPipeline：识别 → 计划 → 上传/校验 → 账本事件 → 反馈
  │  （run 的统一出口按 source.eject 卸载；Windows 不操作）
  ↓
退出 0 / 1
```

### 5.1 启动预检

- `backend: local` 直接通过，不需要 OpenSSH。
- `backend: webdav` 检查 `httpx` 可选依赖与离线配置（URL、密码文件、CA/TLS 组合），非法或缺失时返回 2。
- `backend: sftp` 检查 `ssh`、`sftp`、`ssh-keygen` 是否存在；缺失任一命令记录安装提示并返回 2。
- 不支持的 `smb` / `ftp` 后端记录错误并提示改用 `webdav` 或 `local`，返回 2。
- SSH 私钥和 `known_hosts` 缺失只告警，真正同步时由 `run()` 返回失败。
- 预检不访问网络，不要求 NAS 在线。

### 5.2 启动扫描与轮询

启动后立即扫描一次，因此“启动前已插卡”和“启动后插卡”行为一致。未发现有效卡时按 `poll_interval_sec` 重新扫描；空闲时只记录一次等待日志，避免刷屏。轮询不依赖 udev、systemd、`findmnt` 或 Windows 服务；每次轮询只做目录/盘符级检测，不遍历整张 SD 卡。候选卷枚举与识别规则见 [`card-detection-design.md`](card-detection-design.md)，本文不重复。

### 5.3 稳定等待

首次识别有效卡后等待 `settle_sec`，再次确认 `DCIM`、DCF 子目录和媒体文件仍有效；确认成功才进入同步。等待期间卡被拔出或变得无效时回到轮询，不退出。

### 5.4 多卡处理

所有候选卷已排序、去重；只处理排序第一张；其余有效卡记录日志后忽略；同步完成后退出，不处理第二张。当前版本明确单卡，不排队、不等待、不并行；多卡队列候选见 [`../roadmap.md`](../roadmap.md)。

### 5.5 锁与同步

空闲等待期间不持有操作锁，因此 `status` 不会被阻塞。进入同步前尝试非阻塞加锁；锁被占用时记录“已有任务正在运行，当前版本不支持多卡/并发，跳过本次插入”，然后退出 1，不排队等待。获取锁后调用 `run()`，`watch` 使用 `SyncResult.exit_code` 作为退出码。

### 5.6 Ctrl+C

等待阶段和同步阶段都捕获 `KeyboardInterrupt`，记录用户中断日志，返回 130。锁由上下文管理器释放，不留下需要手工清理的死锁文件。

### 5.7 `--loop` 常驻流程

`watch --loop` 或 `source.watch.loop: true` 用于 NAS 本机/容器：

1. 等待一张有效相机卡。
2. 在操作锁内同步一次。
3. 等待卡片从候选卷消失并稳定 `removed_settle_sec`。
4. 等待 `loop_interval_sec` 后继续下一轮。

限制与信号语义：

- 卡片一直插着时不会重复同步；需要拔出后重新插入。
- `SIGTERM` 返回 0，`SIGINT` 返回 130；信号语义仅 POSIX 有效，Windows 上不作为常驻部署目标。
- 信号处理器只设置停止标志与退出码，不在处理器内写日志或获取锁；信号日志在处理器之外记录。
- 常驻等待使用最长 0.25 秒的分段休眠并检查停止标志，收到信号后尽快退出，不会被长 `loop_interval_sec` 或 `removed_settle_sec` 拖延。
- 锁冲突时记录日志并等待下一轮，不排队。
- 预检、配置错误、等待超时仍返回 2/3。
- 等待移除属于轮询：检测命中降为 DEBUG，只在“发现卡/卡移除”时记录 INFO。
- 容器中的热插拔与卡片标识依赖见 [`docker-deployment-design.md`](docker-deployment-design.md)。

---

## 6. 模块架构与调用关系

`watch` 的编排位于 `app/watch.py`（单次）与 `app/watch_loop.py`（常驻），CLI 入口在 `cli/commands/sync.py`。调用关系：

```text
cli/commands/sync.cmd_watch
  └─ app/watch.watch_once
       ├─ app/config.Config.watch_settings
       ├─ source/mounts.list_candidate_mounts
       ├─ source/cardcheck / source/detector
       ├─ platforms/locking.operation_lock
       └─ app/runner.run
            ├─ app/runtime.build_sync_deps
            ├─ sync/pipeline.SyncPipeline
            └─ 统一出口：卸载、反馈、关闭资源
```

`run()` 的公开签名约束：`device_name` 与 `mount_point` 互斥；`config` 与 `config_path` 互斥；显式 `mount_point` 时不再枚举候选卷；`watch` 把自己的内存配置传给 `run()`，保证 `--no-eject` 等临时覆盖生效。完整函数签名以代码为准；包结构与依赖方向见 [`../architecture.md`](../architecture.md)。

---

## 7. 平台差异对 `watch` 的影响

平台能力矩阵见 [`platform-support.md`](platform-support.md)；声音/通知实现见 [`audio-notification-design.md`](audio-notification-design.md)。对 `watch` 生命周期有直接影响的差异：

- 文件锁：POSIX 使用 `fcntl.flock`；Windows 使用 `msvcrt.locking` 字节范围锁。
- 挂载点发现：Linux 使用 `lsblk` 真实卷枚举与目录回退；Windows 使用盘符枚举 + BusType。
- 卸载：Linux 按 `source.eject` 尝试；Windows 不操作，只记录提示。
- SSH 连接复用：POSIX 启用 `ControlMaster`/`ControlPath`/`ControlPersist`；Windows 禁用，避免套接字路径与盘符歧义。
- 单文件上传：所有平台统一使用 `sftp put`，避免旧版 `scp` 远端 shell 路径解释与 `C:\...` 冒号歧义。
- 常驻循环：Linux 支持 `SIGTERM`/`SIGINT` 语义；Windows 信号语义有限，不作为推荐目标。

Windows 相关模块通过平台分支或延迟导入实现，不在模块顶层导入 Windows 专属模块；Linux 上导入 CLI 不依赖 `fcntl`、`os.uname`、`df`、`findmnt`、`udisksctl`、`sudo`、`beep` 或 `/dev/console`。

---

## 8. 锁、并发与维护任务

操作锁把同步、对账、审计、重建和维护命令串行化。锁文件默认位于 `~/.local/share/nas-photosync/nas-photosync.lock`，可用 `state.lock_path` 覆盖。公共 API 是 `operation_lock(lock_path, blocking=True/False)`。

并发语义：

- udev 同步使用非阻塞锁，遇忙按良性跳过退出 0，避免服务堆积。
- `watch` 空闲等待不持锁，因此 `status` 不被阻塞。
- `watch` 同步阶段遇忙立即退出 1，不排队、不等待；当前版本只支持单卡。
- `watch --loop` 同步阶段遇忙记录日志并等待下一轮。
- `verify-card`、`preview` 与维护任务默认阻塞等待；`inspect` / `doctor` / `system` 不持锁。
- 进程退出或崩溃时由操作系统释放锁，不产生“死锁文件”。

Windows 实现细节：统一使用非阻塞标志，阻塞语义由 Python 层循环实现；重试间隔 0.1 秒，允许 Ctrl+C 及时中断；不能通过 `read()` 判断锁文件是否为空，因为另一个句柄持有字节范围锁时读取会抛 `PermissionError`，改用 `os.fstat(...).st_size` 判断是否需要初始化锁文件；锁文件 PID 写入属于辅助信息，失败可忽略；权限设置失败只记录 debug。锁文件安全打开与权限收紧见 [`../security-hardening.md`](../security-hardening.md) SEC-06。

---

## 9. 卸载策略

`source.eject` 支持 `auto` / `always` / `never`：

| 策略 | Linux | Windows |
|---|---|---|
| `auto` | 只尝试 `udisksctl unmount -b <block_device>`；失败只记录日志 | 不操作 |
| `always` | 按平台能力尝试；可回退到 `sudo umount` | 不操作 |
| `never` | 不卸载 | 不卸载 |

`--no-eject` 覆盖配置，等价于本次运行使用 `never`。卸载在 `run()` 的统一出口执行，条件是已识别相机卡且本次不是 dry-run；空卡、无新照片和成功上传都会走统一出口。卸载失败不影响同步结果，只记录 warning。Windows 返回“不支持”，不抛异常，不自动弹出 SD 卡。

无头 Linux 可选的 `--automount` 不由 `source.eject` 控制：helper 在服务退出后卸载自己创建的挂载，发生在程序退出之后，因此不会经过程序卸载流程或触发 `notify_ejected`。automount 模式建议仍将 `source.eject` 设为 `never`，避免程序重复尝试。详见 [`card-detection-design.md`](card-detection-design.md)。

---

## 10. SSH 安全策略与 Windows 前置条件

Windows SFTP 后端需要系统 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）、SSH 私钥与 `known_hosts`；`local` 不需要 SSH；`webdav` 需要可选 extra、合法离线配置与密码文件，不需要 OpenSSH。缺少 OpenSSH 命令时 `watch` 启动即退出 2；私钥或 `known_hosts` 缺失时只告警，真正同步时失败并退出 1。

安全约束：始终使用 `StrictHostKeyChecking=yes` 与 `BatchMode=yes`；不关闭主机密钥校验，不交互式询问密码，不引入 SSH 密码认证；远程路径始终使用 POSIX 风格，本地路径在 SFTP 批处理中转换为 POSIX 形式。OpenSSH 对默认端口 22 使用纯主机名记录，非默认端口才使用 `[host]:port`；`check_known_host()` 必须按同样规则调用 `ssh-keygen -F`。

Windows 禁用 SSH 连接复用；POSIX `ControlPath` 优先使用用户专属私有目录，缺失或不可用时回退到按 UID 隔离的临时私有目录。所有平台单文件与批量上传统一使用 `sftp put`；批处理路径经过控制字符/引号/通配符/`..` 校验后再引用。远端改名超时与重试由 `transfer.rename.*` 配置，超时/断连后探测最终与临时文件状态，绝不覆盖最终文件；见 [`upload-safety-design.md`](upload-safety-design.md)。完整安全基线见 [`../security-hardening.md`](../security-hardening.md) SEC-07/SEC-08。

---

## 11. 失败处理与边界情况

| 场景 | 行为 |
|---|---|
| 启动时无卡 | 打印一次等待日志，按间隔轮询 |
| `--timeout` 到期无卡 | 退出 3 |
| 启动时已插卡 | 立即扫描并处理 |
| 普通 U 盘 | 忽略并继续等待，不响铃、不通知、不访问 NAS |
| 空相机卡 | 进入同步，报告“无照片”，退出 0 |
| 同时多张有效卡 | 排序取第一张，其余记录忽略 |
| 稳定等待期间拔卡 | 回到轮询，不退出 |
| 同步期间拔卡 | 上传/读取失败，返回失败结果，退出 1 |
| NAS 不可达 | 账本拉取或连接测试失败，退出 1 |
| `known_hosts` 缺少主机密钥 | 同步前失败，退出 1 |
| 部分照片上传失败 | 返回 `UPLOAD_FAILED`，退出 1，失败计数写入结果 |
| 操作锁被占用 | `watch` 记录警告并退出 1；`--loop` 等待下一轮 |
| 空闲等待时执行 `status` | 不被阻塞 |
| Ctrl+C | 记录用户中断，退出 130 |
| 路径含空格 | 配置、卡路径、缓存路径均按参数传递，不拼接 shell 字符串 |
| 读卡器被识别为固定盘 | 通过 BusType 判断；失败时使用 `--mount-point` |
| 远端改名超时/断连 | 探测最终与临时文件后返回成功、已存在、可重试或失败；重试耗尽则本次失败，下次重新上传 |
| 提示音不可用 | 静默降级，不影响退出码 |

---

## 12. 测试与验收入口

自动化测试覆盖 `watch` 超时、启动已插卡、插卡后发现、U 盘忽略、空卡、多卡、锁冲突、同步失败、`--mount-point`、`--no-eject`、Ctrl+C、后端预检、`--loop` 信号与分段等待、钩子异常隔离等；测试分层与门禁见 [`../testing.md`](../testing.md)。本文不维护测试文件清单或测试数量。

Windows 实机回归已完成，当前结果、BLOCKED 项与复现步骤见 [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.md)。Linux 识别与 udev 验收见 [`card-detection-design.md`](card-detection-design.md) 与 [`../test-plans/`](../test-plans/README.md)；尚未完成的硬件缺口见 [`../roadmap.md`](../roadmap.md)。

---

## 13. 未来扩展

多卡顺序队列是未实现候选，关键约束见 [`../roadmap.md`](../roadmap.md)。完全离线预览由独立的 `preview` 命令提供；离线等待形态尚未承诺。Windows 常驻部署、托盘/开机自启、自动卸载仍不是目标。
