# 变更日志

本文件记录用户可见的变化。格式参考[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循`MAJOR.MINOR.PATCH`；0.x 阶段的 MINOR 版本可能包含行为调整。只记录软件行为与分发变化；文档同步随对应功能交付，不单列条目。

## [0.11.0] - 2027-01-01

### 新增

- 新增全局 `--license` 选项：输出 `GPL-3.0-or-later` 标识、版权声明、GPL 简短声明与完整许可证链接后直接退出，不读取配置、不访问 NAS、不触发默认 `sync`；
- 各级 `--help` 末尾新增在线文档、源码仓库与许可证标识，并根据界面语言选择中文根路径或英文 `/en/` 文档地址。

### 变更

- `--version` 在保持首行 `nasphotosync X.Y.Z` 稳定的前提下，追加版权、许可证标识、自由软件声明与无担保提示；
- 为所有子命令补充用途描述，并在 `ledger`、`config`、`system` 等命令组未指定子命令时输出当前层级帮助（退出码 2）；`ledger import` 未指定 `--from-nas` 时改为在参数解析阶段直接报错。

### 修复

- 修复中文界面下 argparse 自动生成的帮助标题、`-h/--help` 说明与参数错误仍显示英文的问题；
- 修复 `doctor` 人类可读输出与 `config init` / `config migrate` 用户可见提示未按界面语言本地化的问题；`doctor --json` 稳定字段与日志保持英文；
- 修复 `fast_skip.known` 写成未加引号的 YAML `off`（被解析为布尔 `false`）时告警并回退 `auto` 的问题，现在与 `source.card_id` 等字段一致按 `off` 处理。

## [0.10.0] - 2026-12-24

### 变更

- 账本事件升级为 V2：拍摄时间改为保存在 `captured_local`、`utc_offset_minutes` 与 `captured_at_utc`，并分别记录 `time_source` 和 `offset_source`，不再保存 IANA 时区名；旧程序拒绝 V2，新程序明确拒绝 V1，升级前需运行一次性迁移工具 `devtools/migrations/migrate_ledger_v1_to_v2.py`；
- 拍摄时间偏移依次从 EXIF `OffsetTime*`、GPS UTC 与本地时钟差、可选 Timezone Finder、同相机相邻会话和默认时区推导；视频容器 UTC 不再被其他照片的时区推断重新解释；
- `timezonefinder` 改为可选扩展 `nas-photosync[timezone]`，基础安装使用内置后备偏移来源；`doctor` 显示扩展是否可用；移除未使用的 `watchdog` 运行时依赖；
- `status --json` 的 `recent[].tz` 替换为 `recent[].utc_offset`；
- Docker 镜像新增可选 `--build-arg WITH_TIMEZONE=1` 以安装 `[timezone]` extra，默认镜像仍保持基础安装；官方 GHCR 同时发布带 `[timezone]` 扩展的 `-timezone` 变体（稳定版本含 `<version>-timezone`、`<major>.<minor>-timezone`、`:latest-timezone`，预发布只发 `<version>-timezone`）；WebDAV extra 仍仅支持本地 `WITH_WEBDAV=1` 构建，两个构建参数可组合，CI 冒烟同时构建并校验默认、WebDAV 与 Timezone 变体；
- Docker 镜像改为三阶段构建，默认镜像只保留运行时 venv 与 LICENSE，移除 uv/uvx、uv 缓存、源码、锁文件与 `.pyc`；默认镜像解压体积约 299 MB、导出约 109 MB（原约 460 MB / 194 MB），运行行为不变；
- 按职责整理仓库 `devtools/` 为 `checks/`、`release/`、`smoke/`、`probes/` 与 `ops/` 子目录，仅迁移文件并同步工作流、测试与文档引用，不改变开发校验、冒烟及发布工具的行为。

## [0.9.1] - 2026-12-22

### 修复

- 配置文件非 UTF-8（例如 ANSI/GBK 或 UTF-16）时给出可操作的本地化错误并返回退出码 2，支持 UTF-8 BOM，且 `config init --force`、`config migrate` 与交互向导不会覆盖原配置；
- 统一 Windows 下的日志、通知、外部钩子与 SFTP/账本传输编码：日志与临时文件固定 UTF-8/LF，钩子 stdin 不会在文本模式下转换为 CRLF，通知文本清理控制字符与孤立代理项并正确转义 Toast XML；
- `source.discovery: fs` 在 Windows 未配置 `scan_roots` 时记录告警并返回空候选，不再错误回退到 Linux 默认扫描目录；
- 修复 Linux systemd 触发服务向子进程注入错误 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS` 的问题（系统级 unit 的 `%U` 解析为 root UID），改由应用按实际运行 UID 探测桌面会话。

## [0.9.0] - 2026-12-21

### 新增

- 新增 `config init --interactive` 交互式配置向导：需要交互式终端，按所选后端询问必填字段与时区，支持已有配置预填与原地编辑、只读连通性探测、变更摘要和原子保存；WebDAV 密码只校验密码文件，不询问或写入密码；`--profile nas-docker` 会被拒绝并提示在宿主机生成模板；
- 新增 `feedback-test` 本地反馈诊断命令：支持 `--sound`、`--notification`、`--check-only` 与 `--json`，复用现有声音/桌面通知降级链，输出固定 JSON schema 与 0/1/2 退出码；不访问 NAS、不读写账本、不扫描卡片、不获取操作锁、不触发外部钩子；
- `hooks.commands` 新增 `started` 与 `ejected` 生命周期事件：`started` 在识别到相机卡并取得同步执行权后、扫描前触发，`ejected` 仅在程序实际成功自动卸载后触发；同一同步顺序固定为 `started` → 同步结果事件 → `ejected`，dry-run、良性跳过、锁冲突、卸载失败与不卸载场景不触发对应生命周期事件；
- `inspect` 增加只读卷与设备诊断信息：人类输出默认显示设备、传输类型与文件系统，`--verbose` 追加卷标、卷标识、只读状态、系统盘判断与发现来源；`inspect --json` 为每个卷追加固定字段的 `volume` 对象，缺失字段统一输出 `null` 且不省略 key；
- `preview --json` 在顶层追加 `classification.reasons` 分类原因统计（`schema_version` 保持 1，只追加字段）；新增 `preview --limit N`（默认 100，`0` 仅显示汇总）与 `--verbose` 分类原因统计，二者仅影响人类可读输出，JSON 始终返回完整候选列表。

### 变更

- 默认配置与 `config init --profile ...` 模板统一将必填字段（`destination.photos_root`、`destination.ledger_root`、`destination.sftp.host`、`destination.sftp.username` 等）留空，不再预填虚构值；`local` 后端也只在目录字段明确配置时使用对应路径并回退到已配置的全局目录，不再静默回退示例路径；旧模板占位符视为未配置，`doctor`、`watch` 与 `sync` 遇到未配置项时明确报错并提示运行 `nasphotosync config init --interactive`。

### 修复

- 修复 `audit --hash --adopt` 对已登记照片重复生成 `adopted` 事件的问题：local/SFTP 复用审计阶段已计算的哈希，仅对未登记且通过过滤条件的路径解析元数据并追加事件，WebDAV 保持单次流式扫描且只对未知路径解析元数据；认证、权限或网络错误中止且不写事件。

## [0.8.0] - 2026-12-20

### 新增

- 新增 `fast_skip.verified_ttl_days`（默认 0）：限制快速跳过对历史已确认条目的信任时间窗口；过期或时间异常条目不再快速跳过，`verify-card --quick`会将其记为未验证；
- `verify-card` 增加更明确的警告，区分远端仅确认文件存在与大小、未重新核对内容哈希的情况，并提示不可信的卡片清单或本地缓存；`--quick` 与 `--offline`模式的最高结论为 `likely_safe`。

### 变更

- 文件名与路径校验更严格：危险或非法文件名会被跳过或规范化，异常字符会在终端、日志与 JSON 输出中安全转义，日志不记录 GPS 位置；
- `host_id` 与账本校验更严格：非法旧 `host_id` 会告警并重新生成，旧本地状态不自动迁移；损坏或截断的账本/outbox 内容会保留但不推送，`verify-card`始终校验远端分段摘要；
- 本地敏感文件和目录权限自动收紧，权限或属主异常的缓存、清单会被隔离重建并暂时禁用快速跳过；`config init --force` 与 `config migrate` 失败时保留原配置，`doctor` 增加权限、属主与符号链接检查；
- SSH/WebDAV 连接校验更严格：显式关闭连接安全保护或交互式密码提示的配置会被拒绝，SSH/WebDAV 地址、端口与密码文件权限/符号链接会被校验；WebDAV、SFTP 以及媒体、账本等不可信输入增加资源上限并安全失败；
- 配置与 CLI 数值解析拒绝 `NaN`/`Infinity`、布尔、溢出和超范围值；`watch`非法间隔会以退出码 2 失败，`watch --loop` 支持信号中断（`SIGTERM` 退出 0、`SIGINT` 退出 130）；Windows 安装脚本拒绝控制字符并正确转义参数；
- 自动挂载安全边界收紧：`--automount` 使用独立的 root helper，只读挂载并收紧目录权限，拒绝路径穿越和非候选设备；已由 fstab/udisks 挂载的设备跳过且不误卸载，旧不安全配置自动迁移并备份，`uninstall-udev` 一并清理 helper；外部命令改用绝对路径与 `--` 参数；
- 容器与分发加固：Docker 镜像基础固定 digest，`/app` 不可写，Compose 示例默认只读根文件系统并限制权限与进程数；预发布镜像只发布明确版本 tag 并附带 provenance/SBOM；PyPI/Docker 发布前校验 tag 来源与版本一致，发布产物附带并复核校验和。

### 修复

- 修复 Windows 上文件身份判断不一致导致同步/`verify-card` 误判文件变化，以及本地后端上传后临时文件残留；
- 修复配置校验失败、`verify-card --json` 出错、锁路径不可用等情况下的错误输出与退出码，避免打印堆栈或输出损坏的 JSON；
- 修正 `inspect`/卡片识别统计与 `sync`/`preview` 计数不一致，以及 `doctor`在线检查重复校验与重复告警。

## [0.7.0] - 2026-12-18

### 新增

- 新增 `preview` 完全离线本地预览命令：扫描相机卡，基于本地账本缓存与卡片清单分类，输出 source → target 预览与目标目录汇总；不访问 NAS、不构建目标后端、不要求 OpenSSH/WebDAV extra/密码文件/host key，不哈希、不写清单/账本/outbox/缓存等业务状态（仅可能创建或更新本地操作锁与日志）、不卸载、不播放声音、不通知、不触发外部钩子；支持 `DEVICE`、`--mount-point`、`--full-hash`/`--no-fast-path` 与 `--json`（稳定 schema）；本地缓存/清单缺失或损坏时安全降级为「全部候选」并给出稳定 warning code；
- WebDAV 后端支持 `audit --hash --adopt` 与 `ledger import --from-nas`：无远端 shell 时由客户端流式下载计算 SHA-256 并解析元数据，每个候选文件只下载一次，临时文件用后即删；临时磁盘需容纳最大单文件，会产生下载流量；
- 新增 `transfer.rename.timeout_sec`（默认 60）、`transfer.rename.retries`（默认 1，额外重试次数）、`transfer.rename.retry_backoff_sec`（默认 1.0，固定退避）：远端最终放置/改名超时或不确定错误后先探测最终与临时文件状态，仅确认临时仍在且最终不存在时才重试，绝不覆盖已有最终文件；
- Docker 镜像新增可选构建参数 `WITH_WEBDAV=1`：默认镜像保持基础安装（不含 httpx），仅显式传入时安装 `[webdav]` extra，非法值构建失败；不发布官方 `-webdav` tag；CI 对默认/WebDAV 两种镜像变体做构建冒烟。

### 变更

- 在线 `sync --dry-run` / `watch --dry-run` 收紧为远端零写入：不再推送outbox、不再创建远端账本目录，账本拉取与目标可写预检均为只读；NAS 不可达或主机密钥缺失时提示改用完全离线的 `preview`；
- `source.policy`、`audit.hash_mode`、`destination.smb`、`destination.ftp`占位废弃：加载时告警并忽略，`config migrate --write` 可清理；
- `destination.backend: smb/ftp` 明确报「不支持」错误，不再静默回退 SFTP：原生 SMB/FTP 后端确认不做，NAS 不开 SSH 时用 `webdav`，SMB/NFS 用操作系统挂载 + `local`；
- `transfer.verify.mode: auto` 废弃：加载时告警并回退默认 `size` 校验（不再按 `off` 静默处理）；
- udev/systemd 集成模板统一为包内单一来源（`src/nas_photosync/udev/`、`src/nas_photosync/systemd/`）：源码安装脚本直接读取包内模板，`scripts/`不再保留副本；渲染改用 `@CLI_COMMAND@`/`@CLI_BIN_DIR@` 占位符，校验无残留占位符后原子替换目标单元；
- `scripts/export-image.sh` 默认输出名保留完整镜像 tag，避免版本号或`-local-webdav` 后缀丢失导致文件碰撞。

## [0.6.0] - 2026-12-18

### 新增

- 新增可选的无头 udev 自动挂载/卸载：`nasphotosync system install-udev
  --automount` 生成 systemd drop-in，在触发服务 `ExecStartPre` 以 root 将候选 exFAT/vfat/NTFS USB/mmc 分区只读挂载到`/run/nas-photosync/mnt/<device>`，在 `ExecStopPost` 自动卸载（无论同步成功、无新照片、非相机卡或失败）；换卡无需逐张配置 `/etc/fstab` UUID，已由 fstab/udisks2 挂载的设备跳过且不误卸载；源码脚本`scripts/install-udev.sh --automount` 同步支持；automount 模式建议`source.eject: never`，服务侧卸载不触发 `notify_ejected`；
- 新增原生 WebDAV 目标后端（可选依赖 `nas-photosync[webdav]`）：支持`destination.backend: webdav`、`config init --profile client-webdav`、HTTP/HTTPS 流式上传与下载哈希、临时文件 + `MOVE Overwrite: F` 不覆盖放置、自签证书校验与 `tls_server_name`、代理开关、账本同步、`verify-card`、`reconcile`、`audit --hash`，以及 `doctor`/`watch` 的 WebDAV 预检；
- WebDAV 无远端 shell：`audit --hash --adopt` 与 `ledger import --from-nas`在入口明确拒绝；无服务端哈希时冲突复用、`verify.mode: hash/sample` 与`audit --hash` 通过流式下载在客户端计算；
- 新增 `devtools/webdav_probe.py` 实机探测脚本与 `client-webdav` 配置模板。

## [0.5.2] - 2026-12-16

### 新增

- 新增顶层 `hooks.commands` 外部命令钩子，可用于无头通知或同步后触发外部扫描等自动化：支持同步结果事件 `success` / `no_photos` / `partial` /
  `failure` / `dry_run`，以及 `watch` / `watch --loop` 的失败事件`watch_config_error` / `watch_preflight_failed` / `watch_timeout`；
- 钩子通过 stdin JSON 与 `NASPHOTOSYNC_*` 环境变量传递结构化载荷；每条命令独立超时，失败或超时只记录日志，不影响同步结果、`watch` 退出码或良性跳过；非法配置条目会整条禁用并记录 WARNING；
- `doctor` 新增 `hooks` 预检，检查钩子配置是否有效以及可执行文件是否存在于`PATH`。

### 变更

- 整理 `scripts/`：面向用户的安装、诊断、启动与镜像导出脚本及公共库保留在`scripts/` 并随 sdist 分发；开发、CI、发布校验脚本和 Windows 验收工具统一迁到项目根目录 `devtools/`，不进入 sdist；
- 上传引擎在预检和上传入口真正执行 `transfer.require_atomic_rename`：目标后端缺少原子不覆盖能力时返回 `target_unsupported` 并拒绝上传，设为 `false`时记录警告并允许降级。

### 修复

- 修正卸载通知文案误用旧字段名 `storage.eject_after_sync` 的问题，改为当前配置字段 `source.eject`；
- 修正多机共享 NAS 账本场景的运行时告警与用户文档描述，明确无跨主机锁时只可能增加重复读取/传输和重复事件，不会覆盖或损坏最终文件；
- 移除已过时的 `scripts/e2e-test.sh`：它仍使用 v1 配置字段和旧版输出文案，且会触及生产配置对应的目标路径；端到端流程由集成测试覆盖。

## [0.5.1] - 2026-12-15

### 修复

- Windows 上子进程输出统一按 UTF-8 解码并替换非法字节，修复首次同步清理远端临时文件时因 GBK 代码页解码 UTF-8 输出而抛 `UnicodeDecodeError` 的问题；
- 日志 handler 过滤 `exifread` 输出的 GPS 字段调试记录，避免排障日志泄露拍摄位置；
- 补充对应单元测试（远端 UTF-8 解码、EXIF GPS 日志过滤）；
- `inspect --json` 语言一致性测试忽略随时间变化的磁盘容量字段，避免偶发失败；
- 符号链接扫描测试在无创建符号链接权限的 Windows 会话中跳过（WinError 1314）；
- 修复 Windows 上 `mypy src` 的 3 条 POSIX 属性错误（`pwd`/`grp` 仅 Linux 调用并兼容 Windows typeshed，`locale.LC_MESSAGES` 缺失时回退默认类别），新增对应语言探测测试；
- sdist 显式排除 `docs/dev/archive/` 与 `docs/dev/progress.md`，并新增`scripts/check-sdist.py` 在 CI/发布流程中检查源码包必需内容与禁止内容。

## [0.5.0] - 2026-12-15

### 新增

- 正式支持从 PyPI 安装：`uv tool install nas-photosync` / `pipx install`；新增 `--version`、`py.typed`、完整 sdist 与 trusted publishing 发布 workflow；
- 新增 `nasphotosync system install-udev|uninstall-udev|install-timers|uninstall-timers|status`，让 PyPI 用户在没有仓库目录时也能安装 udev/systemd 集成；
- HEIF/HEIC/HIF 传输级支持，以及 `DCIM` 内 MP4/MOV/M4V/MTS/M2TS 视频；视频使用 `mvhd` 容器时间，大视频缓存不足时自动直传；
- `verify-card` 只读核验卡片是否已安全备份，支持 full/quick/offline、`--strict-ignored` 与 JSON 输出；
- `audit --media/--since/--max-size` 过滤，降低全量审计成本。

### 变更

- `requires-python` 从 `>=3.14` 调整为 `>=3.12`，支持 Python 3.12/3.13/3.14；
- README 链接改为绝对地址，保证 PyPI 项目页可用。

### 修复

- Python 3.12 下清理临时目录时 `Path.exists()` 的 `OSError` 不再中断上传；
- 避免 v2 配置被误判为旧版并触发错误迁移。

## [0.4.0] - 2026-12-14

### 新增

- `backend: local` 本地目录/已挂载共享目标，与 SFTP 共用上传和账本语义；
- v2 配置分组（`destination`、`source`、`transfer`、`ledger`、`state`、`cache`、`feedback`）与 `config init/migrate`、`doctor` 预检；
- `watch --loop` 常驻模式与源扫描根（容器/NAS 场景）；
- NAS Docker 镜像、GHCR 发布 workflow、离线导入脚本；
- 容器内只读挂载 `/run/udev` 以恢复卡片标识和快速跳过。

### 变更

- 目标后端抽离为 `TargetBackend` 契约，local/SFTP 共用上传流程；
- 包结构从 `device`/`remote` 重命名为 `source`/`target`。

### 修复

- 未加引号的 `card_id: off` 被 YAML 解析成布尔后失效；
- `watch` 轮询命中不再每秒刷一条日志。

## [0.3.1] - 2026-12-13

### 新增

- `sync --json` / `status --json` 机器可读输出；
- 候选照片暂存时内联计算哈希，避免同一文件从源卡读取两次；
- 缓存空间预检、成功后清理、旧会话按保留天数清理；
- 源卡变化检测与多主机同时写入同一 NAS 的冲突保护。

### 变更

- 删除从未生效的 `performance.parallel_uploads` 假配置。

### 修复

- 修复缓存损坏自愈、NAS 导入容错和哈希失败检测。

## [0.3.0] - 2026-12-13

### 新增

- `photos.layout: monthly` 按月目录，账本记录相对路径；
- 批次 journal 与中断恢复；
- 上传超时按文件大小动态计算，并清理 `.temp` 残留。

## [0.2.0] - 2026-12-13

### 新增

- 上传后校验（`size`/`hash`/`sample`），校验通过才写账本；
- 目标文件不覆盖，重名时复用或生成带哈希后缀的新名；
- 本地缓存写入增加 fsync 与原子替换。

### 修复

- 修复 Windows 下的 fsync 与本地后端路径分隔符问题。

## [0.1.1] - 2026-12-13

### 新增

- CLI、状态输出、通知与安装脚本中英双语；
- 日志与诊断信息改为英文并写入 stderr。

## [0.1.0] - 2026-12-12

### 新增

- 相机卡识别、SHA-256 去重、NAS 只追加账本；
- SFTP 上传、本地缓存、缓存重建；
- `status`、`reconcile`、`audit`、`restore`、`ignore` 等维护命令；
- 快速跳过、udev/systemd 自动触发、声音与桌面通知。

<!-- 版本对比链接；0.5.0 未打 tag，使用其发布提交 df88e63 作为边界 -->

[Unreleased]: https://github.com/muziing/nas-photosync/compare/v0.11.0...master
[0.11.0]: https://github.com/muziing/nas-photosync/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/muziing/nas-photosync/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/muziing/nas-photosync/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/muziing/nas-photosync/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/muziing/nas-photosync/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/muziing/nas-photosync/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/muziing/nas-photosync/compare/v0.5.2...v0.6.0
[0.5.2]: https://github.com/muziing/nas-photosync/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/muziing/nas-photosync/compare/df88e6383166d09ee007e1647348350c6fb3f8b3...v0.5.1
[0.5.0]: https://github.com/muziing/nas-photosync/compare/v0.4.0...df88e6383166d09ee007e1647348350c6fb3f8b3
[0.4.0]: https://github.com/muziing/nas-photosync/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/muziing/nas-photosync/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/muziing/nas-photosync/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/muziing/nas-photosync/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/muziing/nas-photosync/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/muziing/nas-photosync/releases/tag/v0.1.0
