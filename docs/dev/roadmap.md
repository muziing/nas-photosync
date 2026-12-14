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
> [`design/competitive-reference.md`](design/competitive-reference.md)（竞品参照）

---

## 1. 当前已实现

- Linux udev 自动触发、systemd 集成、动态挂载点发现；
- Linux/Windows 单次 `watch`；`watch --loop` 常驻；
- 相机卡内容识别（DCIM/DCF/JPG/RAW/HEIF/EXIF，以及 DCIM 内视频）；
- HEIF/HEIC/HIF 传输级支持、DCIM 内 MP4/MOV/M4V/MTS/M2TS 支持；
- HEIF 内嵌 EXIF、MP4 `mvhd` 容器时间、账本 `kind` 与 `container` 时间来源；
- 缓存不足以容纳大视频时自动直传，侧车文件统计告警；
- `audit --hash --media/--since/--max-size` 过滤；
- SHA-256 内容哈希、NAS 只追加账本、缓存可重建；
- 快速跳过（本地清单 + 账本元数据）；
- 候选照片暂存时内联哈希（同一文件只从源卡完整读取一次）；
- 缓存空间预检（`cache_min_free_gb`）、校验后才清理、旧缓存按保留天数清理；
- 删除从未生效的 `performance.parallel_uploads` 假配置；
- `sync --json` / `status --json` 稳定机器可读输出；
- SSH/SFTP 与本地目录 (`backend: local`) 上传、临时文件 + 不覆盖改名、
  上传后校验、动态大文件超时、
  `.temp` 清理、批次 journal、连接复用、批量上传；
- 照片目录布局 `flat | monthly`，账本 `name` 使用相对路径；
- 多主机临时文件隔离（`host_id` + `run_id`）、冲突复用强制 SHA-256；
- NAS 目标目录可写预检、多相机卡告警、DCIM 未知扩展名告警；
- 源卡中途变化检测（staging/直传/最终放置前复核 + 卡片身份复核）；
- 源卡只读契约（测试 + 用户文档）；
- 本地 SSD staging；
- 每日 `reconcile`、每周 `audit --hash`；
- v2 配置分组、`config init/migrate`、`doctor` 预检；
- `status`、`inspect`、`ledger pull/import/export`、`rebuild`、
  `restore`、`ignore`；
- 声音、桌面通知、蜂鸣器回退、Linux 卸载；
- 本地目标后端、Dockerfile/Compose、NAS Docker 安装文档；
- 容器镜像发布 workflow（tag 触发 buildx → GHCR）与离线 `docker save`/`load` 分发；
- 容器内 `/run/udev` 只读挂载恢复卡片 UUID，重复插卡走 fast-skip；
- 容器日志轮转与轮询日志降噪；
- 中英双语 CLI/通知、英文日志；
- PyPI 构建基础（`uv_build`），尚未发布；
- `verify-card` 只读卡片核验、full/quick/offline、JSON 输出与 `--strict-ignored`
  （2026-12-15，自动化测试与 Nikon Z50 II 实机验收通过）。

---

## 2. 优化清单

### P0：可信拷贝的底线

目标文件覆盖、上传后校验、rename 前 fsync、大文件超时、`.temp`/中断恢复、
月度目录六项已实现，见第 1 节和
[`design/upload-safety-design.md`](design/upload-safety-design.md)、
[`design/photo-layout-design.md`](design/photo-layout-design.md)。

| 项目 | 现状 | 优化 | 借鉴 |
|---|---|---|---|
| 无 | — | 当前没有未完成的 P0 项；新问题按「损坏/静默丢数据」标准重新定级 | — |

### P1：可靠性与可运维性

已完成项见第 1 节；下表只保留仍待处理的工作。详细实施计划见 3.6。

| 项目 | 优化 | 借鉴 |
|---|---|---|
| 无头通知 | 先做 `notify_command` MVP；webhook/心跳后置 | dropbay、ingesto |
| 审计成本 | 已实现 `--media photos|videos`、`--since`、`--max-size` | restic、Bitmatch |

### P2：可选/后续

| 项目 | 说明 |
|---|---|
| 多机并发同卡 | 临时文件隔离与冲突哈希已实现；NAS 锁/claim 仍待设计，计划见 3.6.7 |
| 旧平铺 → 月度迁移 | 暂缓；先混存；以后 `--dry-run` |
| 多卡队列 | 暂缓；`watch --loop` 已实现为串行等待，见 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) |
| macOS | 不承诺；保留可移植性，买 Mac 后再评估 |
| `rclone` backend | 候选；不想挂载时覆盖 SMB/WebDAV/S3 |
| Python 3.14 下限 | 当前 `>=3.14`；若扩大 PyPI 用户面需评估降到 3.12+ |

---

## 3. 已确认计划

### 3.1 视频传输

状态：已实现（2026-12-14，代码、自动化测试与 Nikon Z50 II 混合卡实机通过；
纯视频-only 卡待验收）。

范围：

- 常见消费级格式：MP4/MOV/M4V/MTS/M2TS；
- 仅 `DCIM` 内视频；Sony `PRIVATE/M4ROOT/CLIP`、AVCHD、`MP_ROOT`
  移到后续独立评估；
- 账本 `kind=video`，`time_source=container`；
- 缓存不足时自动直传；
- `audit --hash --media/--since/--max-size` 支持按媒体过滤。

验收：

- 混合 JPG/RAW/MP4 卡、`DCIM` 内纯视频卡能同步；
- 视频去重、删片不重传、`restore` 可恢复；
- 大文件不因 300 秒超时失败。

参考：[`design/media-support.md`](design/media-support.md)。

### 3.1.1 HEIF 传输级支持

状态：已实现（2026-12-14，代码、自动化测试与 Nikon Z50 II 混合卡实机通过；
纯 HEIF-only 卡待验收）。

范围：

- `.hif`/`.heic`/`.heif` 扫描、哈希、上传、记账；
- HEIF `ftyp` 文件头校验与内嵌 Exif item 时间读取；
- strict 可凭有效 HEIF 文件头接受 HEIF-only 卡；
- 不做 HEIF 解码、缩略图、HDR 色调映射或格式转换。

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

状态：已实现（2026-12-13），详细 schema 见 3.6.3 和
[`docs/user/commands.md`](../user/commands.md) 第 2.1、5.1 节。保留
`sync --json` / `status --json`，用于脚本和排障；不是 MHL/PDF 报告。

### 3.6 后续实施计划

以下计划来自 2026-12-13 的可靠性加固与可运维性讨论，按独立主题拆分，
不要求一次全部实现；其中 3.6.7 属于 P2。

#### 3.6.1 staging 清理

状态：已实现（2026-12-13）。

目标：避免本地缓存占满磁盘，并让清理时机与上传校验结果一致。

实现：

- 新增 `performance.cache_min_free_gb`（默认 `5`）；
- 新增 `performance.cache_retention_days`（默认 `7`，`0` 关闭自动清理）；
- 有效缓存上限 = `min(max_cache_size_gb, 可用空间 - cache_min_free_gb)`；
  计算后不大于 0 时返回 `local_cache_full`，在复制前失败，避免写满磁盘；
- 每次同步启动时清理超过保留天数的旧 session 目录，当前会话永不删除；
  清理失败只告警；
- 只有本批全部上传成功、且每个成功文件都通过 `size`/`hash` 校验后才清理
  该批 staging；失败、未校验（`upload.verify.mode: off`）或源卡变化时保留
  缓存并记录原因；
- `use_local_cache: false` 的直传模式在流水线分支处直接返回，不创建
  staging 目录。

验收：磁盘不足、旧 session 清理、verify 失败/未校验保留、直传模式不落盘；
覆盖见 `tests/sync/test_cache.py`、`tests/sync/test_staging.py`。

参考：[`design/upload-safety-design.md`](design/upload-safety-design.md) 第 2.5、7 节。

#### 3.6.2 二次读卡

状态：已实现（2026-12-13）。

原问题：`hashing.py` 先在 SD 卡上计算候选照片 SHA-256；`cache.py` 复制到
staging 时又计算一次，候选文件实际被读两遍。

实现方式：

- 新增 `sync/staging.py`：候选照片复制到本地 SSD 时内联计算哈希，上传阶段
  复用同一个 `content_hash`；
- 已处理与重复内容的照片在哈希后立即删除 `.part`，不做 `fsync` 和读回校验；
  只有确认要上传的照片走 `commit`（`fsync → 读回校验 → 原子改名`）；
- 清单按批次记录本轮真实计算过的哈希，卡记录与 trusted 条目在批次前写入；
- 去重、清单更新和 L0/L1 快速跳过语义保持不变；
- 直传模式（`use_local_cache: false`）仍是“卡上哈希 + 直接上传”，流式
  哈希与上传作为后续独立评估；
- 顺带修复 staging 同名文件互相覆盖的问题（不同 DCIM 子目录的同名文件
  现在使用 `<seq>-<basename>` 唯一落盘名）。

已知代价：`--full-hash`、清单未初始化或元数据退化时，候选集合可能是整卡，
其中大部分已在账本中；这些照片会被写入 SSD 再删除。以 64 GB 卡估算，最坏
大约多花一次 SSD 写入的时间，远小于省掉的一遍 SD 卡读取。

验收：候选文件只完整读取一次；哈希与上传结果一致；快速跳过和失败路径
回归通过。

#### 3.6.3 机器可读输出

状态：已实现（2026-12-13）。

实现：

- `sync --json` 输出单个 JSON 对象：`status`、`uploaded`、`failed`、
  `verified`、`size_only`、`mount_point`、`detail`、`exit_code`；
- 锁冲突同样输出上述字段，`status` 为新增的 `lock_busy`（udev 模式
  `exit_code=0`，手动模式为 1）；
- `status --json` 输出 `status`、`counts`、`segments`、`recent`、`detail`；
  主机密钥缺失时仍输出 JSON，`status=error`、退出码 1；
- JSON 字段名、配置键和退出码永不翻译；字符串使用 ASCII 转义，保证在
  Windows 旧控制台或非 UTF-8 管道下字节安全；
- 日志继续写 stderr 和日志文件，不混入 stdout；`--json` 不改变退出码和
  账本行为。

验收：成功、失败、空卡、锁冲突、目标不可写、源卡变化都有稳定 JSON；
中英文界面的 JSON 输出逐字节一致。测试见 `tests/cli/test_cli_json.py`。

#### 3.6.4 无头通知

目标：无桌面会话时仍能把同步结果推送到手机、Home Assistant 或监控系统。

第一版（MVP）：

- 新增 `notifications.command`，空字符串表示关闭；
- 新增 `notifications.command_events`，默认 `["failure"]`，可选
  `success` / `no_photos` / `started` / `ejected`；
- 新增 `notifications.command_timeout_sec`，建议默认 `10`；
- 命令与桌面通知独立：`notifications.mode: off` 只关闭桌面通知；
- 默认不走 shell；字符串用 `shlex.split`，也支持 YAML argv 列表；
- 通过环境变量和 stdin JSON 传递结构化结果，不要求解析本地化文案；
- 命令失败只记 WARNING，不影响同步结果和退出码。

后续可选：

- 内置 webhook（`urllib.request`，固定 JSON + 自定义 headers）；
- heartbeat（Healthchecks.io / Uptime Kuma）检测“根本没跑”；
- systemd `OnFailure=` 示例、`status --json` 每日摘要；
- ntfy / Home Assistant / Discord / Telegram / 邮件 recipe 文档。

安全边界：不把 token 放进命令行；配置权限建议 `600`；日志不输出完整
URL、token、照片路径或 GPS；通知是 best-effort，不进入 outbox。

参考：[`design/audio-notification-design.md`](design/audio-notification-design.md)。

#### 3.6.5 审计成本

计划：

- `audit --media photos|videos`：视频支持前先按扩展名过滤；
- `audit --since <date>`：只哈希指定时间之后的文件；
- `audit --max-size <size>`：跳过超大文件；
- 过滤在远端枚举/哈希前完成，避免先全量哈希再丢弃；
- 输出被过滤掉的数量，审计结果仍区分 missing / changed / unknown。

验收：过滤条件组合、空结果、远端 `find` 不支持时的回退、与 `--adopt`
组合行为明确。

#### 3.6.6 配置清理：`parallel_uploads`

状态：已实现（2026-12-13）。

原现状：`performance.parallel_uploads` 会传入上传器，但 SFTP 批量模式
明确忽略，属于假配置。

实现：从默认配置、配置参考、开发文档、示例配置和测试中删除该字段；
`upload_files_detailed` / `upload_files` 的 `parallel` 参数一并移除，不再
向下传递；不实现并行 SFTP 批量上传。项目尚未发布稳定版，按无向后兼容
处理，旧配置中的该键会被忽略，迁移说明见
[`docs/user/configuration.md`](../user/configuration.md) 第 3 节。

#### 3.6.7 跨主机锁/claim（P2）

现状：多主机临时文件已隔离、冲突复用强制哈希，因此并发不会损坏或误复用；
但仍可能重复上传，产生重复文件和账本事件。

设计方向：

- 在 NAS 上使用原子 `mkdir` 获取目标锁，例如
  `.nas-photosync/locks/<target_id>.lock`；
- 锁内记录 `host_id`、启动时间、目标根和版本；
- 获取失败时按 `lock_wait_sec` 等待，超时返回 `REMOTE_BUSY`；
- 锁拥有者退出时只删除自己的锁；stale lock 按 TTL 清理；
- 需要处理 NAS 时钟、NFS/SMB 原子性、长上传续期和实机验收。

该功能不进入第一批，当前承诺仍是“不损坏、不误复用”，不是“跨主机去重”。

#### 3.6.8 `verify-card` 只读卡片核验（P2）

状态：已实现并实机验收（2026-12-15，Nikon Z50 II + 真实 NAS）。

目标：回答“这张卡是否可以格式化”，而不是自动格式化。默认现场对同步范围内
每个受支持媒体文件计算完整 SHA-256，逐文件对照账本状态与 NAS 位置；只有
全部证明存在且一致时才返回 `safe`。

关键决策：

- 默认 full 哈希；`--quick` 只信任清单中曾完整校验且元数据未变的条目，最高
  `likely_safe`；`--offline` 只使用本地缓存，最高 `likely_safe`；
- `safe` 同时要求账本 `processed`、NAS 位置存在、远端大小一致、无超范围媒体、
  无读取失败和源卡变化；
- 侧车只警告；`DCIM` 外的受支持媒体、被配置排除的视频默认阻止 `safe`；
  `ignored` 默认放行，可用 `--strict-ignored` 改为阻止；
- 不写卡、不追加账本、不主动更新 `present`/清单、不卸载；只有 `safe` 返回 0。

详细需求、判定矩阵、JSON schema 和验收计划见
[`design/verify-card-design.md`](design/verify-card-design.md)。

---

## 4. 推荐但待确认

| 项目 | 理由 |
|---|---|
| `backend: local` | 已实现并实机验收；覆盖 NAS 本机、Docker bind mount 与 OS 挂载共享目录 |
| `doctor` / `config init` | 已实现；降低首次配置成本 |
| Docker 镜像 | 已实现并实机验收：GHCR workflow、离线导入、Compose 示例 |
| `verify-card` | 已实现并实机验收；用户真正想要的是“能不能格式化”，不是自动格式化；设计见 [`design/verify-card-design.md`](design/verify-card-design.md) |
| `post_sync_command` | 相册/外部工具集成的逃生口；不绑 API |

---

## 5. 暂缓/待定

| 项目 | 状态 |
|---|---|
| 原生 WebDAV 后端 | 下一个候选；复用 `UploadEngine`，需处理无服务端哈希与无 fsync |
| `target_temp` 策略 | 卡 → 目标 `.temp` 流式复制；当前只有 `stage`/`direct` |
| 跨主机目标锁 | NAS 原子 `mkdir`；当前承诺“不损坏、不误复用”，不是跨主机去重 |
| 多卡队列 | 暂缓；单卡 |
| 视频时间来源 | 已实现 MP4 `mvhd`；MTS/M2TS 暂回退 mtime |
| 旧平铺自动迁移 | 暂缓；先混存 |
| `rclone` backend | 候选 |
| 多架构镜像（arm64） | 暂缓；CI 当前只出 `linux/amd64` |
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
