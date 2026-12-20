# Linux 无头安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 无头服务器 / NAS 主机（无桌面会话）
> 最后更新：2026-12-19

本文适用于没有桌面环境的 Linux 机器，例如 NAS、家庭服务器、远程小主机。
这类环境没有 udisks2 自动挂载，也没有桌面会话，因此与桌面方案有关键区别：

- 推荐使用 `system install-udev --automount`，由 udev 服务自动只读挂载任意
  exFAT/vfat/NTFS 相机卡并在同步结束后卸载，无需逐张卡写 `/etc/fstab`；
- 不使用 automount 时，仍可通过 `/etc/fstab`、systemd `.mount` 等**系统级方式**
  手工挂载相机卡；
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
| 卡片挂载 | 登录后由 udisks2 自动挂载 | 推荐的 `--automount`，或 `/etc/fstab` / systemd `.mount` |
| 触发方式 | udev 或手动 `watch` | udev |
| 需要登录 | udev 模式需要 | 不需要 |
| 声音 | 桌面音频优先 | 蜂鸣器兜底 |
| 桌面通知 | 有会话时可用 | 通常不可用 |
| 卸载 | `udisksctl unmount` | automount 模式由服务自动卸载，或手工管理 |
| 定时维护 | 可选 | 推荐 |

---

## 2. 准备条件

- Linux 服务器，使用 systemd 和 udev；
- Python 3.12 或更高版本；
- [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`；仅 `backend: sftp` 需要）；
- 一个普通运行用户（不要用 root 运行 NAS PhotoSync）；
- 已完成 [`install-nas.md`](install-nas.md) 的密钥与 `known_hosts` 准备（仅 `backend: sftp` 需要）；
- 准备使用内置 automount，或为相机卡准备稳定、可预测的手工挂载点。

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

## 4. 配置自动挂载（推荐）

无头系统没有桌面自动挂载。推荐使用 NAS PhotoSync 内置的 automount：在第 5
节安装 udev 集成时加 `--automount`，服务会在同步前以 root 权限把候选卡分区
**只读**挂载到 `/run/nas-photosync/mnt/<设备名>`，并在触发服务退出时（无论
同步结果如何）自动卸载：

- 换一张不同 UUID 的新 SD 卡也无需修改任何配置；
- 挂载选项固定为 `ro,nosuid,nodev,noexec,uid=<运行用户>,gid=<运行用户主组>,umask=077`，
  不会写入源卡；挂载根目录 `/run/nas-photosync/mnt` 归 root/helper 所有、权限
  `0711`（仅可遍历，运行用户无法创建或替换挂载点），挂载点目录归 helper 所有
  `0700`；挂载后卡内文件按 `uid/gid/umask=077` 只对运行用户可读，其他本地
  用户无法遍历或读取；
- 普通 U 盘会被临时只读挂载，程序识别为非相机卡后静默退出并自动卸载，不访问
  NAS；
- 如果设备已被旧的 `/etc/fstab`、systemd `.mount` 或 udisks2 挂载，helper 会跳过
  自己的挂载且不会卸载他人的挂载；因此启用 automount 后建议移除旧的逐卡 fstab
  条目，避免重复挂载；
- automount 模式下挂载和卸载由 systemd 服务生命周期负责，建议将
  `source.eject` 设为 `never`，避免程序再尝试一次自己的卸载。若希望同步后保留
  挂载，请不要使用 `--automount`，改用下面的手工挂载方式；
- `--automount` 会安装 root 所有的独立 helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（目录与文件均为 root
  所有、权限 0755）；drop-in 的 root 前缀使用干净
  `PATH=/usr/sbin:/usr/bin:/sbin:/bin` 调用该 helper 并传入运行用户/组，
  不执行用户虚拟环境或项目目录中的 Python；helper 只依赖系统 Python 标准库
  并只调用绝对路径系统工具，`mount`/`umount` 操作数前使用 `--`；
- 安装/卸载必须以 root 通过 `sudo` 运行。源码安装/卸载/诊断脚本会拒绝符号
  链接、属主不是 root/安装用户、或组/其他可写（非私有主组）的脚本、消息与模板
  文件，并用绝对路径调用特权命令；渲染模板时会拒绝控制字符并将 `%` 转义；
- `uninstall-udev` 同时移除 helper 文件与空目录，不删除配置、账本或照片。

### 4.1 手工固定挂载（不启用 automount 时）

如果不使用内置 automount，则需要自己准备系统级挂载点。先找到卡片 UUID：

插入相机卡后：

```bash
lsblk -f
```

记下相机卡分区的 `UUID` 和文件系统类型（通常是 exfat、vfat 或 ntfs）。

#### 写入 /etc/fstab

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

#### 可选：使用 systemd mount 单元

如果不想改 `/etc/fstab`，也可以创建 `mnt-camera\x2dcard.mount` 单元，效果相同。
关键是：**udev 服务触发时，卡必须已经挂载，或能在约 10 秒内完成挂载。**

NAS PhotoSync 的 udev 流程会等待挂载点最多 10 秒；超时后按良性跳过处理。

---

## 5. 安装 udev 自动触发

无头服务器推荐同时启用自动挂载与自动卸载：

```bash
# 必须以普通用户身份通过 sudo 运行；服务以 SUDO_USER 身份运行
sudo "$(command -v nasphotosync)" system install-udev --automount
```

不带 `--automount` 时只安装 udev 规则和触发服务，要求卡已由系统挂载。

命令会安装并渲染：

```text
/etc/udev/rules.d/99-nas-photosync.rules
/etc/systemd/system/nas-photosync-trigger@.service
/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf  # 仅 --automount
/usr/libexec/nas-photosync/nas-photosync-udev-helper  # 仅 --automount，root 所有 0755
```

可先预览将写入的内容：

```bash
nasphotosync system install-udev --automount --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

从源码目录运行时仍可使用 `sudo scripts/install-udev.sh --automount`。安装后
拔出读卡器，等待 3 秒，再重新插入相机卡。

### 从旧版本升级（SEC-03 自动挂载迁移）

旧版本安装的 automount drop-in 会以 root 调用用户虚拟环境中的
`nasphotosync system udev-mount`，属于不安全路径。新版本的
`system install-udev` 与 `scripts/install-udev.sh` 即使**不带** `--automount`
重装，也会检查已有受管 drop-in
`nas-photosync-trigger@.service.d/50-automount.conf`：

- 若仍包含 `system udev-mount`/`udev-unmount`、用户可写 CLI 路径，或旧版
  受保护 helper 调用缺少运行用户/组（`mount %i` 结尾），会记录英文告警（Python
  安装）并自动安装受保护 helper、重写该 drop-in；Python 与 Shell 安装都会把
  旧内容备份为 `.bak.<时间戳>`；
- 安全的自定义 drop-in（例如非 root 自定义指令或不引用用户可写目录）保持
  不变，其他 drop-in 文件不受影响；
- 也可以显式运行 `sudo "$(command -v nasphotosync)" system install-udev --automount`
  主动安装/迁移 helper 与 drop-in；
- 迁移完成后确认 `/usr/libexec/nas-photosync/nas-photosync-udev-helper` 属主为
  root、权限 0755。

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
等待轮询。启用 `--automount` 时，正常插卡会自动只读挂载并触发同步，无需手动
指定 `/mnt/camera-card`；手动命令主要用于未启用 automount 或临时诊断。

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

使用 `install-udev --automount` 时，helper 创建的只读挂载由 systemd 服务在
退出时自动卸载，无论同步成功、无新照片、非相机卡还是失败都会执行清理。此时
建议配置：

```yaml
source:
  eject: "never"    # 推荐：避免程序重复尝试卸载，服务会负责清理
```

如果不使用 automount，卡由 fstab/udisks 管理，则无头环境通常没有可用桌面
会话的 udisks2 权限，可按需选择：

```yaml
source:
  eject: "always"   # 尝试 udisksctl，失败后回退 sudo umount
```

`always` 依赖服务用户具备免密 `sudo umount` 权限；没有配置时卸载会失败并
记录日志，但不会影响同步结果。手工挂载时也可以设为 `never` 自行管理。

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

journal 同时包含 `udev-mount` / `udev-unmount` helper 的英文挂载、卸载与失败
日志；应用日志文件只记录同步主体的日志。

---

## 11. 验收清单

- [ ] 启用 automount 时：`ls -l /usr/libexec/nas-photosync/nas-photosync-udev-helper`
      为 root 所有且可执行，drop-in root 前缀不含用户可写路径；
- [ ] 启用 automount 时：插卡后 `findmnt /dev/<设备>` 显示挂载在
      `/run/nas-photosync/mnt/<设备名>`，选项包含 `ro`、`nosuid,nodev,noexec`
      与 `uid/gid/umask=077`，且挂载根目录为 root/helper 所有 `0711`、挂载点
      为 helper 所有 `0700`；
- [ ] 同步结束后该挂载已自动卸载；
- [ ] 更换一张不同 UUID 的 SD 卡无需修改配置也能自动挂载并同步；
- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] 手动 `nasphotosync sync --mount-point` 能完成上传；
- [ ] udev 插卡能自动触发，日志中能看到本次设备；
- [ ] 普通 U 盘不会上传、不会响铃、不访问 NAS，并会被自动卸载；
- [ ] 蜂鸣器或声音行为符合预期；
- [ ] 定时器已启用，`systemctl list-timers` 可见；
- [ ] 重新插卡不会重复上传。

---

## 12. 常见问题

- **插卡后服务没有触发**：检查 udev 规则、`diagnose-udev.sh`、`journalctl`；
- **服务触发但找不到挂载点**：检查是否安装 automount drop-in
  `/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf`，
  查看 `journalctl -u 'nas-photosync-trigger@*'` 中 `udev-mount` 报错；手工挂载
  场景检查 `/etc/fstab`、`findmnt`、挂载是否在 10 秒内完成；
- **automount 挂载失败**：确认文件系统是 exfat/vfat/ntfs、设备是 USB/mmc 或
  Flash-SD 候选卷，并查看 journal 中 helper 输出的英文错误；同时确认
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper` 存在且属主为 root；
- **其他本地用户无法读取挂载的卡片**：这是预期安全行为；挂载根为
  root/helper 所有、权限 `0711`（仅可遍历），挂载点为 helper 所有 `0700`，
  且卡内文件按 `uid/gid/umask=077` 挂载，只有运行用户可访问；
- **安装脚本报 untrusted path**：源码脚本检测到脚本目录、`_install-common.sh`、
  `_i18n.sh`、消息目录或模板为符号链接/属主不可信/组或其他用户可写（非私有
  主组），请修正属主与权限后重试；
- **无法连接 NAS**：在服务用户下手工执行 `ssh` 验证密钥和 `known_hosts`；
- **没有声音**：确认 `beep` 是否存在或 `/dev/console` 是否可写；
- **卡没有被卸载**：automount 模式检查 `journalctl -u 'nas-photosync-trigger@*'`
  的 `udev-unmount` 日志；手工挂载模式设置 `never` 或配置免密 `sudo umount`。

完整排障见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
