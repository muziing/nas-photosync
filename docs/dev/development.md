# NAS PhotoSync 开发文档与技术手册

> 文档类型：开发文档 / 技术手册
> 状态：当前实现
> 适用平台：Linux / Windows
> 最后更新：2026-12-19
> 读者：维护者、贡献者、需要在本地调试或扩展 NAS PhotoSync 的开发者
>
> 相关文档：
> [`docs/user/README.md`](../user/README.md)（用户文档）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`architecture.md`](architecture.md)（架构分册）、
> [`design/ledger-design.md`](design/ledger-design.md)、
> [`design/fast-skip-design.md`](design/fast-skip-design.md)、
> [`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/watch-mode-design.md`](design/watch-mode-design.md)、
> [`design/audio-notification-design.md`](design/audio-notification-design.md)（声音与通知设计）

---

## 1. 文档定位

本文面向要修改 NAS PhotoSync 代码的人，回答“怎么开发、代码在哪、改哪里、
怎么验证”。它不重复用户安装步骤，也不替代深度设计文档：

- 安装、配置字段、日常命令、退出码：看 [`docs/user/README.md`](../user/README.md)。
- 包结构与依赖方向：看 [`architecture.md`](architecture.md)。
- 账本、快速跳过、相机卡识别、核验、钩子等原理：看对应的 `*-design.md`。
- 本文只保留开发所需的摘要、入口和扩展步骤，完整模块清单与依赖约束在架构文档。

推荐阅读顺序：

```text
README.md（知道工具做什么）
  → development.md（本文，能跑起来并找到代码）
  → architecture.md（理解分层与装配）
  → 按任务阅读对应设计文档（ledger / fast-skip / card-detection / watch-mode /
    audio-notification / upload-safety / verify-card / command-hooks 等）
```

---

## 2. 开发环境与常用命令

### 2.1 环境要求

- Python 3.12 或更高版本（`pyproject.toml` 中 `requires-python = ">=3.12"`）；
  本地开发推荐 3.14。CI 矩阵：Linux 覆盖 3.12/3.13/3.14，Windows 覆盖
  3.12/3.14；Windows 3.13 已在 2026-12-15 实机补充验证。
- [uv](https://docs.astral.sh/uv/) 管理虚拟环境和依赖。
- Linux 开发 udev 自动触发时需要 systemd；只开发 `watch` 模式不需要 root。
- Windows 开发 `watch` 模式需要系统 OpenSSH Client（`ssh`、`sftp`、
  `ssh-keygen`，仅 SFTP 后端需要）；`backend: local` 不需要 SSH；
  `backend: webdav` 不需要 OpenSSH，但需要可选依赖 `httpx`（dev 依赖组已包含，
  源码方式也可用 `uv sync --extra webdav`）。

### 2.2 初始化

```bash
cd /path/to/nas-photosync
uv sync
source .venv/bin/activate   # 可选；后续命令也可以统一使用 uv run
pre-commit install
```

`uv sync` 会按 `uv.lock` 安装运行与开发依赖。项目固定使用官方 PyPI，
配置见根目录 `uv.toml`；需要镜像或代理时，可通过 `UV_DEFAULT_INDEX`、
`HTTPS_PROXY` / `ALL_PROXY` 等环境变量覆盖本地设置。

### 2.3 常用命令

```bash
# 全量测试（pyproject 已默认开启行/分支 coverage）
uv run pytest

# 只跑某个模块
uv run pytest tests/sync/test_pipeline.py -q

# 并行测试（pytest-xdist）
uv run pytest -n auto

# 只跑受改动影响的测试（pytest-testmon）
uv run pytest --testmon

# 只检查文档相对链接（不参与覆盖率统计）
uv run pytest tests/test_docs_links.py -q --no-cov

# 文档站点本地预览 / 严格构建
uv run mkdocs serve
uv run mkdocs build --strict

# 检查模块/类/函数 docstring 覆盖率
uv run python devtools/check-docstrings.py

# 类型检查（strict）
uv run mypy src

# 代码检查与格式化
uv run ruff check .
uv run ruff format --check .

# 自动修复/格式化
uv run ruff check --fix .
uv run ruff format .

# 版本号一致性
uv run python devtools/check-version.py

# 运行覆盖率门禁（需先执行 pytest 生成 .coverage）
uv run python devtools/check-coverage.py

# 全部 pre-commit 检查
uv run pre-commit run --all-files

# 构建 wheel 与 sdist（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
```

质量门禁：

- `pytest` 默认带 `--cov=nas_photosync --cov-branch --cov-report=term-missing
  --cov-report=html`。
- `pyproject.toml` 中 `[tool.coverage.report] fail_under = 99`，总体覆盖率
  低于 99% 会失败。
- `devtools/check-coverage.py` 在 pre-commit 中分别检查行覆盖率与分支覆盖率，
  当前阈值均为 99%；任一低于阈值即失败。
- `mypy` 使用 `strict = true`；测试代码通过 overrides 放宽为允许无类型
  def。
- `devtools/check-docstrings.py` 要求模块、类、函数（含 dunder 与嵌套函数）
  docstring 覆盖 100%，在 pre-commit 中执行。
- `devtools/check-version.py` 在 pre-commit/CI 中校验 `pyproject.toml` 与
  `core/version.py` 版本一致。
- `ruff` 选择 `E/W/F/I/N/UP/B/C4`，行宽 88，双引号。
- 文档链接与架构检查：`uv run pytest tests/test_docs_links.py
  tests/test_architecture.py -q --no-cov`。

### 2.4 本地运行与调试

```bash
# 自动同步（无参数时等价于 sync；会枚举候选卷）
uv run nasphotosync

# 指定设备或挂载点
uv run nasphotosync sync sda1
uv run nasphotosync sync --mount-point /media/user/SD_CARD

# 本地 watch：等待一张卡，同步一次后退出
uv run nasphotosync watch
uv run nasphotosync watch --timeout 600
uv run nasphotosync watch --mount-point /media/user/SD_CARD --no-eject

# 只做识别诊断，不访问 NAS、不上传、不写数据库
uv run nasphotosync inspect
uv run nasphotosync inspect /media/user/SD_CARD --json --verbose

# 完全离线本地预览：不访问 NAS，不写任何状态
uv run nasphotosync preview

# 在线只读预演：会拉取 NAS 最新账本并检查目标可写，不写 NAS/清单
# （read_only=True 仅不创建远端目录，本地镜像/缓存仍可能更新）
uv run nasphotosync sync --dry-run

# 只读备份核验与预检
uv run nasphotosync verify-card
uv run nasphotosync doctor
```

日志默认写入 `~/.local/share/nas-photosync/logs/nasphotosync.log`，同时输出到
stderr（固定英文）。排查 udev 触发问题时使用：

```bash
sudo journalctl -u nas-photosync-trigger@* -f
```

调试锁冲突时注意：`sync` 使用非阻塞锁；`status`、`ledger pull/import`、
`rebuild`、`reconcile`、`audit`、`restore`、`ignore`、`verify-card` 等维护命令
使用阻塞锁。`watch` 空闲等待不持锁，只在真正同步时获取非阻塞锁；`watch
--loop` 遇到锁冲突会等待下一轮。

---

## 3. 代码结构

### 3.1 源码定位

完整的包结构、模块职责与测试目录以 [`architecture.md`](architecture.md) 第 2、5
节为准；本节只列出常见任务的入口，避免两处清单漂移。

| 要改什么 | 主要位置 |
|---|---|
| 同步阶段与结果汇总 | `sync/pipeline.py` 及 `sync/` 下各阶段模块 |
| 配置加载、默认值、校验 | `app/config.py`、`config_defaults.py`、`config_parsers.py`、`config_models.py` |
| 运行时装配与 CLI 门面 | `app/runtime.py`、`app/runner.py`、`app/services.py`、`app/hooks.py` |
| 参数解析与命令实现 | `cli/parser.py`、`cli/commands/*.py`、`cli/context.py`、`cli/decorators.py` |
| 相机卡识别、挂载与卸载 | `source/cardcheck.py`、`source/detector.py`、`source/cardid.py`、`source/mounts.py`、`source/lifecycle.py` |
| udev 自动挂载/卸载 helper | `platforms/mounting.py`（同时安装为 `/usr/libexec/nas-photosync/nas-photosync-udev-helper`）、`app/udev_mount.py`、`app/system.py`、`systemd/nas-photosync-trigger@.service.d/50-automount.conf` |
| 媒体格式、元数据、命名与时区 | `media/`（扩展名常量在 `core/media.py`） |
| 本地 SQLite、清单与 journal | `storage/sqlite.py`、`storage/ledger_store.py`、`storage/manifest.py`、`storage/journal.py` |
| NAS 账本与导入 | `ledger/client.py`、`sync/import_nas.py`、`sync/remote_scan.py` |
| 目标后端与上传引擎 | `target/contracts.py`、`target/local.py`、`target/sftp.py`、`target/webdav.py`、`target/uploader.py` |
| 系统集成模板与安装 | `app/system.py`、`app/udev_mount.py`、`platforms/systemd.py`、`platforms/mounting.py`、包内 `systemd/`、`udev/` |
| `watch` 单次/常驻与反馈 | `app/watch.py`、`app/watch_loop.py`、`platforms/feedback.py`、`platforms/sound.py`、`platforms/notify.py` |
| 只读核验 | `core/verify.py`、`media/scanner.py`、`sync/card_verify.py`、`cli/commands/verify.py` |

### 3.2 依赖约束

依赖方向图和逐包实际依赖见 [`architecture.md`](architecture.md) 第 3 节，由
`tests/test_architecture.py` 静态校验。开发时重点记住：

- `core/` 无内部依赖；`cli/` 只依赖 `app/`、`core/`；
- `target/`、`ledger/` 不依赖 `media/`；`media/` 不依赖 `source/`；
- `sync/` 不依赖 `app/`；`app/runtime.py` 是唯一同时装配所有组件的点；
- 平台差异放 `platforms/` 或既有 `source/mounts.py`、`source/cardid.py`；
- 新增 EXIF/GPS 解析放 `media/exif.py`；新增 SQLite 存储统一用
  `storage/sqlite.connect()`。

---

## 4. 运行时装配与同步流水线

### 4.1 调用入口

```text
nasphotosync / python -m nas_photosync
  → nas_photosync.cli.main
  → argparse 子命令
  → cmd_sync / cmd_watch / cmd_verify_card / cmd_doctor / ...
```

- `src/nas_photosync/__init__.py` 的 `main()` 只调用 `cli.main()` 并抛出
  `SystemExit`；`cli/__init__.py` 只保留参数解析和命令分发，无子命令时默认补
  `sync`（传设备名请显式写 `sync <device>`）。
- `cli/commands/sync.py` 负责策略映射、操作锁和调用 `run()` / `watch` 流程；
  `cmd_watch` 根据 `--loop` 或 `source.watch.loop` 选择 `watch_once` 或
  `watch_loop`。
- `cli/commands/verify.py` 的 `verify-card` 走只读路径：
  `app.services.verify_card()` → `build_card_verify_session()` →
  `sync/card_verify.py`，会获取阻塞操作锁，但不进入同步流水线，也不写账本、
  清单或源卡。
- `app/runner.run()` 负责参数校验、配置加载、日志初始化、依赖装配，交给
  `SyncPipeline` 后在结果边界发送桌面通知与外部命令钩子。
- `app/runtime.py` 是唯一的“配置 → 组件”映射点：`build_ssh_config`、
  `build_webdav_config`、`build_backend`、`build_ledger_paths`、
  `build_uploader`、`build_notifier`、`build_feedback`、`build_sync_deps`、
  `build_card_verify_session`、`build_runtime`；`build_backend` 的 `webdav`
  分支延迟导入 `httpx`，缺失时由 CLI/doctor/watch 转为安装提示。

### 4.2 同步阶段

`SyncPipeline.run()` 先创建本地缓存、按开关注册清单工厂与账本客户端，然后由
`_run()` 按顺序执行：

| 阶段 | 方法 | 职责 |
|---|---|---|
| 1 | `_resolve_mount` | 解析设备名/显式挂载点/候选卷，识别相机卡；udev 模式把非相机卡和挂载点消失视为良性跳过 |
| 2 | `scan_directory` | 扫描 `DCIM` 下的 JPG/RAW/HEIF 与视频，仅读目录和文件元数据；空卡直接返回 `NO_PHOTOS` |
| 3 | `_prepare_ledger` | 检查目标端主机密钥（本地后端恒通过）；非 dry-run 时推送 outbox、拉取账本；dry-run 以只读方式拉取且不推送 outbox；读取已处理哈希与元数据；多主机共享账本时告警 |
| 4 | `_preflight_target` | 检查后端能力与目标照片目录可写；缺少强制要求的原子不覆盖能力返回 `TARGET_UNSUPPORTED`，明确不可写返回 `TARGET_UNWRITABLE`，无法判断仅告警 |
| 5 | `_identify_card` | 读取卡片稳定标识；容量与历史不一致时视为克隆卡并全量哈希；全量哈希过期时告警 |
| 6 | `_build_plan` | 调用 `classify_photos` 做 L0/L1 分类；清单不可用时全部作为候选 |
| 7 | dry-run 出口 | 在线只读预演：预览目标路径与目录汇总；不哈希、不上传、不写清单、不向 NAS 写入。完全离线预览由独立的 `preview` 命令完成 |
| 8 | `_verify_samples` | 滚动校验 trusted 照片；发现不一致时整卡回退全量哈希 |
| 9 | `_stage_and_upload` | 本地缓存可用（`transfer.strategy` 为 `auto`/`stage`）时：分批暂存候选照片并内联计算 SHA-256，过滤已处理/重复内容，只为要上传的照片落盘校验，再读 EXIF、上传、写账本、按条件清理缓存 |
| 10 | `_direct_upload` | 直传模式（`transfer.strategy: direct`，或单个候选超过缓存上限自动回退）时：先在卡上计算候选哈希并去重，再读 EXIF 并直传 |

注意：在线 `dry-run` 仍会执行扫描、只读 `_prepare_ledger` 与只读
`_preflight_target`，因此**不是完全离线模式**；它只是不计算整文件哈希、
不上传、不写清单，也不向 NAS 写入（不推送 outbox、不创建远端目录）。完全
离线预览走 `nasphotosync preview`：由 `sync/preview.py` 编排，只读本地
`cache.db`/`manifest.db`，不构建目标后端、不访问 NAS、不触发反馈或钩子，
输出与 `--json` schema 见 [`design/preview-design.md`](design/preview-design.md)。
第 8–10 阶段实现分别在 `sync/verify.py`、`sync/staging.py`、`sync/hashing.py`、
`sync/upload.py`；`SyncPipeline` 中的同名方法只保留薄委托。

统一出口负责：

- 未预期异常转换为 `SyncStatus.ERROR` 并播放失败音；
- 已识别到相机卡且不是 dry-run 时，按 `source.eject` 卸载（包括 `NO_PHOTOS`
  和无新照片的 `SUCCESS`）；
- 关闭清单和本地缓存。

`SyncDeps` 通过工厂延迟创建 `LedgerStore`、`LedgerClient` 和
`ManifestStore`；`SyncDeps` 持有 `TargetBackend`、`Feedback`、`journal_dir`
等依赖，非相机卡或空卡场景不会访问 NAS。

### 4.3 结果与退出码

`core/results.py` 定义 `SyncStatus` 与 `SyncResult`：

| 状态 | 含义 | 退出码 |
|---|---|---|
| `SUCCESS` | 上传成功，或没有新照片 | 0 |
| `NO_PHOTOS` | 卡内没有匹配照片（空卡） | 0 |
| `NOT_CAMERA_CARD` | 不是相机卡、未找到候选卷 | 1（udev 为 0） |
| `MOUNT_NOT_FOUND` | 找不到设备挂载点 | 1（udev 为 0） |
| `NAS_UNREACHABLE` | NAS 不可达或账本拉取失败 | 1 |
| `HOST_KEY_MISSING` | `known_hosts` 缺少主机密钥 | 1 |
| `TARGET_UNWRITABLE` | 目标照片目录明确不可写 | 1 |
| `TARGET_UNSUPPORTED` | 目标后端缺少配置强制要求的能力（如原子不覆盖放置） | 1 |
| `LOCAL_CACHE_FULL` | 本地缓存可用空间不足，无法安全开始复制 | 1 |
| `SOURCE_CHANGED` | 同步期间源卡身份发生变化，已中止上传 | 1 |
| `UPLOAD_FAILED` | 部分或全部照片上传失败 | 1 |
| `ERROR` | 未预期异常 | 1 |
| `LOCK_BUSY` | CLI 层操作锁被占用（不是流水线状态，用于 `sync --json`） | 1（udev/手动）；0（udev 跳过后） |

`SyncResult.benign=True` 时退出码强制为 0，用于 udev 的非相机卡、挂载点
消失等良性跳过场景。`watch` 还使用 2（配置/环境错误）、3（等待超时）、
130（Ctrl+C）；完整退出码以 [`docs/user/commands.md`](../user/commands.md)
为准，详见 [`design/watch-mode-design.md`](design/watch-mode-design.md)。

---

## 5. 配置系统

### 5.1 加载与合并

`app/config.py` 的 `Config`：

1. 默认路径 `~/.config/nas-photosync/config.yaml`；也可通过 `--config` 指定。
2. 文件不存在时，写入完整默认配置（默认值定义在
   `app/config_defaults.py::default_config()`）。
3. 文件存在时，与默认配置通过 `_deep_merge` 深度合并；缺少的新字段自动补齐。
4. 非字典 YAML 内容按空配置处理。
5. 检测到旧版顶层键（`nas`、`storage`、`database`、`performance`、`upload`、
   旧 `watch`/`sound`/`notifications` 等）时在内存中迁移为 v2 并记录告警；
   `nasphotosync config migrate` 可写回备份后的 v2 文件。映射见
   [`docs/user/configuration.md`](../user/configuration.md) 第 3.1 节。

字段的完整示例和用户说明以 [`docs/user/configuration.md`](../user/configuration.md)
为准，本文不复制第二份配置清单。

### 5.2 关键派生与校验

- `config.manifest_path`：`state.manifest` 为空时使用 `state.database` 同目录下的
  `manifest.db`；`state.database` 为空时使用 `state.dir/cache.db`。
- `config.ledger_local_dir` / `ledger_outbox_dir`：缺省为 `state.dir` 下的
  `ledger/` 与 `outbox/`；`config.journal_dir` 缺省为账本本地目录的
  `journal/`；`config.lock_path` 缺省为账本本地目录父目录下的
  `nas-photosync.lock`，均可用 `state.*` 显式覆盖。
- `config.photo_root` / `ledger_root`：`destination.backend == "local"` 时优先取
  `destination.local.photos_dir` / `ledger_dir`，否则取
  `destination.photos_root` / `destination.ledger_root`。
- `watch_settings()`：`poll_interval_sec > 0`、`settle_sec >= 0`、
  `timeout_sec >= 0`；非法值抛出 `ValueError`，`watch` 返回 2。
  `source.watch.loop` / `loop_interval_sec` / `removed_settle_sec` 由 `watch_loop`
  读取。
- `source.eject`：只接受 `auto` / `always` / `never`；非法值告警并回退 `auto`。
  `watch --no-eject` 通过 `Config.override_eject_after_sync()` 只修改内存配置，
  不写回文件。
- `source.discovery`：`auto` / `lsblk` / `fs`，非法值回退 `auto`；
  `source.scan_roots` 必须为列表；`source.card_id` 只接受 `auto` / `off`
  （YAML 未加引号的 `off` 解析为 `False` 时按 `off` 处理）。
- `media.include_videos` 必须是 YAML 布尔值，否则回退 `true`；
  `photos.layout` 只接受 `flat` / `monthly`；`destination.backend` 只支持
  `sftp` / `local` / `webdav`；WebDAV 通过可选 extra
  `nas-photosync[webdav]` 延迟加载 `httpx`；`smb` / `ftp` 已明确不做原生后端，
  在 `build_backend()`、`doctor` 与 `watch` 预检阶段给出“不支持”错误。
- `transfer.strategy`：`auto` / `stage` / `direct`；`transfer.verify.mode`：
  `off` / `size` / `hash` / `sample`（废弃的 `auto` 会告警并回退 `size`）；
  `transfer.verify.sample_percent` 0–100；`transfer.timeout.*`、
  `transfer.rename.*`（`timeout_sec` 正数、`retries` 非负整数、
  `retry_backoff_sec` 非负秒数）与 `transfer.temp.max_age_hours` 在解析层
  回退默认值并告警；`transfer.remote_fsync`
  只接受 `auto` / `off`；`transfer.require_atomic_rename` 由上传引擎在预检和
  上传入口消费，后端缺少 `atomic_no_overwrite` 时拒绝上传并返回
  `TARGET_UNSUPPORTED`，设为 `false` 则降级并记录告警。
- `fast_skip.known` 只接受 `auto` / `off`；`fast_skip.verify_sample`、
  `full_hash_interval_days` 为非负整数，非法值告警并回退默认值。
- `feedback.sound.*` / `feedback.notifications.*` 通过 `sound_settings()` /
  `notification_settings()` 校验并回退默认值；`hooks.commands` 由
  `hook_command_settings()` 逐条校验，非法条目整条禁用。
- 历史配置中的 `source.policy`、`audit.hash_mode` 以及
  `destination.smb` / `destination.ftp` 占位已废弃：加载时记录告警并在内存中
  移除，不改变命令入口策略或审计行为；`config migrate --write` 可清理并保留
  备份。

### 5.3 新增配置项

1. 在 `app/config_defaults.py::default_config()` 增加默认值。
2. 需要校验时在 `app/config.py` / `config_parsers.py` / `config_models.py`
   增加 property 或解析函数，明确非法值的回退/异常策略。
3. 在 `app/runtime.py` 或 `sync/pipeline.py` 消费该配置；不要在业务模块
   直接读 YAML。
4. 更新 [`docs/user/configuration.md`](../user/configuration.md) 的字段说明、默认值
   与适用平台。
5. 在 `tests/app/test_config.py` 或 `test_config_edge.py` 增加默认值、非法值、
   配置合并与迁移测试。

---

## 6. CLI 与扩展

### 6.1 命令树

完整参数、输出与退出码以 [`docs/user/commands.md`](../user/commands.md) 为准；
下表是开发视角的命令域摘要。

| 命令 | 作用 | 锁 |
|---|---|---|
| `nasphotosync sync [device]` | 同步一张卡；无参数时枚举候选卷 | 非阻塞 |
| `nasphotosync watch` | 等待一张卡并同步一次；`--loop` 常驻 | 空闲不持锁，同步时非阻塞 |
| `nasphotosync inspect [path]` | 只读识别诊断 | 不持锁 |
| `nasphotosync preview [device]` | 完全离线本地预览目标路径与候选（只读本地状态，不访问 NAS） | 阻塞 |
| `nasphotosync verify-card [path]` | 只读备份核验（`--quick` / `--offline` / `--strict-ignored`） | 阻塞 |
| `nasphotosync status` | 推送 outbox、拉取账本、显示缓存状态 | 阻塞 |
| `nasphotosync ledger pull [--force]` | 拉取账本并显示状态 | 阻塞 |
| `nasphotosync ledger import --from-nas` | 从 NAS 已有照片生成 adopted 事件 | 阻塞 |
| `nasphotosync ledger export --out FILE` | 导出本地账本镜像 | 无锁 |
| `nasphotosync rebuild` | 从本地镜像重建缓存 | 阻塞 |
| `nasphotosync reconcile` | 扫描目标目录，更新 present | 阻塞 |
| `nasphotosync audit [--hash] [--adopt] [--media ...] [--since ...] [--max-size ...]` | 快速审计或全量 SHA-256 审计 | 阻塞 |
| `nasphotosync restore <hash>` / `--missing --yes` | 允许某个/全部缺失哈希重新上传 | 阻塞 |
| `nasphotosync ignore <hash>` / `--path FILE` | 忽略某个哈希或文件 | 阻塞 |
| `nasphotosync config init [--profile ...]` / `config migrate` | 生成 v2 配置或迁移旧配置 | 无锁 |
| `nasphotosync doctor [--offline] [--json]` | 配置与目标端预检 | 无锁 |
| `nasphotosync system install-udev` / `uninstall-udev` | 安装/移除 udev 规则与触发服务；`--automount` 额外安装 root 所有的受保护 helper 与 automount drop-in | 无锁 |
| `nasphotosync system install-timers` / `uninstall-timers` | 安装/移除定时维护单元 | 无锁 |
| `nasphotosync system status` | 查看系统集成安装状态（含 automount helper 与 drop-in） | 无锁 |
| `nasphotosync system udev-mount` / `udev-unmount` | 内部兼容/诊断入口：保留供手工以 root 调用，automount drop-in 已改用独立受保护 helper | 无锁 |

全局参数：`--version`、`--config`、`--lang`。`--config` 可放在子命令之前，
`watch` 也支持放在子命令之后。`sync` / `watch` 共享参数：`--full-hash`、
`--no-fast-path`、`--verify-sample N`、`--dry-run`；`watch` 另有 `--timeout`、
`--interval`、`--mount-point`、`--no-eject`、`--loop`；`sync` 另有
`--mount-point`、`--json` 和内部 `--udev`。`preview` 支持 `DEVICE`、
`--mount-point`、`--full-hash`/`--no-fast-path` 与 `--json`。`inspect`、`status`、
`verify-card`、`preview`、`doctor` 支持 `--json`。

`watch --timeout` / `--interval` 必须是有限数值（上限 10 年 / `315360000` 秒，
`--interval` 与配置 `poll_interval_sec` 必须大于 0），`--verify-sample` 必须是
非负 32 位整数；`NaN`、`Infinity`、非法字符串、负数或超大值由参数解析直接报错
（退出码 2）。配置侧对应的解析规则见 `app/config_parsers.py`。

`system` 命令只做系统集成：模板唯一来源位于包内
`src/nas_photosync/systemd/` 与 `src/nas_photosync/udev/`（含 automount
drop-in），`scripts/` 下的源码安装脚本直接读取同一份模板；Python 渲染与写文件
在 `app/system.py`，源码脚本渲染与源文件属主/权限校验在
`scripts/_install-common.sh`，root/用户解析和 `systemctl`/`udevadm` 调用在
`platforms/systemd.py`；`--automount` 安装 root 所有的受保护 helper
`/usr/libexec/nas-photosync/nas-photosync-udev-helper`（内容为
`platforms/mounting.py` 副本，带 `/usr/bin/python3 -I` shebang）并生成
`nas-photosync-trigger@.service.d/50-automount.conf`；drop-in root 前缀使用干净
`PATH` 调用 helper 并传入运行用户/组（挂载根 root 所有 `0711`、挂载点 `0700`、
挂载选项带 `uid/gid/umask=077` 且命令使用 `--`，目录基于 fd 收紧并在 mount
前复核 inode），底层只读挂载与卸载逻辑在 `platforms/mounting.py`（只调用
绝对路径系统工具），内部兼容入口 `app/udev_mount.py` 保留用于手工诊断；
CLI 不直接导入 `platforms`。模板渲染拒绝控制字符并转义 `%`，临时文件使用
`mkstemp`/`mktemp`。

### 6.2 代码分工

- `cli/parser.py`：只定义子命令和参数，不做 I/O。
- `cli/commands/`：按业务域实现命令（`sync`、`ledger`、`maintenance`、`verify`、
  `config`、`doctor`、`system`）；不要在 `cli/__init__.py` 堆业务逻辑。
- `cli/context.py`：按参数缓存 `Config`，并在配置加载后重新归并界面语言。
- `cli/output.py`：`sync --json`、`status`、`inspect` 与 `verify-card` 输出构造。
- `cli/decorators.py`：维护命令的阻塞锁装饰器。
- `cmd_sync` 自己管理非阻塞锁，因为 udev 锁冲突要按良性跳过返回 0；
  `watch` 在同步阶段自行获取非阻塞锁，空闲等待不持锁。

### 6.3 新增子命令

1. 在 `cli/parser.py` 注册子命令和参数，设置 `func`。
2. 在 `cli/commands/` 对应域模块实现 `cmd_xxx(args)`，返回整数退出码。
3. 需要串行化时使用 `@_locked(blocking=True/False)` 或显式
   `operation_lock`。
4. 需要配置时通过 `cli.context.get_config(args)` 获取配置，再调用
   `app.runtime` 的构建函数或 `app/services.py` 门面；不要在命令里手工拼装
   SSH/账本对象。
5. 在 `tests/cli/` 增加参数、退出码与 JSON 输出测试；必要时加集成测试。
6. 更新 [`docs/user/commands.md`](../user/commands.md) 的命令说明，并同步
   中英两份用户文档。

---

## 7. 数据与持久化

### 7.1 账本

- NAS 上的 `destination.ledger_root`（本地后端为 `destination.local.ledger_dir`）
  是唯一真相来源，只追加 JSONL 段。
- 每台主机只写 `ledger/<host_id>/`，读取时合并所有主机目录。
- 事件类型：`uploaded`、`adopted`、`ignored`、`forgotten`；状态只有
  `processed` / `forgotten` 两种；事件带 `kind`（`photo`/`video`，缺省按
  `photo`）与 `time_source`（`exif`/`container`/`mtime`）。
- 本地 `state.ledger_dir` 保存已推送段的镜像，`state.outbox_dir` 保存尚未推送
  的段；NAS 不可用时靠本地镜像支撑 `rebuild` 和部分审计。
- 账本不记录 GPS；EXIF/容器时间、时区和归一化 UTC 时间会落盘；默认单段上限
  `ledger.segment_max_events: 500`。

完整数据模型、段格式、rev 规则、删除/恢复语义见
[`design/ledger-design.md`](design/ledger-design.md)。

### 7.2 本地 SQLite 缓存

`storage/ledger_store.py` 的 `LedgerStore` 是可删除重建的缓存，主要表：

- `ledger_segments`：已拉取段的路径、大小、SHA-256、拉取时间；
- `photos`：内容哈希、状态、rev、EXIF/容器元数据与 `present` 状态；
- `photo_locations`：哈希对应的远端相对路径。

缓存损坏时，`storage/sqlite.py` 会备份损坏文件并清掉 WAL/SHM，再重建。

### 7.3 卡片清单

`storage/manifest.py` 的 `ManifestStore` 记录“某张卡上某个相对路径对应哪个
内容哈希”，用于 L0 快速跳过：

- `cards`：卡片标识、来源、容量、初始化状态、首次/最近出现、最近全量哈希时间；
- `card_files`：相对路径、大小、mtime_ns、内容哈希、来源与验证时间 `verified_ts`。

清单是本地缓存，不是真相来源；删除或损坏只会导致下一次全量哈希。清单中
的哈希必须与账本 `processed` 集合交叉验证后才会被信任；路径查找在 Windows/
Linux 间按大小写不敏感兼容，存在仅大小写不同歧义时回退哈希。

### 7.4 快速跳过

`sync/fastskip.py`（模型与健康检查分别在 `fastskip_models.py`、
`fastskip_health.py`）按三级判定：

- L0：本地清单精确命中（卡片、路径、大小、mtime、哈希一致且哈希为
  `processed`）；
- L1：账本元数据 + 轻量媒体时间匹配（本卡清单中的 `(basename, size)` 唯一、
  EXIF/容器/HEIF 时间一致）；
- L2：完整 SHA-256。

`sync/verify.py` 执行滚动校验，发现不一致时整卡回退全量哈希并标记清单未验证；
`--full-hash` / `--no-fast-path` 强制所有媒体走 L2。算法细节、漏传概率和边界见
[`design/fast-skip-design.md`](design/fast-skip-design.md)。

### 7.5 性能与缓存设计

同步性能的核心原则是“先筛选，再缓存”：

1. **扫描**：只读取 SD 卡目录与文件元数据，不读文件内容；
2. **筛选**：用本地清单/账本元数据分类，只对候选媒体计算 SHA-256；
3. **缓存**：只把候选照片暂存到本地 SSD，并在复制时内联计算哈希；
4. **过滤**：已处理/重复内容在哈希后直接丢弃 `.part`，不落盘、不做读回校验；
5. **处理与上传**：在 SSD 上读取 EXIF、批量上传，SFTP 优先使用批量模式与
   SSH 连接复用。

由此带来的行为：

- 没有候选时，不产生缓存写入和删除；
- 本地缓存模式下，候选媒体只从卡上完整读取一次；
- SFTP 批量失败时回退到单文件上传，保证可靠性；
- Windows 禁用 SSH 连接复用，单文件使用 `sftp put`，避免盘符冒号歧义。

缓存管理（字段完整说明见 [`docs/user/configuration.md`](../user/configuration.md)）：

- `transfer.strategy` 控制 `auto` / `stage` / `direct`；`auto` 当前等同 `stage`，
  单个候选超过有效缓存上限时本次自动回退直传；
- `cache.dir` 建议放在 SSD；检测到 HDD 会告警；
- 有效缓存上限取 `min(cache.max_size_gb, 可用空间 - cache.min_free_gb)`，超过时
  自动分批；不大于 0 时在复制前返回 `LOCAL_CACHE_FULL`；
- `cache.retention_days` 控制失败/未校验会话的保留天数，`0` 关闭；
- `cache.cleanup_on_success` 只在本批全部成功且都通过 `size`/`hash` 校验时清理
  暂存；`off` 视为未校验并保留缓存。

快速跳过的判定与漏传边界见 [`design/fast-skip-design.md`](design/fast-skip-design.md)；
上传落盘、校验、超时、临时文件与 journal 见
[`design/upload-safety-design.md`](design/upload-safety-design.md)；上传器的平台差异见
[`design/watch-mode-design.md`](design/watch-mode-design.md) 第 7 节（平台适配）。

---

## 8. 设备与平台适配

### 8.1 相机卡识别

`source/cardcheck.py` 使用内容识别，不依赖读卡器型号：

- 硬门槛：根目录有 `DCIM`，`DCIM` 下存在 DCF 子目录（3 位数字 + 5 位字符）
  且其中有媒体文件（JPG/RAW/HEIF 或 `media.include_videos` 开启时的视频）；
- 来源证据：JPG/RAW/HEIF 的完整 EXIF（`Make` / `Model` / `DateTimeOriginal`）
  或 HEIF/视频的有效容器头；
- 三种策略：`strict`、`balanced`、`manual`；`manual` 只要求存在 `DCIM`；
  `balanced` 允许只有 DCF 目录的空卡；RAW EXIF 不可读时允许从 `strict`
  降级为 `balanced` 并告警。

策略映射：

| 入口 | 策略 |
|---|---|
| 无参数 `nasphotosync sync` | `strict` |
| `nasphotosync sync sda1` / 显式设备 | `balanced` |
| `nasphotosync sync --mount-point PATH` | `manual` |
| `nasphotosync watch` | `balanced` |
| `nasphotosync watch --mount-point PATH` | `manual` |
| udev `sync --udev %i` | `strict` |

完整的判定表、DCF 正则、EXIF 规则、误识别边界和验收记录见
[`design/card-detection-design.md`](design/card-detection-design.md)。

### 8.2 挂载点与卷枚举

- Linux：`source/mounts.py` 按 `source.discovery` 工作：`auto` 优先
  `lsblk --json` 枚举真实挂载卷，失败或无匹配时回退；`lsblk` 只使用块设备
  枚举；`fs` 只扫描 `source.scan_roots` 或 `/media/<user>`、
  `/run/media/<user>`、`/mnt` 的直接子目录。
- Windows：通过 `ctypes` 枚举盘符，结合 `GetDriveTypeW` 与 BusType 判断
  可移动盘/SD/MMC；固定盘 BusType 读取失败时不进入自动候选。
- udev 模式按设备名查找挂载点，最多重试 10 秒；
- `--mount-point` / `source.mount_point` 跳过枚举，直接处理指定路径。

### 8.3 Linux 自动触发

- 包内唯一模板 `src/nas_photosync/udev/99-nas-photosync.rules`（源码安装脚本
  直接读取同一文件）宽匹配 mmc、USB 存储、`ID_DRIVE_FLASH_SD` 以及 superfloppy 卡；
- udev 触发 `nas-photosync-trigger@<device>.service`；
- 服务执行安装后的 `nasphotosync sync --udev %i`（模板占位符由
  `system install-udev` 或 `scripts/install-udev.sh` 分别渲染为已安装可执行文件
  或项目 `.venv/bin/python -m nas_photosync`）；
- 服务模板注入 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`，用户已登录时
  可播放桌面声音并发送通知；未登录时自动降级；`TimeoutStartSec=infinity`；
- 无头服务器可加 `--automount` 安装受保护 helper 与 drop-in，在
  `ExecStartPre` 以 root、干净 `PATH` 只读挂载到
  `/run/nas-photosync/mnt/<device>`（挂载根 root 所有 `0711`、挂载点 `0700`、
  按运行用户 `uid/gid/umask=077`），在 `ExecStopPost` 自动卸载；
- 触发服务模板的运行 `PATH` 固定为 `/usr/sbin:/usr/bin:/sbin:/bin`，不含用户
  可写目录或 `@CLI_BIN_DIR@`；
- 默认 udev 模式仍要求卡已被系统挂载；登录界面不会自动挂载，此时服务等待后良性退出；
- 程序内识别相机卡，普通 U 盘静默退出，不访问 NAS、不响铃；
- 已有任务持锁时，新进程输出 WARNING 后退出 0，不排队。

### 8.4 Windows watch 与平台差异

| 能力 | Linux | Windows |
|---|---|---|
| 文件锁 | `fcntl.flock` | `msvcrt.locking` 字节范围锁 |
| 挂载点发现 | `lsblk` 真实卷枚举 + 目录回退 | 盘符枚举 + BusType |
| 卸载 | `auto` 仅 `udisksctl`；`always` 可回退 `sudo umount` | 不支持，不操作 |
| 提示音 | 桌面音频（`pw-play`/`paplay`/`aplay`）优先，蜂鸣器回退；通知使用 `notify-send`/`gdbus` | `winsound.Beep`，不可用静默降级 |
| 桌面通知 | `notify-send`，缺失时 `gdbus` | PowerShell WinRT Toast，失败回退 `NotifyIcon` 气泡 |
| SSD 检测 | `findmnt` / sysfs（`platforms/disk.py`） | 无可靠信息时保守返回 `True` |
| SSH 连接复用 | `ControlMaster` / `ControlPath` / `ControlPersist` | 禁用 |
| 单文件上传 | `sftp put` | `sftp put`，避免 `scp` 远端 shell 注入与 `C:\...` 冒号歧义 |
| 常驻循环 | `watch --loop`（SIGTERM/SIGINT） | 非推荐目标（信号语义有限） |

> 声音与系统通知的实现细节、配置字段和降级规则见
> [`design/audio-notification-design.md`](design/audio-notification-design.md)。

`watch` 的单次/常驻流程、稳定等待、锁、卸载策略、Ctrl+C 和 Windows 前置条件见
[`design/watch-mode-design.md`](design/watch-mode-design.md)。

---

## 9. 测试与质量

### 9.1 目录与命名

测试目录镜像源码包，完整结构见 [`architecture.md`](architecture.md) 第 5 节：

```text
tests/
├── conftest.py
├── test_architecture.py / test_docs_links.py / test_entrypoint.py
├── test_i18n_catalog.py / test_log_language.py / test_packaging.py
├── app/ cli/ core/ integration/ ledger/ media/
├── platforms/ source/ storage/ sync/ target/
```

约定：

- 一个源码模块对应一个 `test_<module>.py`；
- 边缘用例放在同目录的 `test_<module>_edge.py`，不再使用全局
  `test_edge_cases.py`；
- 类名对应被测类或函数组；
- 集成测试放在 `tests/integration/`（watch 流程、本地后端、只读卡、脚本）；
- pytest 使用 `--import-mode=importlib` 与 `pythonpath = ["src"]`，不要修改
  `sys.path`。

### 9.2 依赖注入与替身

- `SyncPipeline` 通过 `SyncDeps` 注入 detector、scanner、uploader、feedback、
  renamer、resolver、backend、journal_dir 及存储/账本/清单工厂；测试不需要
  patch 模块全局变量。
- `watch_once` / `watch_loop` 提供 `sync_func`、`notify_func` 注入点；时钟与
  休眠也有薄封装便于测试替换。
- `tests/integration/test_watch_flow.py` 使用临时目录模拟 SD 卡和本地模拟
  NAS，覆盖 watch 端到端流程、status 并发和退出码；`test_local_backend.py`
  覆盖本地后端；`test_read_only_card.py` 验证源卡只读。
- WebDAV 协议测试使用 `tests/target/webdav_fake.py` 提供的仅标准库内存 fake
  服务端，不访问真实 NAS；`tests/target/test_webdav.py`、
  `tests/target/test_webdav_protocol.py` 覆盖配置/协议/上传引擎，
  `tests/app/test_webdav_config.py` 覆盖配置解析与 CLI 缺失 extra，
  `tests/sync/test_remote_scan.py` 覆盖无远端 shell 的客户端下载扫描、元数据
  解析与临时文件清理，`tests/integration/test_webdav_backend.py` 覆盖账本往返、
  单次下载审计采纳/导入、失败不写账本、doctor 与 watch 预检，
  `tests/integration/test_webdav_packaging.py` 覆盖可选依赖打包契约。

### 9.3 测试分层

| 层级 | 位置 | 重点 |
|---|---|---|
| 单元测试 | `tests/<package>/` | 纯函数、边界、异常分支、平台分支 |
| 集成测试 | `tests/integration/` | watch 流程、锁、退出码、模拟 NAS |
| 脚本/部署 | `tests/integration/test_scripts.py` | shell、systemd、udev、Windows 配置、安装/卸载冒烟 |
| 实机测试 | 手工 / 脚本 | udev、真实读卡器、真实 NAS、Windows、WebDAV（`devtools/webdav_probe.py` + [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md)） |

平台分支测试要显式设置 `IS_WINDOWS` 或使用平台专属文件，避免在 Linux 上
误跑 Windows 分支；涉及真实盘符的测试要隔离候选卷。

### 9.4 脚本与实机验收

脚本分为面向用户的 `scripts/` 与项目根目录仅开发使用的 `devtools/`；
清单和分发约定见 [`scripts/README.md`](https://github.com/muziing/nas-photosync/blob/master/scripts/README.md) 与
[`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md)。`devtools/` 不随 sdist
分发；原先依赖生产 NAS 配置、已与 v2 配置/输出不匹配的
`scripts/e2e-test.sh` 已移除，端到端流程由
`tests/integration/test_watch_flow.py` 使用模拟卡和本地目标覆盖。

```bash
# Linux udev 安装与诊断（源码目录）
sudo scripts/install-udev.sh
# 无头自动挂载/卸载：
sudo scripts/install-udev.sh --automount
sudo scripts/diagnose-udev.sh

# 脚本静态检查（bash/systemd/udev/PowerShell 配置）
uv run pytest tests/integration/test_scripts.py -q --no-cov

# WebDAV 协议/后端/配置/打包定向测试（不访问真实 NAS）
uv run pytest tests/target/test_webdav.py tests/target/test_webdav_protocol.py \
  tests/app/test_webdav_config.py tests/integration/test_webdav_backend.py \
  tests/integration/test_webdav_packaging.py -q --no-cov

# WebDAV 实机探测（仅操作显式指定的测试根目录，地址与密码按实际替换）
# 默认严格校验 TLS，校验失败即 FAIL 且不发送凭据；仅诊断时显式加 --insecure
uv run python devtools/webdav_probe.py \
  --url https://192.168.1.10:5006 \
  --username your-nas-user \
  --password-file ~/.config/nas-photosync/webdav.pass \
  --test-root /WebDAVTest
```

Windows 验收工具：

```text
devtools/windows/config.win-e2e.example.yaml   # 隔离测试配置模板
devtools/windows/setup-win-e2e.ps1             # 创建隔离测试环境
devtools/windows/run-win-smoke.ps1             # 自动化冒烟检查
```

完整步骤、逐项命令和判定标准见
[`windows-test-plan.md`](test-plans/windows-test-plan.md)。

### 9.5 验收状态

| 项目 | 状态 |
|---|---|
| Linux 内置 mmc / USB 读卡器识别 | 已实机验证 |
| 普通 U 盘拒绝、udev 静默退出 | 已实机验证 |
| 相机卡 udev 自动触发 | 已实机验证 |
| udev `--automount` 自动挂载/卸载（helper、drop-in） | 已实机验收主链路（2026-12-18，无头 Ubuntu 26.04，本地构建 wheel：root 安装 drop-in、只读挂载、strict 识别、快速跳过、服务退出自动卸载，测试后恢复）；SEC-03 后改为 root 所有独立 helper 与干净 PATH，并支持旧 drop-in 自动迁移（2026-12-19，渲染/权限/绝对命令/迁移路径自动化覆盖；实机复验建议见 `design/card-detection-design.md` 18.7）；换不同 UUID 卡、普通 U 盘清理与同步失败卸载由自动化测试覆盖 |
| Linux 桌面声音与系统通知 | 已实机验证（watch 与 udev 登录态；未登录受挂载限制）；SEC-08 后通知/音频命令参数前加 `--`、音频路径使用绝对路径，外部命令与挂载参数安全边界由自动化测试覆盖 |
| Windows 声音与桌面通知 | 已实机验证（2026-12-11；Toast 未注册 AUMID 时自动回退气泡） |
| 蜂鸣器硬件 | 本机 `winsound.Beep` 可听；专用蜂鸣器设备仍待验证 |
| 快速跳过与滚动校验 | 已实机验证（Windows 真实卡 L0 1790 命中） |
| 自动卸载、操作锁冲突 | 已实机验证（Windows 不自动卸载属预期） |
| `verify-card` 只读核验 | 已实机验收（2026-12-15，Nikon Z50 II；详见 `verify-card-design.md` 第 16.1 节） |
| Windows `watch` | 已实机验证（2026-12-11，R-01–R-36；2026-12-15 补充 Python 3.12/3.13/3.14） |
| NAS Docker 部署（fnOS） | 已实机验证（2026-12-14，D-01–D-21） |
| 原生 WebDAV 后端（fnOS） | 已实机验收（2026-12-16，隔离测试目录）；客户端导入/采纳于 2026-12-18 补齐，2026-12-19 完成 fnOS 实机复测（F4/F5）；少量条件性未覆盖项与部署注意事项见 [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md) 第 5.2、5.3、5.4 节 |
| 容器内 fast-skip 与热插拔 | 已实机验证（`/run/udev` + `rslave`） |
| Python 3.12–3.14 | Linux CI/全量测试通过；Windows 11 实机全量测试通过（2026-12-15，3.12.10/3.13.17/3.14.10） |
| PyPI 发布与安装 | 0.7.0 已于 2026-12-18 发布到 PyPI；TestPyPI 演练、`uv tool` / `pipx` 安装及版本验证通过；GitHub Release 与 GHCR 镜像同步发布 |
| `system` 系统集成 | Windows 上返回 2 已验证；Linux 使用正式 PyPI 0.5.1 安装环境完成真实 root udev/timer 安装、插卡触发、锁串行、卸载与普通 U 盘静默退出验收（2026-12-16） |
| 外部命令钩子 | 单元测试与集成测试通过；支持无头通知脚本与同步后集成 |
| 其他 NAS 厂商、ARM64 镜像 | 待验证 |
| 真实 RAW-only 卡 | 待实机验证（Windows 合成/复制 NEF 已补充验证） |
| 纯 HEIF-only / 视频-only 卡 | 待实机验证（Windows 合成样本已补充验证） |
| 多张相机卡同时插入告警 | 待实机验证 |
| 多卡队列 | 未实现，见 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) |

未完成项的优先级与下一步统一见 [`roadmap.md`](roadmap.md) 第 4 节。识别验收明细见
[`design/card-detection-design.md`](design/card-detection-design.md) 第 18 节；
Windows `watch` 明细见 [`design/watch-mode-design.md`](design/watch-mode-design.md)
第 14.2.1 节；NAS Docker 明细见
[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) 第 4 节。

---

## 10. 构建、发布与部署

### 10.1 构建

```bash
uv build --no-build-isolation
```

产物在 `dist/`：wheel 与 sdist。项目使用 `uv_build` 后端；
`[project.scripts]` 注册 `nasphotosync = "nas_photosync:main"`。

wheel 只包含运行所需内容：`nas_photosync/**`、`locales/**`、`py.typed`、
`systemd/**`（含 `nas-photosync-trigger@.service.d/50-automount.conf`）与
`udev/**` 模板。sdist 通过
`[tool.uv.build-backend] source-include` 额外包含 `docs/`、面向用户的
`scripts/`、`tests/` 和 `docker/`，用于源码审查、用户脚本和独立构建；
`devtools/**` 以及本地过程文档 `docs/dev/archive/**`、`docs/dev/progress.md`
在 `source-exclude` 中排除，不会进入对外分发的 sdist。

```bash
# 检查 wheel 内容
unzip -l dist/nas_photosync-*.whl

# 检查 wheel 内容与 metadata（CI 使用）
uv run python devtools/check-wheel.py dist/*.whl

# 检查 sdist 必需内容并排除过程文档、缓存与敏感文件（CI 使用）
uv run python devtools/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
```

构建后端 `uv_build` 在 `[build-system]` 中精确固定为 `0.13.14`，并由
`dev` 依赖组的 `uv-build==0.13.14` 与 `uv.lock` 记录哈希；PEP 517 隔离构建
不读取 `uv.lock`，因此先 `uv sync --locked` 再用
`uv build --no-build-isolation` 复用锁文件哈希约束的后端。`twine` 也在
`dev` 组锁定，发布/CI 使用 `uv run --locked twine check`，不使用 `uvx`
临时解析发布工具。运行时依赖均声明兼容上界，避免用户侧解析到不兼容大版本。
workflow 中所有 Actions 固定完整 commit SHA，pre-commit
hook `rev` 同样固定 SHA，依赖更新由 Dependabot 每周创建 PR 后人工审核。

### 10.2 版本号

- `pyproject.toml` 的 `version` 是唯一事实来源；
- `src/nas_photosync/core/version.py` 的 `__version__` 必须与之一致，
  `nas_photosync.__version__` 与 CLI `--version` 都从该模块读取；
- Git tag 使用 `v<version>`；
- `devtools/check-version.py` 在 CI 和发布前校验 `pyproject.toml`、`core/version.py`
  与可选期望 tag 的版本一致性；
- 发布流程见 [`release.md`](release.md)。

发布前保持版本一致，并更新 `docs/user/` 中受影响的安装/兼容性说明。

### 10.3 发布

PyPI 发布由 [`.github/workflows/release.yml`](https://github.com/muziing/nas-photosync/blob/master/.github/workflows/release.yml)
执行：

- 推送 `v*` tag → 构建、校验、发布到 PyPI；
- 手动触发并输入 `testpypi` → 发布到 TestPyPI；
- 使用 PyPI Trusted Publishing，不保存 API token；
- 发布 job 使用 GitHub Environment `pypi` / `testpypi`。

发布检查清单、版本 bump、TestPyPI 演练和回滚步骤见
[`release.md`](release.md)；设计与决策见
[`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)。

### 10.4 部署脚本

| 脚本 | 作用 |
|---|---|
| `scripts/install-udev.sh` | 安装 udev 规则、systemd 服务模板；`--automount` 安装受保护 helper 与 drop-in |
| `scripts/uninstall-udev.sh` | 移除 udev 规则、服务、automount drop-in 与受保护 helper |
| `scripts/diagnose-udev.sh` | 静态检查 udev 安装状态（含 automount helper 路径），或实时监控设备事件 |
| `scripts/install-timers.sh` | 安装每日对账/每周审计 timer |
| `scripts/uninstall-timers.sh` | 移除 timer，不删除数据 |
| `scripts/nas-photosync-watch.sh` | Linux 源码目录 watch 启动脚本 |
| `scripts/nas-photosync-watch.cmd` | Windows 源码目录 watch 启动脚本 |
| `scripts/export-image.sh` | 导出离线 Docker 镜像 `.tar.gz` |

`install-udev.sh` 与 `install-timers.sh` 都会按当前项目路径、`SUDO_USER`
及其主目录/主组渲染单元模板，不再把开发机路径原样复制到 `/etc`。
两者共用 `scripts/_install-common.sh` 中的 root 检查、用户解析、源文件属主/
权限校验和单元渲染函数。脚本在任何 `source` 之前及公共函数内部都会校验
脚本目录及其全部父目录链（直到 `/`，含项目根目录）、公共脚本、消息目录与模板
不是符号链接、属主可信（root 或安装用户）且不是世界可写/非私有组可写；组可写
仅在本机私有主组（组名等于属主且无成员）时兼容。父目录链校验阻止共享仓库中
其他用户重命名替换 `scripts/` 目录的 TOCTOU；残余竞态仅限 root 或主动执行
`sudo` 的安装用户修改自己拥有的文件（该用户本身就是安装授权主体），因此源码
脚本不复制到 root 目录执行，而是以完整链校验限制可修改主体。Shell 渲染器显式
检查 ASCII/C1 控制字符、`sed` 失败通过子 shell `EXIT` trap 清理临时文件；
特权命令使用 `/usr/bin/...` 绝对路径并设置干净 `PATH`。安装后仍建议运行
`sudo scripts/diagnose-udev.sh` 确认规则命中。

系统集成模板只有一份：包内 `src/nas_photosync/udev/` 与
`src/nas_photosync/systemd/`（sdist 与 wheel 都包含，含 automount drop-in）。
模板只使用以下占位符，由两条安装路径分别渲染：

| 占位符 | `nasphotosync system` | 源码安装脚本 |
|---|---|---|
| `@CLI_COMMAND@` | 安装后的 `nasphotosync` 绝对路径 | `<项目>/.venv/bin/python -m nas_photosync` |
| `@CLI_BIN_DIR@` | 可执行文件所在目录 | `<项目>/.venv/bin` |
| `@RUN_USER@` / `@RUN_GROUP@` | 运行用户/主组 | `SUDO_USER` 的用户/主组 |
| `@RUN_HOME@` | 运行用户主目录 | `SUDO_USER` 主目录 |
| `@UDEV_HELPER@` | `/usr/libexec/nas-photosync/nas-photosync-udev-helper` | 同左（固定 root helper 路径） |

两条路径渲染后都校验不得残留未知占位符，并拒绝占位符取值中的控制字符、
把 `%` 转义为 `%%`；`scripts/` 不再保留模板副本，模板契约由
`tests/integration/test_scripts.py` 和 `tests/app/test_system.py` 覆盖。新增
占位符时必须同时更新 `app/system.py`、`scripts/_install-common.sh` 与契约测试。

PyPI 安装用户没有仓库目录，应使用 `nasphotosync system install-udev` /
`install-timers`；模板随 wheel 分发（含
`systemd/nas-photosync-trigger@.service.d/50-automount.conf`），渲染逻辑在
`app/system.py`，`platforms/systemd.py` 负责 root/用户解析与
`systemctl`/`udevadm` 调用；`--automount` 把包内 `platforms/mounting.py` 安装
为 root 所有的 `/usr/libexec/nas-photosync/nas-photosync-udev-helper`，由干净
`PATH` 的 drop-in root 前缀调用，不执行用户可写 venv 中的 Python；内部
`system udev-mount` / `udev-unmount` 入口通过 `app/udev_mount.py` 保留用于
手工诊断与兼容。
`scripts/` 下的 shell 安装脚本保留给源码运行和兼容旧流程，直接从仓库或
sdist 的 `src/nas_photosync/` 读取模板；开发、CI 与发布校验脚本统一放在
`devtools/`，不随 sdist 分发。

### 10.5 容器镜像

镜像结构与运行时契约见
[`design/docker-deployment-design.md`](design/docker-deployment-design.md)；
实机验收步骤见
[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)。

```bash
# 本地构建（网络受限时加 --network host 与代理 build-arg）
docker build -t nas-photosync:0.7.0-local .

# 可选：构建带 WebDAV extra 的本地镜像（不发布官方 -webdav tag）
docker build --build-arg WITH_WEBDAV=1 \
  -t nas-photosync:0.7.0-local-webdav .
python3 devtools/check-docker-image.py --variant default \
  nas-photosync:0.7.0-local
python3 devtools/check-docker-image.py --variant webdav \
  nas-photosync:0.7.0-local-webdav

# 离线导出 / 目标机导入
scripts/export-image.sh -t nas-photosync:0.7.0-local
gunzip -c nas-photosync-0.7.0-local.tar.gz | docker load

# 容器内诊断（示例路径）
docker run --rm --user 1000:1001 --group-add 1000 \
  -v ./config:/config:ro -v ./state:/state -v ./cache:/cache \
  -v ./photos:/photos -v ./ledger:/ledger \
  nas-photosync:0.7.0-local --config /config/config.yaml doctor --offline --json
```

约定：

- 本地补丁镜像使用 `-local` / `-local-webdav` 等后缀，不覆盖发布 tag；
- 默认镜像不含 WebDAV extra；容器内使用 WebDAV 时通过 `WITH_WEBDAV=1`
  自行构建，不发布官方 `-webdav` tag；
- 基础镜像默认固定 `tag@sha256:` digest，升级时用 `docker buildx imagetools
  inspect <image:tag>` 核实并同步更新 `Dockerfile` 与 `tests/integration/test_docker_assets.py`；
  `check-docker-image.py` 使用无网络/只读/无 capability 容器执行检查；
- 发布镜像由 [`.github/workflows/docker.yml`](https://github.com/muziing/nas-photosync/blob/master/.github/workflows/docker.yml)
  在推送 `v*` 标签时构建并推送到 GHCR（当前仅 `linux/amd64`）；修改
  Docker 相关文件时该 workflow 在 PR 上运行两种镜像的构建冒烟检查；
- 构建需要网络（基础镜像 + PyPI），运行期不联网；
- 修改 Dockerfile、compose 或容器权限模型后，必须重跑
  [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)。

---

## 11. 开发约定

### 11.1 代码

- 注释和 docstring 使用中文；所有模块、类、函数（含 dunder 和内部嵌套函数）
  都必须有 docstring，由 `devtools/check-docstrings.py` 强制检查。
- 使用 `ruff format`，不要手工对齐；行宽 88，双引号。
- 类型注解按 `mypy --strict` 编写；确实无法标注时使用 `Any` 并说明原因。
- 异常在流水线边界转换为 `SyncResult`，不要让未预期异常直接冒泡到
  systemd/udev。
- 平台差异集中在 `platforms/`；路径处理统一用 `pathlib`，远端路径使用
  POSIX 风格。
- 日志固定英文、可操作的信息，不调用 `tr()`；用户可见文案使用 `tr()`/`trn()`，
  英文原文即 msgid，中文译文放 `locales/zh-Hans.json`。不要记录 GPS 坐标、
  照片内容或完整 EXIF 字典；EXIF/GPS 异常日志只记录异常类型，不拼接第三方
  异常文本。人类可读输出与日志统一使用 `core/filenames.py` 的
  `escape_control_characters` / `app/logging.py` 的 `SafeFormatter` 转义
  文件名、路径、EXIF 与错误文本中的控制字符，不要直接打印原始控制字符。
- Shell 脚本的用户可见消息放 `scripts/i18n/en.sh` 与 `scripts/i18n/zh-Hans.sh`，
  通过 `msg <key> [args]` 调用；英文目录是兜底，新增消息必须同时补两份。
- 新增同步阶段优先在 `SyncPipeline` 增加私有方法，不在 `app/runner.py`
  写业务逻辑。

### 11.2 测试

- 修改模块位置时同步更新 `tests/` 的镜像路径与 patch 目标。
- 新增分支要有对应测试；异常路径和平台分支不能只靠手工验证。
- 行覆盖率与分支覆盖率均不得低于 99%；不要用无意义的测试堆覆盖率。
- 涉及真实硬件的测试放到手工验收文档，不放进单元测试。

### 11.3 文档

- 用户可见行为变化：更新 `docs/user/` 下对应文档（安装、命令、日常使用等）。
- 用户文档保持中英双语：中文是事实来源，英文镜像放 `docs/user/` 同目录、以 `.en.md` 结尾；
  开发文档、设计文档和测试计划只保留中文。规则见
  [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) 第 9 节。
- 开发流程、模块职责、扩展方式变化：更新本文；包结构与依赖方向变化更新
  `architecture.md`；当前进度/待办变化更新 `roadmap.md`；安全加固进度与状态更新
  [`security-hardening.md`](security-hardening.md)。
- 数据格式、算法、恢复语义变化：更新对应设计文档；验收结论变化更新设计文档的
  验收章节或 `test-plans/`，其他文档只链接，不复制。
- 每篇文档头部保留“文档类型 / 状态 / 最后更新 / 相关文档”。
- 历史决策/迁移过程就地标注“历史”，不再作为当前实现依据；本地过程报告放
  `docs/dev/archive/`（已被 `.gitignore` 与 sdist 排除），不得混入当前文档或
  提交跟踪。
- 修改文档后运行 `uv run pytest tests/test_docs_links.py -q --no-cov`，确保相对
  链接有效且中英文档配对完整；涉及架构约束时同时运行
  `tests/test_architecture.py`；修改导航、站点结构或文档后运行
  `uv run mkdocs build --strict`，确保站点构建无告警。

### 11.4 分支与 Pull Request

分支模型是单主干：`master` 是唯一长期分支，始终可发布。不建 `develop`、
`release/*`、`hotfix/*`，也不保留长期存活的特性分支。

**分支命名与生命周期**

- 前缀与提交类型一致：`feat/`、`fix/`、`docs/`、`refactor/`、`test/`、
  `ci/`、`chore/`，后接短横线主题，例如 `docs/en-user-docs`；
- 一律从最新 `master` 切出，1～3 天内合并，合并后删除本地与远程分支；
- 分支存活超过一周，说明应该拆小或先合并一部分。

**一个 PR 装多少东西**

| 情况 | 建议 |
|---|---|
| 默认 | 一个主题一个分支一个 PR |
| diff 超过约 800 行，或需要分阶段审阅 | 拆成多个 PR |
| 同一主题的代码 + 测试 + 文档 | 不拆，拆开无法独立验证 |
| 纯文档的错别字、链接修正 | 直接提交 `master`，不必开 PR |
| 依赖关系强（下层不合并上层就编译不过） | 可以堆叠，但不超过 3～4 层 |

堆叠 PR（stack）适合“基础设施 → 迁移 → 收尾”这种必须按顺序合的链条；纯文档
改动通常没必要堆叠，一个 PR 即可。堆叠层数越多，底层返工时上层重落的成本越高。

**合并流程**

1. 推分支后开 Draft PR，等 CI 全绿：`Lint, types, docs`、`Test (Linux)`、
   `Test (Windows)`、`Build artifacts`；
2. 自审 Files changed，确认没有密钥、真实 NAS 地址、日志、数据库或生成物；
3. PR 标题即最终提交标题，使用中文约定式提交格式，正文写变更要点和验证结论；
4. 用 **Rebase and merge** 合并，保持 `master` 线性；不要用 merge commit；
5. 合并后删除分支，本地 `git switch master && git pull --ff-only`；
6. 堆叠 PR 从底层往顶层依次合并；若底层提交被改写，用
   `git rebase --onto origin/master <底层分支>` 重落上层并
   `git push --force-with-lease`。

`master` 没有分支保护，CI 是否通过靠自觉；不要在 CI 红的情况下合并，也不要
`--force` 推送 `master`。

---

## 12. 路线图

当前进度、已完成、待完成、候选/待评估、暂缓项和非目标统一维护在
[`roadmap.md`](roadmap.md)，安全加固待办与阶段维护在
[`security-hardening.md`](security-hardening.md)，本页不再重复列表，避免两处漂移。

- 安全加固待办：[`security-hardening.md`](security-hardening.md)
- 项目定位与非目标：[`design/project-positioning.md`](design/project-positioning.md)
- 平台支持矩阵：[`design/platform-support.md`](design/platform-support.md)
- 媒体格式范围：[`design/media-support.md`](design/media-support.md)
- 相册集成策略：[`design/library-integration.md`](design/library-integration.md)
- 竞品参照：[`design/competitive-reference.md`](design/competitive-reference.md)

路线图是方向性说明，不代表已承诺的版本时间。

---

## 13. 参考文档

- [`docs/user/README.md`](../user/README.md)：用户安装、配置、使用、FAQ。
- [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)：文档索引与单一事实来源。
- [`roadmap.md`](roadmap.md)：路线图、优先级、非目标。
- [`design/project-positioning.md`](design/project-positioning.md)：定位、目标用户、边界。
- [`design/platform-support.md`](design/platform-support.md)：平台矩阵、macOS 策略、挂载。
- [`design/media-support.md`](design/media-support.md)：照片、HEIF、视频范围。
- [`design/library-integration.md`](design/library-integration.md)：Immich/PhotoPrism 集成。
- [`design/competitive-reference.md`](design/competitive-reference.md)：竞品参照。
- [`architecture.md`](architecture.md)：包结构、依赖方向、装配、测试结构。
- [`design/ledger-design.md`](design/ledger-design.md)：账本、缓存、恢复、对账、审计。
- [`design/fast-skip-design.md`](design/fast-skip-design.md)：快速跳过与漏传边界。
- [`design/card-detection-design.md`](design/card-detection-design.md)：相机卡识别、
  udev、卷枚举、`inspect`、验收记录。
- [`design/watch-mode-design.md`](design/watch-mode-design.md)：`watch` 单次/常驻流程、
  平台差异、Windows 验收。
- [`design/audio-notification-design.md`](design/audio-notification-design.md)：声音提示、
  桌面通知、会话探测与降级链。
- [`design/upload-safety-design.md`](design/upload-safety-design.md)：本地落盘、
  不覆盖、上传后校验、超时、临时文件与中断恢复。
- [`design/backend-architecture.md`](design/backend-architecture.md)：local/SFTP/WebDAV
  后端契约、能力模型与扩展方式。
- [`design/webdav-backend-design.md`](design/webdav-backend-design.md)：原生 WebDAV
  后端设计、可选依赖、协议与验收计划。
- [`design/verify-card-design.md`](design/verify-card-design.md)：只读备份核验。
- [`design/command-hooks-design.md`](design/command-hooks-design.md)：外部命令钩子与
  事件契约。
- [`design/docker-deployment-design.md`](design/docker-deployment-design.md)：容器镜像与
  NAS 部署。
- [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)：PyPI 分发、
  打包与系统集成。
- [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md)：多卡队列草案。
- [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md)：Windows 实机验收指南。
- [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)：NAS Docker
  实机验收指南。
