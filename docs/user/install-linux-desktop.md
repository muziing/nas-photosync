# Linux 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 桌面（systemd、udisks2）
> 最后更新：2026-12-12

**简体中文** | [English](en/install-linux-desktop.md)

本文覆盖 Linux 桌面上的两种运行方式：

- **本地 `watch` 模式**：不需要 root，不需要 udev；启动后等待一张相机卡，同步一次后退出；
- **udev 自动触发**：安装 udev 规则和 systemd 服务，插卡后自动同步。

两种方式可以同时存在：已经安装 udev 的用户仍然可以临时运行 `nasphotosync watch`。

> 先完成 NAS 与 SSH 准备：[`install-nas.md`](install-nas.md)。

---

## 1. 选择运行方式

| 需求 | `watch` | udev 自动触发 |
|---|---|---|
| 插卡后完全自动 | 否，需要先启动命令 | 是 |
| 需要 root 安装 | 否 | 是，安装规则和服务时需要 |
| 依赖 systemd / udev | 否 | 是 |
| 需要桌面已登录并自动挂载 | 否，但卡必须已挂载 | 是 |
| 适合场景 | 偶尔使用、临时同步、排查问题 | 日常固定使用 |

桌面用户如果希望「插卡即同步」，用 udev；如果只是偶尔同步，或者不想改动
系统配置，用 `watch`。

---

## 2. 安装程序

需要：

- Linux 桌面（推荐 Ubuntu 等使用 systemd + udisks2 的发行版）；
- Python 3.14 或更高版本；
- [uv](https://docs.astral.sh/uv/)；
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）；
- 已完成 [`install-nas.md`](install-nas.md) 的密钥与 `known_hosts` 准备。

```bash
cd /path/to/nas-photosync
uv sync
```

首次运行会生成配置文件：

```text
~/.config/nas-photosync/config.yaml
```

编辑 `nas` 和 `photos` 段，至少填写 `host`、`username`、`key_path`、
`photos.root`：

```yaml
nas:
  host: "192.168.1.10"
  port: 22
  username: "photos"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"

photos:
  root: "/volume1/Photos"
  layout: flat
```

完整字段说明见 [`configuration.md`](configuration.md)。

---

## 3. 先做识别诊断

在真正同步前，插入相机卡，然后运行：

```bash
uv run nasphotosync inspect
```

它会列出当前候选卷，并给出 strict / balanced / manual 三种识别结果和原因。
不会访问 NAS、不会上传、不会写数据库。

如果卡没有被识别，先看 [`troubleshooting.md`](troubleshooting.md)，不要直接
开始同步。

---

## 4. 方式一：本地 `watch` 模式

### 4.1 运行

```bash
# 方式一：直接运行
uv run nasphotosync watch

# 方式二：使用启动脚本（参数会原样传给 nasphotosync watch）
./scripts/nas-photosync-watch.sh
```

脚本会自动进入项目目录并执行 `uv run nasphotosync watch`。

### 4.2 行为

- 启动时先扫描一次，因此启动前已经插卡也会被处理；
- 启动后插入的卡通过轮询发现；
- 卡被识别后等待 `watch.settle_sec`（默认 2 秒）确认挂载稳定；
- 只同步一次，完成后退出，不会继续等待下一张卡；
- 空闲等待时不持有操作锁，不会阻塞 `nasphotosync status`；
- 真正同步时使用本地操作锁；如果已有任务在运行，输出警告并以退出码 1 退出；
- 普通 U 盘会被忽略并继续等待；
- 多张有效卡同时插入时，按路径排序处理第一张，其余记录日志后忽略。

### 4.3 常用参数

```bash
# 最多等待 600 秒；超时退出码为 3
uv run nasphotosync watch --timeout 600

# 只检查指定挂载点，不做平台枚举
uv run nasphotosync watch --mount-point /media/user/SD_CARD

# 本次不卸载 SD 卡
uv run nasphotosync watch --no-eject

# 强制完整 SHA-256，不使用快速跳过
uv run nasphotosync watch --full-hash

# 本次额外滚动校验 200 张 trusted 照片
uv run nasphotosync watch --verify-sample 200

# 只扫描和分类，不哈希、不上传、不写清单
uv run nasphotosync watch --dry-run

# 配置文件可放在子命令之前或之后
uv run nasphotosync --config ~/nas-photosync.yaml watch
uv run nasphotosync watch --config ~/nas-photosync.yaml
```

### 4.4 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括没有新照片、空卡 |
| 1 | 检测到卡但同步失败（NAS 不可达、认证失败、上传失败等），或锁被占用 |
| 2 | 参数、配置错误，或缺少 OpenSSH 命令 |
| 3 | `--timeout` 到期仍未检测到有效卡 |
| 130 | 用户按下 Ctrl+C 中断 |

---

## 5. 方式二：udev 自动触发

### 5.1 安装 udev 规则与服务

```bash
# 必须以普通用户身份通过 sudo 运行；脚本使用 SUDO_USER 作为服务运行用户
sudo scripts/install-udev.sh
```

脚本输出跟随系统语言；`sudo` 重置环境变量时会读取你的 NAS PhotoSync 配置中的
`language`。需要固定语言时可使用
`sudo env NASPHOTOSYNC_LANG=zh-Hans ./scripts/install-udev.sh`。

脚本会：

- 安装 `/etc/udev/rules.d/99-nas-photosync.rules`；
- 安装并渲染 `/etc/systemd/system/nas-photosync-trigger@.service`；
- 把项目路径、运行用户、用户主目录写入服务；
- 重新加载 udev 规则。

安装后拔出读卡器，等待 3 秒，再重新插入相机卡。

### 5.2 验证

```bash
# 静态检查；sudo 下会额外做规则匹配测试
sudo scripts/diagnose-udev.sh

# 实时查看触发日志
sudo journalctl -u nas-photosync-trigger@* -f
```

更详细的设备检查：

```bash
udevadm info --query=property --name=/dev/sda1
udevadm info --query=property --name=/dev/mmcblk0p1
```

### 5.3 udev 触发的前提

udev 服务只能在 SD 卡**已经被系统挂载**时同步。桌面环境通常由 udisks2
自动挂载可移动介质，但有两个重要限制：

- **用户必须已登录**：Ubuntu 登录界面不会自动挂载可移动介质。未登录时插卡，
  服务会等待约 10 秒后良性退出，不上传、不响铃、不通知；
- **卡必须有可识别的文件系统**：NAS PhotoSync 支持 exFAT、vfat/FAT、NTFS。

如果未登录也必须同步，请改用 Linux 无头方案，通过 `/etc/fstab` 或 systemd
mount 做系统级挂载：[`install-linux-headless.md`](install-linux-headless.md)。

### 5.4 udev 规则匹配范围

当前规则是宽匹配：

- 内置 mmc/SD 读卡器分区；
- 任意 USB 存储设备分区（包括普通 U 盘）；
- 被 udisks 标记为 SD 的其他读卡器；
- 无分区表的 superfloppy 卡。

普通 U 盘也会启动服务，但程序内的 strict 识别会拒绝它，静默退出，不响铃，
也不访问 NAS。

---

## 6. 同步后的卸载

卸载策略由 `storage.eject_after_sync` 控制，`watch --no-eject` 可覆盖本次运行：

| 取值 | Linux 行为 |
|---|---|
| `auto` | 只尝试 `udisksctl unmount`，通常不需要 root |
| `always` | 按平台能力尝试，Linux 可回退到 `sudo umount` |
| `never` | 不卸载 |

默认 `auto`，同步完成后会卸载卡片，便于直接拔出。如果希望保留挂载以便手动
操作文件：

```yaml
storage:
  eject_after_sync: "never"
```

或本次运行加 `--no-eject`。

---

## 7. 日志与状态

```bash
# udev 服务日志
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager

# 文件日志（watch 和 udev 都会写入）
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# 账本缓存状态
uv run nasphotosync status
```

配置文件里的 `logging.file` 可以修改日志位置。

---

## 8. 声音与通知

默认配置下：

- 有桌面会话时，使用 `pw-play` / `paplay` / `aplay` 播放提示音，并发送桌面通知；
- 桌面音频或通知守护不可用时自动降级，不影响同步；
- 无桌面会话时回退到 `beep` 或 `/dev/console` 蜂鸣器。

声音和通知的完整行为和开关见 [`notifications.md`](notifications.md)。

---

## 9. 验收清单

完成安装后，建议逐项确认：

- [ ] `uv run nasphotosync inspect` 能识别相机卡；
- [ ] `uv run nasphotosync watch` 能上传照片并退出 0；
- [ ] 重复插入同一张卡不会重复上传；
- [ ] udev 模式下插卡会自动触发，`journalctl` 有本次同步日志；
- [ ] 普通 U 盘不会上传、不会响铃；
- [ ] 同步完成后卡片按配置卸载；
- [ ] 声音或系统通知符合预期；
- [ ] `uv run nasphotosync status` 能看到 processed / present 等状态。

---

## 下一步

- 日常命令和快速跳过：[`daily-use.md`](daily-use.md)
- 配置字段：[`configuration.md`](configuration.md)
- 账本与恢复：[`ledger-and-recovery.md`](ledger-and-recovery.md)
- 出问题：[`troubleshooting.md`](troubleshooting.md)
