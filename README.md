# NAS PhotoSync

[![CI](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/nas-photosync?logo=pypi&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![Python](https://img.shields.io/pypi/pyversions/nas-photosync?logo=python&logoColor=white)](https://pypi.org/project/nas-photosync/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg?logo=gnu&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-2F6FEB?logo=linux&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.md)
[![Docs](https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%20%7C%20English-0A7EA4?logo=readthedocs&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/README.md)

[English](https://github.com/muziing/nas-photosync/blob/master/README.en.md) | **简体中文**

> **状态：0.5.2 早期版本（已发布到 PyPI，2026-12-16）。** 可通过
> `uv tool install nas-photosync` 或 `pipx install nas-photosync` 安装；Linux 与
> Windows 已实机验证。配置字段和命令行在稳定版前仍可能变化，发布与升级步骤见
> [`docs/dev/release.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/release.md)。

**把相机 SD 卡里的照片和视频，安全、自动、不重复地同步到 NAS。**

NAS PhotoSync 在相机卡插入后识别卡内容、筛选新照片/视频、上传到 NAS，并在 NAS 上
维护一个只追加账本，避免重复上传。它不依赖特定读卡器型号，内置 SD 卡槽和任意
USB 读卡器都可以使用。

> **第一次使用？** 从 [`docs/user/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/README.md)
> 开始，按你的设备和场景选择安装文档即可。

---

## 功能特性

- **自动触发**：Linux 通过 udev 检测候选存储卷，程序内根据卡内容识别相机卡
- **本地 `watch` 模式**：不依赖 udev，启动后等待相机卡，同步一次后退出；
  适合 Linux 桌面和 Windows
- **内容识别**：用 SHA-256 精确识别照片/视频内容，避免重复上传
- **媒体格式**：JPG、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内
  MP4/MOV/M4V/MTS/M2TS 视频
- **快速跳过**：基于本地卡片清单和账本元数据跳过已上传照片，避免重复读取
  整张 SD 卡
- **只读核验**：`verify-card` 逐文件确认卡片是否已安全备份，回答“能否格式化”
- **NAS 只追加账本**：删除 NAS 照片不会导致下次插卡重传；需要时显式恢复
- **可重建缓存**：本地 SQLite 只是缓存，可随时从 NAS 账本重建
- **任意读卡器**：不依赖 USB 读卡器型号；内置 SD 卡槽与 USB 读卡器均可
- **本地缓存加速**：先把新照片复制到本地 SSD，再批量上传到 NAS
- **安全上传**：临时文件 + 上传后校验 + 不覆盖改名，避免中断损坏、内容损坏和
  同名覆盖；中断后可安全重试，不重复上传已完成照片
- **可选按月分目录**：`photos.layout: monthly` 把新照片放入 `YYYY-MM` 目录，
  避免单个文件夹文件过多；旧平铺文件不自动迁移
- **声音与通知**：桌面端播放提示音并发送系统通知；无桌面时回退蜂鸣器；
  可通过 `hooks.commands` 外部命令钩子接入无头通知推送或同步后集成
- **定时维护**：每日对账、每周全量哈希审计，与插卡同步通过本地锁串行化
- **PyPI 安装与系统集成**：`uv tool` / `pipx` 安装；
  `nasphotosync system` 安装 udev/systemd，无需仓库目录
- **原生 WebDAV 后端（可选 extra）**：NAS 只开放 WebDAV 时可直接通过
  HTTP/HTTPS 上传照片并同步账本，支持自签证书校验、流式大文件与冲突不覆盖；
  安装 `nas-photosync[webdav]` 启用
- **双语界面**：CLI 帮助、状态输出、桌面通知与安装脚本支持简体中文/英文，
  按系统语言自动选择；日志固定英文，便于跨语言排障

---

## 选择你的使用方式

| 你的环境 | 推荐方式 | 前置条件 | 安装文档 |
|---|---|---|---|
| Linux 桌面 | udev 自动触发，或手动 `watch` | systemd；udev 模式需登录并自动挂载 | [`docs/user/install-linux-desktop.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-desktop.md) |
| Linux 无头服务器 | udev + 系统级挂载 | `/etc/fstab` 或 systemd mount；无桌面会话 | [`docs/user/install-linux-headless.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-headless.md) |
| Windows 桌面 | 本地 `watch`，单次运行 | Python、uv、OpenSSH Client | [`docs/user/install-windows.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-windows.md) |
| NAS 上 Docker + USB | 容器内 `watch --loop` | Docker、NAS USB 自动挂载 | [`docs/user/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas-docker.md) |
| NAS 本机/已挂载共享 | `backend: local` | 可写照片与账本目录 | [`docs/user/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) |
| NAS 只开放 WebDAV、没有 SSH | `backend: webdav`（可选 extra） | 安装 `nas-photosync[webdav]`，配置 WebDAV 地址与密码文件 | [`docs/user/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) 第 4.3 节 |

使用 SSH/SFTP 时需要先准备 NAS 和 SSH；`backend: local` 只需要可写目录；
`backend: webdav` 只需安装可选 extra 并按第 4.3 节配置：
[`docs/user/install-nas.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.md)。

---

## 快速开始

从 PyPI 安装（推荐；使用 WebDAV 后端时安装 `'nas-photosync[webdav]'`）：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync

nasphotosync --version
nasphotosync config init   # 生成 v2 配置，默认 profile: client-sftp
nasphotosync doctor        # 配置与目标端预检
nasphotosync watch
```

需要 Python 3.12 或更高版本、[uv](https://docs.astral.sh/uv/) 或
[pipx](https://pipx.pypa.io/)，以及 OpenSSH Client（`ssh`、`sftp`、
`ssh-keygen`；仅 `backend: sftp` 需要）。`backend: webdav` 需要可选依赖
`httpx`（`nas-photosync[webdav]`）。

从源码运行（开发者）：

```bash
git clone https://github.com/muziing/nas-photosync.git
cd nas-photosync
uv sync                    # 启用 WebDAV 时：uv sync --extra webdav
uv run nasphotosync config init
uv run nasphotosync doctor
uv run nasphotosync watch
```

至少填写 NAS 地址、用户名、私钥和照片/账本目录：

```yaml
config_version: 2

destination:
  backend: sftp                     # sftp | local | webdav
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "192.168.1.10"
    port: 22
    username: "photos"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat                      # flat | monthly
```

然后插入相机卡：

```bash
# 只读诊断，不访问 NAS
nasphotosync inspect

# 等待一张卡，同步一次后退出
nasphotosync watch
```

NAS 上使用容器时，镜像可来自 GHCR 或离线导入：

```bash
cp docker/compose.example.yaml docker/compose.yaml
# 修改宿主路径与 UID/GID
docker compose -f docker/compose.yaml up -d
```

完整配置字段见 [`docs/user/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md)，
容器部署见 [`docs/user/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas-docker.md)。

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
| Windows：`watch`、内置/USB 读卡器 | ✅ 已实机验证（2026-12-11；2026-12-15 补充 Python 3.12/3.13/3.14） |
| Windows：Toast 不可用时气泡回退 | ✅ 已实机验证 |
| NAS Docker（fnOS） | ✅ 已实机验证（2026-12-14） |
| 原生 WebDAV 后端（fnOS） | ✅ 已实机验收（2026-12-16；少量条件性未覆盖见测试计划） |
| PyPI 发布 | ✅ 0.5.2 已发布（2026-12-16） |
| 真实 RAW-only 卡 | ⏳ 待实机验证（混合 JPG+NEF 已通过） |
| 纯 HEIF-only / 纯视频-only 卡 | ⏳ 待实机验证（合成样本已通过） |
| 多张相机卡同时插入 | ⏳ 待实机验证 |
| 多卡队列 | ❌ 当前版本未实现 |

表中状态只描述当前版本的实际能力，不代表后续计划。各能力的验收记录见
对应设计文档和 Windows 测试计划；后续方向见
[`docs/dev/roadmap.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md)。

---

## 当前限制

以下只说明当前版本的实际行为，不构成后续支持计划：

- **单卡**：不支持多卡队列或并发处理；已有任务运行时，新任务会跳过；
- **不支持 PTP/MTP**：只支持以磁盘形式挂载的读卡器；
- **Windows 只支持 `watch`**：不自动触发、不自动卸载、不开机自启；
- **没有图形界面**：通过命令行、systemd 和桌面通知使用；
- **从 PyPI 安装**：`uv tool install nas-photosync` 或
  `pipx install nas-photosync`；只有开发才需要源码目录；
- **WebDAV 为可选 extra**：需要 `nas-photosync[webdav]`，无远端 shell，
  `audit --hash --adopt` 与 `ledger import --from-nas` 不支持。

---

## 文档导航

### 📖 用户文档

| 文档 | 内容 |
|---|---|
| [`docs/user/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/README.md) | 用户入口、场景选择、术语速查 |
| [`docs/user/install-nas.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.md) | NAS、SSH 密钥与 `known_hosts` |
| [`docs/user/install-linux-desktop.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-desktop.md) | Linux 桌面安装与使用 |
| [`docs/user/install-linux-headless.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-headless.md) | Linux 无头安装与使用 |
| [`docs/user/install-windows.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-windows.md) | Windows 安装与使用 |
| [`docs/user/install-nas-docker.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas-docker.md) | NAS 上 Docker + USB 读卡器 |
| [`docs/user/configuration.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) | 配置字段参考 |
| [`docs/user/commands.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/commands.md) | 命令、参数与退出码 |
| [`docs/user/daily-use.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/daily-use.md) | 日常使用、快速跳过、日志、卸载 |
| [`docs/user/notifications.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/notifications.md) | 声音、桌面通知与无头推送 |
| [`docs/user/ledger-and-recovery.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/ledger-and-recovery.md) | 账本、缓存、恢复、定时维护 |
| [`docs/user/supported-cards.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.md) | 哪些卡会识别 / 会拒绝 |
| [`docs/user/troubleshooting.md`](https://github.com/muziing/nas-photosync/blob/master/docs/user/troubleshooting.md) | 故障排查与 FAQ |

### 🛠️ 开发文档

开发文档目前仅提供中文。

| 文档 | 内容 |
|---|---|
| [`docs/dev/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/README.md) | 开发入口、阅读顺序、文档维护约定 |
| [`docs/dev/development.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/development.md) | 开发环境、代码结构、扩展、测试、构建 |
| [`docs/dev/architecture.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/architecture.md) | 包结构与依赖方向 |
| [`docs/dev/roadmap.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md) | 当前进度、待完成事项与候选方向 |
| [`docs/dev/design/`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/) | 账本、快速跳过、卡识别、`watch`、通知、钩子设计 |
| [`docs/dev/test-plans/windows-test-plan.md`](https://github.com/muziing/nas-photosync/blob/master/docs/dev/test-plans/windows-test-plan.md) | Windows 实机验收 |
| [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) | 全局文档索引与单一事实来源 |

---

## 参与贡献

- 开发环境、测试门禁、代码风格和提交规范见 [`CONTRIBUTING.md`](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.md)；
- 安全问题和漏洞披露方式见 [`SECURITY.md`](https://github.com/muziing/nas-photosync/blob/master/SECURITY.md)；
- 提交前请确保没有把真实 NAS 地址、私钥、`known_hosts`、照片或账本数据带入仓库。

---

## 许可证

[![GPLv3 Logo](https://www.gnu.org/graphics/gplv3-127x51.png)](https://www.gnu.org/licenses/gpl-3.0.html)

本项目采用 **GNU General Public License v3.0 或更高版本**
（GPL-3.0-or-later）发布。完整条款见
[`LICENSE`](https://github.com/muziing/nas-photosync/blob/master/LICENSE)，许可证
说明见 <https://www.gnu.org/licenses/gpl-3.0.html>。
