# NAS PhotoSync 架构说明

> 文档类型：架构分册
> 状态：当前实现
> 适用平台：Linux / Windows
> 最后更新：2026-12-20
> 读者：需要理解包结构、依赖方向或运行时装配的开发者
>
> 相关文档：
> [`docs/user/README.md`](../user/README.md)（用户文档）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](development.md)（开发文档与技术手册）、
> [`design/ledger-design.md`](design/ledger-design.md)、
> [`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/watch-mode-design.md`](design/watch-mode-design.md)、
> [`design/fast-skip-design.md`](design/fast-skip-design.md)

---

## 1. 架构背景（历史）

以下内容是 2026-12-09 重构前的背景记录，用于解释当前分层为什么存在。
当前开发约定以本文第 3、4、7 节和
[`development.md`](development.md) 为准。

NAS PhotoSync 早期将所有模块平铺在 `src/nas_photosync/` 顶层，随着功能增加出现：

- `main.py` 同时承担装配、编排、清单策略、卸载和异常映射；
- `cli.py` 同时承担参数解析、命令实现、输出格式化和运行时装配；
- EXIF 解析、SQLite 连接参数、大小写不敏感路径查找等逻辑重复；
- 测试通过大量 patch 模块全局变量与实现强绑定；
- 设备识别与媒体处理之间的依赖方向不清晰。

重构按“变化原因”划分包，目标是：

- 单文件职责单一，主流程可读；
- 依赖方向清晰，平台差异集中在 `platforms/`；
- 同步流程可注入依赖，测试不再依赖模块全局变量；
- 测试目录与源码包镜像，文件、类、函数命名对齐。

---

## 2. 当前目录结构

```text
src/nas_photosync/
├── __init__.py                 # console_scripts 入口（re-export __version__）
├── __main__.py                 # python -m nas_photosync
│
├── app/                        # 进程级装配
│   ├── config.py               # v2 配置加载、兼容迁移与路径派生
│   ├── config_defaults.py      # v2 默认配置字典
│   ├── config_models.py        # Watch/Sound/Notification/Hook 设置模型
│   ├── config_parsers.py       # 配置值解析与回退
│   ├── i18n.py                 # 语言协商、目录加载与激活
│   ├── logging.py              # 日志初始化、安全格式化与敏感 EXIF 过滤
│   ├── runtime.py              # 唯一装配点：sync / verify-card / 运行时组件
│   ├── hooks.py                # 外部命令钩子事件分类、载荷与调度
│   ├── runner.py               # run() 公共门面：配置→日志→依赖→流水线
│   ├── services.py             # CLI 服务门面（锁、挂载点、诊断、导入、核验）
│   ├── system.py               # udev/systemd 安装模板渲染与受管文件操作
│   ├── udev_mount.py           # udev 自动挂载/卸载 CLI 入口与退出码转换
│   ├── doctor.py               # 配置与目标端预检
│   ├── watch.py                # watch 单次流程（等待、锁、通知、调用 run）
│   └── watch_loop.py           # watch --loop 常驻流程
│
├── cli/                        # 用户接口层
│   ├── __init__.py             # main() 与命令分发
│   ├── parser.py               # 参数解析
│   ├── context.py              # 配置对象缓存与语言归并
│   ├── decorators.py           # 操作锁装饰器
│   ├── output.py               # sync/status/inspect/preview/verify-card 等输出辅助
│   └── commands/
│       ├── sync.py             # sync / watch / inspect
│       ├── preview.py          # preview 本地只读预览命令
│       ├── ledger.py           # status / ledger pull,import,export / rebuild
│       ├── maintenance.py      # reconcile / audit / restore / ignore
│       ├── verify.py           # verify-card 只读核验
│       ├── config.py           # config init / migrate
│       ├── doctor.py           # doctor 预检
│       └── system.py           # system install/uninstall/status
│
├── core/                       # 模型、常量与仅依赖标准库的跨层安全文件原语
│   ├── version.py              # 静态版本号（与 pyproject.toml 双处同步，check-version 校验）
│   ├── events.py               # 账本事件模型、kind/time_source、UTC 时间
│   ├── i18n.py                 # tr()/trn() 内存查表，缺翻译回落英文
│   ├── media.py                # 媒体扩展名与 photo/video 类型判断
│   ├── photo.py                # PhotoFile 共享数据模型与 fstat 快照比较
│   ├── filenames.py            # 跨平台文件名清洗、host_id 校验与控制字符转义
│   ├── fsutil.py               # 私有目录/文件权限、O_NOFOLLOW、原子写与安全遍历
│   ├── results.py              # SyncResult / SyncStatus
│   ├── preview.py              # preview 结果模型、状态与稳定 warning code
│   └── verify.py               # verify-card 结论、状态与计数模型

├── locales/                    # 用户可见文案的 JSON 目录
│   └── zh-Hans.json            # 英文 msgid → 简体中文
├── systemd/                    # systemd 单元模板唯一来源（含 automount drop-in）
├── udev/                       # udev 规则模板唯一来源
│
├── platforms/                  # 操作系统差异
│   ├── systemd.py              # root/运行用户解析与 systemctl/udevadm 调用
│   ├── mounting.py             # udev 设备校验、只读挂载与卸载清理
│   ├── session.py              # 桌面会话探测
│   ├── sound.py                # WAV 合成与声音后端
│   ├── notify.py               # 桌面通知后端
│   ├── feedback.py             # 声音与通知组合门面
│   ├── command.py              # 外部命令钩子子进程执行器
│   ├── locking.py              # 操作锁（接收锁文件 Path）
│   ├── fs.py                   # 文件/目录 fsync 与原子替换
│   └── disk.py                 # SSD/介质类型检测
│
├── source/                     # 相机卡与源设备生命周期
│   ├── cardcheck.py            # CardVerdict / inspect_card / 识别策略
│   ├── detector.py             # 挂载、卸载、挂载点查找
│   ├── lifecycle.py            # udev 挂载点重试、按策略卸载
│   ├── cardid.py               # 卡片稳定标识
│   └── mounts.py               # 候选挂载点枚举
│
├── media/                      # 照片/视频内容与元数据
│   ├── exif.py                 # JPG/RAW EXIF 时间/型号/GPS 解析
│   ├── bmff.py                 # ISO BMFF 盒子只读解析
│   ├── heif.py                 # HEIF 文件头与内嵌 Exif item
│   ├── video_meta.py           # 视频文件头与 mvhd 时间
│   ├── metadata.py             # 按扩展名分发媒体元数据读取
│   ├── paths.py                # 大小写不敏感路径查找
│   ├── scanner.py              # 扫描、哈希、媒体时间 enrich、侧车统计
│   ├── formats.py              # 兼容导出 core.media 的扩展名常量
│   ├── renamer.py              # 重命名与原始文件名提取
│   └── timezone.py             # 时区推断
│
├── storage/                    # 本地 SQLite
│   ├── sqlite.py               # 统一连接、PRAGMA、损坏备份
│   ├── ledger_store.py         # 账本缓存（原 database.py）
│   ├── manifest.py             # 卡片清单
│   └── journal.py              # 上传批次 journal（辅助状态）
│
├── ledger/                     # NAS 只追加账本
│   └── client.py               # LedgerClient / 账本路径
│
├── target/                     # 目标端传输
│   ├── __init__.py             # LocalBackend / SSHBackend / WebDAVBackend 与公共导出
│   ├── contracts.py            # RemoteFile / TargetCapabilities / 协议与异常
│   ├── local.py                # LocalBackend（本地目录/挂载共享）
│   ├── sftp.py                 # SSHConfig / SSHBackend
│   ├── webdav.py               # WebDAVConfig / WebDAVClient / WebDAVBackend（延迟加载 httpx）
│   └── uploader.py             # UploadEngine / NASUploader 兼容门面
│
└── sync/                       # 同步编排
    ├── pipeline.py             # SyncRequest / SyncDeps / SyncPipeline
    ├── discovery.py            # 挂载点解析与卡片识别
    ├── verify.py               # 滚动校验阶段
    ├── preview.py              # preview 本地只读预览编排（不访问 NAS）
    ├── card_verify.py          # verify-card 只读核验流程
    ├── staging.py              # 本地暂存、内联哈希、过滤与上传阶段
    ├── hashing.py              # 直传模式：候选哈希、去重、清单更新
    ├── upload.py               # 直传模式：EXIF 补读、批次上传
    ├── outcome.py              # 成功/失败结果汇总与提示音
    ├── import_nas.py           # 从 NAS 已有照片生成账本（local/SFTP 用 exiftool，WebDAV 走客户端扫描）
    ├── remote_scan.py          # 无远端 shell：流式下载、本地哈希与客户端元数据解析
    ├── batch.py                # 去重、时区、事件、批次上传
    ├── manifest_sync.py        # 扫描结果→清单写入策略
    ├── fastskip.py             # 快速跳过分类主流程
    ├── fastskip_models.py      # 快速跳过模型、阈值与路径工具
    ├── fastskip_health.py      # mtime/大小/EXIF 健康检查
    └── cache.py                # 本地 SSD 缓存（stage/commit/discard）
```

---

## 3. 依赖方向

### 3.1 依赖规则

```text
core
  ↑
platforms → core
storage   → core
target    → core
media     → core
source    → core, media
ledger    → core, target, storage
sync      → core, platforms, media, source, storage, target, ledger
app       → 以上全部（组合根）
cli       → app, core
```

约束（由 `tests/test_architecture.py` 静态校验）：

- `core/` 不导入任何 `nas_photosync.*` 模块；`core/fsutil.py` 只使用标准库，
  为各层提供统一的私有权限、`O_NOFOLLOW`/`O_NONBLOCK` 普通文件打开与父级符号
  链接拒绝（保留原始 `..` 组件；平台不支持 `O_NOFOLLOW` 时以 `lstat` + `fstat`
  身份复核替代；支持传入可信根前缀跳过根锚点但继续拒绝根以下符号链接）、
  原子写与符号链接安全遍历原语。
- `storage/` 不导入 `ledger/`、`sync/`、`cli/`。
- `media/` 不导入 `source/`；设备识别通过 `media/exif.py`、`media/heif.py`、
  `media/video_meta.py`、`media/paths.py` 使用媒体能力。
- `target/`、`ledger/` 不导入 `media/`；共享模型放在 `core/photo.py`。
- `cli/` 只依赖 `app/` 与 `core/`，不直接依赖 `source/`、`ledger/`、
  `platforms/` 或 `sync/`。
- `sync/pipeline.py` 不创建配置、不初始化日志、不装配真实组件；这些由
  `app/runner.py` 与 `app/runtime.py` 完成。
- `app/watch.py` 提供 `sync_func` 注入点，测试和未来的多卡队列可替换同步函数。
- 只有 `app/runtime.py` 可以同时依赖所有组件并装配真实实现。

### 3.2 实际依赖审计（2026-12-15）

下表按源码中的实际导入统计；当前与上述规则一致，没有反向跨层依赖。

| 包 | 实际依赖 | 说明 |
|---|---|---|
| `core` | 无 | 无内部依赖；`core/fsutil.py` 是共享文件安全原语，`core/filenames.py` 是文件名清洗与输出转义单一来源 |
| `platforms` | `core` | 无 |
| `storage` | `core` | 无 |
| `media` | `core` | 扩展名常量集中在 `core/media.py`，`PhotoFile` 也在 `core`；`media/formats.py` 仅兼容导出 |
| `source` | `core`、`media` | 使用 `core` 的文件名/模型与 `media` 的扫描、元数据能力；未直接使用 `platforms`，不影响分层 |
| `target` | `core` | 使用 `core/photo.PhotoFile`；本地、SFTP 与 WebDAV 后端各自实现文件原语，WebDAV 的 `httpx` 延迟导入 |
| `ledger` | `core`、`target`、`storage` | 导入编排位于 `sync/import_nas.py` |
| `sync` | `core`、`source`、`ledger`、`media`、`platforms`、`target`、`storage` | 不依赖 `app` |
| `app` | 以上全部 | 组合根（另有无 I/O 的根包转发 `cli`） |
| `cli` | `app`、`core` | 通过 `app/services.py` 访问锁、挂载点、诊断、核验与导入服务 |

包级环检查：**当前无包级循环依赖，也没有反向跨层导入**。历史重构中已完成：

- `app ↔ sync`：`watch` 编排上移到 `app/watch.py`，`sync` 不再引用 `app`；
- `app ↔ source`：`source.lifecycle` 改为接收卸载策略字符串，不再引用
  `app.config`；
- `source ↔ media`：扩展名常量集中到 `core/media.py`，`media` 不再引用
  `source`；
- `target/ledger → media`：`PhotoFile` 移到 `core`，NAS 导入编排移到
  `sync/import_nas.py`；
- `cli → source/ledger/platforms/sync`：统一改走 `app/services.py` 门面。

阶段逻辑分别位于 `sync/verify.py`、`sync/staging.py`、`sync/hashing.py`、
`sync/upload.py`，配置默认值与解析器位于 `app/config_*.py`，
`verify-card` 编排位于 `sync/card_verify.py`。

---

## 4. 关键设计决策

### 4.1 同步流水线

`SyncPipeline` 按阶段拆分：

```text
_resolve_mount / scan_directory
  → 无照片：NO_PHOTOS（仍走统一出口）
_prepare_ledger
_preflight_target
_identify_card
_build_plan
  → dry-run：在线只读预演，预览后返回（不哈希、不上传、不写清单、不向 NAS 写入）
_verify_samples
_stage_and_upload    # transfer.strategy=stage/auto（本地缓存可用时）
_direct_upload       # transfer.strategy=direct 或单个超大文件回退直传
  └─ _hash_candidates → _upload
```

`_resolve_mount` 与 `_identify_card` 委托给 `sync/discovery.py`；
`_verify_samples`、`_stage_and_upload`、`_direct_upload`、`_upload` 只保留薄委托，
具体阶段实现分别在 `sync/verify.py`、`sync/staging.py`、`sync/hashing.py`、
`sync/upload.py`。阶段职责与 dry-run/preview 边界以上文流程与
[`design/preview-design.md`](design/preview-design.md) 为准。

统一出口负责：

- 未预期异常转换为 `SyncStatus.ERROR`；
- 已识别相机卡且不是 dry-run 时按 `source.eject` 策略卸载；
- 关闭清单与本地缓存。

`SyncDeps` 通过工厂延迟创建 `LedgerStore`、`LedgerClient` 和
`ManifestStore`，保持非相机卡场景不访问 NAS 的行为。

完全离线的 `preview` 不走 `SyncPipeline`：`sync/preview.py` 只装配源卡识别、
扫描、重命名和只读本地状态读取，不构建目标后端、账本客户端或上传器，也不
调用 `Feedback`/外部钩子；详见 [`design/preview-design.md`](design/preview-design.md)。

### 4.2 运行时装配

`app/runtime.py` 是唯一的配置到组件映射点：

- `build_ssh_config`（仅 SFTP 后端）
- `build_webdav_config`（仅 WebDAV 后端，校验 URL、密码文件与 TLS 配置）
- `build_backend`（按 `destination.backend` 返回 `LocalBackend`、`SSHBackend` 或 `WebDAVBackend`）
- `build_ledger_paths`
- `build_uploader`
- `build_notifier` / `build_feedback`
- `build_preview_deps`（`preview` 的纯本地只读依赖，不构建目标后端）
- `build_sync_deps`
- `build_card_verify_session`（`verify-card` 的只读组件会话）
- `build_runtime`

`SyncDeps` 持有 `TargetBackend`，不再持有 `ssh_config`；`Runtime.backend`
是当前目标后端，`Runtime.ssh_config` 仅 SFTP 后端有值。后端契约与能力模型见
[`design/backend-architecture.md`](design/backend-architecture.md)。

`app/runner.py` 只做参数校验、配置加载、日志初始化、依赖装配和流水线调用。

### 4.3 CLI

`cli/__init__.py` 只保留 `main()` 和命令分发；参数、输出、锁装饰器和命令实现
分别位于独立模块。命令按业务域分组，避免单文件继续膨胀。

### 4.4 去重与收敛

- JPG/RAW EXIF 解析在 `media/exif.py`；HEIF/视频时间分别由
  `media/heif.py`、`media/video_meta.py` 读取，统一经 `media/metadata.py`
  分发；扩展名与媒体类型常量在 `core/media.py`。
- SQLite 连接、PRAGMA 与损坏备份统一在 `storage/sqlite.py`；状态/缓存/日志/
  outbox 目录与本地敏感文件权限、`O_NOFOLLOW` 与原子写原语统一在
  `core/fsutil.py`，避免各层重复实现或直接按 umask 创建敏感文件。
- 跨平台文件名清洗、`host_id` 校验与控制字符转义统一在
  `core/filenames.py`（`sanitize_filename`、`escape_control_characters`），
  扫描/重命名/暂存/SFTP 边界、CLI 人类可读输出与 `app/logging.py` 的
  `SafeFormatter` 共用，避免各处重复实现或遗漏转义。
- 大小写不敏感路径查找统一在 `media/paths.py`。
- SSD 检测从缓存模块移到 `platforms/disk.py`。
- `NASUploader` 保留为 `UploadEngine` + `SSHBackend` 的兼容门面，新代码应
  直接依赖 `TargetBackend` 与 `UploadEngine`。
- `operation_lock` 接收锁文件路径，平台锁不再依赖 `Config`。
- `list_candidate_mounts()` 不再接收未使用的配置参数。
- `verify-card` 的只读判定在 `sync/card_verify.py`，通过
  `build_card_verify_session` 装配；它不进入同步流水线，也不写账本、清单或
  源卡。

### 4.5 平台模块边界

`source/mounts.py` 与 `source/cardid.py` 仍在一个文件内包含 Linux/Windows
分支。当前两处逻辑规模有限、共享常量与辅助函数，继续拆分带来的测试 patch
成本高于收益，因此保留为单一平台适配模块；`platforms/disk.py` 已独立。

---

### 4.6 国际化（i18n）

- **分层**：`core/i18n.py` 只做内存查表；`app/i18n.py` 负责语言协商、
  `locales/*.json` 加载与 fallback；`cli/context.py` 在配置加载后按
  `language` 重新归并语言。
- **语言优先级**：`--lang` > `NASPHOTOSYNC_LANG` > 配置 `language` >
  `LC_ALL`/`LC_MESSAGES`/`LANGUAGE`/`LANG` > 系统 UI 语言 > `en`。
- **两阶段**：构造解析器前只按 CLI/环境/系统设置语言，保证 `--help` 不依赖
  配置文件；配置加载后再叠加 `language`。
- **翻译方式**：英文原文即 msgid，用户可见文案调用 `tr()`/`trn()`；缺翻译
  回落英文。繁体暂由别名映射到简体，注册 `zh-Hant` 即可扩展。
- **日志以英文为主**：核心流程日志不调用 `tr()`，并写入 stderr（少数组件/后端
  错误细节可能保留原语言）；`--json` 输出、配置键、
  退出码与账本格式永不翻译。
- **Shell 脚本**：`scripts/i18n/en.sh` 与 `zh-Hans.sh` 提供 `msg_*` 函数，
  `_i18n.sh` 负责检测与加载；`sudo` 下会读取 `SUDO_USER` 的配置回落。

### 4.7 udev 自动挂载与卸载

`system install-udev --automount` 在包内模板
`systemd/nas-photosync-trigger@.service.d/50-automount.conf` 渲染 drop-in，并把
包内 `platforms/mounting.py` 安装为 root 所有的独立 helper
`/usr/libexec/nas-photosync/nas-photosync-udev-helper`：

- drop-in 的 `ExecStartPre`/`ExecStopPost` 使用 systemd `+` 前缀，以
  `/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin` 和固定 helper 路径调用
  `mount %i @RUN_USER@ @RUN_GROUP@` / `unmount %i`；root 前缀不含用户可写
  路径或 `@CLI_BIN_DIR@`，同步主体 `ExecStart` 仍以运行用户执行；触发服务
  模板的 `PATH` 固定为系统目录；
- helper 带 `#!/usr/bin/python3 -I` shebang，自包含且只依赖标准库；内部只调用
  `/usr/bin/{lsblk,udevadm,findmnt,mount,umount}` 绝对路径，并为子进程设置
  最小干净环境；`app/system.py` 与 `scripts/_install-common.sh` 在渲染时拒绝
  换行/NUL/控制字符并转义 `%`，临时文件使用 `mkstemp`/`mktemp`；
- `platforms/systemd.py` 执行 `systemctl`/`udevadm` 时固定使用
  `/usr/bin/systemctl` / `/usr/bin/udevadm` 绝对路径、拒绝相对命令并只传入
  最小干净环境；`app/system.py` 的 `InstallReport.commands` 展示同样使用绝对
  路径；
- 不带 `--automount` 重装会检查已有受管 drop-in；若包含旧
  `system udev-mount`/`udev-unmount`、用户可写 CLI 路径，或 SEC-03 helper
  调用缺少运行用户/组参数则自动安装 helper 并重写 drop-in（保留备份），安全
  自定义内容保持不变；
- CLI 入口在 `cli/commands/system.py`（内部 `udev-mount` / `udev-unmount`，
  保留用于手工诊断与兼容，drop-in 不再调用），编排与退出码/英文输出在
  `app/udev_mount.py`；
- 设备名、块设备节点、exfat/vfat/ntfs 文件系统、USB/mmc/可移动/`ID_DRIVE_FLASH_SD`
  校验以及 `mount -o ro,nosuid,nodev,noexec,uid=<uid>,gid=<gid>,umask=077 --`
  / `findmnt` / `umount --` 调用全部在 `platforms/mounting.py`；
- 挂载根目录由 helper/root 所有、权限 `0711`（仅可遍历），挂载点由 helper
  所有 `0700`，卡内文件通过 `uid/gid/umask=077` 授权的运行用户访问；目录创建/
  收紧基于 `O_DIRECTORY|O_NOFOLLOW` fd 的 `fstat`/`fchown`/`fchmod`，挂载前
  复核 fd 与路径 inode 防替换；已由 fstab/udisks2 挂载时跳过，清理阶段只卸载
  helper 自己的挂载点；普通 U 盘被临时只读挂载后由 strict 识别拒绝并随服务
  退出卸载；
- `source.eject` 不控制 helper 挂载；服务退出后的卸载发生在程序退出之后，
  因此不触发 `notify_ejected`；
- `app/system.py` 的 `install_udev(..., automount=...)` 与
  `uninstall_udev()` 负责 helper、drop-in 的创建/删除、权限校验与空目录清理，
  `system status` 与 `managed_paths` 包含 helper 与 drop-in 路径；
- 源码脚本 `scripts/_install-common.sh` 在 `source` 公共脚本前校验脚本目录及
  全部父目录链到 `/`、公共文件、消息目录与模板的属主/权限，显式检查 C1 控制
  字符并用 EXIT trap 清理渲染临时文件，特权命令使用绝对路径；
  `install-udev.sh` 支持 --automount 或旧 drop-in 自动迁移，卸载脚本同步移除
  helper。父目录链校验消除了其他用户重命名替换 scripts 目录的竞态，残余窗口
  仅限 root 或主动 sudo 的安装用户修改自身文件（该用户本身是安装授权主体）。

设计与安全边界见 [`design/card-detection-design.md`](design/card-detection-design.md)
第 6.7 节。

---

## 5. 测试结构

测试目录镜像源码包，并按需保留跨模块/脚本/文档测试：

```text
tests/
├── conftest.py
├── test_architecture.py       # 包依赖方向与无环检查
├── test_docs_links.py         # 文档相对链接与中英配对
├── test_docs_site.py          # 文档站点导航/翻译配置检查
├── test_entrypoint.py         # 包入口与退出码透传
├── test_i18n_catalog.py       # 文案目录与代码一致性
├── test_log_language.py       # 日志语言检查
├── test_packaging.py          # 元数据、模板与 sdist 排除规则
├── test_supply_chain.py       # CI/发布供应链固定与权限检查
├── app/
├── cli/
├── core/
├── integration/
├── ledger/
├── media/
├── platforms/
├── source/
├── storage/
├── sync/
└── target/
```

约定：

- 一个源码模块对应一个 `test_<module>.py`；边缘用例放在同目录的
  `test_<module>_edge.py`，不使用全局 `test_edge_cases.py`。
- 类名对应被测类或函数组，例如 `TestLedgerStore`、`TestSyncPipelineDeps`。
- 集成测试放在 `tests/integration/`，覆盖 watch 流程、本地后端、只读卡与脚本。
- 测试使用 `--import-mode=importlib` 与 `pythonpath = ["src"]`，不修改
  `sys.path`。
- `SyncPipeline` 通过 `SyncDeps` 注入替身；`watch_once` / `watch_loop` 支持
  `sync_func` 与 `notify_func` 注入，减少模块全局变量 patch。
- 阶段模块有对应测试文件：`test_discovery.py`、`test_verify.py`、
  `test_staging.py`、`test_hashing.py`、`test_upload.py`、`test_card_verify.py`、
  `test_import_nas.py`、`test_remote_scan.py`、`test_fastskip*.py`；共用构造器在
  `tests/sync/factories.py`。
- 系统集成的 automount root helper 与模板渲染由
  `tests/platforms/test_mounting.py`、`tests/app/test_udev_mount.py`、
  `tests/app/test_system.py`、`tests/cli/test_system.py`、`tests/source/test_detector.py`
  与 `tests/integration/test_scripts.py` 覆盖；测试通过临时根目录/模拟 `_run`
  校验绝对命令、干净环境、渲染转义、`--` 参数、挂载根 `0711`/挂载点 `0700`/
  uid/gid/umask=077、目录 fd 竞态复核与 helper 属主/权限/卸载清理，不挂载
  真实设备。

---

## 6. 架构演进记录（历史）

| 阶段 | 内容 | 提交 |
|---|---|---|
| 0 | 基线、pytest 配置、移除 `sys.path` hack | `666e209` |
| 1 | 源码包拆分、测试目录镜像、`python -m nas_photosync` | `666e209` |
| 2 | 同步流水线、批次/清单/生命周期拆分、运行时统一装配 | `955f861` |
| 3 | CLI 参数、输出、装饰器和命令模块拆分 | `d00772e` |
| 4 | 测试拆分、依赖注入覆盖、watch 注入点 | `acd3968` |
| 5 | EXIF/SQLite/路径去重、SSD 检测、上传器与锁解耦 | `0ab2cba` |
| 6 | 架构文档、文档路径同步、覆盖率门禁 | `baec211` 及后续文档整理 |

本节只用于追溯，不代表当前任务清单。

---

## 7. 开发约定

- 新增同步阶段时优先在 `SyncPipeline` 中增加私有方法，不在 `app/runner.py`
  写业务逻辑。
- 新增平台能力放到 `platforms/`，不要在 `sync/` 中直接判断 `sys.platform`。
- 新增本地 SQLite 存储使用 `storage/sqlite.connect()`，不要重复 PRAGMA。
- 新增 EXIF/GPS 解析放到 `media/exif.py`。
- 新增 CLI 子命令在 `cli/commands/` 对应域模块实现，并在 `cli/parser.py` 注册。
- 修改模块位置时同步更新 `tests/` 的镜像路径与 patch 目标。
- 用户可见行为变化更新 `docs/user/` 下对应文档；开发流程和扩展方式更新
  [`development.md`](development.md)；设计语义变化更新对应设计文档。

## 8. 验证命令

开发环境、常用测试与提交前门禁统一见 [`development.md`](development.md)
第 2、9 节；修改架构或依赖边界时至少运行：

```bash
uv run pytest tests/test_architecture.py -q --no-cov
uv run ruff check .
uv run mypy src
```
