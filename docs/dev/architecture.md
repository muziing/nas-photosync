# NAS PhotoSync 架构说明

> 文档类型：架构分册
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01
> 读者：需要理解包结构、依赖方向或运行时装配的开发者
>
> 相关文档：
> [`development.md`](development.md)（开发手册与质量门禁）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引，GitHub 仓库文件）、
> [`design/ledger-design.md`](design/ledger-design.md)、
> [`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/watch-mode-design.md`](design/watch-mode-design.md)、
> [`design/backend-architecture.md`](design/backend-architecture.md)

---

## 1. 架构背景

早期所有模块平铺在 `src/nas_photosync/` 顶层，`main.py` 同时承担装配、编排、清单策略、卸载和异常映射，`cli.py` 同时承担参数解析、命令实现、输出格式化和运行时装配；EXIF、SQLite 连接、大小写不敏感路径查找等逻辑重复，测试大量 patch 模块全局变量。重构按“变化原因”划分包，目标是单文件职责单一、依赖方向清晰、平台差异集中、同步流程可注入依赖、测试目录与源码包镜像。当前开发约定以本文第 3、4 节和 [`development.md`](development.md) 为准。

---

## 2. 包结构

```text
src/nas_photosync/
├── __init__.py / __main__.py     # console_scripts 入口与 python -m 入口
├── app/                          # 组合根：配置、日志、运行时装配、run/watch、系统集成、doctor、hooks
├── cli/                          # 参数解析、命令分发、输出、锁装饰器、按业务域划分的 commands/
├── core/                         # 模型、常量与仅依赖标准库的跨层安全文件原语
├── locales/                      # 用户可见文案 JSON（英文 msgid → 简体中文）
├── systemd/ / udev/              # 系统集成模板唯一来源（含 automount drop-in）
├── platforms/                    # 操作系统差异：锁、声音、通知、会话、磁盘、挂载、systemd、外部命令
├── source/                       # 相机卡识别、挂载点查找、卷枚举、卡片标识、卸载生命周期
├── media/                        # EXIF、HEIF/视频容器、扫描、哈希、时区、重命名、路径查找
├── storage/                      # 本地 SQLite、账本缓存、卡片清单、上传批次 journal
├── ledger/                       # NAS 只追加账本客户端
├── target/                       # 目标后端契约与 local/SFTP/WebDAV 实现、上传引擎
└── sync/                         # 同步流水线与各阶段：发现、滚动校验、预览、核验、暂存、直传、快速跳过、导入
```

关键模块入口：

| 包 | 关键模块 | 职责 |
|---|---|---|
| `app` | `config.py` / `config_defaults.py` / `config_parsers.py` / `config_models.py` / `config_validation.py` / `config_wizard.py` | v2 配置加载、默认值、解析回退、设置模型、字段校验与交互式向导 |
| `app` | `runtime.py` / `runner.py` / `services.py` | 唯一装配点、run 门面、CLI 服务门面 |
| `app` | `watch.py` / `watch_loop.py` / `hooks.py` / `system.py` / `udev_mount.py` | watch 单次/常驻、外部钩子、系统集成、automount 兼容入口 |
| `app` | `doctor.py` / `doctor_messages.py` / `i18n.py` / `logging.py` | 预检诊断与文案、界面语言协商、日志安全格式化 |
| `cli` | `parser.py` / `parser_common.py` / `argparse_localization.py` / `program_info.py` / `parsers/` / `commands/` / `context.py` / `output.py` / `decorators.py` | 参数注册与本地化、版本与许可证声明、命令实现、配置上下文、按域拆分输出辅助、操作锁装饰器 |
| `core` | `results.py` / `events.py` / `photo.py` / `media.py` / `filenames.py` / `fsutil.py` / `preview.py` / `verify.py` / `capture.py` / `feedback.py` / `i18n.py` / `version.py` | 结果、账本事件、共享媒体模型、扩展名、文件名安全、文件安全原语、预览/核验/拍摄时间/反馈模型、界面文案查表、版本号 |
| `platforms` | `locking.py` / `feedback.py` / `sound.py` / `notify.py` / `session.py` / `mounting.py` / `systemd.py` / `disk.py` / `command.py` / `fs.py` / `timezone.py` | 平台差异与反馈/挂载/系统命令、本地时区探测 |
| `source` | `cardcheck.py` / `detector.py` / `mounts.py` / `cardid.py` / `lifecycle.py` | 识别、挂载/卸载、卷枚举、卡片标识、生命周期 |
| `media` | `scanner.py` / `hashing.py` / `exif.py` / `heif.py` / `bmff.py` / `video_meta.py` / `metadata.py` / `renamer.py` / `timezone.py` / `paths.py` | 扫描、安全哈希、元数据、BMFF 解析、命名、时区、路径查找 |
| `storage` | `sqlite.py` / `ledger_format.py` / `ledger_store.py` / `manifest.py` / `journal.py` | 统一 SQLite、账本格式与完整性、账本缓存、卡片清单、journal |
| `ledger` | `client.py` | 段拉取/推送、outbox、本地镜像 |
| `target` | `contracts.py` / `local.py` / `sftp.py` / `webdav.py` / `uploader.py` | 后端契约、三个后端、上传引擎 |
| `sync` | `pipeline.py` / `planning.py` / `discovery.py` / `verify.py` / `staging.py` / `hashing.py` / `upload.py` / `fastskip*.py` / `cache.py` / `preview.py` / `card_verify.py` / `import_nas.py` / `remote_scan.py` / `batch.py` / `manifest_sync.py` / `outcome.py` | 同步编排、计划共享与阶段实现、批次统计、清单同步与结果汇总 |

完整文件级清单以源码为准；新增模块时同步更新测试镜像路径。常见开发任务入口见 [`development.md`](development.md) 第 3 节。

---

## 3. 依赖方向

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

硬约束（由 `tests/test_architecture.py` 静态校验）：

- 顶层包必须符合 `ALLOWED_PACKAGE_EDGES` 允许矩阵：`core` 不依赖内部包；`platforms`、`storage`、`target`、`media` 只依赖 `core`；`source` 只依赖 `core` 与 `media`；`ledger` 只依赖 `core`、`target`、`storage`；`sync` 只依赖 `core`、`platforms`、`media`、`source`、`storage`、`target`、`ledger`；`app` 依赖业务组件但不依赖 `cli`；`cli` 只依赖 `app` 与 `core`；根目录入口只依赖 `core` 与 `cli`。
- `core/` 不导入任何 `nas_photosync.*`；`core/fsutil.py` 只使用标准库，提供私有权限、`O_NOFOLLOW`/普通文件校验、原子写与安全遍历原语；`core/filenames.py` 是文件名清洗、`host_id` 校验与控制字符转义的单一来源。
- 包级与包内模块级依赖均不得有循环；跨顶层包不得导入单下划线私有符号。
- `target/`、`ledger/` 不导入 `media/`；共享模型放在 `core/photo.py`。WebDAV 通过可选 extra 延迟加载 `httpx`，拍摄时间偏移解析通过 `[timezone]` extra 延迟加载 `timezonefinder`。
- `sync/` 不导入 `app/`；`sync/pipeline.py` 不创建配置、不初始化日志、不装配真实组件。
- 只有 `app/runtime.py` 可以构造 `LocalBackend`、`SSHBackend`、`WebDAVBackend` 等具体目标后端实例。`app/services.py`、`app/config_validation.py`、`app/doctor.py`、`app/watch.py` 只能按白名单引用 `target` 的异常、纯校验函数、可选依赖探测或类型，具体后端构造统一走 `runtime.build_backend`。
- `app/config.py` 等基础配置模块不反向依赖 `sync` 业务模块。
- 平台分支判断（`sys.platform`、`os.name` 或导入的 `IS_WINDOWS` 平台常量）限定在白名单：`platforms/**`、`core/fsutil.py`、`storage/sqlite.py`、`source/mounts.py`、`source/cardid.py`、`source/detector.py`、`target/local.py`、`target/sftp.py`、`target/webdav.py`、`sync/fastskip_models.py`、`app/config.py`、`app/config_validation.py`、`app/doctor.py`、`app/i18n.py`；`fcntl`/`msvcrt`/`winreg` 只允许在 `platforms/` 导入。新增平台差异应优先放入 `platforms/`，确实属于协议适配或跨层原语时再更新白名单与文档。

当前源码导入与上述规则一致，没有反向跨层依赖、包级/模块级循环或跨包私有导入。历史重构已经把 watch 编排上移到 `app/watch.py`，卸载策略改为字符串注入，扩展名常量集中到 `core/media.py`，`PhotoFile` 移到 `core`，NAS 导入编排移到 `sync/import_nas.py`，CLI 统一通过 `app/services.py` 访问业务服务。

---

## 4. 关键设计决策

### 4.1 同步流水线

`SyncPipeline` 按阶段拆分，阶段方法只做薄委托，具体实现位于 `sync/` 各模块：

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

统一出口负责把未预期异常转换为 `SyncStatus.ERROR`，在已识别相机卡且非 dry-run 时按 `source.eject` 卸载，并关闭清单与本地缓存。`SyncDeps` 通过工厂延迟创建账本缓存、账本客户端和清单，保持非相机卡场景不访问 NAS。完全离线的 `preview` 不走 `SyncPipeline`，只装配源卡识别、扫描、重命名和只读本地状态读取；语义见 [`design/preview-design.md`](design/preview-design.md)。

### 4.2 运行时装配

`app/runtime.py` 是唯一的配置到组件映射点，提供 `build_ssh_config`、`build_webdav_config`、`build_backend`、`build_ledger_paths`、`build_uploader`、`build_feedback`、`build_preview_deps`、`build_sync_deps`、`build_card_verify_session`、`build_runtime` 等构建函数。`doctor` 的在线检查与配置向导的连通性探测也通过 `runtime.build_backend` 装配后端，不直接构造具体后端类；`doctor` 会把预检阶段已校验的 SSH/WebDAV 配置传给 `build_backend` 复用，避免重复校验和重复告警。`SyncDeps` 持有 `TargetBackend`，不再持有 `ssh_config`；`Runtime.ssh_config` 仅 SFTP 后端有值。后端契约与能力模型见 [`design/backend-architecture.md`](design/backend-architecture.md)。`app/runner.py` 只做参数校验、配置加载、日志初始化、依赖装配和流水线调用。

一次同步的运行时数据流与持久化边界：

```text
配置 → app/runtime.py → SyncDeps → SyncPipeline
                         │
                         ├─ 源卡（只读）：识别 → 扫描 → 哈希
                         ├─ 本地状态：SQLite 缓存 + 卡片清单 + outbox/镜像
                         ├─ TargetBackend → NAS 照片目录（临时文件 → 校验 → 不覆盖）
                         └─ LedgerClient  → NAS 账本根（先写 outbox，再推送只追加段）
```

### 4.3 CLI

`cli/__init__.py` 提供 `main()` 入口、反馈诊断参数错误 JSON 兜底、未指定子命令时的默认 `sync`/帮助处理与配置/目标异常到退出码的统一映射；`cli/parser.py` 只负责顶层解析器组装与命令函数注入，`cli/argparse_localization.py` 集中处理帮助与错误文案本地化，`cli/parser_common.py` 提供共享参数校验、用户帮助页脚（在线文档、源码地址与许可证标识）和子命令注册辅助，`cli/program_info.py` 维护 `--version`/`--license` 的版权、SPDX 标识与 GNU 风格法律声明，具体子命令定义按业务域位于 `cli/parsers/`。命令实现位于 `cli/commands/`，识别、预览、核验、同步、doctor 等命令域的输出按需拆分到 `cli/commands/*_output.py`，其余仍留在对应命令模块；跨命令共享的 JSON/状态辅助保留在 `cli/output.py`。新增子命令的步骤见 [`development.md`](development.md) 第 6 节；用户命令、参数和退出码以 [`../user/commands.md`](../user/commands.md) 为准。

### 4.4 去重与收敛

- JPG/RAW EXIF、HEIF/视频时间统一经 `media/metadata.py` 分发；扩展名与媒体类型常量在 `core/media.py`。
- SQLite 连接、PRAGMA 与损坏备份统一在 `storage/sqlite.py`；`ManifestStore` 与 `LedgerStore` 通过 `SQLiteStoreBase` 共享信任状态、schema 受控校验、只读探针与上下文关闭；状态目录与敏感文件权限、`O_NOFOLLOW`、原子写原语统一在 `core/fsutil.py`。
- 账本段/outbox/边车限额、摘要解析、换行候选摘要与段文件名可移植性判断集中在 `storage/ledger_format.py`，`ledger/client.py` 与 `storage/ledger_store.py` 共用并保留各自异常与错误文案包装。
- 源文件安全哈希、快照校验与 fstat 一致性判断集中在 `media/hashing.py`，扫描器、`verify-card` 与本地缓存共用并保留各自错误映射。
- 快速跳过计划构建、公共配置视图与预览目标路径解析集中在 `sync/planning.py`，`sync/pipeline.py` 与 `sync/preview.py` 共用并保留原日志文案与降级优先级。
- 平台命令失败详情统一经 `platforms/command.py::command_error_detail` 提供；通知与声音模块保留原私有别名。
- `source/cardcheck.py` 在单次 DCF 目录遍历中汇总媒体样本、侧车与未知文件统计，同时保留原私有查询包装。
- 跨平台文件名清洗、`host_id` 校验与控制字符转义统一在 `core/filenames.py`，扫描/重命名/暂存/SFTP 边界、CLI 人类输出与日志 `SafeFormatter` 共用。
- 大小写不敏感路径查找统一在 `media/paths.py`；SSD 检测在 `platforms/disk.py`。
- `UploadEngine` 只依赖 `target.contracts` 中协议中立的 `UploadBackend`；SSH/SFTP 批量与远端脚本原语仅保留在 `SSHBackend` 内部，临时目录由引擎通过 `temp_dir` 参数显式传入。`NASUploader` 兼容门面与 `runtime.NASUploader` 别名已移除；`target/__init__.py` 只重导出契约，具体后端由 `app/runtime.py` 从各自子模块装配。
- `operation_lock` 接收锁文件路径，平台锁不依赖 `Config`。
- `verify-card` 只读判定在 `sync/card_verify.py`，通过 `build_card_verify_session` 装配；不进入同步流水线，也不写账本、清单或源卡。

### 4.5 平台模块边界

`source/mounts.py` 与 `source/cardid.py` 仍在一个文件内包含 Linux/Windows 分支。两处逻辑规模有限、共享常量与辅助函数，继续拆分带来的测试 patch 成本高于收益，因此保留为单一平台适配模块；其他平台差异放 `platforms/`。

### 4.6 国际化

`core/i18n.py` 只做内存查表；`app/i18n.py` 负责语言协商、`locales/*.json` 加载与 fallback；`cli/context.py` 在配置加载后按 `language` 重新归并语言。语言优先级为 `--lang` > `NASPHOTOSYNC_LANG` > 配置 `language` > `LC_ALL`/`LC_MESSAGES`/`LANGUAGE`/`LANG` > 系统 UI 语言 > `en`。构造解析器前只按 CLI/环境/系统设置语言，保证 `--help` 不依赖配置文件；配置加载后再叠加 `language`。英文原文即 msgid，用户可见文案调用 `tr()`/`trn()`，缺翻译回落英文。日志以英文为主，不调用 `tr()`；`--json` 输出、配置键、退出码与账本格式永不翻译。Shell 脚本消息目录在 `scripts/i18n/`，`sudo` 下会读取 `SUDO_USER` 配置回落。

### 4.7 udev 自动挂载与卸载

`system install-udev --automount` 渲染包内 automount drop-in，并把 `platforms/mounting.py` 安装为 root 所有的独立 helper。设计要点是：同步主体仍以普通用户运行；root 前缀只调用固定路径 helper，不执行用户可写 venv/项目目录中的 Python；helper 自包含、只依赖标准库和绝对路径系统工具；挂载根/挂载点权限与只读挂载选项限制其他本地用户访问；服务退出后清理 helper 自己创建的挂载，不触发程序卸载通知。具体识别/udev 设计见 [`design/card-detection-design.md`](design/card-detection-design.md)，安全控制与信任边界见 [`security-hardening.md`](security-hardening.md) SEC-03/SEC-08。

---

## 5. 测试与验证入口

测试目录镜像源码包，测试分层、依赖注入与质量门禁见 [`testing.md`](testing.md)，常用命令见 [`development.md`](development.md) §2.3。修改架构或依赖边界时至少运行：

```bash
uv run pytest tests/test_architecture.py -q --no-cov
uv run ruff check .
uv run mypy src
```

开发约定、文档同步和提交前全量门禁见 [`development.md`](development.md) 第 11 节与 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）。
