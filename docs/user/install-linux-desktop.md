# Linux 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 桌面（systemd、udisks2）
> 最后更新：2026-12-20

本文说明 Linux 桌面上的两种运行方式：

- **本地 `watch` 模式**：不需要 root 和 udev，启动后等待一张卡，同步一次后退出；
- **udev 自动触发**：安装 udev 规则和 systemd 服务，插卡后自动同步。

两种方式可以共存：装了 udev 也可以随时临时运行 `nasphotosync watch`。

> 使用 SSH/SFTP 前先完成 [`install-nas.md`](install-nas.md)；使用 `backend: webdav`
> 见 [`configuration.md`](configuration.md) 第 4.3 节，不需要 SSH；使用已挂载目录时
> 选 `backend: local`。配置字段统一查 [`configuration.md`](configuration.md)。

---

## 1. 选择运行方式

| 需求 | `watch` | udev 自动触发 |
|---|---|---|
| 插卡后自动开始 | 否，需要先运行命令 | 是 |
| 安装时需要 root | 否 | 是 |
| 需要已登录桌面 | 否，但卡必须已挂载 | 是（由桌面自动挂载） |
| 适合场景 | 偶尔使用、临时同步、排查 | 日常固定使用 |

---

## 2. 安装与初始化

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
使用 `backend: sftp` 还需要 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）并完成
[`install-nas.md`](install-nas.md)。udev 模式需要 systemd 与 udisks2。
若使用 `backend: local` 执行 `ledger import --from-nas` 或 `audit --hash --adopt`，
还需本机安装 `exiftool`；SFTP 所需工具在 NAS 侧（见 [`install-nas.md`](install-nas.md)）。

```bash
uv tool install nas-photosync
# 或：pipx install nas-photosync
nasphotosync --version

# 使用 WebDAV 时安装可选依赖
# uv tool install 'nas-photosync[webdav]'
# pipx install 'nas-photosync[webdav]'

nasphotosync config init --interactive
```

在交互式终端运行 `nasphotosync config init --interactive`，按提示选择目标后端
（SSH/SFTP、本地目录或 WebDAV）、填写必填项和时区；向导会做只读连通性检查，
并把配置保存到 `~/.config/nas-photosync/config.yaml`。完整流程见
[`quickstart.md`](quickstart.md)。非交互环境也可以生成模板，例如
`nasphotosync config init --profile client-sftp`（或 `client-local` /
`client-webdav`）；模板中的必填项默认为空，需要按
[`configuration.md`](configuration.md) 填写，再运行 `nasphotosync doctor`。
提示 `nasphotosync: command not found` 时，把 `~/.local/bin` 加入 `PATH`，或执行
`uv tool update-shell` 后重开终端。从源码运行见
[`../dev/development.md`](../dev/development.md)。

---

## 3. 先做识别诊断

插入相机卡后先只读检查，不会访问 NAS、上传或写数据库：

```bash
nasphotosync inspect
nasphotosync preview          # 完全离线预览目标文件名与候选数量
```

如果卡没有被识别，先按 [`troubleshooting.md`](troubleshooting.md) 排查。

---

## 4. 方式一：本地 `watch`

```bash
nasphotosync watch
```

- 启动时先扫描一次，因此启动前已插卡也会处理；之后轮询等待新卡；
- 识别到卡后等待 `source.watch.settle_sec`（默认 2 秒）确认挂载稳定；
- 只同步一次，完成后退出；空闲等待不持有操作锁；
- 已有任务运行时输出警告并以退出码 1 退出；
- 普通 U 盘会被忽略并继续等待；多张有效卡只处理路径排序第一张。

常用参数：

```bash
nasphotosync watch --timeout 600          # 最长等待 600 秒，超时退出码 3
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --no-eject             # 本次同步后不卸载
nasphotosync watch --full-hash            # 强制完整 SHA-256
nasphotosync watch --verify-sample 200    # 本次额外滚动校验 200 张
nasphotosync --config ~/nas-photosync.yaml watch
```

`watch` 的退出码见 [`commands.md`](commands.md) 第 12 节。

---

## 5. 方式二：udev 自动触发

安装 udev 规则与触发服务（以普通用户身份通过 `sudo` 运行）：

```bash
sudo "$(command -v nasphotosync)" system install-udev
```

`command -v` 用于取得当前用户的 `nasphotosync` 绝对路径，避免 `sudo` 的
`secure_path` 找不到 `~/.local/bin` 中的命令。可先预览将写入的内容：

```bash
nasphotosync system install-udev --dry-run --user "$USER" \
  --executable "$(command -v nasphotosync)"
```

常用选项：

| 选项 | 说明 |
|---|---|
| `--user USER` | 服务运行用户；默认使用 `SUDO_USER` |
| `--executable PATH` | 指定 `nasphotosync` 路径；默认自动查找 |
| `--dry-run` | 只显示将要创建或更新的文件与命令 |

重复安装是幂等的；目标内容变化时会先保留 `.bak.<时间戳>` 备份。源码目录也可
使用 `sudo scripts/install-udev.sh`，与 `system install-udev` 写入的内容一致。
卸载：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

安装后拔出读卡器等待 3 秒再重新插入。验证：

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

默认（未启用 `--automount`）的 udev 服务要求卡已被系统挂载：

- 需要桌面用户已登录，由 udisks2 自动挂载可移动介质；未登录时服务等待约 10 秒
  后良性退出；
- 文件系统需为 exFAT、vfat/FAT 或 NTFS。

如果未登录也要同步，请改用
[`install-linux-headless.md`](install-linux-headless.md) 的 `--automount` 方案，
或在桌面机额外启用 `--automount`（由服务只读挂载并在退出时卸载）。

当前 udev 规则是宽匹配：普通 U 盘也会触发服务，但程序识别为非相机卡后会静默
退出，不上传、不响铃、不访问 NAS。

---

## 6. 同步后的卸载

`source.eject` 控制卸载策略（`watch --no-eject` 可覆盖本次运行）：

| 取值 | Linux 行为 |
|---|---|
| `auto`（默认） | 尝试 `udisksctl unmount`，通常不需要 root |
| `always` | 按平台能力尝试，失败时回退 `sudo umount` |
| `never` | 不卸载 |

保留挂载可设置 `source.eject: "never"` 或临时加 `--no-eject`。启用 `--automount`
时，服务负责卸载自己创建的只读挂载，建议把 `source.eject` 设为 `never`。

---

## 7. 日志、声音与验收

日志、`status`、声音与通知的完整行为分别见
[`daily-use.md`](daily-use.md) 与 [`notifications.md`](notifications.md)。

完成安装后建议确认：

- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] `nasphotosync watch` 能上传照片并退出 0；
- [ ] 重复插入同一张卡不会重复上传；
- [ ] udev 模式下插卡会自动触发，`journalctl` 有本次日志；
- [ ] 普通 U 盘不上传、不响铃；
- [ ] 同步后卡片按配置卸载；
- [ ] 提示音或桌面通知符合预期；
- [ ] `nasphotosync status` 能看到 processed / present 状态。

---

## 下一步

- 日常使用与快速跳过：[`daily-use.md`](daily-use.md)
- 配置字段：[`configuration.md`](configuration.md)
- 账本、恢复与 `verify-card`：[`ledger-and-recovery.md`](ledger-and-recovery.md)
- 出问题：[`troubleshooting.md`](troubleshooting.md)

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
