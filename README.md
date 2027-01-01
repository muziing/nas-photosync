# NAS PhotoSync

[![CI](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/muziing/nas-photosync/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/nas-photosync?logo=pypi&logoColor=white)](https://pypi.org/project/nas-photosync/) [![Python](https://img.shields.io/pypi/pyversions/nas-photosync?logo=python&logoColor=white)](https://pypi.org/project/nas-photosync/) [![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg?logo=gnu&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/LICENSE) [![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-2F6FEB?logo=linux&logoColor=white)](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.md) [![Docs](https://img.shields.io/badge/Docs-%E4%B8%AD%E6%96%87%20%7C%20English-0A7EA4?logo=readthedocs&logoColor=white)](https://nas-photosync.muzing.top/)

[English](https://github.com/muziing/nas-photosync/blob/master/README.en.md) | **简体中文**

**在线文档**：<https://nas-photosync.muzing.top/>（中文；英文版 <https://nas-photosync.muzing.top/en/>）

**插上相机 SD 卡，新照片和视频自动进入 NAS——永不重复上传，删掉的废片也不会再传回来。**

NAS PhotoSync 是一个面向有 NAS 的摄影爱好者的命令行同步工具：插卡后自动识别相机卡，找出还没备份过的照片/视频，校验并上传到 NAS，同时在 NAS 上记一笔「账本」。之后无论是重复插卡、换电脑，还是在 NAS 相册里删片，都不会引起重复上传。NAS 上不需要安装任何软件——有 SSH/SFTP、WebDAV 或一个可写的挂载目录就够了。

> **当前状态**：0.11.x 版本，已发布到 PyPI，Linux 桌面/无头、Windows 与 NAS（fnOS）Docker/WebDAV 均已实机验证；稳定版前配置和命令仍可能调整。进度与后续方向见 [路线图](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md)。

---

## 为什么用它

- **插卡即同步**：Linux 可装成 udev 自动触发，也可手动 `watch`；无头主机可加 `--automount` 自动只读挂载并在同步后卸载；读卡器插在 NAS 上时可用 Docker 容器常驻监听。内置 SD 卡槽和任意 USB 读卡器都支持；
- **永不重复上传**：按文件内容（SHA-256）识别身份，已处理过的内容直接跳过，重复插同一张卡不必重新读取整张卡；
- **删片不重传**：NAS 账本记住「哪些内容处理过」。在相册里删掉废片，下次插卡不会又传回来；想找回时显式执行 `restore`；
- **换机不丢状态**：账本保存在 NAS 上，本地缓存随时可重建；多台电脑往同一个 NAS 同步时共享「已处理」状态；
- **安全可靠**：源卡始终只读，不删不改不格式化；上传走临时文件 + 上传后校验 + 不覆盖，中断后可安全重试；`verify-card` 逐文件核验是否已备份，回答「这张卡能不能格式化」；
- **反馈省心**：完成后播放提示音、发送桌面通知，无头环境可用命令钩子接入手机推送；界面中英双语，按系统语言自动选择。

支持 JPG、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内的 MP4/MOV/M4V/MTS/M2TS 视频。普通 U 盘会被静默跳过，不会误触发同步。

---

## 适合谁

- 有 NAS（群晖、威联通、飞牛 fnOS、自建 Linux NAS 等），经常用相机拍照/拍视频，想告别「插卡 → 手动复制 → 担心漏传/重复」的重复劳动；
- 愿意照文档复制命令、修改简单配置，**不需要会写代码**；
- 照片上传后交给 Immich、PhotoPrism 或 NAS 自带相册扫描管理——本工具只负责把原始文件可靠地送到 NAS 目录。

**它不做**：相册浏览/AI 搜索、图形界面、相机或手机直连（PTP/MTP）、格式化或删除卡内容、通用文件备份。完整边界见 [项目定位](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/project-positioning.md)。

---

## 快速开始

需要 Python 3.12+ 和 [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)：

```bash
uv tool install nas-photosync        # 或 pipx install nas-photosync
nasphotosync config init --interactive  # 交互式填写必填项和时区
nasphotosync doctor                     # 预检配置与 NAS 连接
nasphotosync watch                      # 等待一张卡，同步一次后退出
```

`config init --interactive` 会按所选后端（SSH/SFTP、本地目录或 WebDAV）只问必填项，并做只读连通性检查；已有配置可原地编辑。NAS Docker 的 `/config` 只读，请在宿主机用 `--profile nas-docker` 生成模板；非交互环境也可用 `--profile client-local`、`--profile client-webdav`（WebDAV 需安装 `nas-photosync[webdav]`）等模板后手工填写。第一次同步前可先用 `nasphotosync inspect` 和 `nasphotosync preview` 预览，完全本地且不访问 NAS；`preview` 不修改清单/账本/outbox 等业务状态（缺失配置时可能生成默认配置骨架，并可能创建或更新本地操作锁、日志与缓存权限异常标记）。

完整的逐步安装、配置和首次同步流程见 [快速上手](https://github.com/muziing/nas-photosync/blob/master/docs/user/quickstart.md)；逐步安装命令请看下方场景表对应的安装文档，全部配置字段见 [配置参考](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md)。

---

## 选择你的场景

找到最接近你情况的一行，打开对应安装文档即可：

| 你的环境 | 使用方式 | 安装文档 |
|---|---|---|
| Linux 桌面，想插卡自动同步 | udev 自动触发（或手动 `watch`） | [Linux 桌面](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-desktop.md) |
| Linux 无头服务器/小主机 | udev + `--automount` 自动挂载/卸载（或系统级挂载） | [Linux 无头](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-linux-headless.md) |
| Windows 10/11 桌面 | 手动 `watch` | [Windows](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-windows.md) |
| 读卡器长期插在 NAS 上（NAS 支持 Docker） | 容器内 `watch --loop` | [NAS Docker](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas-docker.md) |
| 程序直接跑在 NAS 上，或 NAS 目录已挂载到本机 | `backend: local`，无需 SSH | [配置参考](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) |
| NAS 只开放 WebDAV，没有 SSH | `backend: webdav`（可选 extra） | [配置参考 §4.3](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) |

使用 SSH/SFTP 时，先准备 NAS 账号、目录和 SSH 密钥：[NAS 准备](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.md)。

---

## 当前限制

- 一次只处理一张卡，暂无多卡队列；
- 没有图形界面；Windows 只支持手动 `watch`，不自动触发、不自动卸载、不开机自启；
- 不支持 PTP/MTP，只支持以磁盘形式挂载的读卡器；
- macOS 未验证、不承诺支持；
- WebDAV 为可选 extra，无服务端哈希/fsync；哈希校验、账本导入与采纳由客户端流式下载完成（详见配置参考）；
- 拍摄时间偏移默认使用 EXIF `OffsetTime*`、GPS UTC 时钟差、同相机会话与配置默认时区；可安装可选 `nas-photosync[timezone]` 扩展启用基于 GPS 坐标的时区查询（未安装时仍可正常同步）；Docker 默认镜像保持基础安装，需要时可直接使用 GHCR 的 `-timezone` 变体（如 `:latest-timezone`）或用 `--build-arg WITH_TIMEZONE=1` 自行构建。

各项能力的实机验收记录与后续方向见 [路线图](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md)。

---

## 文档导航

完整文档已部署为在线站点：<https://nas-photosync.muzing.top/>（中文；英文入口 <https://nas-photosync.muzing.top/en/>）。仓库内文档仍是事实来源和 GitHub 浏览入口。

中文是事实来源；用户文档与开发文档的英文镜像与中文同目录、以 `.en.md` 结尾，本页英文版为 [README.en.md](https://github.com/muziing/nas-photosync/blob/master/README.en.md)。

### 📖 用户文档

| 我想…… | 看这里 |
|---|---|
| 第一次使用，快速完成安装、配置和首次同步 | [快速上手](https://github.com/muziing/nas-photosync/blob/master/docs/user/quickstart.md) |
| 第一次使用，按场景选安装方式 | [用户入口](https://github.com/muziing/nas-photosync/blob/master/docs/user/README.md) |
| 准备 NAS、SSH 密钥与目录 | [NAS 准备](https://github.com/muziing/nas-photosync/blob/master/docs/user/install-nas.md) |
| 查所有配置字段与默认值 | [配置参考](https://github.com/muziing/nas-photosync/blob/master/docs/user/configuration.md) |
| 查命令、参数与退出码 | [命令参考](https://github.com/muziing/nas-photosync/blob/master/docs/user/commands.md) |
| 了解日常同步、日志与卸载 | [日常使用](https://github.com/muziing/nas-photosync/blob/master/docs/user/daily-use.md) |
| 理解账本、恢复、`verify-card` 与定时维护 | [账本与恢复](https://github.com/muziing/nas-photosync/blob/master/docs/user/ledger-and-recovery.md) |
| 配置声音、通知或无头推送 | [声音与通知](https://github.com/muziing/nas-photosync/blob/master/docs/user/notifications.md) |
| 判断某张卡/U 盘会不会被识别 | [卡片识别](https://github.com/muziing/nas-photosync/blob/master/docs/user/supported-cards.md) |
| 遇到问题排查 | [故障排查](https://github.com/muziing/nas-photosync/blob/master/docs/user/troubleshooting.md) |

### 🛠️ 开发文档（中英双语）

从 [开发入口](https://github.com/muziing/nas-photosync/blob/master/docs/dev/README.md) 开始（英文：[Developer Documentation](https://github.com/muziing/nas-photosync/blob/master/docs/dev/README.en.md)）：[开发手册](https://github.com/muziing/nas-photosync/blob/master/docs/dev/development.md) 覆盖环境搭建、代码结构与测试门禁（从源码运行：`git clone` 后 `uv sync`，再 `uv run nasphotosync …`）；[架构](https://github.com/muziing/nas-photosync/blob/master/docs/dev/architecture.md) 说明包结构与依赖方向；[设计文档](https://github.com/muziing/nas-photosync/blob/master/docs/dev/design/) 解释账本、快速跳过、后端等「为什么」；进度见 [路线图](https://github.com/muziing/nas-photosync/blob/master/docs/dev/roadmap.md)。

---

## 参与贡献

- 开发环境、测试门禁、代码风格和提交规范见 [`CONTRIBUTING.md`](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.md)（[English](https://github.com/muziing/nas-photosync/blob/master/CONTRIBUTING.en.md)）；
- 安全问题和漏洞披露方式见 [`SECURITY.md`](https://github.com/muziing/nas-photosync/blob/master/SECURITY.md)（[English](https://github.com/muziing/nas-photosync/blob/master/SECURITY.en.md)）；
- 提交前请确保没有把真实 NAS 地址、私钥、`known_hosts`、照片或账本数据带入仓库。

---

## 许可证

[![GPLv3 Logo](https://www.gnu.org/graphics/gplv3-127x51.png)](https://www.gnu.org/licenses/gpl-3.0.html)

本项目采用 **GNU General Public License v3.0 或更高版本**（GPL-3.0-or-later）发布。完整条款见 [`LICENSE`](https://github.com/muziing/nas-photosync/blob/master/LICENSE)，许可证说明见 <https://www.gnu.org/licenses/gpl-3.0.html>。
