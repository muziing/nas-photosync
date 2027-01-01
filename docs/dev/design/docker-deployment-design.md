# Docker 部署设计

> 文档类型：设计说明
> 状态：当前
> 最后更新：2027-01-01
> 读者：维护容器镜像、调整部署方式或排查 NAS 容器问题的开发者
>
> 相关文档：
> [`backend-architecture.md`](backend-architecture.md)（目标后端契约）、
> [`upload-safety-design.md`](upload-safety-design.md)（落盘与校验）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch --loop` 生命周期）、
> [`card-detection-design.md`](card-detection-design.md)（卡识别与卷枚举）、
> [`fast-skip-design.md`](fast-skip-design.md)（卡片标识与快速跳过）、
> [`../release.md`](../release.md)（发布操作与镜像 digest 升级）、
> [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)（实机验收记录）、
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)（用户安装步骤）

---

## 1. 目标与范围

容器部署面向“读卡器直接插在 NAS 上”的场景：容器读取宿主已挂载的卡，用 `backend: local` 把照片与账本写到 NAS 的持久目录，用 `watch --loop` 常驻等待下一张卡。

目标：NAS 上不安装 Python、uv 或项目代码，只需要 Docker；运行期不联网（镜像自带 venv 与依赖），也不在目标机器上构建；不使用 privileged、不挂载 Docker socket、不运行 udev；与既有 SSH/SFTP 部署共享同一套账本语义与相对路径约定。

非目标：容器内挂载/卸载卡片（由 NAS 宿主负责）；多卡并发队列；跨主机目标锁；官方发布带原生 WebDAV 的独立镜像 tag（默认镜像保持基础安装；Timezone extra 作为独立官方镜像变体发布，WebDAV 仅提供 `WITH_WEBDAV=1` 本地构建参数，两个构建参数可独立或组合使用）；多架构发布（CI 暂只产出 linux/amd64）。

---

## 2. 镜像结构

`Dockerfile` 采用三阶段构建：uv 镜像阶段只提供 uv/uvx；builder 阶段基于固定 digest 的 Python slim 镜像，复制 uv、项目元数据与源码，以关闭缓存和字节码编译的方式将锁定依赖安装到 `/app/.venv`；runtime 阶段同样基于固定 digest 的 Python slim 镜像，安装运行所需最小系统包（ca-certificates、libimage-exiftool-perl（提供 exiftool）、openssh-client、tzdata），创建非 root 运行用户与持久化目录，只从 builder 复制 `.venv` 与 `LICENSE`，不把 uv/uvx、uv 缓存、源码、锁文件或 `.pyc` 带入最终镜像。程序目录保持 root 所有且不可写，入口为 `nasphotosync`，默认命令为 `watch --loop --config /config/config.yaml`。

设计要点：

| 决策 | 原因 |
|---|---|
| 基础镜像用全局 ARG 并固定 `tag@sha256:` | 默认保持上游地址与不可变内容；网络受限环境用 build-arg 指向镜像站，覆盖时仍保留 digest |
| builder 与 runtime 分离，只复制 `.venv` 与 `LICENSE` | 运行期不需要 uv/uvx、源码、锁文件或项目元数据，避免构建工具与构建残留进入最终镜像 |
| `uv sync --locked --no-dev --no-editable --no-cache` | 不安装 dev 依赖；校验锁文件一致；不保留 uv 下载/解压缓存；依赖装进镜像 venv，运行期不需要源码目录或联网；按 `WITH_WEBDAV` / `WITH_TIMEZONE` 追加对应 `--extra` |
| `UV_COMPILE_BYTECODE=0` | 安装阶段不生成 `.pyc`，减少镜像体积；运行期仍设置 `PYTHONDONTWRITEBYTECODE=1`，常驻容器首次导入的编译开销可忽略 |
| 程序目录保持 root 所有 | 运行用户对程序与 venv 不可写，容器内进程无法改写代码 |
| apt 包不固定到 Debian 精确版本 | Debian 仓库会移除被安全更新替代的旧版本；基础镜像已由 digest 固定，apt 源使用签名元数据，只安装最小包集合 |
| 保留 exiftool | 容器内即可运行账本导入，不依赖宿主机 |
| 保留 openssh-client | SFTP 后端仍可在容器中使用；local 后端不需要，但保留兼容 |
| 非 root 用户 | 以宿主 UID/GID 运行，避免照片变成 root 所有 |
| `WITH_WEBDAV` / `WITH_TIMEZONE` 只接受 0/1 | 默认基础安装（不含 WebDAV 与 timezone extra）；分别显式设为 1 才安装对应 extra，可同时启用；timezonefinder 会引入 numpy 等依赖使镜像明显变大；非法值构建失败 |
| 官方发布 Timezone 变体，不发布官方 `-webdav` tag | 默认镜像保持精简；基于 GPS 坐标的时区查询是正式能力，单独发布 `-timezone` 变体便于直接拉取；WebDAV 容器只是边缘补充，仅保留本地构建；官方发布矩阵因此增加一个体积更大的镜像变体，GHCR 存储与构建时间增加 |

基础镜像 digest 的具体值与升级命令以 `Dockerfile`、资产测试和 [`../release.md`](../release.md) 为准；升级时需同时更新 tag 与 digest，并同步更新测试。镜像构建需要网络（基础镜像 + PyPI），运行期不需要。

---

## 3. 运行时契约

### 3.1 挂载

| 宿主 | 容器 | 读写 | 原因 |
|---|---|---|---|
| config/ | /config | 只读 | 配置不含在镜像内，修改后重启容器生效 |
| state/ | /state | 读写 | SQLite、manifest、账本镜像、outbox、journal、host_id |
| cache/ | /cache | 读写 | staging 暂存与内联哈希 |
| 照片库 | /photos | 读写 | `destination.local.photos_dir` |
| 账本 | /ledger | 读写 | `destination.local.ledger_dir` |
| 卡挂载父目录 | /cards | 只读 | `source.scan_roots`，由宿主负责挂载 |
| /run/udev | /run/udev | 只读 | 让容器内读取卡的文件系统 UUID |

```text
宿主机 NAS                                      容器（非 root，根文件系统只读）
├── /vol.../cards  ──只读 bind(+rslave)──►  /cards（source.scan_roots）
├── config/        ──只读 bind──────────►  /config/config.yaml
├── state/         ──读写 bind──────────►  /state（SQLite/清单/outbox/镜像/journal）
├── cache/         ──读写 bind──────────►  /cache（staging 暂存）
├── photos/        ──读写 bind──────────►  /photos（destination.local.photos_dir）
├── ledger/        ──读写 bind──────────►  /ledger（destination.local.ledger_dir）
└── /run/udev      ──只读 bind──────────►  /run/udev（卡片 UUID → fast-skip）
```

配置与照片目录只通过挂载进入容器：镜像只复制程序与依赖，构建上下文排除文档、测试、脚本、开发工具、Git、本地笔记、环境文件、配置、数据库、密钥、日志与缓存等敏感或开发产物。个人路径不会被打进镜像层。

### 3.2 配置与路径

配置由 `nasphotosync config init --profile nas-docker` 生成，宿主持久化后只读挂载；容器内 `--config /config/config.yaml` 指向它。`source.scan_roots`、`destination.local.photos_dir` / `ledger_dir`、`state.dir`、`cache.dir` 全部是容器内路径；宿主真实路径只出现在 compose 的挂载左侧。账本事件里的 `name` 始终相对照片根目录，因此同一份 NAS 账本可以同时被 SSH/SFTP、原生 WebDAV 与容器 local 上传复用，不会因为部署方式切换而重传。

---

## 4. 权限模型

容器以非 root 运行，UID/GID 必须与宿主照片/账本目录属主一致。NAS 若用附加组控制外接存储，用 `group_add` 追加对应 GID。外接存储的父目录必须可穿越：例如 fnOS 的 `/vol00` 默认不可访问，只授予穿越位（如 711）即可，不授予列目录。不要用 `chmod 777` 解决权限问题，优先对齐 UID/GID 或组。

安全基线：`no-new-privileges: true`、根文件系统只读、丢弃全部 capability、限制容器进程数、卡目录只读、不使用 privileged、不挂载 Docker socket。根文件系统只读时仅 bind mount 的持久目录和 `/tmp` tmpfs 可写；程序目录归 root 所有不可写。WebDAV 导入/校验临时文件较大时需按最大单文件调大 `/tmp` 或改用专用持久卷。直接 `docker run` 时也建议传入只读根文件系统、丢弃 capability、no-new-privileges 与 `/tmp` tmpfs。

fnOS 实测结论：数据卷上的 POSIX 权限可能看似严格，但厂商 ACL 对特定 UID 放行；外接存储没有这层兜底，因此需要附加组与父目录穿越位。具体验收环境见测试计划，不把验收值当作固定契约。

---

## 5. 相机卡与热插拔

### 5.1 宿主挂载与传播

NAS 把卡挂到厂商决定的目录，挂载名不稳定，同一张卡可能变化，配置不应写死具体子目录。compose 对卡挂载父目录使用只读 bind + `rslave` 传播，容器启动后插入/拔出卡片会被容器内看到。`source.discovery: fs` + `source.scan_roots: ["/cards"]` 寻找含 `DCIM` 的目录，不依赖容器内 lsblk。`source.eject: never`：容器不尝试卸载宿主的卡。

### 5.2 卡片标识与快速跳过

快速跳过依赖稳定卡片标识。Linux 上标识来自挂载文件系统 UUID，而容器内读取 UUID 需要 udev 数据库：

| 是否挂载 /run/udev | 卡片标识 | 行为 |
|---|---|---|
| 挂载（推荐） | `linux-uuid:<UUID>`，可靠 | fast-skip 命中，重复插卡数秒完成 |
| 未挂载 | unknown | 每次全量哈希，并把同等大小的临时数据写进缓存 |

`source.card_id: "off"` 只用于完全读不到 UUID 的环境，它意味着主动放弃快速跳过，不是容器默认建议。实测性能量级见 [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)。

---

## 6. 分发与版本

| 渠道 | 实现 | 适用 |
|---|---|---|
| GHCR 预构建（默认） | 仅推送 `v*` 标签触发发布；PR（修改 Docker 相关文件）/手动触发运行无凭据冒烟（覆盖默认、WebDAV、Timezone 三个变体） | NAS 可访问 ghcr.io 或镜像站 |
| GHCR Timezone 变体 | publish job 以 `WITH_TIMEZONE=1` 同时构建；tag 在默认标签后追加 `-timezone`（稳定版本含 `<major>.<minor>-timezone` 与 `:latest-timezone`） | 需要仅凭 GPS 坐标查询所在地时区的用户 |
| 离线导入 | `scripts/export-image.sh` 导出压缩包，目标机 `docker load` | NAS 不联网、内网部署 |
| 本地构建 | `docker build`，网络受限时配合 build-arg 与 host 网络；本地补丁可使用 `-local-timezone` 等 tag | 开发验证、定制镜像（如 WebDAV+Timezone） |
| 可选 WebDAV 构建 | `--build-arg WITH_WEBDAV=1`，tag 使用 `-local-webdav` 后缀；可与 `WITH_TIMEZONE=1` 组合 | 容器不在 NAS 本机或目标目录无法方便 bind mount 的边缘场景 |

版本约定：发布镜像 tag 由 CI 从 Git 标签生成；本地补丁镜像使用 `-local` 等后缀，不覆盖发布 tag。稳定版本默认镜像更新 `:<version>`、`:<major>.<minor>` 与 `:latest`，Timezone 变体同时更新 `:<version>-timezone`、`:<major>.<minor>-timezone` 与 `:latest-timezone`；预发布版本只发布明确的 `:<version>` 与 `:<version>-timezone`，不移动 latest/minor 及对应 `-timezone` tag。发布 job 在登录/推送前校验 tag 提交位于主分支历史且 tag 与项目版本一致；发布镜像附带 provenance 与 SBOM attestation。所有 Actions 固定完整 commit SHA，依赖更新由 Dependabot 创建 PR 后人工审核；workflow 顶层最小权限，发布权限只授予发布 job。具体操作与复核命令见 [`../release.md`](../release.md)。

compose 用镜像变量指定镜像，默认跟随稳定 latest；需要可复现部署时固定到具体版本 tag。compose 示例不含 `build:`，升级靠镜像 tag，NAS 上不要用 `up --build`。仅构建 linux/amd64；要支持 ARM NAS 时改 workflow 平台并确认 QEMU/binfmt 与依赖 wheel 可用性。

---

## 7. 健康检查与日志

镜像内置健康检查：`doctor --offline --json`，失败会让 Docker 标记 unhealthy。配置 `logging.file: ""` 时不写日志文件，日志只写 stderr，由 Docker 收集。compose 必须配置 json-file 轮转，否则常驻容器日志会无限增长。轮询日志已降噪：等待下一张卡时不再每秒输出检出日志，只在状态变化时记录 INFO。

---

## 8. 升级、回滚与数据安全

升级只替换镜像与容器，状态、照片库、账本目录不动。从使用 V1 账本的版本升级到 V2 账本版本前，需要先在宿主机按用户账本恢复文档迁移账本并重建本地缓存；迁移工具不随镜像分发，容器内也无法运行。账本是唯一真相；状态丢失后可以从账本重建，代价是重新哈希卡片。不要删除 outbox，它保存尚未推送的账本事件。回滚只需把 compose 的 image 指回旧 tag 并重新创建容器。首次部署到生产照片库前，建议先用临时照片目录 + 账本副本演练，确认权限、去重与账本写入无误后再切换。

---

## 9. 已验证边界与未覆盖项

已在 fnOS 上完成 Docker 部署主链路验收：镜像构建/导入导出、离线 doctor/status、真实卡识别与同步、二次同步 fast-skip、审计与导入、常驻循环与停止信号、健康检查、热插拔、compose 生命周期。默认、WebDAV 与 Timezone 变体镜像内容检查、SEC-09 镜像固定与运行期加固、SEC-14 发布标签与 Compose 进程数限制已通过本地/静态契约验证。详细步骤、环境与结果见 [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)。

未覆盖或部分验证：NAS 本机 Docker 内原生 WebDAV 完整复测（开发机 Docker 已部分验证）；SEC-09 加固后 compose 在真实 NAS 上的完整长跑复测；GHCR 线上 attestation 已随 0.10.0 发布复核（默认与 Timezone 标签 digest 一致且包含 attestation manifest，2026-12-24），但异常与回滚流程未演练；其他 NAS 厂商与不同 UID 映射；ARM64；大文件/视频、长时间运行（>24h）、容器重建后的完整恢复；仅图形界面管理流程；多卡并发与跨主机目标锁。缺口优先级见 [`../roadmap.md`](../roadmap.md)。

---

## 10. 设计决策记录

| 决策 | 理由 | 代价 |
|---|---|---|
| 容器用 local 而非容器内 sftp | 不依赖 SSH、不暴露密钥；路径直接可审计 | 需要宿主把卡与目录挂载进来 |
| 保留 staging 而非直传 | 复用既有校验/journal/不覆盖改名语义，失败可重试 | 首次同步需要一份缓存写入 |
| 只读挂载 /run/udev | 恢复卡片 UUID 与 fast-skip，不暴露块设备 | 依赖宿主有 udev 数据库 |
| 不在容器内跑 udev | 容器没有 systemd/udev 管理权限，越权风险高 | 热插拔依赖 bind propagation |
| 日志轮转放在 compose | 由部署方决定保留策略，应用不绑定宿主机 | 用户必须显式配置 |
| NAS 内路径 + 相对账本 | SSH 与 Docker 共享账本，切换部署方式不重传 | 要求照片根目录语义一致 |
| Timezone extra 以独立官方镜像变体发布 | 需要基于 GPS 坐标查询时区的用户可直接从 GHCR 拉取；默认镜像仍保持基础安装精简 | 官方发布矩阵增加一个体积更大的镜像变体（timezonefinder 会引入 numpy 等依赖） |
| WebDAV extra 只做本地构建参数 | 主力场景是 NAS 本机 local，WebDAV 是边缘路径；可与 Timezone 组合本地构建 | 需要 WebDAV 的用户需自行构建 |
| 基础镜像 tag + digest 固定，apt 不精确锁版本 | 防止上游 tag 漂移；apt 仓库不保留旧版本，精确锁版本会使构建不可复现地失败 | 升级基础镜像需维护者核实 digest 并同步测试 |
| 运行期只读根文件系统 + 丢弃 capability + tmpfs | 容器内进程无法改写镜像代码或获得额外能力 | WebDAV 大文件临时空间受 tmpfs 大小限制 |
| Compose 限制进程数 | 降低 fork 炸弹或进程失控风险 | 极端并发扩展或外部钩子可能需要调大 |
| 发布标签使用 PEP 440 + latest=auto | 与 PyPI 版本标签一致；仅稳定版本移动 latest | 预发布需显式拉取预发布 tag |
| 发布 job 启用 provenance/SBOM | 镜像可追溯到构建材料与依赖清单 | 首次线上发布需实际复核 |
| 发布 job 只在推送 v* tag 时运行 | 防止手动触发或分支事件绕过版本发布语义 | 手动触发只用于冒烟 |
| publish 校验 tag 祖先与版本一致性 | 与 PyPI 发布保持同一供应链门禁 | 需要完整历史与版本校验步骤 |

---

## 11. 相关文档

用户安装与排障：[`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)；实机验收记录：[`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)；后端能力与扩展：[`backend-architecture.md`](backend-architecture.md)；落盘与校验语义：[`upload-safety-design.md`](upload-safety-design.md)；常驻循环与信号：[`watch-mode-design.md`](watch-mode-design.md)；发布操作：[`../release.md`](../release.md)。
