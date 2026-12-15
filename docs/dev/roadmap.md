# 路线图与优先级

> 文档类型：路线图
> 状态：当前（方向性说明，不代表版本承诺）
> 最后更新：2026-12-15
> 读者：维护者、贡献者、需要判断下一步做什么的用户
>
> 相关文档：
> [`design/project-positioning.md`](design/project-positioning.md)（定位与非目标）、
> [`design/platform-support.md`](design/platform-support.md)（平台矩阵）、
> [`design/media-support.md`](design/media-support.md)（HEIF/视频范围）、
> [`design/library-integration.md`](design/library-integration.md)（相册集成）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)
> （PyPI 分发）、[`release.md`](release.md)（发布操作）

---

## 1. 当前状态

当前开发版本为 0.5.1；代码、文档和发布 workflow 已准备，首次 PyPI 发布步骤见
[`release.md`](release.md)。

已实现并可用：

- **同步核心**：相机卡识别、SHA-256 去重、NAS 只追加账本、删除不重传、
  快速跳过（L0/L1/L2）、滚动校验、缓存可重建；
- **媒体**：JPG、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内
  MP4/MOV/M4V/MTS/M2TS 视频；HEIF 内嵌 EXIF 与 MP4 `mvhd` 时间；
- **上传安全**：本地 SSD staging、内联哈希、临时文件 + 不覆盖改名、
  上传后校验、`.temp`/批次 journal、中断重试、源卡变化检测；
- **目录布局**：`flat` 与 `monthly`，账本记录相对路径；
- **平台**：Linux udev/systemd 自动触发、Linux/Windows 单次 `watch`、
  `watch --loop` 常驻、桌面声音/通知/蜂鸣器降级、Linux 自动卸载；
  Windows 3.12/3.13/3.14 已完成实机补充测试（2026-12-15）；
- **可运维性**：`status`、`inspect`、`verify-card`、`ledger pull/import/export`、
  `rebuild`、`reconcile`、`audit`（含媒体/时间/大小过滤）、`restore`、`ignore`、
  `config init/migrate`、`doctor`；
- **分发**：PyPI wheel/sdist 与发布 workflow（首次发布后 `uv tool`/`pipx`
  可用）、`nasphotosync system` udev/systemd 安装命令、Docker 镜像与 GHCR
  workflow、离线导入；
- **机器可读输出**：`sync --json`、`status --json`、`verify-card --json`；
- **双语**：CLI/通知/安装脚本中英双语，日志固定英文。

历史验收记录：

- Linux 识别、udev、U 盘、卸载：[`design/card-detection-design.md`](design/card-detection-design.md)；
- Windows 回归：[`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md)；
- NAS Docker：[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)；
- `verify-card`：[`design/verify-card-design.md`](design/verify-card-design.md)。

---

## 2. 优先级

### P0：可信拷贝的底线

当前没有未完成的 P0 项。目标文件不覆盖、上传后校验、rename 前 fsync、
大文件超时、`.temp`/中断恢复、月度目录六项已实现，见
[`design/upload-safety-design.md`](design/upload-safety-design.md) 与
[`design/photo-layout-design.md`](design/photo-layout-design.md)。

### P1：可靠性与可运维性

| 项目 | 现状 | 下一步 |
|---|---|---|
| 无头通知 | 只有桌面通知/声音；无桌面或需要推送时只能看日志 | 实现 `feedback.notifications.command` MVP，见第 3.1 节 |
| 实机验收空白 | RAW-only、HEIF-only、视频-only、多卡告警尚未实机验收 | 有对应卡片时补验收，结论写回设计文档 |

### P2：可选/后续

| 项目 | 说明 |
|---|---|
| 跨主机锁/claim | 多机临时文件已隔离、冲突复用强制哈希；仍可能重复上传，见第 3.2 节 |
| 旧平铺 → 月度迁移 | 暂缓；当前允许混存，迁移需同时修复账本 `name` |
| 多卡队列 | 暂缓；`watch --loop` 已实现为串行等待，见 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) |
| macOS | 不承诺；保留可移植性，购买设备后再评估 |
| `rclone` backend | 候选；不挂载时覆盖 SMB/WebDAV/S3 |
| `post_sync_command` | 相册/外部工具集成的逃生口；不绑定任何相册 API |

---

## 3. 待实施计划

### 3.1 无头通知（MVP）

目标：无桌面会话时仍能把同步结果推送到手机、Home Assistant 或监控系统。

第一版范围：

- 新增 `feedback.notifications.command`，空字符串表示关闭；
- 新增 `feedback.notifications.command_events`，默认 `["failure"]`；
- 新增 `feedback.notifications.command_timeout_sec`，默认 `10`；
- 命令与桌面通知独立；默认不走 shell，使用 `shlex.split` 或 YAML argv；
- 通过环境变量和 stdin JSON 传递结构化结果，不要求解析本地化文案；
- 命令失败只记 WARNING，不影响同步结果和退出码。

后续可选：内置 webhook、heartbeat、systemd `OnFailure=` 示例、ntfy /
Home Assistant / Discord / Telegram recipe。

安全边界：不把 token 放进命令行；日志不输出完整 URL、token、照片路径或 GPS。

### 3.2 跨主机锁/claim（P2）

现状：多主机临时文件已隔离、冲突复用强制哈希，因此并发不会损坏或误复用；
但仍可能重复上传，产生重复文件和账本事件。

设计方向：

- 在 NAS 上使用原子 `mkdir` 获取目标锁，例如
  `.nas-photosync/locks/<target_id>.lock`；
- 锁内记录 `host_id`、启动时间、目标根和版本；
- 获取失败时按 `lock_wait_sec` 等待，超时返回 `REMOTE_BUSY`；
- 锁拥有者退出时只删除自己的锁；stale lock 按 TTL 清理；
- 需要处理 NAS 时钟、NFS/SMB 原子性、长上传续期和实机验收。

当前承诺仍是“不损坏、不误复用”，不是“跨主机去重”。

---

## 4. 已交付功能索引

实现细节和验收记录在对应设计文档；本表只做入口，不重复设计内容。

| 功能 | 设计文档 |
|---|---|
| 账本、删除/恢复、审计、多机 | [`design/ledger-design.md`](design/ledger-design.md) |
| 快速跳过与滚动校验 | [`design/fast-skip-design.md`](design/fast-skip-design.md) |
| 相机卡识别、udev、卷枚举 | [`design/card-detection-design.md`](design/card-detection-design.md) |
| `watch` 生命周期与平台差异 | [`design/watch-mode-design.md`](design/watch-mode-design.md) |
| 声音与桌面通知 | [`design/audio-notification-design.md`](design/audio-notification-design.md) |
| 上传安全、校验、中断恢复 | [`design/upload-safety-design.md`](design/upload-safety-design.md) |
| 目标后端 local/SFTP | [`design/backend-architecture.md`](design/backend-architecture.md) |
| 照片目录布局 | [`design/photo-layout-design.md`](design/photo-layout-design.md) |
| 媒体格式与时间来源 | [`design/media-support.md`](design/media-support.md) |
| `verify-card` | [`design/verify-card-design.md`](design/verify-card-design.md) |
| Docker 部署 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md) |
| PyPI 分发与系统集成命令 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) |
| 相册集成策略 | [`design/library-integration.md`](design/library-integration.md) |

---

## 5. 暂缓/待定

| 项目 | 状态 |
|---|---|
| 原生 WebDAV 后端 | 下一个候选；复用 `UploadEngine`，需处理无服务端哈希与无 fsync |
| `target_temp` 策略 | 卡 → 目标 `.temp` 流式复制；当前只有 `stage`/`direct` |
| 跨主机目标锁 | NAS 原子 `mkdir`；见第 3.2 节 |
| 多卡队列 | 暂缓；单卡 |
| 视频时间来源 | MP4 `mvhd` 已实现；MTS/M2TS 暂回退 mtime |
| 旧平铺自动迁移 | 暂缓；先混存 |
| `rclone` backend | 候选 |
| 多架构镜像（arm64） | 暂缓；CI 当前只出 `linux/amd64` |
| macOS 适配 | 不承诺；保留可移植性 |

---

## 6. 非目标

见 [`design/project-positioning.md`](design/project-positioning.md) 第 7 节。
核心非目标：

- 相册/GUI/AI；
- PTP/MTP；
- 格式化/擦卡/删卡；
- 多目标/第二份/云备份；
- 手机备份/通用同步/多用户；
- MHL/ASC MHL/PDF；
- 专业视频格式；
- Immich/PhotoPrism 直接上传；
- Windows 自动卸载。

---

## 7. 竞品借鉴原则

- 借工程细节：no-overwrite、fsync、read-back、journal、目录预览、模板、通知；
- 不借产品边界：GUI、MHL/PDF、多目标、相册、PTP/MTP、格式化；
- 不正面竞争“拷卡速度/多盘/DIT”；
- 把账本、删片不重传、多机、缓存重建放在第一屏。

详细参照：[`design/competitive-reference.md`](design/competitive-reference.md)。

---

## 8. 发布原则

- 路线图是方向性说明，不承诺版本时间；
- 每次发布先保证 P0 安全项，再谈新功能；
- 用户可见行为变化同步更新 `docs/user/`；
- 设计/范围变化同步更新本页与相关设计文档；
- 发布操作见 [`release.md`](release.md)；
- 推送/合并仍按项目约定，需要当次明确授权。
