# 路线图与优先级

> 文档类型：路线图
> 状态：当前（方向性说明，不代表版本承诺）
> 最后更新：2027-01-01
> 读者：维护者、贡献者、需要判断项目现状与下一步方向的开发者
>
> 相关文档：
> [`security-hardening.md`](security-hardening.md)（安全加固完成基线与边界）、
> [`design/project-positioning.md`](design/project-positioning.md)（定位、范围与非目标）、
> [`design/platform-support.md`](design/platform-support.md)（平台矩阵）、
> [`release.md`](release.md)（日常发布流程）、
> [`release-setup.md`](release-setup.md)（首次发布配置）、
> [`test-plans/`](test-plans/README.md)（实机验收步骤与结果）

---

## 1. 当前状态

当前版本为 **0.11.0**，已于 2027-01-01 发布到 PyPI；上一版本 **0.10.0** 已于 2026-12-24 发布。推荐安装方式是 `uv tool install nas-photosync` 或 `pipx install nas-photosync`，源码运行和 Docker 镜像继续保留。0.11.0 已完成 TestPyPI 演练、SSH 签名 tag `v0.11.0`、GitHub Release 与 GHCR 镜像（默认镜像 `0.11.0` / `0.11` / `latest` 与 Timezone 变体 `0.11.0-timezone` / `0.11-timezone` / `latest-timezone`，digest 一致且包含 attestation manifest）发布，`uv tool` 与 `pipx` 从正式 PyPI 安装、元数据与版本确认通过。

当前 **P0（可信拷贝底线）在功能交付上没有未完成项**。核心能力已经实现并有自动化测试：相机卡内容识别、SHA-256 去重、NAS 只追加账本、删片不重传、快速跳过与滚动校验、本地缓存可重建、上传安全与中断恢复、`local`/`sftp`/可选 `webdav` 后端、flat/monthly 目录布局、桌面声音/通知/蜂鸣器降级、外部命令钩子、Linux udev/`--automount`、Linux/Windows `watch` 与 `watch --loop`、只读 `inspect`/`preview`/`verify-card`、本地反馈诊断 `feedback-test`、账本维护命令、PyPI 分发与系统集成命令、机器可读输出和中英双语用户文案。

主要实机验收已经完成：Linux 卡片识别/udev/普通 U 盘拒绝/自动卸载/快速跳过、无头 `--automount` 主链路及 SEC-03/SEC-08 加固后复验、Windows `watch` 回归与多 Python 版本补充验证、混合卡 HEIF/视频、`verify-card`、正式 PyPI 安装与系统集成、NAS Docker、fnOS WebDAV。详细步骤、环境、结果和未覆盖项统一见 [`test-plans/`](test-plans/README.md) 与对应设计文档；本页不复制验收日志。

SEC-01～SEC-14（S0/S1/S2）已全部完成，最终安全边界见 [`security-hardening.md`](security-hardening.md)。这不是功能回退；后续发布仍须按 [`release.md`](release.md) 确认适用安全项。

---

## 2. 状态与优先级约定

| 类别 | 含义 |
|---|---|
| **已完成** | 代码、测试、文档已交付，并达到对应设计文档的验收条件 |
| **待完成** | 方向已确认或工作已部分完成，仍需收尾、补验收或补文档；不代表已排期到某一版本 |
| **候选 / 待评估** | 已讨论或留有设计入口，但尚未承诺实现；需要先确认需求和成本 |
| **暂缓** | 明确当前不做；未来条件变化时可重新评估 |
| **非目标** | 已确认不属于本项目范围，见 [`design/project-positioning.md`](design/project-positioning.md) |

优先级约定：

- **P0**：可信拷贝底线，任何版本不得回退；
- **P1**：发布收尾、可靠性与可运维性验证；
- **P2**：可选增强或依赖特定硬件/环境的验证。

---

## 3. 已完成功能索引

实现细节、配置语义和验收记录以对应设计文档为准，本页只做入口。

| 功能 | 设计文档 | 备注 |
|---|---|---|
| 账本、删除/恢复、审计、多机合并 | [`design/ledger-design.md`](design/ledger-design.md) | 跨主机并发协调为低优先级候选 |
| 快速跳过与滚动校验 | [`design/fast-skip-design.md`](design/fast-skip-design.md) | Linux/Windows 已实测 |
| 相机卡识别、udev、`--automount`、卷枚举、`inspect` | [`design/card-detection-design.md`](design/card-detection-design.md) | 主链路已验收；物理多卡同时插入仍待补 |
| `watch` 生命周期与平台差异 | [`design/watch-mode-design.md`](design/watch-mode-design.md) | Linux/Windows 已验收 |
| 声音、桌面通知与蜂鸣器降级、`feedback-test` 诊断 | [`design/audio-notification-design.md`](design/audio-notification-design.md) | Linux/Windows 已实测 |
| 外部命令钩子与无头通知接入 | [`design/command-hooks-design.md`](design/command-hooks-design.md) | 同步结果、`started`/`ejected` 生命周期与 watch 控制流事件 |
| 上传安全、不覆盖、校验、中断恢复 | [`design/upload-safety-design.md`](design/upload-safety-design.md) | 含远端改名超时与安全重试 |
| 目标后端 `local` / `sftp` / `webdav` | [`design/backend-architecture.md`](design/backend-architecture.md)、[`design/webdav-backend-design.md`](design/webdav-backend-design.md) | WebDAV 为可选 extra，fnOS 已验收 |
| 照片目录布局 `flat` / `monthly` | [`design/photo-layout-design.md`](design/photo-layout-design.md) | 混存受支持，不提供存量迁移 |
| 媒体格式与时间来源 | [`design/media-support.md`](design/media-support.md) | 混合卡 HEIF/视频已验收 |
| `verify-card` 只读核验 | [`design/verify-card-design.md`](design/verify-card-design.md) | 已实现并实机验收 |
| `preview` 本地只读预览与在线 dry-run 收紧 | [`design/preview-design.md`](design/preview-design.md) | 完全离线，不触发反馈/钩子 |
| Docker 部署与热插拔 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md) | fnOS 已验收 |
| PyPI 分发与 `system` 安装命令 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) | 0.11.0 已发布到 PyPI（2027-01-01）；发布后验收已完成 |
| 相册集成边界 | [`design/project-positioning.md`](design/project-positioning.md)、[`design/command-hooks-design.md`](design/command-hooks-design.md) | 不内置上传适配；external library/index + hook |

---

## 4. 待完成

以下事项不阻塞当前版本日常使用，但应在条件具备时收尾，并把结果写回对应设计文档或测试计划。

### 4.1 实机验收缺口（P1，具备硬件时补）

| 项目 | 已有证据 | 待补内容 |
|---|---|---|
| 真实 RAW-only 卡 | 混合卡 NEF 已上传；Windows 复制 NEF 样本通过 | 纯 RAW 卡识别、时间、上传、账本、二次去重实机验收 |
| 纯 HEIF-only 卡 | 混合卡 `.HIF` 已验收；Windows 合成 HEIF 样本通过 | 纯 HEIF 卡实机验收 |
| 纯 DCIM 视频-only 卡 | 混合卡 MOV 已验收；Windows 合成 MP4/MTS/M2TS 通过 | 纯视频卡与 MTS/M2TS 回退 mtime 的实机验收 |
| 多张相机卡同时插入告警 | 代码与自动化测试覆盖“只处理第一张 + WARNING” | 使用两张物理卡验证 udev 与 `watch` 行为 |

### 4.2 其他环境与硬件验收（P2，按需）

| 项目 | 当前状态 | 说明 |
|---|---|---|
| Windows 固定盘读卡器 / BusType 失败 | 无对应硬件，BLOCKED | 显式 `--mount-point` 已验证；有硬件时补验收 |
| 专用蜂鸣器硬件 | Windows `winsound.Beep` 已确认可听；Linux 专用蜂鸣器后端未实机验证 | 无头机器已有基本蜂鸣器提示；专项硬件验收优先级较低 |
| 其他 NAS 厂商 | 仅 fnOS 完成 Docker/WebDAV 验收 | 验证挂载路径、权限、`/run/udev` 与 fast-skip |
| ARM64 容器镜像 | 未构建；CI 当前只出 `linux/amd64` | 属于多架构构建增强，见候选列表 |
| Docker 大视频/长时间运行 | 未验证直传大视频与 >24h 常驻 | 按需补 Docker 验收 |
| 容器重建后的完整状态恢复 | 仅验证 `host_id` 保持 | 补 `/state`、`/cache`、outbox、journal 恢复验证 |
| fnOS Docker GUI 流程 | 只按 SSH + Compose/CLI 验收 | 按 GUI 流程补验收 |

### 4.3 安全加固

SEC-01～SEC-14 已全部完成，最终实现摘要、安全边界与维护要求统一见 [`security-hardening.md`](security-hardening.md)。发布前仍遵循 [`release.md`](release.md) 的安全门禁：确认适用安全项已完成，或明确记录暂缓理由。

---

## 5. 候选 / 待评估

以下项目没有确定的实现承诺或版本安排；决定要做时，应先更新对应设计文档并写清验收标准。当前承诺仍是“不损坏、不误复用”，而不是跨主机去重。

| 方向 | 项目 | 现状与决策点 |
|---|---|---|
| 并发与多机 | 多机并发协调/claim | 典型部署是每次只把一张卡插入一台机器；真实并发至多造成重复读取/传输和重复事件，不会损坏或覆盖。候选方向是 NAS 原子 `mkdir` 协调并处理 stale/TTL、NFS/SMB 原子性与续期；只有实际观察到重复耗时成为问题时再评估 |
| 触发与队列 | 多卡顺序队列 | 当前单卡 + `watch --loop` 串行等待；关键约束见下方“多卡队列候选” |
| 目标后端 | `rclone` backend | 用于不挂载时覆盖 SMB/WebDAV/S3，尚未做需求与安全语义评估 |
| 上传策略 | `target_temp` 卡 → 目标 `.temp` 流式策略 | 当前只有 `stage`/`direct`；需评估目标端权限、校验与中断恢复复杂度 |
| 媒体 | MTS/M2TS 容器时间解析 | 当前 MP4/MOV/M4V 解析 `mvhd`，MTS/M2TS 回退 mtime；需评估是否值得解析复杂容器 |
| 媒体 | `include_sidecars` 配置 | 默认不复制侧车文件，`inspect`/`sync` 会统计告警；未来可按需增加开关 |
| 媒体 | Sony XAVC/AVCHD/`MP_ROOT` 目录 | 当前只扫描 `DCIM`；属于独立范围扩展，需另行评估 |
| 平台 | 多架构 Docker 镜像（arm64） | 当前 CI 只出 `linux/amd64`；需确认目标 NAS 硬件与构建成本 |
| 平台 | macOS 适配 | 不承诺；保留可移植性，买 Mac 后再评估 `/Volumes`、`diskutil`、`launchd` 等 |
| 快速跳过 | RAW/固定大小格式专门策略、阶段计时基线 | 当前正确性已覆盖；性能优化与更强内容指纹属于待评估改进 |

### 多卡队列候选（未实现）

原 `multi-card-queue-design.md` 草案已删除，关键设计约束保留在这里，未来立项时再重建完整设计：

- 当前明确单卡：已有任务运行时，udev 新进程非阻塞锁冲突后 WARNING 并退出 0；`watch` 枚举到多张有效卡时只处理路径排序第一张，其余记录日志后忽略；不排队、不等待、不并行。
- 未来若支持多卡，优先做**顺序队列**而不是并行：`app.runner.run()` 保持单卡职责，外层批量编排器负责枚举、排序、去重、逐卡锁、结果聚合和提示音；不长时间持锁，允许维护命令在卡片之间运行。
- udev 有两个候选模型：模型 A 为每设备服务 + 阻塞锁，改动小但可能多进程排队、同一卡重复事件重复扫描；模型 B 为单 worker 队列，可汇总提示音和顺序，但架构调整大。立项时先评估模型 A。
- 不采用短期 `recent` 标记去重：会让快速拔插被误跳过；当前依靠锁 + SHA-256 幂等保证数据安全，接受重复服务可能重复扫描/读取。
- 失败策略候选：NAS 不可达、主机密钥缺失、配置错误等全局失败停止整批；单卡上传/读取失败继续下一张并最终返回失败；Ctrl+C 立即停止整批。
- 卸载与提示音候选：每张卡按 `source.eject` 卸载；多槽读卡器卸载可能影响其他槽，建议 `never`；批量运行结束汇总一次提示音，udev 跨服务汇总需要单 worker。
- 实现前必须定稿：批量编排模块位置与 API、`cmd_sync` 全局锁改逐卡锁、`SyncResult` 聚合、单卡提示音关闭与预识别卡片身份传入、致命失败状态集合、`watch` 退出边界、配置/行为迁移。

---

## 6. 暂缓与非目标

当前明确暂缓：多卡顺序队列、多架构镜像（arm64）、macOS 功能开发与测试、大范围性能优化和算法重写。“暂缓”不等于放弃，重新评估时先确认真实需求、数据安全边界和验收条件。

非目标统一见 [`design/project-positioning.md`](design/project-positioning.md)。核心边界包括：不做相册/GUI/AI、PTP/MTP、格式化/擦卡/删卡、多目标/第二份副本/云备份、手机备份/通用文件同步、专业 DIT 报告、Immich/PhotoPrism 直接上传、原生 SMB/FTP 后端、存量目录布局迁移、Windows 自动卸载。

---

## 7. 工作原则

- 每次发布先保证 P0 安全项，再谈新功能；安全基线见 [`security-hardening.md`](security-hardening.md)，发布操作见 [`release.md`](release.md)。
- 用户可见行为变化同步更新 `docs/user/`（中英）与 `docs/dev/` 对应设计；开发流程变化更新 [`development.md`](development.md)。
- 路线图是方向性说明，不承诺版本时间；推送、打 tag 与合并 PR 需要当次明确授权。
- 竞品借鉴原则：借工程细节（no-overwrite、fsync、read-back、journal、目录预览、模板、通知），不借产品边界（GUI、MHL/PDF、多目标、相册、PTP/MTP、格式化）；把账本、删片不重传、多机、缓存重建放在第一屏。详细竞品快照已移到本地归档，不作为当前实现依据。
