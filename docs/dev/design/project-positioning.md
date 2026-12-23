# 项目定位与范围

> 文档类型：项目定位 / 范围说明
> 状态：当前
> 最后更新：2026-12-23
> 读者：维护者、贡献者、评估是否使用本项目的开发者
>
> 相关文档：
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档总索引，GitHub 仓库文件）、
> [`../roadmap.md`](../roadmap.md)（路线图与优先级）、
> [`platform-support.md`](platform-support.md)（平台支持矩阵）、
> [`media-support.md`](media-support.md)（照片、HEIF、视频范围）、
> [`command-hooks-design.md`](command-hooks-design.md)（外部命令钩子）

---

## 1. 一句话定位

**NAS PhotoSync 是一个 headless-first 的相机卡摄取工具：把卡上的照片和视频按内容哈希登记到 NAS 上的只追加账本，保证重复插卡不重传、删片不重传、换机或丢缓存可重建。**

它不是更快的拷卡工具，也不是相册或备份软件。拷卡、校验和目录组织只是入口；真正独特的是“同一内容只处理一次”的长期状态。

---

## 2. 要解决的问题

相机卡会反复插入不同电脑，照片和视频会重复出现。常见工具能完成“复制”，但下面这些问题通常没有答案：同一张照片已经上传过，再次插卡时如何不重复上传？在 NAS 相册里删掉废片后，下次插卡为什么不会又传回来？本地 SQLite 损坏、删除或换一台电脑后，如何知道哪些内容已经处理过？多台电脑都往同一个 NAS 同步时，如何共享“已处理”状态？NAS 上不想安装 Python、Docker、agent，只有 SSH、WebDAV 或一个挂载目录，能否工作？相机卡在同步过程中被拔出、文件变化或目标文件重名时，如何不丢数据、不覆盖？

NAS PhotoSync 用“内容哈希 + NAS 只追加账本”回答这些问题。

---

## 3. 目标用户与非目标用户

目标用户：有 NAS（SSH、原生 WebDAV，或 SMB/WebDAV/NFS 挂载）的摄影爱好者、半专业用户；使用 Linux 无头服务器、Linux 桌面或 Windows 桌面；接受 CLI/YAML，不需要图形界面；在意“不重复上传、删片不重传、换机不丢状态”，而不只是“把卡拷空”；一次处理一张卡，不需要多卡并发队列。

非目标用户：需要桌面 GUI、相册浏览、分享、AI 搜索、人脸识别的用户；需要手机备份、PTP/MTP 直连相机、通用文件同步的用户；需要专业 DIT 交接、MHL/ASC MHL、PDF 报告的用户；需要多目标/第二份副本/云备份的用户；macOS 用户（当前没有实机验证，不承诺支持）。

---

## 4. 核心不变量

这些是产品语义，不应因为新增功能而改变：

1. **内容哈希是身份**：照片/视频的身份是 SHA-256，不是文件名、路径或拍摄时间。
2. **NAS 账本是唯一真相**：本地 SQLite、卡片清单都只是缓存，可删除、可重建。
3. **只追加**：账本事件不删除、不改写；状态由事件推导。
4. **删片不重传**：NAS 上的文件被删除后，账本仍保留“已处理”事实；需要重传必须显式执行 `restore`。
5. **多机共享**：每台机器只写自己的 `ledger/<host_id>/`，读取时合并所有主机目录。
6. **NAS 零 agent**：NAS 只需要 SSH、可访问的 WebDAV 服务或一个可写挂载目录，不要求安装 Python、Docker 或本项目的服务。
7. **源卡只读**：不删除、不改名、不写入、不格式化相机卡。
8. **失败不记账本**：上传/校验失败时不得追加 `uploaded` 事件，避免“账本说有、NAS 上没有”。

---

## 5. 与替代方案的关系

| 类别 | 代表 | 与本项目的关系 |
|---|---|---|
| 验证拷卡/卸载 | dropbay、piclift、SD Offload、Bitmatch、ingesto、offloadmaster、RPD | 解决“把卡安全复制到某处”；本项目解决“复制之后如何长期不重复” |
| 自托管相册 | Immich、PhotoPrism、Synology Photos、fnOS 相册 | 下游展示/管理；本项目只负责把原始文件送到 NAS 目录 |
| 通用备份 | restic、borg、Kopia、rsync/rclone | 备份/快照/仓库；本项目不做仓库格式和保留策略 |
| NAS 厂商内置 | Synology USB Copy、UGREEN/飞牛 USB 导入 | 零安装但平台锁定、去重弱、无账本；可作为 NAS USB 场景的替代 |
| DIY 脚本 | udev + exiftool + rsync | 少量脚本可跑；本项目把“校验、账本、恢复、审计、多机”做成产品 |

竞品借鉴原则：借工程细节（no-overwrite、fsync、read-back、journal、目录预览、模板、通知），不借产品边界（GUI、MHL/PDF、多目标、相册、PTP/MTP、格式化）；不正面竞争“拷卡速度/多盘/DIT”；把账本、删片不重传、多机、缓存重建放在第一屏。详细竞品快照已移到本地归档，不作为当前实现依据。

---

## 6. 范围内

| 能力 | 说明 |
|---|---|
| 相机卡识别 | 基于 DCIM/DCF/媒体文件/EXIF，不依赖读卡器型号 |
| 照片 | JPG/JPEG/JPE + 常见 RAW；HEIF/HEIC/HIF 采用传输级支持 |
| 视频 | DCIM 内 MP4/MOV/M4V/MTS/M2TS；不做专业电影格式 |
| 哈希与去重 | SHA-256；快速跳过；强制全量哈希 |
| NAS 账本 | 只追加段、outbox、adopt/reconcile/audit/restore/ignore/rebuild |
| 上传 | SSH/SFTP、本地目录与原生 WebDAV（可选 extra）；原子写入、上传后校验 |
| 目录组织 | 平铺与按月份目录；布局只影响新上传，混存受支持 |
| 反馈 | 桌面通知、声音、蜂鸣器回退；外部命令钩子支持无头推送与同步后集成 |
| 卸载 | Linux 自动卸载（无头可用 automount 由服务只读挂载并在退出时卸载）；Windows 手动弹出 |
| 分发 | PyPI 主分发；Docker 可选；源码供开发 |

---

## 7. 非目标

### 7.1 已确认不做

| 项目 | 说明 |
|---|---|
| 相册/浏览/分享/搜索/AI/人脸/标签 | 交给 Immich、PhotoPrism、Synology Photos 等 |
| GUI（桌面/Web/tray） | CLI + systemd/udev + 通知 |
| PTP/MTP | 只支持块设备/读卡器；不做相机或手机直连 |
| 格式化/擦卡/删卡 | 源卡只读；需要时由用户自己操作 |
| 多目标/第二份副本/云备份 | NAS 自己负责备份；多目标交给专用拷卡工具 |
| 手机备份/通用文件同步/多用户 | 不是本工具的职责 |
| MHL/ASC MHL/PDF 报告 | 专业交接标准；个人账本不需要 |
| 专业视频格式（MXF/CRM/ProRes RAW 等） | 只支持常见消费级格式 |
| Windows 自动卸载 | 手动弹出即可 |
| Immich/PhotoPrism 直接上传 | 只上传到 NAS 目录；相册应用自己扫描 |
| 原生 SMB/FTP 后端 | NAS 不支持或不想开启 SSH 时使用 WebDAV；SMB/NFS 使用操作系统挂载 + local |
| 存量目录布局迁移/重排 | 目录布局是上传时的路径策略，只影响新上传；flat 与 monthly 混存受支持 |

### 7.2 暂缓/待定

多卡队列：当前单卡，候选约束见 [`../roadmap.md`](../roadmap.md)。macOS 支持：不承诺，不做功能实现和测试，保留可移植性。`rclone` backend：候选，不想挂载时覆盖 SMB/WebDAV/S3。完整候选与优先级以路线图为准。

---

## 8. 相册集成边界

**本工具只把原始文件上传到 NAS 目录，不直接调用 Immich/PhotoPrism 的上传 API。** NAS 目录是唯一真相；相册应用是下游视图。

推荐方式：

- Immich：把 NAS 照片目录配置为 External Library，只读索引，不复制文件；需要给容器挂载 NAS 目录并确保权限可读；NAS 上的自动文件监听通常不可靠，使用定时扫描。External library 不做哈希去重，但文件已经由本工具按 SHA-256 去重。不要同时用 upload library 和 external library 指向同一批文件，否则可能出现重复。
- PhotoPrism：把 NAS 照片目录作为 originals/index，运行索引；不复制文件，NAS 仍是真相；需要确认目录权限与 sidecar 行为。
- Synology Photos / fnOS 相册：指向同一个 NAS 目录，让它们自己扫描。

替代方式与代价：import folder + CLI 会复制/移动到相册托管库，需要额外存储，并可能引入删除语义冲突；直接上传 API 会带来存储重复、删除语义冲突、API 耦合、密钥/权限分发和产品边界扩张。如果用户就是要“插卡直接进 Immich”，推荐专门工具或用户自己的脚本，而不是扩展本项目。

需要同步后自动触发扫描/上传时，使用通用 `hooks.commands`，而不是内置相册适配。钩子只在订阅事件结束后执行，通过 stdin JSON 和环境变量传递结构化结果，默认不走 shell，有超时，失败只记录日志，不改变同步结果和退出码；API Key 等敏感值由用户脚本自己管理。事件与载荷契约见 [`command-hooks-design.md`](command-hooks-design.md)。

---

## 9. 边界决策摘要

| 边界 | 决策 |
|---|---|
| 源设备 | 相机卡（DCIM/DCF），拒绝普通 U 盘 |
| 目的地 | 单个 NAS 根目录；SSH/SFTP、原生 WebDAV 或本地挂载 |
| 目标协议 | 原生支持 SFTP、WebDAV；原生 SMB/FTP 不做 |
| 状态真相 | NAS 账本；本地缓存可重建 |
| 卡写操作 | 只读，不删/不改/不格式化 |
| UI | CLI + systemd/udev + 通知 |
| 平台 | Linux（无头/桌面）+ Windows；macOS 未测试/不承诺 |
| 触发 | Linux udev；Linux/Windows watch（单次或 loop） |
| 并发 | 单卡；多卡队列暂缓 |
| 媒体 | JPG/RAW/HEIF + DCIM 内常见视频；专业格式不做 |
| 目录布局 | flat 默认；monthly 可选；只影响新上传，混存合法，不提供存量迁移 |
| 上传后校验 | 已实现，模式可配置 |
| 分发 | PyPI 主分发；Docker 可选 |
| 机器可读输出 | 保留 JSON（不是 MHL/PDF） |
| 相册集成 | 不直接上传；external library/index + 外部命令钩子 |

---

## 10. 定位自检

新增功能前先问：

1. 它是否强化“内容哈希 + 账本 + 删片不重传 + 多机/缓存重建”？
2. 它是否让 NAS 端多装东西、让源卡被写入、或让账本不再是唯一真相？
3. 它是否把项目拖进相册、GUI、专业 DIT、通用备份或多目标赛道？
4. 它能否用 JSON/CSV/命令 hook 交给外部工具，而不是进核心？
5. 它是否可以在没有 GUI、没有 macOS、没有多卡队列的前提下独立交付？

如果答案主要是“不”，就不应该进入核心范围。
