# 路线图与优先级

> 文档类型：路线图
> 状态：当前（方向性说明，不代表版本承诺）
> 最后更新：2026-12-20
> 读者：维护者、贡献者、需要判断项目现状与下一步方向的用户
>
> 相关文档：
> [`security-hardening.md`](security-hardening.md)（安全加固待办与阶段）、
> [`design/project-positioning.md`](design/project-positioning.md)（定位与非目标）、
> [`design/platform-support.md`](design/platform-support.md)（平台矩阵）、
> [`design/media-support.md`](design/media-support.md)（媒体范围）、
> [`design/library-integration.md`](design/library-integration.md)（相册集成）、
> [`design/command-hooks-design.md`](design/command-hooks-design.md)（外部命令钩子）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)（PyPI 分发）、
> [`release.md`](release.md)（发布操作）

---

## 1. 当前状态

当前版本为 **0.7.0**，已于 2026-12-18 发布到 PyPI；`uv tool install
nas-photosync` 与 `pipx install nas-photosync` 是推荐安装方式，源码安装和
Docker 镜像继续保留。

当前 **P0（可信拷贝底线）在功能交付上没有未完成项**。以下能力已经实现并有自动化测试：

- **同步核心**：相机卡识别、SHA-256 去重、NAS 只追加账本、删片不重传、
  快速跳过（L0/L1/L2）、滚动校验、缓存可重建；
- **媒体**：JPG、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内
  MP4/MOV/M4V/MTS/M2TS 视频；HEIF 内嵌 EXIF、MP4 `mvhd` 容器时间；
- **上传安全**：本地 SSD staging、内联哈希、临时文件、不覆盖改名、上传后
  校验、`.temp`/批次 journal、中断恢复、源卡变化检测；
- **目标后端**：`sftp`、`local` 与原生可选 `webdav`（`nas-photosync[webdav]`
  extra；流式上传/下载哈希、MOVE 不覆盖、自签证书校验、账本共享与客户端
  流式导入/采纳）；
- **目录布局**：`flat` 与 `monthly`，账本记录相对路径；
- **反馈与集成**：桌面声音/通知/蜂鸣器降级；`hooks.commands` 外部命令钩子
  支持同步结果与 watch 控制流事件，可用于无头推送或同步后触发扫描；
- **平台**：Linux udev/systemd 自动触发、可选 `--automount` 只读自动挂载/
  服务退出自动卸载（已完成无头 Ubuntu 26.04 主链路实机验收，2026-12-18）、
  Linux/Windows 单次 `watch`、`watch --loop` 常驻、Linux 自动卸载；Windows
  不自动卸载；
- **运维命令**：`status`、`inspect`、`preview`（完全离线本地预览）、
  `verify-card`、`ledger pull/import/export`、`rebuild`、`reconcile`、
  `audit`（含媒体/时间/大小过滤）、`restore`、`ignore`、`config init/migrate`、
  `doctor`；
- **分发与系统集成**：PyPI wheel/sdist、Trusted Publishing、`nasphotosync system`
  udev/systemd 安装命令、Docker 镜像与 GHCR workflow、离线导入；
- **机器可读与双语**：`sync --json`、`status --json`、`verify-card --json`、
  `preview --json`；CLI/通知/安装脚本中英双语，日志固定英文。

已完成的主要实机验收：

- Linux 卡片识别、udev、普通 U 盘拒绝、自动卸载、快速跳过；
- 无头 Ubuntu 26.04 的 udev `--automount` 主链路（2026-12-18，本地构建
  wheel + 测试 venv）：root 安装 drop-in、逐卡 fstab 停用、udevadm trigger
  触发、只读挂载、strict 识别、1790 张快速跳过、50 张滚动校验、服务退出
  自动卸载，以及测试后系统集成恢复；详见
  [`design/card-detection-design.md`](design/card-detection-design.md) 第 18.6 节；
- Windows `watch` 全量回归（2026-12-11），以及 Python 3.12/3.13/3.14
  实机补充验证（2026-12-15）；
- 混合卡上的 HEIF 与 DCIM 视频（Nikon Z50 II，2026-12-14）；
- `verify-card` 只读核验（2026-12-15）；
- 正式 PyPI 的 Linux `pipx` 安装/升级/卸载、PyPI 元数据复核、Linux
  Python 3.12/3.13 真实卡 + NAS 同步，以及 `system install-udev` /
  `install-timers` 真实 root 安装、触发、锁串行与卸载验收（2026-12-16）；
- PyPI 0.5.2 发布：TestPyPI 演练、正式发布、GitHub Release、GHCR 镜像，以及
  `uv tool` / `pipx` 安装升级与真实相机卡 + NAS 同步验证（2026-12-16）；
- PyPI 0.6.0 发布（2026-12-18）：包含原生 WebDAV 后端与无头 `--automount`，
  完成 TestPyPI 演练、正式发布、GitHub Release 与 GHCR 镜像发布，并验证
  `uv tool` / `pipx`（含 `[webdav]` extra）安装、版本与配置模板可用；
- PyPI 0.7.0 发布（2026-12-18）：包含 `preview` 本地预览、WebDAV 客户端
  流式导入/采纳、`transfer.rename.*` 改名安全重试与 `WITH_WEBDAV` 构建参数，
  完成 TestPyPI 演练、正式发布、GitHub Release 与 GHCR 镜像发布，并验证
  `uv tool` / `pipx` 安装与版本可用；
- NAS Docker 部署（fnOS，D-01–D-21，2026-12-14）；
- 原生 WebDAV 后端（fnOS，2026-12-16；少量条件性未覆盖项与部署注意事项见
  [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md)）；
- Linux/Windows 单元与集成测试、Python 3.12–3.14 测试矩阵。

> 2026-12-19 完成一轮本地静态安全审计，另见 §4.4 安全加固待办（S0/S1/S2
> 阶段）。S0 项涉及本机执行、本地文件越界、root 信任边界与发布供应链，已在
> 2026-12-19 全部完成；S1 的 SEC-05～SEC-12 已在 2026-12-19 完成；S2 的
> SEC-13/SEC-14 已在 2026-12-20 完成。S0/S1/S2 与 SEC-01～SEC-14 均已全部完成，
> 该清单不代表当前功能回退。

---

## 2. 状态与优先级约定

| 类别 | 含义 |
|---|---|
| **已完成** | 代码、测试、文档已交付，并达到对应设计文档的验收条件 |
| **待完成** | 方向已经确认或工作已部分完成，仍需收尾、补验收或补文档；不代表已排期到某一版本 |
| **候选 / 待评估** | 已讨论或留有设计入口，但尚未承诺实现；需要先确认需求和成本 |
| **暂缓** | 明确当前不做；未来条件变化时可重新评估 |
| **非目标** | 已确认不属于本项目范围，见 [`project-positioning.md`](design/project-positioning.md) 第 7 节 |

优先级约定：

- **P0**：可信拷贝底线，任何版本不得回退；
- **P1**：发布收尾、可靠性与可运维性验证；
- **P2**：可选增强或依赖特定硬件/环境的验证。

---

## 3. 已完成功能索引

实现细节、配置语义和验收记录以对应设计文档为准，本页只做入口。

| 功能 | 设计文档 | 验收/备注 |
|---|---|---|
| 账本、删除/恢复、审计、多机合并 | [`design/ledger-design.md`](design/ledger-design.md) | 已实现；跨主机并发协调为低优先级候选 |
| 快速跳过与滚动校验 | [`design/fast-skip-design.md`](design/fast-skip-design.md) | Linux、Windows 已实测 |
| 相机卡识别、udev、`--automount` 自动挂载/卸载、卷枚举、`inspect` | [`design/card-detection-design.md`](design/card-detection-design.md) | 基础识别与 udev Linux 已验收；Windows `watch` 已回归；`--automount` 已实机验收主链路（2026-12-18，见设计文档 18.6） |
| `watch` 生命周期与平台差异 | [`design/watch-mode-design.md`](design/watch-mode-design.md) | Linux/Windows 已验收 |
| 声音、桌面通知与蜂鸣器降级 | [`design/audio-notification-design.md`](design/audio-notification-design.md) | Linux/Windows 已实测 |
| 外部命令钩子与无头通知接入 | [`design/command-hooks-design.md`](design/command-hooks-design.md) | 代码与自动化测试完成 |
| 上传安全、不覆盖、校验、中断恢复 | [`design/upload-safety-design.md`](design/upload-safety-design.md) | 已实现；含远端改名超时与安全重试（`transfer.rename.*`，探测状态后才重试，绝不覆盖最终文件） |
| 目标后端 `local` / `sftp` / `webdav` | [`design/backend-architecture.md`](design/backend-architecture.md) | 已实现；WebDAV 为可选 extra，Phase 5 fnOS 实机验收已完成；客户端导入/采纳于 2026-12-19 完成 fnOS 实机复测（见测试计划） |
| 照片目录布局 `flat` / `monthly` | [`design/photo-layout-design.md`](design/photo-layout-design.md) | 已实现 |
| 媒体格式与时间来源 | [`design/media-support.md`](design/media-support.md) | 混合卡 HEIF/视频已验收 |
| `verify-card` 只读核验 | [`design/verify-card-design.md`](design/verify-card-design.md) | 已实现并实机验收 |
| Docker 部署与热插拔 | [`design/docker-deployment-design.md`](design/docker-deployment-design.md) | fnOS 已实机验收 |
| PyPI 分发与 `system` 安装命令 | [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) | 0.7.0 已发布到 PyPI（2026-12-18）；发布后验收已完成 |
| 相册集成策略（external library/index + hook） | [`design/library-integration.md`](design/library-integration.md) | 决策已确认，不内置上传适配 |
| `preview` 本地只读预览与在线 dry-run 收紧 | [`design/preview-design.md`](design/preview-design.md) | 已实现（2026-12-18）：完全离线、只读本地缓存/清单、不触发反馈/钩子；在线 dry-run 不再向 NAS 写入 |

---

## 4. 待完成（已确定方向，但尚未完成）

以下事项不阻塞当前版本日常使用，但应在条件具备时收尾，并把结果写回对应设计
文档或验收记录。

### 4.1 发布后收尾与系统集成验收（P1）

| 项目 | 当前状态 | 下一步 |
|---|---|---|
| 正式 PyPI 安装补充验证 | 已完成（2026-12-16）：临时 `HOME`/`PIPX_HOME` 中从正式 PyPI 用 `pipx`（Python 3.14.10）安装 `0.5.1`、`pipx upgrade`（已最新）、强制重装、卸载，并确认可执行文件移除且配置/状态保留；PyPI JSON API 核对版本、Python 下限、许可证、分类、项目链接、README 绝对链接及 wheel/sdist SHA-256 | 无；发布新版本时按 `release.md` 复核升级 |
| `system install-udev` 真实 Linux 安装 | 已完成（2026-12-16，正式 PyPI pipx 环境 + root）：真实安装更新原有源码版规则/服务并生成备份，路径指向已安装命令；重复安装幂等；`udevadm trigger --action=add` 模拟插卡成功触发服务并完成 1790 文件快速跳过、100 张滚动校验与自动卸载；`uninstall-udev` 移除受管文件；测试后恢复原源码版文件且 SHA-256 与测试前一致。实体普通 U 盘（Samsung Flash Drive，NTFS + vfat 双分区）插入后 udev 自动触发两个服务实例，均 `Result=success`、`ExecMainStatus=0`，检测为非相机卡后静默跳过，无 NAS/上传/账本/反馈/卸载日志，U 盘保持挂载；正式 PyPI 0.5.1 的 `sync --udev sda1/sda2 --json` 均返回 `not_camera_card`、`exit_code=0` | 无 |
| `system install-timers` 真实启用 | 已完成（2026-12-16，正式 PyPI pipx 环境 + root）：两个 timer `enabled`/`active`，`list-timers` 显示每日 03 点与每周一 04 点计划；真实 `reconcile.service` 运行成功；持锁时服务为 `activating`，释放后 `Result=success`、`ExecMainStatus=0`；`uninstall-timers` 移除 4 个单元且账本文件数与配置 SHA-256 不变，配置/缓存/账本保留；测试后恢复测试前状态（timer 不存在、原 udev 文件恢复） | 无 |
| `system install-udev --automount` 实机验收 | 已完成主链路实机验收（2026-12-18，无头 Ubuntu 26.04 + 本地构建 wheel + 测试 venv）：root 安装 drop-in、停用逐卡 fstab、udevadm trigger 触发、只读挂载 `/dev/sdb1`、strict 识别、1790 张 trusted 快速跳过、50 张滚动校验、服务退出自动卸载均通过，测试后恢复原系统集成与配置；详见 [`design/card-detection-design.md`](design/card-detection-design.md) 第 18.6 节 | 无；0.6.0 已随版本发布；不同 UUID 换卡、普通 U 盘清理与同步失败卸载由自动化测试覆盖，具备物理硬件时可补实机 |

### 4.2 实机验收缺口（P1，具备硬件时补）

| 项目 | 已有证据 | 待补内容 |
|---|---|---|
| 真实 RAW-only 卡 | 混合卡 NEF 已上传；Windows 复制 18 个 NEF 的补充验证通过 | 纯 RAW 卡识别、时间、上传、账本、二次去重实机验收 |
| 纯 HEIF-only 卡 | 混合卡含 `.HIF` 已验收；Windows 合成 HEIF 样本通过 | 纯 HEIF 卡实机验收 |
| 纯 DCIM 视频-only 卡 | 混合卡含 MOV 已验收；Windows 合成 MP4/MTS/M2TS 通过 | 纯视频卡与 MTS/M2TS 回退 mtime 的实机验收 |
| 多张相机卡同时插入告警 | 代码与单测覆盖“只处理第一张 + WARNING” | 使用两张物理卡验证 udev 与 `watch` 行为 |

### 4.3 其他环境与硬件验收（P2，按需）

| 项目 | 当前状态 | 说明 |
|---|---|---|
| Linux Python 3.12/3.13 真实同步 | 已完成（2026-12-16）：Linux 上用 Python 3.12.16 / 3.13.18 从正式 PyPI 安装 0.5.1，对真实相机卡（1790 个媒体文件）与 NAS 完成 `inspect` + `watch` 同步，快速跳过与滚动校验通过、退出 0 | 无 |
| Windows 固定盘读卡器 / BusType 失败（R-06） | 无对应硬件，BLOCKED | 显式 `--mount-point` 已验证；有硬件时补验收 |
| 专用蜂鸣器硬件 | Windows `winsound.Beep` 已确认可听；Linux 专用蜂鸣器后端未实机验证 | 无头机器已有基本蜂鸣器提示；专项无头系统/硬件验收优先级较低 |
| 其他 NAS 厂商（群晖/威联通等） | 仅 fnOS 完成 Docker 验收 | 验证挂载路径、权限、`/run/udev` 与 fast-skip |
| ARM64 容器镜像 | 未构建；CI 当前只出 `linux/amd64` | 属于多架构构建增强，见候选列表 |
| Docker 大视频/长时间运行 | 未验证直传大视频与 >24h 常驻 | 按需补 Docker 验收 |
| 容器重建后的完整状态恢复 | 仅验证 `host_id` 保持 | 补 `/state`、`/cache`、outbox、journal 恢复验证 |
| fnOS Docker GUI 流程 | 只按 SSH + Compose/CLI 验收 | 按 GUI 流程补验收 |

### 4.4 安全加固（S0/S1/S2，全部完成）

2026-12-19 完成一轮本地静态安全审计（报告保存在本地
`docs/dev/archive/2026-12-19-security-audit-report.md`，不入库）；发现的
可执行待办、验收项与实现记录统一维护在
[`security-hardening.md`](security-hardening.md)。S0/S1/S2 三个阶段均已完成：
SEC-01、SEC-02、SEC-03、SEC-04 于 2026-12-19 完成（S0 阶段完成），
SEC-05、SEC-06、SEC-07、SEC-08、SEC-09、SEC-10、SEC-11、SEC-12 于 2026-12-19
完成（S1 阶段完成），SEC-13、SEC-14 于 2026-12-20 完成（S2 阶段完成）。

| 批次 | 阶段 | 主题 | 待办入口 | 状态 |
|---|---|---|---|---|
| 第一批：信任边界与发布链 | S0（对应 P0 投入） | SEC-01 SFTP 批处理命令注入与文件名校验；SEC-02 账本路径穿越与 `host_id` 校验；SEC-03 自动挂载 root helper 与安装脚本信任边界；SEC-04 CI/发布供应链固定 | [`security-hardening.md`](security-hardening.md) §3 SEC-01～SEC-04 | 已完成（SEC-01、SEC-02、SEC-03、SEC-04 均已完成；S0 阶段完成） |
| 第二批：核心加固 | S1（对应 P1 投入） | SEC-05 账本完整性与 outbox 原子性；SEC-06 本地文件权限/配置/锁；SEC-07 SSH/WebDAV 校验与凭据；SEC-08 外部命令、挂载与脚本参数；SEC-09 Docker 工作流与镜像；SEC-10 输入资源上限；SEC-11 文件名与终端/日志转义；SEC-12 快速跳过与 `verify-card` 信任边界 | [`security-hardening.md`](security-hardening.md) §3 SEC-05～SEC-12 | 已完成（SEC-05、SEC-06、SEC-07、SEC-08、SEC-09、SEC-10、SEC-11、SEC-12 均已完成；S1 阶段完成） |
| 第三批：纵深防御与收尾 | S2（对应 P2 投入） | SEC-13 数值解析、watch 信号与 Windows 开发脚本健壮性；SEC-14 Compose、发布标签与文档/验收收尾 | [`security-hardening.md`](security-hardening.md) §3 SEC-13、SEC-14 | 已完成（SEC-13、SEC-14 均已完成；S2 阶段完成） |

执行规则：

- 每完成一个工作包，在 [`security-hardening.md`](security-hardening.md) 勾选
  复选框并补实现记录，同时更新本表状态；
- 涉及用户可见行为变化时同步 `docs/user/` 中英镜像与对应设计文档；
- 发布前遵循 [`release.md`](release.md) 中新增的安全门禁：确认 S0 项已完成或
  明确记录暂缓理由。

---

## 5. 候选 / 待评估（方向已讨论，尚未承诺）

以下项目没有确定的实现承诺或版本安排；决定要做时，应先更新对应设计文档并
写清验收标准。当前承诺仍是“不损坏、不误复用”，而不是跨主机去重。

| 方向 | 项目 | 现状与决策点 |
|---|---|---|
| 并发与多机 | 多机并发协调/claim（P2，低优先级） | 同一张物理卡不会同时插入两台机器，典型部署是每次只把一张卡插入一台机器、多张卡也逐张处理；真实并发是多台机器各自同步不同的卡，或同一张卡在前一跳账本未同步时换机，结果至多是重复读取/传输和重复事件，不会损坏或覆盖。候选方向是 NAS 原子 `mkdir` 协调并处理 stale/TTL、NFS/SMB 原子性与续期；只有实际观察到重复耗时成为问题时再评估 |
| 触发与队列 | 多卡顺序队列 | 已有草案 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md)；当前单卡 + `watch --loop` 串行等待，需确认是否有足够多卡需求 |
| 目标后端 | `rclone` backend | 候选；用于不挂载时覆盖 SMB/WebDAV/S3，尚未做需求与安全语义评估 |
| 上传策略 | `target_temp` 卡 → 目标 `.temp` 流式策略 | 当前只有 `stage`/`direct`；需评估目标端权限、校验与中断恢复复杂度 |
| 媒体 | MTS/M2TS 容器时间解析 | 当前 MP4/MOV/M4V 解析 `mvhd`，MTS/M2TS 回退 mtime；需评估是否值得解析复杂容器 |
| 媒体 | `include_sidecars` 配置 | 默认不复制侧车文件，`inspect`/`sync` 会统计告警；未来可按需增加开关 |
| 媒体 | Sony XAVC/AVCHD/`MP_ROOT` 目录 | 当前只扫描 `DCIM`；属于独立范围扩展，需另行评估 |
| 钩子 | `started` / `ejected` 事件 | 第一版只提供 sync 结果和 watch 失败事件；名字已保留，按需追加 |
| 诊断 | `nasphotosync feedback-test` | 是否增加一个现场确认声音/通知可用性的诊断命令，尚未决定 |
| 平台 | 多架构 Docker 镜像（arm64） | 当前 CI 只出 `linux/amd64`；需确认目标 NAS 硬件与构建成本 |
| 平台 | macOS 适配 | 不承诺；保留可移植性，买 Mac 后再评估 `/Volumes`、`diskutil`、`launchd` 等 |
| 快速跳过 | RAW/固定大小格式专门策略、阶段计时基线 | 当前正确性已覆盖；性能优化与更强内容指纹属于待评估改进 |

---

## 6. 暂缓与非目标

### 6.1 当前明确暂缓

- 多卡顺序队列（单卡优先）；
- 多架构镜像（arm64）；
- 平台适配中的 macOS 功能开发与测试；
- 大范围性能优化和算法重写。

"暂缓"不等于放弃，只是当前阶段不投入；重新评估时先确认真实需求、数据
安全边界和验收条件。

### 6.2 非目标

见 [`design/project-positioning.md`](design/project-positioning.md) 第 7 节。
核心非目标：

- 相册/GUI/AI/人脸/标签；
- PTP/MTP 直连相机或手机；
- 格式化/擦卡/删卡；
- 多目标/第二份副本/云备份；
- 手机备份/通用文件同步/多用户；
- MHL/ASC MHL/PDF 报告；
- 专业视频格式（MXF/CRM/ProRes RAW 等）；
- Immich/PhotoPrism 直接上传；
- 原生 SMB/FTP 后端：NAS 不开 SSH 时用 WebDAV，SMB/NFS 用操作系统挂载 +
  `local`；
- 存量目录布局迁移/重排：布局只影响新上传，`flat` 与 `monthly` 混存受支持，
  见 [`design/photo-layout-design.md`](design/photo-layout-design.md) 第 8 节；
- Windows 自动卸载。

---

## 7. 工作原则

### 7.1 发布原则

- 每次发布先保证 P0 安全项，再谈新功能；安全加固待办按
  [`security-hardening.md`](security-hardening.md) 的 S0/S1/S2 阶段推进，
  S0/S1/S2 与 SEC-01～SEC-14 当前均已全部完成；每次发布仍须按
  [`release.md`](release.md) 确认 S0 项与当前适用安全项已完成，或明确记录
  暂缓理由；
- 用户可见行为变化同步更新 `docs/user/`（中英）与 `docs/dev/` 对应设计；
- 路线图是方向性说明，不承诺版本时间；发布操作见 [`release.md`](release.md)；
- 推送、打 tag 与合并 PR 需要当次明确授权。

### 7.2 竞品借鉴原则

- 借工程细节：no-overwrite、fsync、read-back、journal、目录预览、模板、通知；
- 不借产品边界：GUI、MHL/PDF、多目标、相册、PTP/MTP、格式化；
- 不正面竞争“拷卡速度/多盘/DIT”；
- 把账本、删片不重传、多机、缓存重建放在第一屏。

详细参照：[`design/competitive-reference.md`](design/competitive-reference.md)。
