# SnapSync

相机 SD 卡照片自动同步到 NAS 的工具。

SnapSync 在相机卡插入后识别卡内容、筛选新照片、上传到 NAS，并在 NAS 上维护
一个只追加账本，避免重复上传。它不依赖特定读卡器型号，内置 SD 卡槽和任意
USB 读卡器都可以使用。

---

## 功能特性

- **自动触发**：Linux 通过 udev 检测候选存储卷，程序内根据卡内容识别相机卡
- **本地 `watch` 模式**：不依赖 udev，启动后等待相机卡，同步一次后退出；
  适合 Linux 桌面和 Windows
- **内容识别**：用 SHA-256 精确识别照片内容，避免重复上传
- **快速跳过**：基于本地卡片清单和账本元数据跳过已上传照片，避免重复读取
  整张 SD 卡
- **NAS 只追加账本**：删除 NAS 照片不会导致下次插卡重传；需要时显式恢复
- **可重建缓存**：本地 SQLite 只是缓存，可随时从 NAS 账本重建
- **任意读卡器**：不依赖 USB 读卡器型号；内置 SD 卡槽与 USB 读卡器均可
- **本地缓存加速**：先把新照片复制到本地 SSD，再批量上传到 NAS
- **安全上传**：临时文件 + 改名，避免中断导致文件损坏；支持断点续传
- **声音与通知**：桌面端播放提示音并发送系统通知；无桌面时回退蜂鸣器
- **定时维护**：每日对账、每周全量哈希审计，与插卡同步通过本地锁串行化

---

## 选择你的使用方式

| 你的环境 | 推荐方式 | 前置条件 | 安装文档 |
|---|---|---|---|
| Linux 桌面 | udev 自动触发，或手动 `watch` | systemd；udev 模式需登录并自动挂载 | [`docs/user/install-linux-desktop.md`](docs/user/install-linux-desktop.md) |
| Linux 无头服务器 | udev + 系统级挂载 | `/etc/fstab` 或 systemd mount；无桌面会话 | [`docs/user/install-linux-headless.md`](docs/user/install-linux-headless.md) |
| Windows 桌面 | 本地 `watch`，单次运行 | Python、uv、OpenSSH Client | [`docs/user/install-windows.md`](docs/user/install-windows.md) |

三种方式都需要先准备 NAS 和 SSH：
[`docs/user/install-nas.md`](docs/user/install-nas.md)。

---

## 快速开始

当前版本从源码运行，需要：

- Python 3.14 或更高版本
- [uv](https://docs.astral.sh/uv/)
- OpenSSH Client（`ssh`、`sftp`、`ssh-keygen`）

```bash
cd /path/to/SnapSync
uv sync
uv run snapsync watch
```

首次运行会生成 `~/.config/snapsync/config.yaml`。至少填写 NAS 地址、用户名、
私钥和照片目录：

```yaml
nas:
  host: "192.168.1.10"
  port: 22
  username: "photos"
  key_path: "~/.ssh/id_ed25519"
  remote_path: "/volume1/Photos"
  known_hosts: "~/.ssh/known_hosts"

ledger:
  remote_path: "/volume1/.snapsync/ledger"
```

然后插入相机卡：

```bash
# 只读诊断，不访问 NAS
uv run snapsync inspect

# 等待一张卡，同步一次后退出
uv run snapsync watch
```

完整配置字段见 [`docs/user/configuration.md`](docs/user/configuration.md)。

---

## 工作流程

```text
插入相机卡 → 识别卡内容 → 扫描文件列表
           → 跳过已上传照片 → 新照片计算 SHA-256
           → 本地缓存（可选）→ 上传 NAS
           → 写账本 → 提示音/通知 → 按策略卸载
```

从用户视角只有三步：插卡、自动上传、听到提示音或看到通知。内部挂载点解析、
快速跳过、缓存和账本流程见开发文档。

---

## 平台与能力状态

| 能力 | 状态 |
|---|---|
| Linux 桌面：内置 / USB 读卡器 | ✅ 已实机验证 |
| Linux 桌面：udev 自动触发、声音与通知 | ✅ 已实机验证 |
| Linux 无头：udev + 系统级挂载 | ✅ 已实机验证 |
| Windows：`watch`、内置/USB 读卡器 | ✅ 已实机验证（2026-12-11） |
| Windows：Toast 不可用时气泡回退 | ✅ 已实机验证 |
| 真实 RAW-only 卡 | ⏳ 待实机验证（混合 JPG+NEF 已通过） |
| 多张相机卡同时插入 | ⏳ 待实机验证 |
| 多卡队列 | ⏳ 下一阶段，未实现 |

详细的验收记录、未实现清单和质量指标见
[`docs/dev/progress.md`](docs/dev/progress.md)。

---

## 当前限制

- **单卡**：不支持多卡队列或并发处理；已有任务运行时，新任务会跳过；
- **不支持 PTP/MTP**：只支持以磁盘形式挂载的读卡器；
- **Windows 只支持 `watch`**：不自动触发、不自动卸载、不开机自启；
- **没有图形界面**：通过命令行、systemd 和桌面通知使用；
- **没有独立安装包**：当前从源码运行，需要 Python 和 uv。

---

## 文档导航

### 用户文档

| 文档 | 内容 |
|---|---|
| [`docs/user/README.md`](docs/user/README.md) | 用户入口、场景选择、术语 |
| [`docs/user/install-nas.md`](docs/user/install-nas.md) | NAS、SSH 密钥与 `known_hosts` |
| [`docs/user/install-linux-desktop.md`](docs/user/install-linux-desktop.md) | Linux 桌面安装与使用 |
| [`docs/user/install-linux-headless.md`](docs/user/install-linux-headless.md) | Linux 无头安装与使用 |
| [`docs/user/install-windows.md`](docs/user/install-windows.md) | Windows 安装与使用 |
| [`docs/user/configuration.md`](docs/user/configuration.md) | 配置字段参考 |
| [`docs/user/commands.md`](docs/user/commands.md) | 命令、参数与退出码 |
| [`docs/user/daily-use.md`](docs/user/daily-use.md) | 日常使用、快速跳过、日志、卸载 |
| [`docs/user/notifications.md`](docs/user/notifications.md) | 声音与桌面通知 |
| [`docs/user/ledger-and-recovery.md`](docs/user/ledger-and-recovery.md) | 账本、缓存、恢复、定时维护 |
| [`docs/user/supported-cards.md`](docs/user/supported-cards.md) | 哪些卡会识别 / 会拒绝 |
| [`docs/user/troubleshooting.md`](docs/user/troubleshooting.md) | 故障排查与 FAQ |

### 开发文档

| 文档 | 内容 |
|---|---|
| [`docs/dev/README.md`](docs/dev/README.md) | 开发入口、阅读顺序、文档维护约定 |
| [`docs/dev/development.md`](docs/dev/development.md) | 开发环境、代码结构、扩展、测试、构建 |
| [`docs/dev/architecture.md`](docs/dev/architecture.md) | 包结构与依赖方向 |
| [`docs/dev/progress.md`](docs/dev/progress.md) | 进度、待验收与质量指标 |
| [`docs/dev/design/`](docs/dev/design/) | 账本、快速跳过、卡识别、`watch`、通知设计 |
| [`docs/dev/test-plans/windows-test-plan.md`](docs/dev/test-plans/windows-test-plan.md) | Windows 实机验收 |
| [`docs/README.md`](docs/README.md) | 全局文档索引与单一事实来源 |

---

## 许可证

本项目采用 **GNU General Public License v3.0 或更高版本**
（GPL-3.0-or-later）发布。完整条款见 [`LICENSE`](LICENSE)。
