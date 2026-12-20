# NAS PhotoSync 本地 `watch` 模式设计

> 文档类型：功能设计
> 状态：当前 `watch` 设计；相机卡识别细节以
> [`card-detection-design.md`](card-detection-design.md) 为准。
> Windows 已于 2026-12-11 完成当前版本实机回归（见 14.2.1）。
> 最后更新：2026-12-20
> 适用平台：普通 Linux 桌面、Windows 10/11
>
> 本文只描述 `watch` 的生命周期、CLI、锁、卸载和平台差异。DCF/EXIF 识别
> 规则、容量检查、`sd_card`、`watch.mount_roots`、
> `watch.include_fixed_drives` 等已由
> [`card-detection-design.md`](card-detection-design.md) 取代，本文
> 不再重复。
>
> 相关文档：
> [`docs/user/README.md`](../../user/README.md)（用户文档入口）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](../development.md)（开发手册）、
> [`card-detection-design.md`](card-detection-design.md)、
> [`audio-notification-design.md`](audio-notification-design.md)（声音与通知设计）、
> [`windows-test-plan.md`](../test-plans/windows-test-plan.md)、
> [`ledger-design.md`](ledger-design.md)

---

## 1. 背景与目标

NAS PhotoSync 原有运行方式面向无头 Ubuntu 系统：

- udev 监听特定 USB 读卡器；
- systemd 触发一次性同步服务；
- 程序按设备名查找挂载点，同步后卸载 SD 卡。

这种方式稳定，但要求用户预先安装 udev 规则和 systemd 服务，不适合普通
Linux 桌面，也无法直接用于 Windows。

`watch` 模式提供一种更简单的使用方式：

```bash
nasphotosync watch
```

用户先在终端启动程序，再插入相机 SD 卡；程序发现有效卡后同步一次，
然后退出。核心目标：

- Linux 与 Windows 同版交付；
- Linux 普通用户无需 root，不依赖 udev / systemd；
- Windows 普通用户无需安装系统服务；SFTP 后端依赖系统 OpenSSH Client，
  `local` 不需要，`webdav` 需要可选 `[webdav]` extra 与外部 HTTP 依赖；
- 复用现有扫描、哈希、缓存、上传、账本与数据库逻辑；
- 不破坏既有 udev / systemd / 手动 `sync` 行为。

## 2. 非目标与限制

明确不做：

- 托盘 GUI、开机自启；
- exe / 单文件打包；
- 多张 SD 卡并行同步；
- PTP/MTP 相机协议，仅支持以磁盘形式挂载的读卡器；
- NAS → 本地反向同步；
- 修改 NAS 端账本格式；
- SSH 密码认证，或关闭 SSH 主机密钥校验（WebDAV 使用 `password_file`，
  不属于 SSH 认证）；
- 引入 `psutil`、`pyudev`、`paramiko` 等新运行时依赖。

默认 `watch` 是单次模式：等待 → 识别 → 同步 → 退出，不会继续等待下一张卡；
`watch --loop`（或 `source.watch.loop: true`）提供常驻等待，见 5.7 节，主要面向
NAS 本机与容器，Windows 上不作为推荐部署方式。

## 3. 用户场景

1. Linux 桌面用户运行 `nasphotosync watch`，插入相机 SD 卡，程序同步后退出。
2. Windows 用户运行 `nasphotosync watch`，插入读卡器，程序同步后退出。
3. 启动程序时卡已插好，程序立即处理，无需重新插拔。
4. 插入普通 U 盘，程序忽略并继续等待。
5. 插入空相机卡，程序识别为相机卡，报告“无照片”，退出码 0。
6. 用户使用 `--timeout`，超时仍无有效卡时退出码 3。
7. 用户已有 udev / systemd 环境，继续使用原方式，不受影响。
8. 用户只关心某个固定盘符或目录，使用 `--mount-point` 跳过自动枚举。

## 4. CLI 与配置

### 4.1 命令形式

```bash
nasphotosync watch
nasphotosync watch --loop
nasphotosync watch --timeout 600
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
nasphotosync watch --no-eject
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--config` 既支持放在子命令之前，也支持放在 `watch` 之后。

### 4.2 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--timeout SECONDS` | 配置值，默认 `0` | 等待有效卡的超时；`0` 表示无限 |
| `--interval SECONDS` | 配置值，默认 `1.0` | 轮询间隔，必须大于 0 |
| `--mount-point PATH` | 配置 `source.mount_point` 或空 | 只检查指定路径，不做平台枚举 |
| `--no-eject` | 无 | 本次运行强制不卸载 |
| `--loop` | 配置 `source.watch.loop`，默认 `false` | 常驻循环等待下一张卡 |
| `--full-hash` / `--no-fast-path` | 无 | 强制本次对全部媒体计算 SHA-256 |
| `--verify-sample N` | 配置 `fast_skip.verify_sample` | 本次滚动校验数量；`0` 关闭 |
| `--dry-run` | 无 | 在线只读预演：读取 NAS 最新账本并检查目标可写性，扫描分类预览 source → target；不哈希、不上传、不写清单，也不向 NAS 写入（不推送 outbox、不创建远端目录）。完全离线预览请使用独立的 `preview` 命令 |
| `--config PATH` | 默认配置 | 可放在子命令前后 |

`--loop` 之外不提供 `--continuous`、`--skip-existing`、`--retry`。

### 4.3 配置

```yaml
source:
  mount_point: ""               # 可选显式挂载点
  scan_roots: []                # 额外扫描根目录（容器常用）
  discovery: auto               # auto / lsblk / fs
  card_id: auto                 # auto / off
  eject: auto                   # auto / always / never
  watch:
    poll_interval_sec: 1.0      # 轮询间隔，必须 > 0
    settle_sec: 2.0             # 首次识别后等待挂载稳定的时间
    timeout_sec: 0              # 0 = 无限等待
    loop: false                 # 常驻循环
    loop_interval_sec: 10.0     # 常驻循环空闲间隔
    removed_settle_sec: 5.0     # 卡片移除确认时间
```

约定：

- 相机卡识别使用 DCF + JPG/RAW/HEIF/视频 + EXIF/容器头，不再检查容量或固定
  文件名模式；`media.include_videos` 控制视频是否参与识别；
- `source.eject` 缺省或非法值回退为 `auto`；
- 配置使用深度合并，缺少的新字段会自动补齐；
- `watch` 配置在运行前统一校验，数值越界、非有限值（`NaN`/`Infinity`）、转换
  溢出或类型错误时退出码为 2；所有秒数字段不得超过 10 年（`315360000` 秒），
  `poll_interval_sec` 必须大于 0，其余不得为负。`--timeout` / `--interval`
  覆盖值与配置使用同样的有限值与范围约束，`--verify-sample` 必须是非负 32 位
  整数。完整字段以
  [`../../user/configuration.md`](../../user/configuration.md) 为准。

### 4.4 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败 |
| 2 | 参数、配置或环境错误（如缺少 OpenSSH 命令、缺少 WebDAV extra 或 WebDAV 离线配置非法） |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户 Ctrl+C 中断 |

退出码 2、3 时，如果 `feedback.notifications.mode` 开启，会发送对应的错误/超时
桌面通知；Ctrl+C（130）不发送。

## 5. 单次 `watch` 行为流程

`watch` 的状态流程如下：

```text
启动
  │
  ├─ 校验 watch 配置
  ├─ 应用 --no-eject 覆盖
  ├─ 启动预检（local 跳过；sftp 检查 OpenSSH/私钥/known_hosts；webdav 检查 extra/离线配置）
  │
  ▼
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
  │
  ▼
获取操作锁（被占用则退出 1）
  │
  ▼
调用 run(mount_point=..., config=config, policy=...)
  │  （run 的统一出口按 source.eject 卸载；Windows 不操作）
  ▼
退出 0 / 1
```

### 5.1 启动预检

- `destination.backend == "local"` 时直接通过，不需要 OpenSSH；
- `destination.backend == "webdav"` 时检查 `httpx` 可选依赖与离线配置
  （URL、密码文件、CA/TLS 组合），非法或缺失时记录错误并返回退出码 2；
- `destination.backend == "sftp"` 时检查 `ssh`、`sftp`、`ssh-keygen` 是否存在；
  缺失任一命令记录安装提示并返回退出码 2；
- 不支持的 `smb` / `ftp` 后端记录错误并提示改用 `webdav` 或 `local`，返回 2；
- 检查配置的 SSH 私钥和 `known_hosts`（仅 SFTP 后端）；缺失只告警，真正同步时
  由 `run()` 返回失败；
- 预检不访问网络，不要求 NAS 在线。

### 5.2 启动扫描与轮询

- 启动后立即扫描一次，因此“启动前已插卡”和“启动后插卡”行为一致；
- 未发现有效卡时按 `poll_interval_sec` 重新扫描；
- 空闲时只记录一次“等待 SD 卡插入...”，避免刷屏；
- 轮询不依赖 udev、systemd、`findmnt` 或 Windows 服务；
- 每次轮询只做目录/盘符级检测，不遍历整张 SD 卡。

### 5.3 稳定等待

- 首次识别有效卡后等待 `settle_sec`；
- 再次确认 `DCIM`、DCF 子目录和媒体文件仍有效；
- 确认成功才进入同步；
- 等待期间卡被拔出或变得无效时回到轮询，不退出。

### 5.4 多卡处理

- 所有候选卷已排序、去重；
- 只处理排序第一张；
- 其余有效卡记录 info 日志后忽略；
- 同步完成后退出，不处理第二张。

### 5.5 锁与同步

- 空闲等待期间不持有操作锁，因此 `nasphotosync status` 不会被阻塞；
- 进入同步前尝试非阻塞加锁；
- 当前版本只支持单卡：锁被占用时记录“已有 NAS PhotoSync 任务正在运行，
  当前版本不支持多卡/并发，跳过本次插入”，然后退出 1，不排队等待；
- 获取锁后调用
  `run(mount_point=..., config=config, policy=..., full_hash=..., verify_sample=..., dry_run=...)`；
- `run()` 返回结构化 `SyncResult`，`watch` 使用其 `exit_code` 作为退出码；
- `--no-eject` 通过修改内存中的配置生效，因此必须把已加载的 `Config`
  直接传给 `run()`，不能让它重新读取配置文件。

### 5.6 Ctrl+C

- 等待阶段和同步阶段都捕获 `KeyboardInterrupt`；
- 记录“用户中断，退出 watch”；
- 返回 130；
- 锁由上下文管理器释放，不留下需要手工清理的死锁文件。

### 5.7 `--loop` 常驻流程

`watch --loop` 或 `source.watch.loop: true` 用于 NAS 本机/容器：

1. 等待一张有效相机卡；
2. 在操作锁内同步一次；
3. 等待卡片从候选卷消失并稳定 `removed_settle_sec`；
4. 等待 `loop_interval_sec` 后继续下一轮。

新增限制：

- 卡片一直插着时不会重复同步；需要拔出后重新插入；
- `SIGTERM` 返回 0，`SIGINT` 返回 130；信号语义仅 POSIX 有效，Windows 上
  `os.kill` 会直接终止进程，不作为常驻部署目标；
- 信号处理器只设置停止标志与退出码，不在处理器内写日志或获取锁；信号日志在
  处理器之外记录。常驻等待（等待卡片、稳定确认、等待移除、锁冲突与空闲间隔）
  使用最长 0.25 秒的分段休眠并检查停止标志，收到 `SIGTERM`/`SIGINT` 后尽快
  退出，不会被长 `loop_interval_sec` 或 `removed_settle_sec` 拖延；
- 锁冲突时记录日志并等待下一轮，不排队；
- 预检、配置错误、等待超时仍返回 2/3；
- 等待移除属于轮询：检测命中降为 DEBUG，只在"发现卡/卡移除"时记录 INFO；
- 容器中的热插拔与卡片标识依赖见
  [`docker-deployment-design.md`](docker-deployment-design.md) 第 5 节。

## 6. 模块架构

| 模块 | 职责 |
|---|---|
| `src/nas_photosync/app/watch.py` | 单次等待、稳定确认、锁获取、调用同步、返回退出码 |
| `src/nas_photosync/app/watch_loop.py` | `--loop` 常驻等待、卡移除确认与信号处理 |
| `src/nas_photosync/source/mounts.py` | Linux / Windows 候选挂载点发现 |
| `src/nas_photosync/source/detector.py` + `source/cardcheck.py` | 相机卡识别、平台挂载/卸载能力 |
| `src/nas_photosync/core/results.py` | `SyncStatus` 与 `SyncResult`，统一结果和退出码 |
| `src/nas_photosync/sync/pipeline.py` | 同步主流程，返回 `SyncResult`，统一卸载出口 |
| `src/nas_photosync/cli/commands/sync.py` | `watch` 子命令实现与参数解析 |
| `src/nas_photosync/app/config.py` | `watch` 配置默认值、校验与临时覆盖 |
| `src/nas_photosync/platforms/locking.py` | 跨平台操作锁 |
| `src/nas_photosync/target/sftp.py` | SSH/SFTP 命令构造、主机密钥检查、平台差异 |
| `src/nas_photosync/target/webdav.py` | WebDAV 配置校验、协议客户端与后端（延迟加载 httpx） |
| `src/nas_photosync/target/contracts.py` | 目标后端契约、能力声明与异常 |
| `src/nas_photosync/target/uploader.py` | 批量上传、Windows 单文件回退、远端 `mv` 超时处理 |
| `src/nas_photosync/platforms/feedback.py` | 成功/失败提示音与桌面通知，桌面音频优先、蜂鸣器回退 |
| `src/nas_photosync/sync/cache.py` | 本地缓存、分批与暂存（SSD 检测调用 `platforms/disk.py`） |
| `src/nas_photosync/app/hooks.py` | watch 控制流失败事件的外部命令钩子 |

调用关系：

```text
cli/commands/sync.cmd_watch
  └─ app/watch.watch_once
       ├─ app/config.Config.watch_settings
       ├─ source/mounts.list_candidate_mounts
       ├─ source/detector.SDCardDetector
       ├─ platforms/locking.operation_lock
       └─ app/runner.run
            ├─ app/runtime.build_sync_deps
            ├─ sync/pipeline.SyncPipeline
            ├─ target/uploader
            ├─ media/scanner / renamer / timezone
            ├─ ledger/client / storage/ledger_store
            └─ sync/cache / platforms/feedback
```

`run()` 的公开签名：

```python
def run(
    device_name: str | None = None,
    config_path: str | None = None,
    *,
    mount_point: Path | None = None,
    config: Config | None = None,
    policy: str | None = None,
    udev_mode: bool = False,
    full_hash: bool = False,
    verify_sample: int | None = None,
    dry_run: bool = False,
) -> SyncResult: ...
```

约束：

- `device_name` 与 `mount_point` 互斥；
- `config` 与 `config_path` 互斥；
- 显式 `mount_point` 时不再枚举候选卷；
- `watch` 把自己的内存配置传给 `run()`，保证 `--no-eject` 等临时覆盖生效。

## 7. Linux / Windows 平台适配

| 能力 | Linux | Windows |
|---|---|---|
| 文件锁 | `fcntl.flock` | `msvcrt.locking` 字节范围锁 |
| 主机 ID | `platform.node()`，逐级兜底 | 同左 |
| IANA 时区 | 系统 tzdata | 依赖 `tzdata` 包 |
| 容量检测 | 已删除（仅卡片标识记录容量） | 同左 |
| 挂载点发现 | `lsblk` 真实卷枚举，失败/`fs` 模式回退 `source.scan_roots` 与 `/media`、`/run/media`、`/mnt` | `ctypes` 枚举盘符 + BusType |
| 相机卡识别 | DCF + JPG/RAW/HEIF/视频 + EXIF/容器头 | 同左 |
| 卸载 | `udisksctl`；`always` 可回退 `sudo umount` | 不支持，记录提示，不弹出 |
| 提示音 | 桌面音频（`pw-play`/`paplay`/`aplay`）优先，蜂鸣器回退；通知使用 `notify-send`/`gdbus` | `winsound.Beep`，不可用时静默降级 |
| 桌面通知 | `notify-send`，缺失时 `gdbus` | PowerShell WinRT Toast，失败回退 `NotifyIcon` 气泡 |
| SSD 检测 | `findmnt` / sysfs | 无可靠信息时保守返回 `True` |
| SSH 连接复用 | 启用 `ControlMaster` / `ControlPath` / `ControlPersist` | 禁用，避免套接字路径与盘符歧义 |
| 单文件上传 | `sftp put` | `sftp put`，避免 `C:\...` 冒号歧义与 `scp` 远端 shell 风险 |
| 同步后卸载 | 按策略尝试 | 不操作 |

> 声音与系统通知的实现细节见
> [`audio-notification-design.md`](audio-notification-design.md)；桌面端优先
> 使用桌面音频与会话通知，蜂鸣器仅作回退。

Windows 相关模块通过平台分支或延迟导入实现，不在模块顶层导入
Windows 专属模块；Linux 上导入 `nas_photosync.cli` 不依赖 `fcntl`、`os.uname`、
`df`、`findmnt`、`udisksctl`、`sudo`、`beep` 或 `/dev/console`。

## 8. 挂载发现与相机卡识别

### 8.1 Linux 候选卷

Linux 按 `source.discovery` 枚举：

- `auto`：优先 `lsblk --json` 找 exFAT/vfat/NTFS 且传输类型为 mmc/usb 或可移动/
  热插拔的挂载卷；没有匹配时回退目录扫描；
- `lsblk`：只使用 `lsblk` 真实卷枚举；
- `fs`：只扫描 `source.scan_roots` 或默认根目录；
- 默认根目录：`/media/<当前用户>`、`/run/media/<当前用户>`、`/mnt`；显式
  `source.scan_roots` 存在时也会扫描其直接子目录和根目录本身；
- `--mount-point` / `source.mount_point` 跳过自动枚举。

规则：

- 目录扫描只扫描根目录的直接子目录，不递归；
- 根目录不存在、不是目录或权限不足时跳过；
- 单个目录项读取失败不影响其他候选；
- 结果去重并按字符串排序；
- 不执行 `mount`、`sudo` 或 `findmnt`。

### 8.2 Windows 候选卷

通过 `ctypes` 调用：

- `GetLogicalDrives()` 获取盘符位掩码；
- `GetDriveTypeW()` 获取盘符类型。

规则：

- 默认接受 `DRIVE_REMOVABLE`；
- 固定盘通过 BusType 判断，SD/MMC/USB 接受，SATA/NVMe 拒绝；
- 盘符形式为 `E:\`；
- 枚举失败、`windll` 不可用或单个盘符读取失败时安全跳过；
- 不依赖 `findmnt`、`df`、`udisksctl` 或 `sudo`。

BusType 读取失败时，固定盘不进入候选；用户可改用 `--mount-point`
显式指定盘符。

### 8.3 触发判定

本节只保留 `watch` 的触发摘要，完整规则见
[`card-detection-design.md`](card-detection-design.md) 第 4 节。

有效相机卡必须满足：

1. 路径存在且根目录存在 `DCIM`；
2. `DCIM` 下存在 DCF 子目录，且其中有媒体文件（JPG/RAW/HEIF，或
   `media.include_videos` 开启时的视频）；
3. `strict` 还要求样本具备完整 EXIF，或 HEIF/视频有效容器头；RAW EXIF
   不可读时允许降级为 `balanced`；`balanced` 还接受只有 DCF 目录的空卡；
   `manual` 只要求存在 `DCIM`。

`watch` 自动枚举时使用 `balanced` 策略，`--mount-point` / `source.mount_point`
时使用 `manual` 策略；空卡（有 DCF 子目录但没有媒体）会进入同步流程，由扫描
阶段报告 `NO_PHOTOS` 并返回 0。完整判定见
[`card-detection-design.md`](card-detection-design.md) 第 4 节。

## 9. 同步结果与退出码

`SyncStatus` 与 `SyncResult` 把同步主流程的结果结构化：

| 状态 | 含义 | `exit_code` |
|---|---|---|
| `SUCCESS` | 上传成功，或没有新照片 | 0 |
| `NO_PHOTOS` | 卡内没有匹配媒体 | 0 |
| `NOT_CAMERA_CARD` | 未识别到相机卡或未找到候选卷 | 1（udev 为 0） |
| `MOUNT_NOT_FOUND` | 无法根据设备名找到挂载点 | 1（udev 为 0） |
| `NAS_UNREACHABLE` | 目标端不可达或账本拉取失败 | 1 |
| `HOST_KEY_MISSING` | `known_hosts` 缺少主机密钥 | 1 |
| `TARGET_UNWRITABLE` | 目标照片目录明确不可写 | 1 |
| `TARGET_UNSUPPORTED` | 目标后端缺少强制要求的能力（如原子不覆盖放置） | 1 |
| `LOCAL_CACHE_FULL` | 本地缓存可用空间不足 | 1 |
| `SOURCE_CHANGED` | 同步期间源卡身份变化 | 1 |
| `UPLOAD_FAILED` | 部分或全部照片上传失败 | 1 |
| `ERROR` | 未预期异常 | 1 |
| `LOCK_BUSY` | CLI 层操作锁冲突（不是流水线状态） | 1（udev 跳过为 0） |

`watch` 在此之上增加等待阶段的退出码：

- 配置或环境错误：2；
- 等待超时：3；
- Ctrl+C：130；
- 其余使用 `SyncResult.exit_code`。

同步主流程的关键顺序（与当前 `SyncPipeline` 一致）：

1. 解析设备名/显式挂载点/候选卷，识别相机卡；
2. 扫描 `DCIM` 下的 JPG/RAW/HEIF/视频；空卡返回 `NO_PHOTOS`（不再访问 NAS）；
3. 校验目标端主机密钥（本地后端恒通过），推送遗留 outbox，拉取远端账本；
4. 预检目标后端能力（如 `transfer.require_atomic_rename` 要求的原子不覆盖放置）与目标照片目录可写；
5. 读取卡片稳定标识，检查克隆卡和全量哈希提醒；
6. 用清单与账本元数据做 L0/L1 分类；
7. 滚动校验 trusted 媒体，必要时整卡回退全量哈希；
8. 暂存候选并内联计算 SHA-256（或直传模式在卡上计算），按内容哈希去重；
9. 没有新照片：非 udev 播放成功提示音，返回 `SUCCESS`；udev 静默；
10. 读取 EXIF/容器时间、解析时区、重命名、批量上传；
11. 写入账本事件与本地数据库；
12. 返回 `SUCCESS` 或 `UPLOAD_FAILED`；
13. 在统一 `finally` 中按 `source.eject` 卸载（非 dry-run），并关闭清单/缓存。

## 10. 锁、并发与维护任务

操作锁把同步、对账、审计、重建和维护命令串行化。锁文件默认位于
`~/.local/share/nas-photosync/nas-photosync.lock`，即账本本地目录的父目录。

公共 API：

```python
with operation_lock(config.lock_path, blocking=True):
    ...

with operation_lock(config.lock_path, blocking=False):
    ...
```

平台实现：

- POSIX：`fcntl.flock`；
- Windows：`msvcrt.locking` 锁定 1 个字节。

Windows 细节：

- 统一使用非阻塞标志 `LK_NBLCK`，阻塞语义由 Python 层循环实现；
- 重试间隔 0.1 秒，允许 Ctrl+C 及时中断；
- 不能通过 `read()` 判断锁文件是否为空：另一个句柄持有字节范围锁时，
  读取会抛 `PermissionError`，从而掩盖真正的锁冲突；
- 改用 `os.fstat(...).st_size` 判断是否需要初始化锁文件；
- 锁文件 PID 写入属于辅助信息，Windows 下失败可忽略；
- 锁文件权限设置失败只记录 debug。

并发语义：

- udev 同步使用非阻塞锁，遇忙按良性跳过退出 0，避免服务堆积；
- `watch` 空闲等待不持锁，因此 `status` 不被阻塞；
- `watch` 同步阶段遇忙立即退出 1，不排队、不等待；当前版本只支持单卡；
- `watch --loop` 同步阶段遇忙记录日志并等待下一轮；
- `verify-card`、`preview` 与维护任务默认阻塞等待；`inspect` / `doctor` / `system` 不持锁；
- 进程退出或崩溃时由操作系统释放锁，不产生“死锁文件”。

## 11. 卸载策略

`source.eject` 支持三个值：

| 策略 | Linux | Windows |
|---|---|---|
| `auto` | 只尝试 `udisksctl unmount -b <block_device>`；失败只记录日志 | 不操作 |
| `always` | 按平台能力尝试；Linux 可回退到 `sudo umount` | 不操作 |
| `never` | 不卸载 | 不卸载 |

`--no-eject` 覆盖配置，等价于本次运行使用 `never`。

实现要点：

- 卸载在 `run()` 的统一 `finally` 中执行，条件是已识别相机卡且本次不是 dry-run；
- 只有已成功识别为相机卡的挂载点才会触发卸载（含空卡、无新照片和成功上传）；
- 卸载失败不影响同步结果，只记录 warning；
- Windows 返回“不支持”，不抛异常，不自动弹出 SD 卡；
- 原 udev 模式仍可使用 `always` 获得 `sudo umount` 回退能力。

> 无头 Linux 可选的 `system install-udev --automount` 不由 `source.eject` 控制：
> helper 在服务 `ExecStartPre` 中只读挂载到 `/run/nas-photosync/mnt/<device>`，
> 在 `ExecStopPost` 中卸载（无论同步结果、非相机卡或失败），发生在程序退出
> 之后，因此不会经过 `_maybe_eject_card()` 或触发 `notify_ejected`。automount
> 模式建议仍将 `source.eject` 设为 `never` 以避免程序重复尝试。详见
> [`card-detection-design.md`](card-detection-design.md) 第 6.7 节。

## 12. SSH 安全策略与 Windows 前置条件

### 12.1 前置条件

Windows 需要：

- Python 3.12+（PyPI/wheel 安装，或源码开发时另需 uv）；
- 系统 OpenSSH Client：`ssh`、`sftp`、`ssh-keygen`（仅 `backend: sftp` 需要）；
- SSH 私钥，默认 `C:\Users\<用户>\.ssh\id_ed25519`（仅 `backend: sftp` 需要）；
- `known_hosts`，默认 `C:\Users\<用户>\.ssh\known_hosts`（仅 `backend: sftp` 需要）；
- 使用 `backend: webdav` 时需可选依赖 `nas-photosync[webdav]`（`httpx`）、
  `destination.webdav` 合法离线配置与 WebDAV 密码文件，不需要 OpenSSH；
- 可达的 NAS，且 NAS 已加入本机公钥（SFTP）或已配置 WebDAV 账号（WebDAV）。

缺少 OpenSSH 命令时 `watch` 启动即退出 2，并提示安装方向；私钥或
`known_hosts` 缺失时只告警，真正同步时失败并退出 1。

### 12.2 安全约束

- 始终使用 `StrictHostKeyChecking=yes`；
- 始终使用 `BatchMode=yes`，不交互式询问密码；
- 不使用 `StrictHostKeyChecking=no`；
- 不引入 SSH 密码认证（WebDAV 使用单独权限受限的 `password_file`，不属于
  SSH 登录）；
- 远程路径始终使用 POSIX 风格；
- 本地路径在 sftp 批处理中使用 `Path.as_posix()`。

### 12.3 `known_hosts` 查找规则

OpenSSH 对默认端口 22 使用纯主机名记录，只有非默认端口才使用
`[host]:port`：

```text
22 端口：host
非 22 端口：[host]:port
```

`check_known_host()` 必须按同样规则调用 `ssh-keygen -F`，否则会出现
`ssh` 可以连接、但 NAS PhotoSync 误报主机密钥缺失的问题。

### 12.4 Windows 连接与上传差异

- Windows 下禁用 `ControlMaster` / `ControlPath` / `ControlPersist`；
- POSIX 保持连接复用；
- `ControlPath` 优先使用 `$XDG_RUNTIME_DIR/nas-photosync`（`0700` 私有目录），
  缺失或不可用时回退到按 UID 隔离的临时私有目录，不直接硬编码 `/tmp`；
- 所有平台单文件与批量上传统一使用 `sftp put`，避免旧版 OpenSSH `scp`
  把远端路径交给远端 shell 解释，也避免 `C:\...` 的盘符冒号歧义；
- 批量上传使用一个 SFTP 批处理文件，本地路径统一转换为 POSIX 形式；路径
  参数经过控制字符/引号/通配符/`..` 校验后再双引号引用；
- 远端改名超时与重试由 `transfer.rename.*` 配置（见
  [`upload-safety-design.md`](upload-safety-design.md) 第 3.8 节）；
  超时/断连后通过短超时探测最终与临时文件状态：目标存在时按成功/已存在
  处理，确认临时仍在且目标不存在时按策略重试，绝不覆盖最终文件。

## 13. 失败处理与边界情况

| 场景 | 行为 |
|---|---|
| 启动时无卡 | 打印一次等待日志，按间隔轮询 |
| `--timeout` 到期无卡 | 退出 3 |
| 启动时已插卡 | 立即扫描并处理 |
| 普通 U 盘 | 无 `DCIM`、无 DCF 子目录或无媒体文件，忽略并继续等待 |
| 空相机卡 | 进入同步，报告“SD 卡中没有照片”，退出 0 |
| 同时多张有效卡 | 排序取第一张，其余记录忽略 |
| 稳定等待期间拔卡 | 回到轮询，不退出 |
| 同步期间拔卡 | 上传/读取失败，返回 `UPLOAD_FAILED` 或 `ERROR`，退出 1 |
| NAS 不可达 | 账本拉取或连接测试失败，退出 1 |
| `known_hosts` 缺少主机密钥 | 同步前失败，退出 1 |
| 部分照片上传失败 | 返回 `UPLOAD_FAILED`，退出 1，失败计数写入结果 |
| 操作锁被占用 | `watch` 记录警告并退出 1，不排队等待（当前单卡语义）；`--loop` 等待下一轮 |
| 空闲等待时执行 `status` | 不被阻塞 |
| Ctrl+C | 记录“用户中断”，退出 130 |
| 路径含空格 | 配置、卡路径、缓存路径均按参数传递，不拼接 shell 字符串 |
| 读卡器被识别为固定盘 | 通过 BusType 判断；失败时使用 `--mount-point` |
| 远端改名超时/断连 | 探测最终与临时文件后返回成功、已存在、可重试或失败；重试耗尽则本次失败（尽力清理临时文件、不写账本），下次重新上传；仅最终文件实际已存在的不确定情形才走冲突复用/哈希后缀 |
| 提示音不可用 | 静默降级，不影响退出码 |

## 14. 测试与验收

### 14.1 自动化测试

测试覆盖：

- `results`：状态与退出码映射；
- `mounts`：Linux 根目录扫描、去重排序、权限异常、Windows 盘符枚举；
- `detector`：DCF/EXIF 识别策略、平台挂载/卸载；
- `watch`：超时、启动已插卡、插卡后发现、U 盘忽略、空卡、多卡、锁冲突、
  同步失败、`--mount-point`、`--no-eject`、Ctrl+C、`local` 后端预检与不支持
  后端（smb/ftp）预检；
- `watch_loop`：常驻循环、卡移除确认、信号处理器只设置停止标志、分段可中断
  等待、锁冲突等待下一轮、非有限/超大配置与覆盖值拒绝；
- `hooks`：watch 控制流失败事件与异常隔离；
- `locking`：POSIX 与 Windows 分支、阻塞/非阻塞、权限与锁文件初始化；
- `remote` / `uploader`：Windows 禁用连接复用、`sftp put` 回退、含空格路径、
  远端 `mv` 超时后的存在性检查；
- `tests/integration/test_watch_flow.py`：真实临时目录模拟 SD 卡与本地
  模拟 NAS，覆盖 watch 端到端流程、`status` 并发和退出码。

Windows 实机全量结果（2026-12-06 重构前基线）：

```text
426 passed, 1 skipped
ruff check / ruff format --check / mypy: 通过
```

跳过项为 Windows 不适用的 POSIX 锁文件权限位测试。Linux 上运行同一套
测试时，POSIX 分支测试执行，Windows 专属测试跳过。重构后测试数量会变化，
以实际运行为准。

### 14.2 Windows 实机验收（2026-12-06，重构前）

> 本节记录重构前的 Windows 实机验收结果，仅作历史参考；当前版本已在
> 2026-12-11 重新回归，见 14.2.1。

| 编号 | 场景 | 结果 |
|---|---|---|
| W-01 | 自动化冒烟与全量 pytest | 通过 |
| W-02 | 无卡超时 | 退出 3，通过 |
| W-03 | 缺少 OpenSSH | 退出 2，通过 |
| W-04 | Ctrl+C | 退出 130，日志“用户中断，退出 watch” |
| W-05 | 等待期间 `status` | 约 1.2 秒返回 0，不阻塞 |
| W-06 | 模拟卡上传 | 退出 0，成功 3 / 失败 0 |
| W-07 | 空卡 | 退出 0，报告无照片 |
| W-08 | 普通 U 盘 | 退出 3，未识别为相机卡 |
| W-09 | 真实 SD 卡（`--mount-point E:\`） | 重测退出 0，1564 张全部入账 |
| W-10 | 同一张卡第二次运行 | 退出 0，无新照片 |
| W-11 | 含空格路径 | 退出 0，上传成功 |
| W-12 | 操作锁等待 | 等待约 17 秒后退出 0（重构前行为；当前单卡语义为退出 1） |
| W-13 | 不自动卸载 | 同步后 `E:` 仍存在 |
| W-14 | 日志检查 | 无平台相关 Traceback |
| W-15 | 不传 `--mount-point` 自动枚举 | 自动发现 `E:\`，扫描 1564 张，无新照片，退出 0 |

W-15 补充确认：

- `list_candidate_mounts()` 在真实 Windows 上返回 `['E:\\']`；
- BusType 为 SD/MMC/USB 的固定盘进入候选；
- `SDCardDetector.detect_camera_sd_card(E:\, policy="balanced")` 为 `True`；
- 真实 `watch` 运行约 3 分钟完成 1564 张照片的扫描与哈希，未产生上传，
  退出 0，`E:` 仍保持挂载。

### 14.2.1 Windows 实机回归（2026-12-11，当前版本）

按 [`windows-test-plan.md`](../test-plans/windows-test-plan.md) 第 0 节 R-01–R-36 执行。
结论：除 R-06（固定盘读卡器，无硬件，BLOCKED）外全部通过。逐项命令与
证据见该文档第 8 节。

| 场景 | 结果 |
|---|---|
| 自动化测试 | `778 passed, 2 skipped`；ruff check/format、mypy 通过 |
| 内置读卡器（SDXC，BusType SD） | 自动枚举 `E:\`，上传 1 张临时测试照片，退出 0 |
| USB 读卡器真实上传 | 1790 张 / 15.9 GiB，1126 秒，成功 1790 / 失败 0 |
| 同一张卡第二次运行 | L0 trusted=1790，候选 0，滚动校验 50 张一致 |
| 卡片标识 | `win-volume:da0c005e:63958941696`，内置与 USB 读卡器一致 |
| 无卡超时 / 预检失败 | 退出 3 / 2，通知均可见 |
| 操作锁冲突 | WARNING + 退出 1 |
| NAS 不可达 | 退出 1，`nas_unreachable`，critical 通知可见 |
| 不自动卸载 | 同步后 `E:` 仍存在 |
| 声音 | 成功/失败音可听；`auto`/`buzzer` 发声，`desktop`/`off` 静音 |
| 通知 | 开始/没有新照片/失败/超时/预检均可见 |

本轮发现并修复：

- 20 项测试未适配 Windows 平台语义（`os.getuid`、`printf`、`tmp_path / "E:"`、
  清单相对路径大小写），已按平台条件修正；
- 未注册 AUMID 的 Toast 在 Windows 11 上被静默丢弃（PowerShell 退出码仍为 0），
  现发送前检查开始菜单应用列表，未注册时回退 `NotifyIcon` 气泡。

2026-12-15 补充：Windows 11 上已用 Python 3.12.10 / 3.13.17 / 3.14.10 完成
全量 `pytest`、TestPyPI 安装与 `watch` 冒烟；详见
[`windows-test-plan.md`](../test-plans/windows-test-plan.md) 头部说明。R-06
（固定盘读卡器）仍无硬件，保持 BLOCKED。

### 14.3 验收环境

- 2026-12-06：Windows 11，Python 3.12.10，uv 0.13.13，OpenSSH 9.5p2；
  SD 卡 59.6GB / 1564 张 JPG；
- 2026-12-11：Windows 11 专业版 10.0.26300，Python 3.14.10，uv 0.13.13，
  OpenSSH_for_Windows_9.5p2；内置 BayHubTech SDXC（BusType SD）+
  USB Generic MassStorageClass；SD 卡 64GB exFAT / 1790 个媒体文件
  （1772 JPG + 18 NEF）/ 15.9 GiB；NAS 为局域网 SSH（非默认端口）；
- 测试配置、缓存、日志、账本均位于独立测试目录，NAS 使用隔离目录。

详细命令与记录见 [`windows-test-plan.md`](../test-plans/windows-test-plan.md)。

## 15. 已知限制与未来扩展

已知限制：

- Windows 不自动卸载/弹出 SD 卡；
- 不支持 PTP/MTP 相机，只支持磁盘形式挂载的读卡器；
- 只处理一张卡，不做并行；
- 默认单次运行，常驻需 `watch --loop`（主要面向 Linux/NAS 容器，Windows 信号
  语义有限）；不做托盘、开机自启或 exe 打包；
- Windows 长路径仍受系统策略限制；
- 固定盘通过 BusType 判断，不再由用户开关扩大候选范围；
- 默认 22 端口的 `known_hosts` 规则由单元测试覆盖，实机验收环境使用
  非默认端口；规则与 OpenSSH 行为一致；
- 提示音依赖硬件/系统能力，不可用时静默降级。

未来可考虑：

- 多卡队列。
