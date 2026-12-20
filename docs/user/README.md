# NAS PhotoSync 用户文档

> 文档类型：用户文档入口
> 状态：当前
> 读者：使用 NAS PhotoSync 同步相机照片的用户
> 最后更新：2026-12-20

---

## NAS PhotoSync 是什么？

**插上相机 SD 卡，它会自动找出还没备份的照片和视频，安全地传到你的 NAS。**
再次插同一张卡不会重复上传；在 NAS 相册里删掉的照片，下次插卡也不会又被传回来。

它适合：

- 有 NAS（群晖、威联通、飞牛 fnOS、自建 Linux NAS 等），经常用相机拍照/拍视频；
- 想减少“插卡 → 打开文件夹 → 手动复制 → 担心漏传/重复”的重复劳动；
- 愿意按文档复制命令和修改简单配置，但**不需要会写代码**；
- 希望照片既进入 NAS 目录，也交给 Immich、PhotoPrism 或 NAS 自带相册扫描。

它不负责：

- 不帮你修图、管理相册、AI 搜索或做人脸识别；
- 不连接相机或手机直接取照片（不支持 PTP/MTP，只使用读卡器/存储卡）；
- 不格式化、不删除、不修改你的相机卡。

> **第一次使用不用担心操作复杂**：平台安装文档会给出可以逐条复制的命令；先用
> 只读诊断确认软件能识别你的卡，再开始第一次同步。

---

## 先了解它的特点

| 你关心的问题 | NAS PhotoSync 的做法 |
|---|---|
| 同一批照片会不会重复上传？ | 按文件内容（SHA-256）判断，已经处理过的内容直接跳过 |
| 在 NAS 相册里删掉废片，下次插卡会回来吗？ | 不会。NAS 上的“账本”记住了处理过的内容，需要时可显式恢复 |
| 换了电脑或重装系统，怎么知道哪些传过？ | 状态保存在 NAS 账本里，本地缓存丢了可重建 |
| 上传一半断开会不会损坏或覆盖？ | 先写临时文件、上传后校验、目标文件不覆盖；可安全重试 |
| 相机卡里的照片会被改坏吗？ | 不会。源卡始终只读，不写入、不改名、不删除、不格式化 |
| 会不会误把普通 U 盘当相机卡？ | 会按卡内目录和内容识别；普通 U 盘会静默跳过，不访问 NAS |
| 支持哪些照片/视频？ | JPG、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内 MP4/MOV/M4V/MTS/M2TS |
| 支持哪些电脑/系统？ | Linux 桌面、Linux 无头服务器、Windows 桌面、NAS 上的 Docker |

---

## 第一步：根据设备选择安装方式

不需要先理解所有命令，只要找到最接近你情况的一行，然后打开对应的安装文档。

| 你的情况 | 推荐方式 | 为什么 | 先看这篇 |
|---|---|---|---|
| 日常用 **Linux 电脑**（Ubuntu、Debian 等），想插卡就自动同步 | udev 自动触发 | 插上卡后系统自动开始，最适合日常使用 | [`install-linux-desktop.md`](install-linux-desktop.md) |
| 用 Linux 电脑但只是偶尔同步 | 本地 `watch` 模式 | 手动运行一次，等待插卡后同步并退出，不需要常驻服务 | [`install-linux-desktop.md`](install-linux-desktop.md) |
| 日常用 **Windows 10/11** | 本地 `watch` 模式 | 每次运行处理一张卡；手动运行或用任务计划定时重复单次 `watch` | [`install-windows.md`](install-windows.md) |
| 读卡器长期插在 **NAS** 上，NAS 支持 Docker（如飞牛 fnOS） | 容器内 `watch --loop` | 容器持续监听挂载进来的卡目录，适合 NAS USB 场景 | [`install-nas-docker.md`](install-nas-docker.md) |
| 有一台常开的 **Linux 无头服务器/小主机** | udev + `--automount` 自动挂载/卸载 | 无需桌面会话，自动只读挂载新卡并在同步后卸载 | [`install-linux-headless.md`](install-linux-headless.md) |
| 程序直接跑在 NAS 上，或目录已经挂载成本地文件夹，**不想用 SSH** | `backend: local` | 直接读写本地/挂载目录，不需要远程登录 | [`configuration.md`](configuration.md) |
| NAS 不支持或**不希望开启 SSH/SFTP** | `backend: webdav`（可选 extra） | 通过 HTTP/HTTPS 原生 WebDAV 上传与同步账本，覆盖绝大多数 NAS；无服务端哈希与远端命令能力；也可改为 OS 挂载 + `local` | [`configuration.md`](configuration.md) 第 4.3 节 |

**还不知道选哪个？**

- 只有一台常用电脑：Linux 选桌面安装，Windows 选 Windows 安装；
- 想让 NAS 自己读卡：读卡器能插在 NAS 上且支持 Docker，选 NAS Docker；否则在常用电脑上运行；
- 不想配置 SSH：优先按 `configuration.md` 第 4.3 节使用 `backend: webdav`；如果系统已经挂载 NAS 目录，也可以使用 `backend: local`。原生 SMB/FTP 后端不提供。

> 无论哪种方式，如果使用 SSH/SFTP，都需要先准备 NAS 账号、目录和 SSH 密钥，见
> [`install-nas.md`](install-nas.md)。使用本地目录（`backend: local`）可跳过 SSH，
> 但仍需要可写的照片目录和账本目录。

---

## 第二步：安装、初始化并验证

### 安装程序

推荐从 PyPI 安装（在终端里执行，复制一条即可）：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync
```

需要 Python 3.12 或更高版本，以及 [uv](https://docs.astral.sh/uv/) 或
[pipx](https://pipx.pypa.io/)；Linux udev/systemd 需要 systemd；使用 SFTP
后端时需要系统 OpenSSH Client。使用 `backend: webdav` 时请安装可选依赖
`nas-photosync[webdav]`（例如 `uv tool install 'nas-photosync[webdav]'`），
并准备 WebDAV 用户名、单行密码文件与证书配置，详见
[`configuration.md`](configuration.md) 第 4.3 节。具体准备步骤以平台安装文档为准。

### 生成配置并预检

```bash
nasphotosync --version
nasphotosync config init                        # SSH/SFTP 默认模板
nasphotosync config init --profile client-local # 本地目录或已挂载共享
nasphotosync config init --profile client-webdav # WebDAV 模板（使用该后端需 webdav extra）
nasphotosync config init --profile nas-docker   # NAS 容器模板
nasphotosync doctor
```

按需选择一种模板（已存在配置时需加 `--force` 才允许写入；会保留未被模板覆盖的旧字段）。首次运行时按平台安装
文档和 `configuration.md` 修改配置，通常只需要填：

- NAS 地址或本地挂载路径；
- 登录用户名和 SSH 私钥（使用 `backend: sftp` 时），或 WebDAV URL、用户名、
  密码文件与证书配置（使用 `backend: webdav` 时）；
- 照片保存目录和账本目录。

### 先做安全验证，再开始第一次同步

```bash
# 只读检查相机卡是否会被识别，不访问 NAS、不上传、不写数据库
nasphotosync inspect

# 完全本地预览目标文件名与候选统计，不访问 NAS、不上传、不写业务状态
nasphotosync preview

# 正式等待一张卡并同步一次
nasphotosync watch
```

第一次成功后，可以再运行 `nasphotosync verify-card` 核对卡内文件是否都已安全
备份，确认无误后你再自行决定是否格式化卡片。

---

## 安装、升级与卸载

升级与卸载不会删除你的照片、NAS 账本、本地缓存或配置文件：

```bash
# 升级
uv tool upgrade nas-photosync
# 或
pipx upgrade nas-photosync

# 卸载
uv tool uninstall nas-photosync
# 或
pipx uninstall nas-photosync
```

如果安装过 udev/systemd 系统集成，卸载程序前先移除系统单元：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

源码运行使用 `git pull` + `uv sync`（启用 WebDAV 时用 `uv sync --extra webdav`）；
容器镜像升级按 [`install-nas-docker.md`](install-nas-docker.md) 更换镜像标签。

---

## 一次同步会发生什么

从用户视角只有四步：

1. 插入相机 SD 卡（内置卡槽或任意 USB 读卡器）；
2. NAS PhotoSync 识别相机卡，找出还没处理过的新照片/视频；
3. 校验并上传到 NAS，在 NAS 账本中登记；
4. 播放提示音、发送桌面通知，并按配置决定是否卸载 SD 卡。

在默认缓存流程下，每张候选照片只从卡上完整读取一次（`transfer.strategy: direct`
直传模式会先哈希再读取上传）；本地缓存只是加速和索引，真正决定“哪些内容处理过”
的是 NAS 上的账本。

> **想了解内部原理？** 详细实现与设计文档面向开发者，见
> [`../dev/README.md`](../dev/README.md)。

---

## 常见需求看哪篇

| 我想…… | 看这里 |
|---|---|
| 第一次使用，准备 NAS、目录和 SSH 密钥 | [`install-nas.md`](install-nas.md) |
| 在我的 Linux / Windows / NAS Docker 上安装 | 上方「第一步」中的平台文档 |
| 查看所有配置字段、默认值和修改示例 | [`configuration.md`](configuration.md) |
| 查询命令、参数和退出码 | [`commands.md`](commands.md) |
| 了解日常同步、日志、并发和卸载 | [`daily-use.md`](daily-use.md) |
| 配置声音、桌面通知或手机无头推送 | [`notifications.md`](notifications.md) |
| 判断某张卡或 U 盘会不会被识别 | [`supported-cards.md`](supported-cards.md) |
| 核验卡片是否已安全备份、能否格式化 | [`ledger-and-recovery.md`](ledger-and-recovery.md)（`verify-card`） |
| 在无 NAS/离线环境下预览目标路径和候选 | [`commands.md`](commands.md)（`preview`） |
| 理解账本、缓存、恢复、对账和定时维护 | [`ledger-and-recovery.md`](ledger-and-recovery.md) |
| 安装/卸载 udev、systemd 或定时任务 | [`commands.md`](commands.md)「system」章节、平台安装文档 |
| 升级或卸载程序 | 本页「安装、升级与卸载」 |
| 遇到「插卡没反应」「连不上 NAS」等问题 | [`troubleshooting.md`](troubleshooting.md) |

---

## 当前限制（先知道）

以下只说明当前版本的实际行为，不构成后续支持计划：

- **一次只处理一张卡**：不支持多卡队列或并发处理；已有任务运行时，新任务会跳过；
- **不支持 PTP/MTP**：只支持以磁盘形式挂载的读卡器，不直接连接相机或手机；
- **Windows 只支持 `watch`**：不提供自动触发、自动卸载和开机自启；
- **原生 WebDAV 为可选 extra**：无服务端哈希与远端命令能力；哈希校验、
  `ledger import --from-nas` 与 `audit --hash --adopt` 由客户端流式下载文件完成，
  需要足够容纳最大单文件的本地临时磁盘空间；
- **没有图形界面**：通过终端命令、systemd 服务和桌面通知使用；
- **macOS 未验证/不承诺**：目前只验证 Linux 和 Windows；macOS 可保留可移植性但不在支持范围；
- **特殊卡片验收**：真实 RAW-only、纯 HEIF-only、纯视频-only 卡和多卡同时插入仍在补实机验收；混合卡上的 RAW/HEIF/视频已验证。

---

## 术语用大白话

| 术语 | 意思 |
|---|---|
| NAS | 接在网络上、24 小时可访问的存储设备或私有云（群晖、威联通、fnOS、Linux 主机等） |
| 相机卡 / SD 卡 | 相机里用于存照片的存储卡，根目录通常有 `DCIM` 文件夹 |
| 读卡器 | 把 SD 卡接到电脑或 NAS 上的设备；内置卡槽也算 |
| 终端 / 命令行 | 输入文字命令的黑框窗口；安装文档里的命令可以复制粘贴执行 |
| SSH | 通过网络登录另一台电脑（这里是 NAS）的方式；`backend: local` 不需要 |
| WebDAV | 基于 HTTP/HTTPS 的文件访问协议；NAS 只开放 WebDAV 时可用原生 `backend: webdav`（需安装可选 extra） |
| 账本 | NAS 上记录“哪些照片内容已经处理过”的只追加文件，是判断去重的唯一依据 |
| 本地缓存 | 自己电脑上的临时数据库和卡片清单，可删除重建，不影响 NAS 上的照片和账本 |
| 快速跳过 | 根据本地清单和账本信息跳过已上传照片，避免每次都重新读取整张卡 |
| `watch` | “等待相机卡”的命令：启动后等一张卡出现，同步完成后退出（加 `--loop` 则继续等待下一张卡） |
| udev / systemd | Linux 的系统服务机制，用来实现插卡自动触发和定时维护；按文档安装即可 |
| Docker | 容器运行方式；适合在 NAS 上长期运行，不需要在 NAS 上直接安装 Python |
| `verify-card` | 只读核验命令：逐文件确认卡片内容是否已安全备份 |
| `preview` | 完全离线的本地预览命令：扫描、分类并预览目标路径，不访问 NAS、不写业务状态（仅可能创建或更新本地操作锁与日志） |

---

## 语言与文档说明

- 中文是事实来源，英文镜像与中文同目录、以 `.en.md` 结尾（如 `README.en.md`），文件名与中文逐篇对应；文档站点会自动提供语言切换；
- CLI 帮助、配置状态、桌面通知和安装脚本支持简体中文/英文，可通过 `language`
  配置或 `--lang` 切换；
- 程序日志主体以英文为主，便于跨语言排障和检索；少数组件/后端错误细节可能保留中文或原文。

---

## 下一步

1. **第一次使用**：使用 SSH/SFTP 时先读 [`install-nas.md`](install-nas.md)，再按上方表格进入你的平台安装文档；使用 Docker 或 `backend: local` 可直接进入对应文档；使用 `backend: webdav` 时先按 [`configuration.md`](configuration.md) 第 4.3 节安装 extra 并配置；
2. **刚安装完成**：直接看 [`daily-use.md`](daily-use.md) 和 [`configuration.md`](configuration.md)；
3. **想确认卡片能否格式化**：看 [`ledger-and-recovery.md`](ledger-and-recovery.md) 的 `verify-card`；
4. **遇到问题**：先看 [`troubleshooting.md`](troubleshooting.md)，或回到平台安装文档核对步骤。
