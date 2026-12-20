# Linux 无头安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 无头服务器 / NAS 主机（无桌面会话）
> 最后更新：2026-12-20

本文适用于没有桌面环境的 Linux 主机。推荐用 `system install-udev --automount`
让 udev 服务自动只读挂载相机卡、同步并在退出时卸载；不使用 automount 时，
仍然需要 `/etc/fstab` 或 systemd `.mount` 等系统级方式挂载卡片。

> 使用 SSH/SFTP 前先完成 [`install-nas.md`](install-nas.md)；使用 `backend: webdav`
> 见 [`configuration.md`](configuration.md) 第 4.3 节，不需要 SSH；使用已挂载目录
> 选 `backend: local`。

---

## 1. 准备条件

- Linux 主机，使用 systemd 与 udev；
- Python 3.12+，以及 [uv](https://docs.astral.sh/uv/) 或
  [pipx](https://pipx.pypa.io/)；
- 使用 `backend: sftp` 时需要 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）并完成
  [`install-nas.md`](install-nas.md)；若使用 `backend: local` 执行
  `ledger import --from-nas` 或 `audit --hash --adopt`，还需本机 `exiftool`；
- 一个普通运行用户（不要用 root 运行 NAS PhotoSync）；
- 准备使用内置 automount，或为每张卡准备稳定挂载点。

| 项目 | 桌面环境 | 无头环境 |
|---|---|---|
| 卡片挂载 | udisks2 自动挂载 | `--automount`（推荐），或 `/etc/fstab` / systemd `.mount` |
| 触发方式 | udev 或手动 `watch` | udev |
| 声音 / 通知 | 桌面音频与通知 | 通常只有蜂鸣器，桌面通知不可用 |
| 卸载 | `udisksctl unmount` | automount 自动卸载，或手工管理 |
| 定时维护 | 可选 | 推荐 |

---

## 2. 安装与初始化

```bash
uv tool install nas-photosync
# 或：pipx install nas-photosync
# 使用 WebDAV：uv tool install 'nas-photosync[webdav]'
# 或：pipx install 'nas-photosync[webdav]'

nasphotosync --version
nasphotosync config init --interactive
```

在交互式终端（例如 SSH 会话）运行 `nasphotosync config init --interactive`，
按提示选择后端、填写必填项和时区，并执行只读连通性检查；配置保存在
`~/.config/nas-photosync/config.yaml`。完整流程见
[`quickstart.md`](quickstart.md)。没有交互式 TTY 时可改用
`nasphotosync config init --profile ...` 生成模板（必填项留空），再按
[`configuration.md`](configuration.md) 编辑并运行 `nasphotosync doctor`。
systemd 服务和定时器以安装时的
`SUDO_USER` 身份运行，因此该用户必须是配置、状态、缓存和 SSH 密钥的所有者：

```text
~/.config/nas-photosync/config.yaml
~/.local/share/nas-photosync/{ledger,outbox,cache.db,manifest.db,logs}
~/.cache/nas-photosync
```

从源码运行见 [`../dev/development.md`](../dev/development.md)。

---

## 3. 配置自动挂载（推荐）

安装 udev 集成时加 `--automount`。服务会在同步前以 root 只读挂载候选分区到
`/run/nas-photosync/mnt/<设备名>`，并在服务退出时（无论同步结果如何）卸载：

- 换不同 UUID 的新卡无需修改配置；不会写入源卡；
- 普通 U 盘会被临时只读挂载，识别为非相机卡后静默退出并卸载，不访问 NAS；
- 已被 `/etc/fstab`、systemd `.mount` 或 udisks2 挂载的设备会被跳过，不会卸载
  他人的挂载；启用 automount 后建议移除旧的逐卡 fstab 条目；
- 建议配置 `source.eject: "never"`，卸载由服务生命周期负责；希望保留挂载时
  请不要使用 `--automount`，改用下一节手工挂载；
- 只有运行用户可以读取挂载后的卡片内容；卸载只清理本工具受管文件，不删除
  配置、账本或照片。

### 3.1 手工固定挂载（不启用 automount 时）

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
- `system install-udev --automount` 使用的 `/run/nas-photosync/mnt/...` 由服务
  自动管理，不需要手工维护。

测试并检查挂载：

```bash
sudo mount -a
findmnt /mnt/camera-card
```

也可以改用 systemd `.mount` 单元，关键是 udev 服务触发时卡已经挂载或能在约
10 秒内完成挂载；超时按良性跳过处理。

---

## 4. 安装 udev 自动触发

```bash
# 必须以普通用户身份通过 sudo 运行；服务以 SUDO_USER 身份运行
sudo "$(command -v nasphotosync)" system install-udev --automount
```

去掉 `--automount` 时只安装规则与触发服务，要求卡已由系统挂载。可先预览：

```bash
nasphotosync system install-udev --automount --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

从源码目录运行时也可使用 `sudo scripts/install-udev.sh --automount`。安装后
拔出读卡器等待 3 秒，再重新插入。验证：

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

源码环境还可以执行 `sudo scripts/diagnose-udev.sh` 做额外规则检查。

### 从旧版本升级

直接重新运行安装命令（推荐带 `--automount`）即可。若检测到旧版本安装的受管
automount 配置，安装器会自动迁移到新格式并保留 `.bak.<时间戳>` 备份；安全的
自定义配置保持不变。升级后可用 `system status` 确认安装状态。

---

## 5. 手动同步（可选）

`watch` 也可以在 SSH 终端里运行一次，但不适合作为长期服务：

```bash
nasphotosync watch --mount-point /mnt/camera-card
nasphotosync watch --timeout 600
nasphotosync sync --mount-point /mnt/camera-card
```

启用 automount 时插卡会自动触发同步，一般不需要手动执行。

---

## 6. 声音、通知与卸载

无头环境通常没有桌面会话，声音与通知的完整行为和开关见
[`notifications.md`](notifications.md)。常用配置：

```yaml
feedback:
  sound:
    mode: "buzzer"   # 或 "off"
  notifications:
    mode: "off"
source:
  eject: "never"     # automount 由服务负责卸载
```

未使用 automount 时，可设置 `source.eject: "always"`（依赖免密 `sudo umount`），
或设为 `never` 自行管理。卸载失败只记录日志，不影响同步结果。

---

## 7. 定时维护

无头服务器推荐安装系统定时器，每天对账、每周审计（完整说明见
[`ledger-and-recovery.md`](ledger-and-recovery.md) 第 6 节）：

```bash
sudo "$(command -v nasphotosync)" system install-timers
systemctl list-timers --all 'nas-photosync-*'
```

定时任务与插卡同步共用本地锁；`Persistent=true` 会补跑关机期间错过的任务。

---

## 8. 日志、状态与验收

日志位置、`status` 字段和日志查看命令见 [`daily-use.md`](daily-use.md)。
安装后建议确认：

- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] 启用 automount 时，插卡后同步完成且挂载已自动卸载；
- [ ] 更换不同 UUID 的卡片无需修改配置即可同步；
- [ ] 手动 `nasphotosync sync --mount-point` 能完成上传；
- [ ] udev 插卡能自动触发，日志中能看到本次设备；
- [ ] 普通 U 盘不上传、不响铃、不访问 NAS，并会被自动卸载；
- [ ] 提示音或通知行为符合预期；
- [ ] 定时器已启用，`systemctl list-timers` 可见；
- [ ] 重新插卡不会重复上传。

---

## 9. 常见问题

- **插卡后服务没有触发**：检查 `system status`、`diagnose-udev.sh` 和
  `journalctl -u 'nas-photosync-trigger@*'`；
- **服务触发但找不到挂载点**：确认已安装 automount 配置，或手工挂载的
  `/etc/fstab`、`findmnt` 以及是否在 10 秒内完成挂载；
- **automount 失败**：确认文件系统是 exfat/vfat/ntfs，查看 journal 中的英文
  错误日志；
- **无法连接 NAS**：在服务用户下手工执行 `ssh` 验证密钥和 `known_hosts`；
- **没有声音**：确认 `beep` 是否存在或 `/dev/console` 是否可写；
- **卡没有被卸载**：automount 模式检查 `udev-unmount` 日志；手工挂载模式可设置
  `source.eject: never` 或配置免密 `sudo umount`。

完整排障见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
