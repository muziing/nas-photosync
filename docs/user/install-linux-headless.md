# Linux 无头安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 无头服务器 / NAS 主机（无桌面会话）
> 最后更新：2026-12-16

**简体中文** | [English](en/install-linux-headless.md)

本文适用于没有桌面环境的 Linux 机器，例如 NAS、家庭服务器、远程小主机。
这类环境没有 udisks2 自动挂载，也没有桌面会话，因此与桌面方案有关键区别：

- 必须通过 `/etc/fstab`、systemd `.mount` 等**系统级方式**挂载相机卡；
- 使用 **udev 自动触发**，不推荐把 `watch` 当作长期服务；
- 声音通常回退到主板蜂鸣器，桌面通知一般不可用；
- 推荐安装定时对账和审计任务。

> 使用 SSH/SFTP 时先完成 NAS 与 SSH 准备：[`install-nas.md`](install-nas.md)；
> 使用 `backend: webdav` 时见 [`configuration.md`](configuration.md) 第 4.3 节，
> 不需要 SSH。

---

## 1. 与桌面方案的区别

| 项目 | Linux 桌面 | Linux 无头 |
|---|---|---|
| 卡片挂载 | 登录后由 udisks2 自动挂载 | `/etc/fstab` 或 systemd `.mount` |
| 触发方式 | udev 或手动 `watch` | udev |
| 需要登录 | udev 模式需要 | 不需要 |
| 声音 | 桌面音频优先 | 蜂鸣器兜底 |
| 桌面通知 | 有会话时可用 | 通常不可用 |
| 卸载 | `udisksctl unmount` | 可能没有 udisks2，建议明确设置策略 |
| 定时维护 | 可选 | 推荐 |

---

## 2. 准备条件

- Linux 服务器，使用 systemd 和 udev；
- Python 3.12 或更高版本；
- [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`；仅 `backend: sftp` 需要）；
- 一个普通运行用户（不要用 root 运行 NAS PhotoSync）；
- 已完成 [`install-nas.md`](install-nas.md) 的密钥与 `known_hosts` 准备（仅 `backend: sftp` 需要）；
- 相机卡有稳定、可预测的挂载点。

---

## 3. 安装程序

从 PyPI 安装（推荐）：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync
nasphotosync --version
```

使用 `backend: webdav` 时请安装 `'nas-photosync[webdav]'`（`uv tool` 与
`pipx` 同理），并按 [`configuration.md`](configuration.md) 第 4.3 节配置。

从源码运行（开发者）：

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync
uv run nasphotosync --version
```

生成配置：

```bash
nasphotosync config init
```

编辑 `~/.config/nas-photosync/config.yaml` 中的 `destination`、`photos`、
`source`、`state` 和 `feedback` 段，字段说明见
[`configuration.md`](configuration.md)。把运行用户的 `HOME` 作为配置和数据目录基准：

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/ledger        # 本地账本镜像
~/.local/share/nas-photosync/outbox
~/.local/share/nas-photosync/cache.db
~/.local/share/nas-photosync/manifest.db
~/.local/share/nas-photosync/logs/nasphotosync.log
~/.cache/nas-photosync                     # 本地 staging 缓存
```

如果使用 systemd 服务和定时器，它们会以安装时 `SUDO_USER` 对应的普通用户
运行，因此该用户必须拥有上述目录和 SSH 密钥。

---

## 4. 配置系统级挂载

这是无头方案最关键的一步。不要依赖桌面自动挂载。

### 4.1 找到卡片 UUID

插入相机卡后：

```bash
lsblk -f
```

记下相机卡分区的 `UUID` 和文件系统类型（通常是 exfat、vfat 或 ntfs）。

### 4.2 写入 /etc/fstab

```bash
sudo mkdir -p /mnt/camera-card
```

编辑 `/etc/fstab`，加入一行（把 UUID 和文件系统替换成实际值）：

```fstab
UUID=1234-ABCD /mnt/camera-card exfat defaults,nofail,x-systemd.device-timeout=10s 0 0
```

说明：

- `nofail`：卡片不在时不阻止系统启动；
- `x-systemd.device-timeout=10s`：设备迟迟不出现时不要无限等待；
- 挂载点必须位于 `/mnt` 的直接子目录，或能被 `lsblk` 正确枚举；
- 不同相机卡 UUID 不同，需要为每张常用卡准备条目；
- 当前版本仍只支持一次处理一张卡，不支持多卡并发。

测试挂载：

```bash
sudo mount -a
findmnt /mnt/camera-card
```

### 4.3 可选：使用 systemd mount 单元

如果不想改 `/etc/fstab`，也可以创建 `mnt-camera\x2dcard.mount` 单元，效果相同。
关键是：**udev 服务触发时，卡必须已经挂载，或能在约 10 秒内完成挂载。**

NAS PhotoSync 的 udev 流程会等待挂载点最多 10 秒；超时后按良性跳过处理。

---

## 5. 安装 udev 自动触发

```bash
# 必须以普通用户身份通过 sudo 运行；服务以 SUDO_USER 身份运行
sudo "$(command -v nasphotosync)" system install-udev
```

命令会安装并渲染：

```text
/etc/udev/rules.d/99-nas-photosync.rules
/etc/systemd/system/nas-photosync-trigger@.service
```

可先预览将写入的内容：

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

从源码目录运行时仍可使用 `sudo scripts/install-udev.sh`。安装后拔出读卡器，
等待 3 秒，再重新插入相机卡。

### 验证

```bash
# 查看规则与单元是否已安装
sudo "$(command -v nasphotosync)" system status

# 查看触发日志
sudo journalctl -u nas-photosync-trigger@* -f
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager
```

从源码运行时还可以执行 `sudo scripts/diagnose-udev.sh`。

也可以先手动跑一次识别：

```bash
nasphotosync inspect
nasphotosync inspect /mnt/camera-card
```

---

## 6. 手动同步（可选）

在无头机器上，`watch` 仍然可以在 SSH 终端里手动运行，但它只同步一次，
不会常驻，也不是推荐的服务方案：

```bash
nasphotosync watch --mount-point /mnt/camera-card
nasphotosync watch --timeout 600
nasphotosync sync --mount-point /mnt/camera-card
```

如果只想验证一次完整流程，用 `nasphotosync sync --mount-point` 即可，不需要
等待轮询。

---

## 7. 声音与通知

无头环境通常没有桌面会话：

- `feedback.sound.mode: auto` 会尝试桌面音频，失败后回退 `beep` 或 `/dev/console`；
- 如果希望只用蜂鸣器，设置 `feedback.sound.mode: "buzzer"`；
- `feedback.notifications.mode: auto` 在没有桌面会话时不会发送通知；
- 蜂鸣器需要系统安装 `beep` 或允许写入 `/dev/console`，否则只会记录日志。

详见 [`notifications.md`](notifications.md)。

---

## 8. 卸载策略

无头环境通常没有 udisks2，`source.eject: "auto"` 可能无法卸载。
按需选择：

```yaml
source:
  eject: "never"    # 推荐：手动管理挂载
```

或：

```yaml
source:
  eject: "always"   # 尝试 udisksctl，失败后回退 sudo umount
```

`always` 依赖服务用户具备免密 `sudo umount` 权限；没有配置时卸载会失败并
记录日志，但不会影响同步结果。

---

## 9. 定时维护

无头服务器建议安装两个 systemd timer：

- `nas-photosync-reconcile.timer`：每天 03:00 扫描 NAS 照片目录，更新 `present`；
- `nas-photosync-audit.timer`：每周一 04:00 校验全部照片 SHA-256（WebDAV 后端为流式下载计算）。

```bash
sudo "$(command -v nasphotosync)" system install-timers
```

查看状态：

```bash
systemctl list-timers --all 'nas-photosync-*'
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

手动触发：

```bash
sudo systemctl start nas-photosync-reconcile.service
sudo systemctl start nas-photosync-audit.service
```

卸载定时器：

```bash
sudo "$(command -v nasphotosync)" system uninstall-timers
```

定时任务与插卡同步共用本地锁：同步遇到维护任务会快速失败，维护任务会等待
同步结束后执行。

---

## 10. 日志与状态

```bash
sudo journalctl -u nas-photosync-trigger@* -f
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
nasphotosync status
```

---

## 11. 验收清单

- [ ] `findmnt /mnt/camera-card` 能看到相机卡；
- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] 手动 `nasphotosync sync --mount-point` 能完成上传；
- [ ] udev 插卡能自动触发，日志中能看到本次设备；
- [ ] 普通 U 盘不会上传、不会响铃、不访问 NAS；
- [ ] 蜂鸣器或声音行为符合预期；
- [ ] 定时器已启用，`systemctl list-timers` 可见；
- [ ] 重新插卡不会重复上传。

---

## 12. 常见问题

- **插卡后服务没有触发**：检查 udev 规则、`diagnose-udev.sh`、`journalctl`；
- **服务触发但找不到挂载点**：检查 `/etc/fstab`、`findmnt`、挂载是否在 10 秒内完成；
- **无法连接 NAS**：在服务用户下手工执行 `ssh` 验证密钥和 `known_hosts`；
- **没有声音**：确认 `beep` 是否存在或 `/dev/console` 是否可写；
- **卡没有被卸载**：无头环境通常没有 udisks2，设置 `never` 或配置免密 `sudo umount`。

完整排障见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
