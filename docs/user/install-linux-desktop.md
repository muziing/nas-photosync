# Linux 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Linux 桌面（systemd、udisks2）
> 最后更新：2027-01-01

本文说明 Linux 桌面上的两种运行方式：

- **本地 `watch` 模式**：不需要 root 和 udev，启动后等待一张卡，同步一次后退出；
- **udev 自动触发**：安装 udev 规则和 systemd 服务，插卡后自动同步。

两种方式可以共存：装了 udev 也可以随时临时运行 `nasphotosync watch`。

> 使用 SSH/SFTP 前先完成 [`install-nas.md`](install-nas.md)；使用 `backend: webdav` 见 [`configuration.md`](configuration.md) 第 4.3 节，不需要 SSH；使用已挂载目录时选 `backend: local`（见同一文档第 2.2 节）。安装、交互式配置与首次同步流程见 [`quickstart.md`](quickstart.md)；配置字段统一查 [`configuration.md`](configuration.md)。

---

## 1. 选择运行方式

| 需求 | `watch` | udev 自动触发 |
|---|---|---|
| 插卡后自动开始 | 否，需要先运行命令 | 是 |
| 安装时需要 root | 否 | 是 |
| 需要已登录桌面 | 否，但卡必须已挂载 | 是（由桌面自动挂载） |
| 适合场景 | 偶尔使用、临时同步、排查 | 日常固定使用 |

---

## 2. 桌面前置条件

- 使用 udev 自动触发时需要 systemd 与 udisks2（桌面用户登录后由 udisks2 自动挂载可移动介质）；
- 使用 `backend: sftp` 需要系统 OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）并完成 [`install-nas.md`](install-nas.md)；
- 使用 `backend: local` 执行 `ledger import --from-nas` 或 `audit --hash --adopt` 时需本机安装 `exiftool`（SFTP 所需工具在 NAS 侧，见 [`install-nas.md`](install-nas.md)）；
- 安装程序（Python 3.12+、[uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)）、交互式配置、预检与首次同步按 [`quickstart.md`](quickstart.md) 执行；配置字段见 [`configuration.md`](configuration.md)。

---

## 3. 方式一：本地 `watch`

偶发同步时直接运行 `nasphotosync watch`：启动时先扫描一次（启动前已插卡也会处理），等待一张卡并按 `source.watch.settle_sec` 确认挂载稳定，同步一次后退出；空闲等待不持有操作锁，普通 U 盘会被忽略。全部参数、行为要点与退出码见 [`commands.md`](commands.md) 第 3 节与第 12 节。

---

## 4. 方式二：udev 自动触发

安装 udev 规则与触发服务（以普通用户身份通过 `sudo` 运行）：

```bash
sudo "$(command -v nasphotosync)" system install-udev
```

`command -v` 用于取得当前用户的 `nasphotosync` 绝对路径，避免 `sudo` 的 `secure_path` 找不到 `~/.local/bin` 中的命令。可先预览将写入的内容：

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

重复安装是幂等的；目标内容变化时会先保留 `.bak.<时间戳>` 备份。源码目录也可使用 `sudo scripts/install-udev.sh`：它与 `system install-udev` 使用相同模板和占位符约定，但 `ExecStart` 指向项目 `.venv`，备份/幂等实现也可能不同；优先使用 `system install-udev`。卸载：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
```

默认（未启用 `--automount`）的 udev 服务要求卡已被系统挂载：

- 需要桌面用户已登录，由 udisks2 自动挂载可移动介质；未登录时服务等待约 10 秒后良性退出；
- 文件系统需为 exFAT、vfat/FAT 或 NTFS。

如果未登录也要同步，请改用 [`install-linux-headless.md`](install-linux-headless.md) 的 `--automount` 方案，或在桌面机额外启用 `--automount`（由服务只读挂载并在退出时卸载）。

当前 udev 规则是宽匹配：普通 U 盘也会触发服务，但程序识别为非相机卡后会静默退出，不上传、不响铃、不访问 NAS。

---

## 5. 同步后的卸载

卸载策略（`auto` / `always` / `never`）的跨平台行为见 [`daily-use.md`](daily-use.md) 第 5 节，字段取值见 [`configuration.md`](configuration.md) 第 5 节；`watch --no-eject` 可覆盖本次运行，保留挂载也可设 `source.eject: "never"`。桌面机启用 `--automount` 时，由服务只读挂载并在退出时卸载，建议把 `source.eject` 设为 `never`；详见 [`install-linux-headless.md`](install-linux-headless.md)。

---

## 6. udev 验证

安装后拔出读卡器等待 3 秒再重新插入，然后检查：

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u nas-photosync-trigger@* -f
```

- [ ] `system status` 显示 udev 规则与触发服务已安装；
- [ ] 插卡后 `journalctl` 有本次触发与同步日志；
- [ ] 普通 U 盘不访问 NAS、不响铃，静默退出；
- [ ] 同步后卡片按 `source.eject` 配置卸载。

日志、状态、声音与通知的完整行为分别见 [`daily-use.md`](daily-use.md) 与 [`notifications.md`](notifications.md)；首次同步与核验见 [`quickstart.md`](quickstart.md)；出问题见 [`troubleshooting.md`](troubleshooting.md)。

---

## 下一步

- 首次安装、交互式配置与首次同步：[`quickstart.md`](quickstart.md)
- 日常使用与快速跳过：[`daily-use.md`](daily-use.md)
- 配置字段：[`configuration.md`](configuration.md)
- 账本、恢复与 `verify-card`：[`ledger-and-recovery.md`](ledger-and-recovery.md)
- 出问题：[`troubleshooting.md`](troubleshooting.md)

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
