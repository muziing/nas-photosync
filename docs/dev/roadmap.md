# 路线图与优先级

> 文档类型：路线图
> 状态：当前（方向性说明，不代表版本承诺）
> 最后更新：2026-12-13
> 读者：维护者、贡献者、需要判断下一步做什么的用户
>
> 相关文档：
> [`design/project-positioning.md`](design/project-positioning.md)（定位与非目标）、
> [`design/platform-support.md`](design/platform-support.md)（平台矩阵）、
> [`design/media-support.md`](design/media-support.md)（HEIF/视频范围）、
> [`design/library-integration.md`](design/library-integration.md)（相册集成）、
> [`design/competitive-reference.md`](design/competitive-reference.md)（竞品参照）

---

## 1. 当前已实现

- Linux udev 自动触发、systemd 集成、动态挂载点发现；
- Linux/Windows 单次 `watch`；
- 相机卡内容识别（DCIM/DCF/JPG/RAW/EXIF）；
- SHA-256 内容哈希、NAS 只追加账本、缓存可重建；
- 快速跳过（本地清单 + 账本元数据）；
- SSH/SFTP 上传、临时文件 + 不覆盖改名、上传后校验、连接复用、批量上传；
- 本地 SSD staging；
- 每日 `reconcile`、每周 `audit --hash`；
- `status`、`inspect`、`ledger pull/import/export`、`rebuild`、
  `restore`、`ignore`；
- 声音、桌面通知、蜂鸣器回退、Linux 卸载；
- 中英双语 CLI/通知、英文日志；
- PyPI 构建基础（`uv_build`），尚未发布。

---

## 2. 优化清单

### P0：可信拷贝的底线

2026-12-13 进展：目标文件覆盖、上传后校验、rename 前 fsync、大文件超时、
`.temp`/中断恢复、月度目录六项已实现，设计见
[`design/upload-safety-design.md`](design/upload-safety-design.md) 与
[`design/photo-layout-design.md`](design/photo-layout-design.md)；其余 P0 项
仍待处理。

| 项目 | 现状 | 优化 | 借鉴 |
|---|---|---|---|
| 目标文件覆盖 | 已实现：最终名存在时不覆盖，冲突生成 `name__<hash8>.ext` | 保持不覆盖语义 | SD Offload、Bitmatch、Alpha |
| 上传后校验 | 已实现：`upload.verify.mode = off/size/hash/sample`，SSH 远端 `sha256sum`，校验通过才写 `uploaded` | 保持默认 `size`，按需启用 `hash` | Bitmatch、SD Offload、ingesto、piclift |
| rename 前 fsync | 已实现：本地 `copy→fsync→replace→hash`；SSH 远端尽力 `sync -f` + 读回校验 | 远端落盘仍依赖 NAS 自身可靠性 | SD Offload、Bitmatch、ingesto |
| 大文件超时 | 已实现：`upload.timeout` 支持 `auto/fixed`，按大小动态计算；批次汇总；耗时/吞吐日志 | 极慢链路通过配置调优 | Bitmatch、ingesto |
| `.temp`/中断恢复 | 已实现：失败即删、`upload.temp` 过期清理、本地批次 journal、文件级幂等重试 | 字节级续传与 staging 复用不在 P0 | SD Offload、Bitmatch |
| 月度目录前置 | 已实现：账本 `name` 使用相对路径；`reconcile` 递归；`.temp` 排除 | 保持相对路径与混存语义 | dropbay、RPD |
| SSH-only 预检 | `watch` 无条件要求 OpenSSH | 如做 `backend: local`，预检按 backend 分支 | dropbay、RPD |

### P1：可靠性与可运维性

2026-12-13 进展：多主机临时文件隔离、冲突复用强制哈希、目标目录可写预检、
多卡/未知文件告警、源卡中途变化检测和只读契约已实现；跨主机锁仍属 P2。

| 项目 | 优化 | 借鉴 |
|---|---|---|
| 二次读卡 | staging 复制时内联哈希，上传复用 | SD Offload |
| 源卡中途变化 | 已实现：扫描快照 + staging 前后 stat + 上传放置前复核 + 卡片身份复核 | SD Offload、Bitmatch、ingesto |
| 预检不足 | 已实现目标可写、多卡告警、未知文件告警；空卡保持 `NO_PHOTOS` | ingesto、dropbay |
| staging 清理 | 只在 verify 后清理；`cache_min_free_gb`、保留天数；local 直达不 staging | SD Offload、piclift |
| 机器可读输出 | `sync --json` / `status --json`（保留） | ingesto、Bitmatch |
| 无头通知 | `notify_command` 或 webhook（ntfy/HA/Discord） | dropbay、ingesto |
| 审计成本 | `--media photos|videos`、`--since`、`--max-size` | restic、Bitmatch |
| 假配置 | `parallel_uploads` 要么实现，要么删除 | — |
| 只读契约 | 已实现：只读契约测试 + 用户文档 | ingesto、Alpha |
| 批量上传冲突 | 已实现：临时文件按主机隔离，冲突复用强制哈希；跨主机锁仍待 P2 | SD Offload、Bitmatch |

### P2：可选/后续

| 项目 | 说明 |
|---|---|
| 多机并发同卡 | 可选 NAS 锁/claim；概率低，文档说明 |
| 旧平铺 → 月度迁移 | 暂缓；先混存；以后 `--dry-run` |
| `verify-card` | 只读报告“卡是否已安全备份”，不格式化 |
| 多卡/`watch --loop` | 暂缓；见 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) |
| macOS | 不承诺；保留可移植性，买 Mac 后再评估 |
| `rclone` backend | 候选；不想挂载时覆盖 SMB/WebDAV/S3 |
| Python 3.14 下限 | 当前 `>=3.14`；若扩大 PyPI 用户面需评估降到 3.12+ |

---

## 3. 已确认计划

### 3.1 视频传输

范围：

- 常见消费级格式：MP4/MOV/M4V/MTS/M2TS；
- 纯视频卡、Sony `PRIVATE/M4ROOT/CLIP`、AVCHD；
- 账本 `kind=video`；
- 大文件超时/缓存/进度；
- `audit --hash` 支持按媒体过滤。

验收：

- 混合 JPG/RAW/MP4 卡、纯视频卡、Sony 视频卡都能同步；
- 视频去重、删片不重传、`restore` 可恢复；
- 大文件不因 300 秒超时失败。

参考：[`design/media-support.md`](design/media-support.md)。

### 3.2 上传后校验

状态：已实现（2026-12-13），见
[`design/upload-safety-design.md`](design/upload-safety-design.md)。

范围：

- `upload.verify.mode = off/size/hash/sample`；
- local：`copy → fsync → replace → hash(dest)`；
- SSH：远端 `sha256sum`；
- 校验通过才写 `uploaded`；
- 批次 journal 与 `.temp` 清理已实现，见
  [`design/upload-safety-design.md`](design/upload-safety-design.md) 第 7 节。

验收：

- 人为破坏目标文件能被发现；
- 失败不记账本；
- 报告区分 verified / size-only / failed。

### 3.3 月度目录

状态：已实现（2026-12-13），见
[`design/photo-layout-design.md`](design/photo-layout-design.md)。

范围：

- `photos.layout: flat | monthly`；
- 月度目录固定为 `YYYY-MM`；
- EXIF/拍摄时间；回退 mtime；
- 账本 `name` 相对路径；
- `--dry-run` 预览 `source → target`；
- 旧平铺文件不迁移，允许混存。

验收：

- NAS 上一个月一个叶子目录；
- 旧文件仍被 `reconcile` 递归扫描；
- 手工移动后需要修复账本 `name`；仅 `audit --hash --adopt` 会追加新位置，
  但旧位置仍会显示 missing。

### 3.4 PyPI 分发

范围：

- wheel/sdist；trusted publishing；
- `uv tool install nas-photosync` / `pipx`；
- `doctor`、`config init`；
- 安装/卸载 udev/systemd 的命令（避免 PyPI 用户拿不到脚本）；
- wheel 包含 `locales` 与必要数据。

验收：

- 干净环境 `uv tool install nas-photosync` 可用；
- Windows `uv tool install` + `watch` 可用；
- 脚本安装命令有明确 root 检查和卸载路径。

### 3.5 机器可读输出

保留 `sync --json` / `status --json`，用于脚本和排障；不是 MHL/PDF 报告。

---

## 4. 推荐但待确认

| 项目 | 理由 |
|---|---|
| `backend: local` | fnOS/Windows/Ubuntu 挂载 SMB/WebDAV 后直接写；SSH 变可选；大文件更快 |
| `doctor` / `config init` | PyPI 用户第一次配置成本高；减少 issue |
| Docker 镜像 | fnOS 上 NAS USB 场景；不是主分发方式 |
| `verify-card` | 用户真正想要的是“能不能格式化”，不是自动格式化 |
| `post_sync_command` | 相册/外部工具集成的逃生口；不绑 API |

---

## 5. 暂缓/待定

| 项目 | 状态 |
|---|---|
| `watch --loop` | 暂缓；当前 udev + 单次 `watch` |
| 多卡队列 | 暂缓；单卡 |
| 视频时间来源 | 待定；先用 `time_source` 预留 |
| 旧平铺自动迁移 | 暂缓；先混存 |
| `rclone` backend | 候选 |
| macOS 适配 | 不承诺；保留可移植性 |

---

## 6. 非目标

见 [`design/project-positioning.md`](design/project-positioning.md) 第 7 节。核心非目标：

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
- 推送/合并仍按项目约定，需要当次明确授权。
