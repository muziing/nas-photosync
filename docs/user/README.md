# NAS PhotoSync 用户文档

> 文档类型：用户文档入口
> 状态：当前
> 读者：使用 NAS PhotoSync 同步相机照片的用户
> 最后更新：2026-12-15

**简体中文** | [English](en/README.md)

NAS PhotoSync 把相机 SD 卡中的照片和 DCIM 内视频自动同步到 NAS。它会识别
插入的相机卡、跳过已经上传过的媒体，把新媒体上传到 NAS，并在 NAS 上维护
只追加账本，避免重复上传。

本页帮助你按自己的场景和任务找到对应文档。

> **语言**：中文是唯一事实来源，英文镜像见 [`en/README.md`](en/README.md)，
> 与中文文件逐篇对应。CLI 与安装脚本同样支持中英切换，见
> [`configuration.md`](configuration.md) 的 `language` 和
> [`commands.md`](commands.md) 的 `--lang`；日志固定英文。
> 语言规则见 [`../README.md`](../README.md) 第 9 节。

---

## 先选运行场景

| 你的环境 | 推荐方式 | 安装文档 |
|---|---|---|
| Linux 桌面，想插卡后自动同步 | udev 自动触发 | [`install-linux-desktop.md`](install-linux-desktop.md) |
| Linux 桌面，偶尔使用，不想装 systemd 服务 | 本地 `watch` 模式 | [`install-linux-desktop.md`](install-linux-desktop.md) |
| Linux 无头服务器 / NAS 主机 | udev + 系统级挂载 | [`install-linux-headless.md`](install-linux-headless.md) |
| Windows 桌面 | 本地 `watch` 模式（单次运行） | [`install-windows.md`](install-windows.md) |
| NAS 上 Docker + USB 读卡器 | 容器内 `watch --loop` | [`install-nas-docker.md`](install-nas-docker.md) |
| NAS 本机或已挂载共享目录 | `backend: local` | [`configuration.md`](configuration.md) |

这些场景的共同点是：照片最终都会上传到 NAS；区别在于**卡片如何挂载**、
**同步如何触发**、**声音和通知是否可用**以及**是否支持自动卸载**。

---

## 按任务查文档

| 我想…… | 看这里 |
|---|---|
| 准备 NAS 账号、SSH 密钥和 `known_hosts` | [`install-nas.md`](install-nas.md) |
| 在自己的平台上完成安装和第一次同步 | 上表中的平台文档 |
| 看懂配置文件里的每个字段 | [`configuration.md`](configuration.md) |
| 查询命令、参数和退出码 | [`commands.md`](commands.md) |
| 了解日常同步、快速跳过、日志和卸载 | [`daily-use.md`](daily-use.md) |
| 配置声音提示和桌面通知 | [`notifications.md`](notifications.md) |
| 理解账本、缓存、恢复、对账和定时维护 | [`ledger-and-recovery.md`](ledger-and-recovery.md) |
| 判断某张卡或某个 U 盘会不会被识别 | [`supported-cards.md`](supported-cards.md) |
| 核验一张卡是否可以安全格式化 | [`ledger-and-recovery.md`](ledger-and-recovery.md)（`verify-card`） |
| 安装/卸载 udev、systemd 或定时任务 | [`commands.md`](commands.md) 第 18 节、平台安装文档 |
| 升级或卸载程序 | 本页「安装、升级与卸载」 |
| 排查「插卡没反应」「连不上 NAS」等问题 | [`troubleshooting.md`](troubleshooting.md) |

---

## 安装、升级与卸载

推荐从 PyPI 安装：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync
```

> 0.5.1 首次发布后 PyPI 安装命令即可使用；源码安装始终可用。

升级与卸载（配置文件、本地缓存、NAS 账本和照片都不会被删除）：

```bash
uv tool upgrade nas-photosync
uv tool uninstall nas-photosync
# 或
pipx upgrade nas-photosync
pipx uninstall nas-photosync
```

如果安装过 udev/systemd 集成，卸载程序前先移除系统单元：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

源码运行使用 `git pull` + `uv sync`；容器镜像升级按
[`install-nas-docker.md`](install-nas-docker.md) 更换镜像 tag。

---

## 一次同步发生了什么

从用户视角，一次同步只有四步：

1. 插入相机 SD 卡（内置读卡器或任意 USB 读卡器）；
2. NAS PhotoSync 识别卡内容，筛选新照片；
3. 新照片上传到 NAS，并在 NAS 账本中登记；
4. 播放提示音、发送桌面通知，并按配置决定是否卸载 SD 卡。

内部流程（挂载点解析、快速跳过、本地缓存、账本写入）属于开发文档范围，
需要时从 [`../dev/README.md`](../dev/README.md) 进入。

---

## 当前限制

以下只说明当前版本的实际行为，不构成后续支持计划：

- **单卡**：当前版本不支持多卡队列或并发处理。已有任务运行时，新任务会跳过或报错；
- **不支持 PTP/MTP**：只支持以磁盘形式挂载的读卡器，不直接连接相机；
- **Windows 只支持 `watch`**：不提供自动触发、自动卸载和开机自启；
- **没有图形界面**：通过命令行、systemd 服务和桌面通知使用。

---

## 术语速查

| 术语 | 含义 |
|---|---|
| 相机卡 | 根目录有 `DCIM`、内部符合 DCF 结构、含 JPG/RAW 照片的存储卡 |
| 快速跳过 | 根据本地清单和账本元数据跳过已上传照片，避免重复读取整张卡 |
| 账本 | NAS 上的只追加记录，保存「哪些内容已经处理过」；这是唯一真相 |
| 本地缓存 | 本地 SQLite 数据库和卡片清单，可删除重建，不承担真相来源 |
| trusted / candidate | 快速跳过流程中「已信任、无需完整哈希」和「需要完整哈希」的照片 |
| 卸载 | 同步结束后按策略把 SD 卡从系统挂载点卸下 |

---

## 下一步

- 第一次使用：先读 [`install-nas.md`](install-nas.md)，再进入你的平台安装文档；
- 已经安装完成：直接看 [`daily-use.md`](daily-use.md) 和 [`configuration.md`](configuration.md)；
- 遇到问题：先看 [`troubleshooting.md`](troubleshooting.md)。
