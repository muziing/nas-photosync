# Linux 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 桌面（systemd、udisks2）
> 最后更新：2026-12-19

本文覆盖 Linux 桌面上的两种运行方式：

- **本地 `watch` 模式**：不需要 root，不需要 udev；启动后等待一张相机卡，同步一次后退出；
- **udev 自动触发**：安装 udev 规则和 systemd 服务，插卡后自动同步。

两种方式可以同时存在：已经安装 udev 的用户仍然可以临时运行 `nasphotosync watch`。

> 使用 SSH/SFTP 时先完成 NAS 与 SSH 准备：[`install-nas.md`](install-nas.md)；
> 使用 `backend: webdav` 时见 [`configuration.md`](configuration.md) 第 4.3 节，
> 不需要 SSH。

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
- Python 3.12 或更高版本；
- [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`；仅 `backend: sftp` 需要）；
- 已完成 [`install-nas.md`](install-nas.md) 的密钥与 `known_hosts` 准备（仅 `backend: sftp` 需要）。

从 PyPI 安装（推荐）：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync

nasphotosync --version
```

使用 `backend: webdav` 时请安装 `'nas-photosync[webdav]'`（`uv tool` 与
`pipx` 同理），并按 [`configuration.md`](configuration.md) 第 4.3 节配置。

如果提示 `nasphotosync: command not found`，把 `~/.local/bin` 加入 `PATH`；
uv 用户也可以执行 `uv tool update-shell` 后重新打开终端。

从源码运行（开发者）：

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
uv run nasphotosync --version
```

首次使用生成配置：

```bash
nasphotosync config init
```

配置文件位于 `~/.config/nas-photosync/config.yaml`。至少填写 NAS 地址、用户名、
私钥和照片/账本目录：

```yaml
config_version: 2

destination:
  backend: sftp
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "192.168.1.10"
    port: 22
    username: "photos"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat
```

完整字段说明见 [`configuration.md`](configuration.md)。

---

## 3. 先做识别诊断

在真正同步前，插入相机卡，然后运行：

```bash
nasphotosync inspect
```

它会列出当前候选卷，并给出 strict / balanced / manual 三种识别结果和原因。
不会访问 NAS、不会上传、不会写数据库。

如果卡没有被识别，先看 [`troubleshooting.md`](troubleshooting.md)，不要直接
开始同步。

---

## 4. 方式一：本地 `watch` 模式

### 4.1 运行

```bash
nasphotosync watch
```

从源码目录运行时，也可以使用启动脚本（参数会原样传给 `nasphotosync watch`）：

```bash
./scripts/nas-photosync-watch.sh
```

### 4.2 行为

- 启动时先扫描一次，因此启动前已经插卡也会被处理；
- 启动后插入的卡通过轮询发现；
- 卡被识别后等待 `source.watch.settle_sec`（默认 2 秒）确认挂载稳定；
- 只同步一次，完成后退出，不会继续等待下一张卡；
- 空闲等待时不持有操作锁，不会阻塞 `nasphotosync status`；
- 真正同步时使用本地操作锁；如果已有任务在运行，输出警告并以退出码 1 退出；
- 普通 U 盘会被忽略并继续等待；
- 多张有效卡同时插入时，按路径排序处理第一张，其余记录日志后忽略。

### 4.3 常用参数

```bash
# 最多等待 600 秒；超时退出码为 3
nasphotosync watch --timeout 600

# 只检查指定挂载点，不做平台枚举
nasphotosync watch --mount-point /media/user/SD_CARD

# 本次不卸载 SD 卡
nasphotosync watch --no-eject

# 强制完整 SHA-256，不使用快速跳过
nasphotosync watch --full-hash

# 本次额外滚动校验 200 张 trusted 照片
nasphotosync watch --verify-sample 200

# 本地只读预览：不访问 NAS、不哈希、不上传、不写状态
nasphotosync preview

# 配置文件可放在子命令之前或之后
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

### 4.4 退出码

`watch` 的退出码（成功、失败、参数错误、超时、Ctrl+C）与全局约定见
[`commands.md`](commands.md) 第 12 节。

---

## 5. 方式二：udev 自动触发

### 5.1 安装 udev 规则与服务

```bash
# 必须以普通用户身份通过 sudo 运行；服务以 SUDO_USER 身份运行
sudo "$(command -v nasphotosync)" system install-udev
```

这里用 `command -v` 取得当前用户的 `nasphotosync` 绝对路径，避免 `sudo` 的
`secure_path` 找不到 `~/.local/bin` 中的命令。命令会：

- 安装 `/etc/udev/rules.d/99-nas-photosync.rules`；
- 渲染并安装 `/etc/systemd/system/nas-photosync-trigger@.service`；
- 在服务中写入已安装命令的绝对路径、运行用户、主组和主目录；
- 重新加载 udev 规则与 systemd。

可先用预览模式检查将写入的内容：

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

常用选项：

| 选项 | 说明 |
|---|---|
| `--user USER` | 指定服务运行用户；默认使用 `SUDO_USER` |
| `--executable PATH` | 指定 `nasphotosync` 路径；默认自动查找 |
| `--dry-run` | 只显示将要创建/更新的文件与命令 |

重复安装是幂等的；目标文件内容不同时会先保存 `.bak.<时间戳>` 备份。
卸载：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

从源码目录安装时，仍可使用 `sudo scripts/install-udev.sh`；两种方式写入的规则
内容一致。源码脚本会校验脚本、消息与模板的属主/权限（拒绝符号链接、不可信
属主和非私有组可写文件），特权命令使用绝对路径，并在渲染模板时拒绝控制字符、
转义 `%`。

启用 `--automount` 时还会安装 root 所有的独立 helper
`/usr/libexec/nas-photosync/nas-photosync-udev-helper`（0755）；drop-in root
前缀使用干净 `PATH=/usr/sbin:/usr/bin:/sbin:/bin` 调用它并传入运行用户/组，
不执行用户虚拟环境或项目目录中的 Python；挂载根归 root/helper 所有 `0711`
（仅可遍历），挂载点归 helper 所有 `0700`，挂载选项包含 `uid/gid/umask=077`
且命令使用 `--`；`uninstall-udev` 会一并移除 helper 与空目录。

从旧版本升级时，即使重装不带 `--automount`，安装命令也会检测受管 drop-in
`nas-photosync-trigger@.service.d/50-automount.conf`：若仍包含旧
`system udev-mount`/`udev-unmount`、用户可写 CLI 路径，或旧版 helper 调用
缺少运行用户/组（`mount %i` 结尾），会自动安装受保护 helper 并重写该 drop-in
（Python 与 Shell 安装均保留 `.bak.<时间戳>` 备份）；安全的自定义 drop-in
保持不变。也可显式运行
`sudo "$(command -v nasphotosync)" system install-udev --automount` 主动迁移。

安装后拔出读卡器，等待 3 秒，再重新插入相机卡。

### 5.2 验证

```bash
# 查看规则与单元是否已安装
sudo "$(command -v nasphotosync)" system status

# 实时查看触发日志
sudo journalctl -u nas-photosync-trigger@* -f
```

从源码运行时，还可以使用 `sudo scripts/diagnose-udev.sh` 做额外的规则匹配检查。

更详细的设备检查：

```bash
udevadm info --query=property --name=/dev/sda1
udevadm info --query=property --name=/dev/mmcblk0p1
```

### 5.3 udev 触发的前提

默认（未启用 `--automount`）的 udev 服务只能在 SD 卡**已经被系统挂载**时
同步。桌面环境通常由 udisks2 自动挂载可移动介质，但有两个重要限制：

- **用户必须已登录**：Ubuntu 登录界面不会自动挂载可移动介质。未登录时插卡，
  服务会等待约 10 秒后良性退出，不上传、不响铃、不通知；
- **卡必须有可识别的文件系统**：NAS PhotoSync 支持 exFAT、vfat/FAT、NTFS。

如果未登录也必须同步，请改用 Linux 无头方案，例如通过
`sudo "$(command -v nasphotosync)" system install-udev --automount` 启用只读自动挂载/卸载，
或使用 `/etc/fstab` / systemd mount 做系统级挂载，详见
[`install-linux-headless.md`](install-linux-headless.md)。桌面环境由 udisks2
自动挂载，通常不需要 `--automount`；如果额外启用，挂载由服务只读创建并在
服务退出时卸载，桌面 eject/通知行为会与默认桌面模式不同。

### 5.4 udev 规则匹配范围

当前规则是宽匹配：

- 内置 mmc/SD 读卡器分区；
- 任意 USB 存储设备分区（包括普通 U 盘）；
- 被 udisks 标记为 SD 的其他读卡器；
- 无分区表的 superfloppy 卡。

普通 U 盘也会启动服务，但程序内的 strict 识别会拒绝它，静默退出，不响铃，
也不访问 NAS。启用 `--automount` 时普通 U 盘会先由 helper 临时只读挂载，识别
拒绝后随服务退出自动卸载。

---

## 6. 同步后的卸载

卸载策略由 `source.eject` 控制，`watch --no-eject` 可覆盖本次运行：

| 取值 | Linux 行为 |
|---|---|
| `auto` | 只尝试 `udisksctl unmount`，通常不需要 root |
| `always` | 按平台能力尝试，Linux 可回退到 `sudo umount` |
| `never` | 不卸载 |

默认 `auto`，同步完成后会卸载卡片，便于直接拔出。如果希望保留挂载以便手动
操作文件：

```yaml
source:
  eject: "never"
```

或本次运行加 `--no-eject`。

如果桌面机也安装了 `--automount` drop-in，则 helper 自己创建的只读挂载由
systemd 服务在退出时卸载，此时 `source.eject` 不再控制这类挂载，且不会发送
程序的自动卸载通知；建议无头 `--automount` 模式配置 `source.eject: never`。

---

## 7. 日志与状态

```bash
# udev 服务日志
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager

# 文件日志（watch 和 udev 都会写入）
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# 账本缓存状态
nasphotosync status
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

- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] `nasphotosync watch` 能上传照片并退出 0；
- [ ] 重复插入同一张卡不会重复上传；
- [ ] udev 模式下插卡会自动触发，`journalctl` 有本次同步日志；
- [ ] 普通 U 盘不会上传、不会响铃；
- [ ] 同步完成后卡片按配置卸载；
- [ ] 声音或系统通知符合预期；
- [ ] `nasphotosync status` 能看到 processed / present 等状态。

---

## 下一步

- 日常命令和快速跳过：[`daily-use.md`](daily-use.md)
- 配置字段：[`configuration.md`](configuration.md)
- 账本与恢复：[`ledger-and-recovery.md`](ledger-and-recovery.md)
- 出问题：[`troubleshooting.md`](troubleshooting.md)

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
