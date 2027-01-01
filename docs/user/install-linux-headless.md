# Linux 无头安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 无头服务器 / NAS 主机（无桌面会话）
> 最后更新：2027-01-01

本文适用于没有桌面环境的 Linux 主机。推荐用 `system install-udev --automount` 让 udev 服务自动只读挂载相机卡、同步并在退出时卸载；不使用 automount 时，仍然需要 `/etc/fstab` 或 systemd `.mount` 等系统级方式挂载卡片。

> 使用 SSH/SFTP 前先完成 [`install-nas.md`](install-nas.md)；使用 `backend: webdav` 见 [`configuration.md`](configuration.md) 第 4.3 节，不需要 SSH；使用已挂载目录选 `backend: local`（见同一文档第 2.2 节）。安装、交互式配置与首次同步按 [`quickstart.md`](quickstart.md) 执行；配置字段见 [`configuration.md`](configuration.md)。

---

## 1. 准备条件与运行用户

- Linux 主机，使用 systemd 与 udev；
- 使用 `backend: sftp` 时需要 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）并完成 [`install-nas.md`](install-nas.md)；若使用 `backend: local` 执行 `ledger import --from-nas` 或 `audit --hash --adopt`，还需本机 `exiftool`；
- 一个普通运行用户（不要用 root 运行 NAS PhotoSync）；
- 准备使用内置 automount，或为每张卡准备稳定挂载点。

systemd 服务和定时器以安装时的 `SUDO_USER` 身份运行，因此该用户必须是配置、状态、缓存和 SSH 密钥的所有者：

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/{ledger,outbox,cache.db,manifest.db,logs}
~/.cache/nas-photosync
```

安装程序（Python 3.12+、[uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)）、交互式配置、预检与首次同步按 [`quickstart.md`](quickstart.md) 执行；配置字段与模板见 [`configuration.md`](configuration.md)。从源码运行见 [`../dev/development.md`](../dev/development.md)。

---

## 2. 自动挂载（推荐）

安装 udev 集成时加 `--automount`。服务会在同步前以 root 只读挂载候选分区到 `/run/nas-photosync/mnt/<设备名>`，并在服务退出时（无论同步结果如何）卸载：

- 换不同 UUID 的新卡无需修改配置；不会写入源卡；
- 普通 U 盘会被临时只读挂载，识别为非相机卡后静默退出并卸载，不访问 NAS；
- 已被 `/etc/fstab`、systemd `.mount` 或 udisks2 挂载的设备会被跳过，不会卸载他人的挂载；启用 automount 后建议移除旧的逐卡 fstab 条目；
- 建议配置 `source.eject: "never"`，卸载由服务生命周期负责；希望保留挂载时请不要使用 `--automount`，改用下一节手工挂载；
- 只有运行用户可以读取挂载后的卡片内容；卸载只清理本工具受管文件，不删除配置、账本或照片。

### 2.1 手工固定挂载（不启用 automount 时）

插入卡片后先找到分区 UUID：

```bash
lsblk -f
```

在 `/etc/fstab` 加入条目（替换 UUID 与文件系统类型）：

```fstab
UUID=1234-ABCD /mnt/camera-card exfat defaults,nofail,x-systemd.device-timeout=10s 0 0
```

说明：

- `nofail` 避免卡片不在时阻塞启动，`x-systemd.device-timeout=10s` 限制等待；
- 挂载点应位于 `/mnt` 的直接子目录或能被 `lsblk` 正确枚举；
- 不同 UUID 的卡需要各自条目；当前版本一次只处理一张卡；
- `system install-udev --automount` 使用的 `/run/nas-photosync/mnt/...` 由服务自动管理，不需要手工维护。

测试并检查挂载：

```bash
sudo mount -a
findmnt /mnt/camera-card
```

也可以改用 systemd `.mount` 单元，关键是 udev 服务触发时卡已经挂载或能在约 10 秒内完成挂载；超时按良性跳过处理。

---

## 3. 安装 udev 自动触发

```bash
# 必须以普通用户身份通过 sudo 运行；服务以 SUDO_USER 身份运行
sudo "$(command -v nasphotosync)" system install-udev --automount
```

去掉 `--automount` 时只安装规则与触发服务，要求卡已由系统挂载。可先预览：

```bash
nasphotosync system install-udev --automount --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

`system` 子命令、选项与行为见 [`commands.md`](commands.md) 第 18 节。从源码目录运行时也可使用 `sudo scripts/install-udev.sh --automount`。安装后拔出读卡器等待 3 秒，再重新插入。验证：

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

源码环境还可以执行 `sudo scripts/diagnose-udev.sh` 做额外规则检查。

### 从旧版本升级

直接重新运行安装命令（推荐带 `--automount`）即可。若检测到旧版本安装的受管 automount 配置，安装器会自动迁移到新格式并保留 `.bak.<时间戳>` 备份；安全的自定义配置保持不变。升级后可用 `system status` 确认安装状态。

---

## 4. 手动同步（可选）

启用 automount 时插卡会自动触发同步，一般不需要手动执行。需要在 SSH 终端手动兜底时，可运行 `nasphotosync watch --mount-point /mnt/camera-card`（等待一次）或 `nasphotosync sync --mount-point /mnt/camera-card`（立即同步一次）；参数与退出码见 [`commands.md`](commands.md) 第 2、3、12 节。

---

## 5. 声音、通知与卸载

无头环境通常没有桌面会话：按 [`notifications.md`](notifications.md) 将 `feedback.sound.mode` 设为 `buzzer` 或 `off`、`feedback.notifications.mode` 设为 `off`（字段见 [`configuration.md`](configuration.md) 第 9.2 节）。如果要使用主板蜂鸣器，需要先按 [`notifications.md`](notifications.md) 第 1.4 节确认系统已安装 `beep` 并给服务用户配置 PC Speaker 设备权限；没有蜂鸣器或不想启用时设为 `off` 即可。启用 automount 时 `source.eject` 设为 `never`，由服务负责卸载；未使用 automount 时可设为 `always`（依赖免密 `sudo umount`）或 `never` 自行管理（字段见 [`configuration.md`](configuration.md) 第 5 节）。卸载失败只记录日志，不影响同步结果。

---

## 6. 定时维护

无头服务器推荐启用系统定时器，每天对账、每周审计；安装命令、定时器列表、锁行为和 `Persistent=true` 补跑说明见 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 6 节。

---

## 下一步

- 首次安装、交互式配置与首次同步：[`quickstart.md`](quickstart.md)
- 日志、状态与日常使用：[`daily-use.md`](daily-use.md)
- 声音与通知：[`notifications.md`](notifications.md)
- 定时维护、账本与恢复：[`ledger-and-recovery.md`](ledger-and-recovery.md) 第 6 节
- 排障（插卡无反应、找不到挂载点、automount 失败等）：[`troubleshooting.md`](troubleshooting.md)
- 配置字段：[`configuration.md`](configuration.md)

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
