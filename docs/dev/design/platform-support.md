# 平台支持与挂载策略

> 文档类型：平台支持 / 部署策略
> 状态：当前
> 最后更新：2027-01-01
> 读者：维护者、贡献者、需要在多平台部署的开发者
>
> 相关文档：
> [`project-positioning.md`](project-positioning.md)（定位与非目标）、
> [`card-detection-design.md`](card-detection-design.md)（卡识别、卷枚举与 udev）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch` 生命周期）、
> [`docker-deployment-design.md`](docker-deployment-design.md)（容器部署）、
> [`../roadmap.md`](../roadmap.md)（验收缺口与候选）、
> [`../../user/README.md`](../../user/README.md)（用户安装入口）

---

## 1. 支持矩阵

| 平台 | 触发方式 | 目的地 | 状态 | 说明 |
|---|---|---|---|---|
| Linux 无头服务器 | udev（可选 `--automount` 自动只读挂载/卸载）；或单次 `watch` | SSH；本地目录；WebDAV（可选 extra） | 已实机验证 | 主力场景；systemd timer 做对账/审计；WebDAV 无远端 shell |
| Linux 桌面 | udev；或单次 `watch` | SSH；本地目录；WebDAV（可选 extra） | 已实机验证 | 桌面通知/声音可用；注意 GVFS 挂载可见性 |
| Windows 桌面 | 单次 `watch`（登录时调度） | SSH；本地目录；WebDAV（可选 extra） | 已实机验证（`watch`） | 不自动触发、不自动卸载、不开机自启 |
| 飞牛 OS（fnOS） | SSH；NAS 上手动 `sync`；Docker `watch --loop` | SSH；本地目录；WebDAV（可选 extra） | SSH、WebDAV 与 Docker 场景均已实机验证 | 容器不运行 udev；卡需宿主挂载 |
| macOS | 手动 `sync --mount-point` 可能可用 | SSH；本地挂载 | 未测试/不承诺 | 不写 macOS 适配代码；保留可移植性 |

实机验收步骤与结果见 [`../test-plans/`](../test-plans/README.md)；尚未覆盖的硬件/环境缺口见 [`../roadmap.md`](../roadmap.md)。本文件不复制验收日志。

---

## 2. 源卡挂载点与 NAS 挂载点必须分开

这是部署设计里最容易混淆的一点。

### 2.1 源卡挂载点：不可预知，动态发现

相机卡在 Ubuntu 桌面可能挂到 `/media/<user>/<label>` 或 `/run/media/<user>/<label>`；Windows 可能是任意盘符；fnOS 可能在 `/vol00/...`、`/mnt/...` 或其他厂商路径。卡标签也可能重复或为空。因此不要统一源卡挂载点：用卷枚举生成候选集，用内容识别确认相机卡，用 `--mount-point` / `source.mount_point` 允许手动覆盖。udev 触发时由程序查找挂载点并重试，等待桌面/系统完成挂载；无头服务器可使用 `system install-udev --automount`，由 helper 将候选分区只读挂载到固定运行目录，服务退出时自动卸载。识别与卷枚举规则见 [`card-detection-design.md`](card-detection-design.md)。

### 2.2 NAS 目的地：建议统一，但不是正确性前提

NAS 目的地是可控的，建议约定：Linux `/mnt/nas`，Windows 映射盘（如 `N:`），fnOS `/vol1/...` 这类本机路径。配置字段以 [`../../user/configuration.md`](../../user/configuration.md) 为准。设计上需要区分两类路径：

- `destination.photos_root` / `destination.ledger_root` 是 NAS 内的逻辑位置，所有机器一致；账本里的 `name` 相对 `photos_root`，才能跨机器解释。
- `destination.local.photos_dir` / `ledger_dir` 是“这台机器把 NAS 挂在哪里”，使用 `backend: local` 时生效，可以每台不同。
- `backend: sftp` 时由 `destination.sftp` 指定 SSH 目标，不依赖本机挂载点。
- `backend: webdav` 时由 `destination.webdav` 指定 URL/认证/TLS，`photos_root` / `ledger_root` 是相对该 URL 根的逻辑路径，不依赖本机挂载点。

不统一本机挂载点也能工作，只是配置更复杂；统一挂载点只降低心智负担。

### 2.3 实际部署的可见性问题

| 场景 | 风险 | 建议 |
|---|---|---|
| Ubuntu 桌面用 GVFS/SMB 挂载 | GVFS 在 `/run/user/<uid>/gvfs/...`，systemd 系统服务看不到 | 用 `/etc/fstab`/systemd mount 挂到 `/mnt/nas`；或在用户会话跑 `watch` |
| udev 触发 systemd 服务 | 服务可能早于 NAS 挂载启动 | 加 `RequiresMountsFor=/mnt/nas`、`After=remote-fs.target network-online.target` |
| Windows 映射盘 + Task Scheduler | 映射盘是 per-user；选“无论用户是否登录”时可能不存在 | 选“只在用户登录时运行”；或使用 UNC 路径/SSH |
| fnOS USB 挂载 | 路径由厂商决定，可能不可预知 | 用 `sync --mount-point` 手动指定；自动触发暂不承诺 |
| Docker 容器 | 容器看不到宿主后插入的挂载 | 用 `rslave`/`rshared` 传播；或宿主机触发 |

---

## 3. 四种环境的落地方式

### 3.1 Ubuntu 无头服务器

触发推荐 udev，可加 `--automount` 自动挂载/卸载；也可单次 `watch`。源卡推荐 automount，或 `/etc/fstab`/systemd mount 逐卡固定挂载；automount 模式建议 `source.eject: never`。NAS 可用 `/etc/fstab`/systemd mount 到 `/mnt/nas` 后 `backend: local`，或 SSH/WebDAV。无桌面通知使用 `hooks.commands` 调用推送脚本（见 [`command-hooks-design.md`](command-hooks-design.md)），不要依赖声音；automount 服务清理挂载不会触发程序卸载通知。定时维护使用 `nas-photosync-reconcile.timer` 与 `nas-photosync-audit.timer`。用户安装步骤见 [`../../user/install-linux-headless.md`](../../user/install-linux-headless.md)。

### 3.2 Ubuntu 桌面笔记本

触发可用 udev 或单次 `watch`。NAS 优先 fstab/systemd mount；GVFS 挂载与 udev 系统服务不兼容。通知使用桌面通知 + 声音；卸载用 udisksctl。不常开机没问题：账本按 host 分段，下次运行合并。用户安装步骤见 [`../../user/install-linux-desktop.md`](../../user/install-linux-desktop.md)。

### 3.3 Windows 桌面

触发推荐登录时用 Task Scheduler 启动单次 `watch`；不承诺自动触发。NAS 可用 SSH，或映射盘 + `backend: local`。卸载不做自动化，用户手动弹出。通知使用 Toast/气泡回退。映射盘注意 Task Scheduler 运行身份要与映射盘所在用户会话一致。用户安装步骤见 [`../../user/install-windows.md`](../../user/install-windows.md)。

### 3.4 飞牛 OS（fnOS）

SSH backend、原生 WebDAV、NAS 本机 `backend: local` 与 Docker bind mount 均已实机验证。卡挂载由宿主负责，容器只读 bind 父目录并用 `rslave` 传播；卡片标识需要只读挂载 `/run/udev`，否则 fast-skip 退化为全量哈希。权限上 `trimacl` 覆盖数据卷，外接存储与父目录需要附加组与穿越位；不在容器里跑 udev，容器不负责挂载/卸载卡。设计细节见 [`docker-deployment-design.md`](docker-deployment-design.md)，用户步骤见 [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)，WebDAV 验收见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)。

---

## 4. macOS 策略

### 4.1 决策

不承诺支持：没有实机测试，不写安装文档，不保证行为。不写 macOS 适配代码：现在不添加 macOS 平台模块或 macOS CI 集成测试。保留可移植性：核心不绑死 Linux，未来移植时不需要重构账本/同步逻辑。

### 4.2 当前 macOS 可能的行为

`sync --mount-point /Volumes/<CARD>` 的核心扫描、哈希、账本、SSH/本地后端大概率可用；`watch` 不识别 `/Volumes`，需要未来补挂载发现；卸载需要 `diskutil`；通知/声音需要 `osascript`/`afplay` 后端；`audit` 的 `ionice` 可能缺失，需要降级；没有 udev，只能轮询。

### 4.3 可移植性约定

1. 平台差异优先放在 `platforms/`、`source/`；其他层的平台分支仅限 [`architecture.md`](../architecture.md) 第 3 节白名单，不在业务层新增平台判断或 Linux 专属命令调用。
2. 锁差异只在 `platforms/locking.py`；不在业务层导入 `fcntl`/`msvcrt`。
3. 路径使用 `pathlib`；账本 `name` 使用 POSIX 相对路径。
4. 可选外部命令用 `shutil.which` 探测；缺失时降级，不崩溃。
5. `LocalBackend` 保持纯 Python；`SSHBackend` 只依赖 OpenSSH。
6. 不引入 Linux-only Python 依赖；wheel 保持 pure Python。
7. 文件名比较考虑大小写不敏感与 Unicode NFD（macOS APFS）；内容哈希不受影响。
8. 对外文档明确写“macOS 未测试/不承诺”，避免用户误以为可用。

### 4.4 未来移植顺序

如果购买 Mac，优先顺序：`/Volumes` 挂载发现 → `watch` 轮询 → 通知/声音后端 → 卸载 → launchd/登录项 → NFD/大小写边界测试 → 实机验收文档与支持矩阵更新。核心哈希、账本、快速跳过、SSH/local/WebDAV 后端不需要重写。CI 可先加纯逻辑/路径测试，不声称支持；不在没有实机验证的情况下发布 macOS 安装说明。

---

## 5. 已知限制

- 单卡；多卡队列暂缓，候选约束见 [`../roadmap.md`](../roadmap.md)。
- Windows 无自动触发、无自动卸载。
- 无头 Linux 自动挂载/卸载已通过 `--automount` 实现；换不同 UUID 卡、普通 U 盘清理和同步失败卸载由自动化测试覆盖，具备硬件时可补实机。
- NAS USB 自动触发暂不承诺。
- macOS 未测试。
- `backend: local` 已实现；SMB/NFS 建议由操作系统挂载后使用；原生 WebDAV 作为可选后端已实现；原生 SMB/FTP 后端不做，NAS 不开 SSH 时使用 WebDAV。
- 本地锁只在本机生效；多台机器各自同步不同卡、或同一张卡在上一跳账本尚未同步时换机，可能重复传输相同内容并追加重复事件，但不会覆盖或损坏已有文件。
- GVFS/映射盘等桌面挂载对系统服务/调度器的可见性因环境而异。

---

## 6. 平台回归入口

已执行的验收记录不在本文件重复：Linux 识别与 udev 见 [`card-detection-design.md`](card-detection-design.md) 与 [`../test-plans/`](../test-plans/README.md)；Windows `watch` 见 [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.md)；NAS Docker 见 [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)；fnOS WebDAV 见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)。平台矩阵或挂载策略变化时，更新本文件第 1、5 节，并把新验收结果写回对应测试计划。
