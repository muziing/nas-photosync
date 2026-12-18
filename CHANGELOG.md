# 变更日志

本文件记录用户可见的变化。格式参考
[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循
`MAJOR.MINOR.PATCH`；0.x 阶段的 MINOR 版本可能包含行为调整。

## [0.6.0] - 2026-12-18

### 新增

- 新增可选的无头 udev 自动挂载/卸载：`nasphotosync system install-udev
  --automount` 生成 systemd drop-in，在触发服务 `ExecStartPre` 以 root 将
  候选 exFAT/vfat/NTFS USB/mmc 分区只读挂载到
  `/run/nas-photosync/mnt/<device>`，在 `ExecStopPost` 自动卸载（无论同步
  成功、无新照片、非相机卡或失败）；换卡无需逐张配置 `/etc/fstab` UUID，
  已由 fstab/udisks2 挂载的设备跳过且不误卸载；源码脚本
  `scripts/install-udev.sh --automount` 同步支持；automount 模式建议
  `source.eject: never`，服务侧卸载不触发 `notify_ejected`；
- 新增原生 WebDAV 目标后端（可选依赖 `nas-photosync[webdav]`）：支持
  `destination.backend: webdav`、`config init --profile client-webdav`、
  HTTP/HTTPS 流式上传与下载哈希、临时文件 + `MOVE Overwrite: F` 不覆盖放置、
  自签证书校验与 `tls_server_name`、代理开关、账本同步、`verify-card`、
  `reconcile`、`audit --hash`，以及 `doctor`/`watch` 的 WebDAV 预检；
- WebDAV 无远端 shell：`audit --hash --adopt` 与 `ledger import --from-nas`
  在入口明确拒绝；无服务端哈希时冲突复用、`verify.mode: hash/sample` 与
  `audit --hash` 通过流式下载在客户端计算；
- 新增 `devtools/webdav_probe.py` 实机探测脚本与 `client-webdav` 配置模板。

### 文档

- 新增 MkDocs Material 双语文档站点与站点首页，重写根 README 为面向用户的
  产品介绍，并将英文用户文档统一为同目录 `.en.md` 镜像布局；
- 补充原生 WebDAV 后端设计、fnOS 实机验收测试计划，以及中英文用户文档中的
  WebDAV 安装、配置、能力限制与排障说明；
- 全面同步 `--automount` 自动挂载/卸载的中英文用户文档（无头安装、命令、
  配置、日常使用、通知、支持设备、排障与 README）以及开发文档（架构、开发
  手册、设计文档、发布检查与路线图）；
- 记录 2026-12-18 无头 Ubuntu 26.04 实机验收结果（root 安装 drop-in、只读
  自动挂载、同步后服务退出自动卸载及系统集成恢复），覆盖边界与自动化测试
  分工见 `docs/dev/design/card-detection-design.md` 第 18.6 节。

## [0.5.2] - 2026-12-16

### 新增

- 新增顶层 `hooks.commands` 外部命令钩子，可用于无头通知或同步后触发外部
  扫描等自动化：支持同步结果事件 `success` / `no_photos` / `partial` /
  `failure` / `dry_run`，以及 `watch` / `watch --loop` 的失败事件
  `watch_config_error` / `watch_preflight_failed` / `watch_timeout`；
- 钩子通过 stdin JSON 与 `NASPHOTOSYNC_*` 环境变量传递结构化载荷；每条命令
  独立超时，失败或超时只记录日志，不影响同步结果、`watch` 退出码或良性跳过；
  非法配置条目会整条禁用并记录 WARNING；
- `doctor` 新增 `hooks` 预检，检查钩子配置是否有效以及可执行文件是否存在于
  `PATH`。

### 变更

- 整理 `scripts/`：面向用户的安装、诊断、启动与镜像导出脚本及公共库保留在
  `scripts/` 并随 sdist 分发；开发、CI、发布校验脚本和 Windows 验收工具统一
  迁到项目根目录 `devtools/`，不进入 sdist；
- 新增 `scripts/README.md` 与 `devtools/README.md` 分别登记用户脚本和开发
  工具的用途与分发约定；
- 上传引擎在预检和上传入口真正执行 `transfer.require_atomic_rename`：目标
  后端缺少原子不覆盖能力时返回 `target_unsupported` 并拒绝上传，设为 `false`
  时记录警告并允许降级；
- 全面校准中英文用户文档、开发文档与路线图，补充多机共享账本场景说明、
  0.5.1 发布后验收记录以及系统集成/普通 U 盘实机验收结果。

### 修复

- 修正卸载通知文案误用旧字段名 `storage.eject_after_sync` 的问题，改为当前
  配置字段 `source.eject`；
- 修正多机共享 NAS 账本场景的运行时告警与用户文档描述，明确无跨主机锁时
  只可能增加重复读取/传输和重复事件，不会覆盖或损坏最终文件；
- 移除已过时的 `scripts/e2e-test.sh`：它仍使用 v1 配置字段和旧版输出文案，
  且会触及生产配置对应的目标路径；端到端流程由集成测试覆盖。

## [0.5.1] - 2026-12-15

### 修复

- Windows 上子进程输出统一按 UTF-8 解码并替换非法字节，修复首次同步清理远端
  临时文件时因 GBK 代码页解码 UTF-8 输出而抛 `UnicodeDecodeError` 的问题；
- 日志 handler 过滤 `exifread` 输出的 GPS 字段调试记录，避免排障日志泄露拍摄位置；
- 补充对应单元测试（远端 UTF-8 解码、EXIF GPS 日志过滤）；
- `inspect --json` 语言一致性测试忽略随时间变化的磁盘容量字段，避免偶发失败；
- 符号链接扫描测试在无创建符号链接权限的 Windows 会话中跳过（WinError 1314）；
- 修复 Windows 上 `mypy src` 的 3 条 POSIX 属性错误（`pwd`/`grp` 仅 Linux 调用并
  兼容 Windows typeshed，`locale.LC_MESSAGES` 缺失时回退默认类别），新增对应语言探测测试；
- sdist 显式排除 `docs/dev/archive/` 与 `docs/dev/progress.md`，并新增
  `scripts/check-sdist.py` 在 CI/发布流程中检查源码包必需内容与禁止内容。

## [0.5.0] - 2026-12-15

### 新增

- 正式支持从 PyPI 安装：`uv tool install nas-photosync` / `pipx install`；
  新增 `--version`、`py.typed`、完整 sdist 与 trusted publishing 发布 workflow；
- 新增 `nasphotosync system install-udev|uninstall-udev|install-timers|uninstall-timers|status`，
  让 PyPI 用户在没有仓库目录时也能安装 udev/systemd 集成；
- HEIF/HEIC/HIF 传输级支持，以及 `DCIM` 内 MP4/MOV/M4V/MTS/M2TS 视频；
  视频使用 `mvhd` 容器时间，大视频缓存不足时自动直传；
- `verify-card` 只读核验卡片是否已安全备份，支持 full/quick/offline、
  `--strict-ignored` 与 JSON 输出；
- `audit --media/--since/--max-size` 过滤，降低全量审计成本。

### 变更

- `requires-python` 从 `>=3.14` 调整为 `>=3.12`，支持 Python 3.12/3.13/3.14；
- 用户文档改为 PyPI 安装优先，并统一使用 v2 配置字段
  （`destination.*`、`source.eject`、`transfer.*`、`feedback.*`、`cache.*`）；
- README 链接改为绝对地址，保证 PyPI 项目页可用。

### 修复

- Python 3.12 下清理临时目录时 `Path.exists()` 的 `OSError` 不再中断上传；
- 避免 v2 配置被误判为旧版并触发错误迁移。

## [0.4.0] - 2026-12-14

### 新增

- `backend: local` 本地目录/已挂载共享目标，与 SFTP 共用上传和账本语义；
- v2 配置分组（`destination`、`source`、`transfer`、`ledger`、`state`、
  `cache`、`feedback`）与 `config init/migrate`、`doctor` 预检；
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
