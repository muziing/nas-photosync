# NAS PhotoSync 开发文档与技术手册

> 文档类型：开发文档 / 技术手册
> 状态：当前实现
> 适用平台：Linux / Windows
> 最后更新：2026-12-15
> 读者：维护者、贡献者、需要在本地调试或扩展 NAS PhotoSync 的开发者
>
> 相关文档：
> [`docs/user/README.md`](../user/README.md)（用户文档）、
> [`docs/README.md`](../README.md)（文档索引）、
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
- 账本、快速跳过、相机卡识别的原理：看对应的 `*-design.md`。
- 本文只保留开发所需的摘要、入口和扩展步骤。

推荐阅读顺序：

```text
README.md（知道工具做什么）
  → development.md（本文，能跑起来并找到代码）
  → architecture.md（理解分层与装配）
  → 按任务阅读 ledger / fast-skip / card-detection / watch-mode / audio-notification 设计文档
```

---

## 2. 开发环境与常用命令

### 2.1 环境要求

- Python 3.12 或更高版本（`pyproject.toml` 中 `requires-python = ">=3.12"`）；
  本地开发推荐 3.14，CI 覆盖 3.12/3.13/3.14。
- [uv](https://docs.astral.sh/uv/) 管理虚拟环境和依赖。
- Linux 开发 udev 自动触发时需要 systemd；只开发 `watch` 模式不需要 root。
- Windows 开发 `watch` 模式需要系统 OpenSSH Client（`ssh`、`sftp`、
  `ssh-keygen`）。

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

# 检查模块/类/函数 docstring 覆盖率
uv run python devtools/check-docstrings.py

# 类型检查（strict）
uv run mypy src

# 代码检查与格式化
uv run ruff check .
uv run ruff format --check src tests

# 自动修复/格式化
uv run ruff check --fix .
uv run ruff format src tests

# 运行覆盖率门禁（需先执行 pytest 生成 .coverage）
uv run python devtools/check-coverage.py

# 全部 pre-commit 检查
uv run pre-commit run --all-files

# 构建 wheel 与 sdist
uv build
```

质量门禁：

- `pytest` 默认带 `--cov=nasphotosync --cov-branch --cov-report=term-missing
  --cov-report=html`。
- `pyproject.toml` 中 `[tool.coverage.report] fail_under = 99`，总体覆盖率
  低于 99% 会失败。
- `devtools/check-coverage.py` 在 pre-commit 中分别检查行覆盖率与分支覆盖率，
  当前阈值均为 99%；任一低于阈值即失败。
- `mypy` 使用 `strict = true`；测试代码通过 overrides 放宽为允许无类型
  def。
- `devtools/check-docstrings.py` 要求模块、类、函数（含 dunder 与嵌套函数）
  docstring 覆盖 100%，在 pre-commit 中执行。
- `ruff` 选择 `E/W/F/I/N/UP/B/C4`，行宽 88，双引号。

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

# 只分类，不哈希、不上传、不写清单
uv run nasphotosync sync --dry-run
```

日志默认写入 `~/.local/share/nas-photosync/logs/nasphotosync.log`，同时输出到
stdout。排查 udev 触发问题时使用：

```bash
sudo journalctl -u nas-photosync-trigger@* -f
```

调试锁冲突时注意：`sync` 使用非阻塞锁；`status`、`reconcile`、`audit` 等
维护命令使用阻塞锁。`watch` 空闲等待不持锁，只在真正同步时获取非阻塞锁。

---

## 3. 代码结构

### 3.1 包结构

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
│   ├── logging.py              # 控制台与滚动文件日志
│   ├── system.py               # udev/systemd 模板渲染与安装
│   ├── runtime.py              # 唯一组件装配点
│   ├── hooks.py                # 外部命令钩子事件分类与调度
│   ├── runner.py               # run() 公共门面
│   ├── services.py             # CLI 服务门面
│   └── watch.py                # watch 单次流程（等待、锁、通知）
│
├── cli/                        # 用户接口层
│   ├── __init__.py             # main() 与命令分发
│   ├── parser.py               # argparse 子命令与参数
│   ├── decorators.py           # 维护命令的操作锁装饰器
│   ├── output.py               # status/inspect 输出
│   └── commands/
│       ├── sync.py             # sync / watch / inspect
│       ├── ledger.py           # status / ledger / rebuild
│       ├── maintenance.py      # reconcile / audit / restore / ignore
│       └── system.py           # system install/uninstall/status
│
├── core/                       # 无 I/O 的模型与常量
│   ├── version.py              # 静态版本号（唯一来源）
│   ├── events.py               # 账本事件模型、kind/time_source、UTC 时间
│   ├── media.py                # 媒体扩展名与 photo/video 类型判断
│   ├── photo.py                # PhotoFile 共享数据模型
│   └── results.py              # SyncResult / SyncStatus / 退出码
│
├── systemd/                    # 随 wheel 分发的 systemd 单元模板
├── udev/                       # 随 wheel 分发的 udev 规则模板
│
├── platforms/                  # 操作系统差异
│   ├── systemd.py              # root/运行用户解析与 systemctl/udevadm 调用
│   ├── session.py              # 桌面会话探测
│   ├── sound.py                # WAV 合成与声音后端
│   ├── notify.py               # 桌面通知后端
│   ├── feedback.py             # 声音与通知组合门面
│   ├── command.py              # 外部命令钩子子进程执行器
│   ├── locking.py              # 跨平台操作锁
│   └── disk.py                 # SSD/介质类型检测
│
├── source/                     # 相机卡与源设备生命周期
│   ├── cardcheck.py            # DCF/JPG/RAW/EXIF 识别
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
│   ├── ledger_store.py         # 账本缓存
│   └── manifest.py             # 卡片清单
│
├── ledger/                     # NAS 只追加账本
│   └── client.py               # LedgerClient / 账本路径
│
├── target/                     # 目标端传输
│   ├── __init__.py             # LocalBackend 与公共导出
│   ├── contracts.py            # RemoteFile / TargetCapabilities / 协议与异常
│   ├── sftp.py                 # SSHConfig / SSHBackend
│   └── uploader.py             # NASUploader
│
└── sync/                       # 同步编排
    ├── pipeline.py             # SyncRequest / SyncDeps / SyncPipeline
    ├── discovery.py            # 挂载点解析与卡片识别
    ├── verify.py               # 滚动校验阶段
    ├── staging.py              # 本地暂存、内联哈希、过滤与上传阶段
    ├── hashing.py              # 直传模式：候选哈希、去重、清单更新
    ├── upload.py               # 直传模式：EXIF 补读、批次上传
    ├── outcome.py              # 成功/失败结果汇总与提示音
    ├── import_nas.py           # 从 NAS 已有照片生成账本
    ├── batch.py                # 去重、时区、事件、批次上传
    ├── manifest_sync.py        # 扫描结果→清单写入策略
    ├── fastskip.py             # 快速跳过分类主流程
    ├── fastskip_models.py      # 快速跳过模型、阈值与路径工具
    ├── fastskip_health.py      # mtime/大小/EXIF 健康检查
    └── cache.py                # 本地 SSD 缓存（stage/commit/discard）
```

完整的模块职责和依赖约束见 [`architecture.md`](architecture.md)。

### 3.2 依赖方向

```text
core
  ↑
platforms → core
storage   → core
target    → core
media     → core
source    → media
ledger    → core, target, storage
sync      → core, platforms, media, source, storage, target, ledger
app       → 以上全部（组合根）
cli       → app, core
```

必须遵守：

- `core/` 不导入任何 `nas_photosync.*` 模块。
- `storage/` 不导入 `ledger/`、`sync/`、`cli/`。
- `media/` 不导入 `source/`；扩展名常量统一放在 `core/media.py`，
  `media/formats.py` 只做兼容导出。
- `target/`、`ledger/` 不导入 `media/`；共享模型放在 `core/photo.py`。
- `sync/` 不导入 `app/`；`watch` 编排属于 `app/watch.py`。
- `source/` 不导入 `app/`；卸载策略由调用方以字符串传入。
- `cli/` 只依赖 `app/` 与 `core/`；设备、账本、平台服务通过
  `app/services.py` 访问。
- `sync/pipeline.py` 不创建配置、不初始化日志、不装配真实组件。
- `app/runtime.py` 是唯一同时依赖所有组件的装配点。
- 新增平台差异放到 `platforms/`，不要在 `sync/` 里直接判断 `sys.platform`。
- 新增 EXIF/GPS 解析放到 `media/exif.py`。
- 新增本地 SQLite 存储使用 `storage/sqlite.connect()`，不要重复 PRAGMA。

---

## 4. 运行时装配与同步流水线

### 4.1 调用入口

```text
nasphotosync / python -m nas_photosync
  → nas_photosync.cli.main
  → argparse 子命令
  → cmd_sync / cmd_watch / cmd_inspect / ...
```

- `src/nas_photosync/__init__.py` 的 `main()` 只负责调用 `cli.main()` 并抛出
  `SystemExit`。
- `cli/__init__.py` 只保留参数解析和命令分发；无子命令时默认补 `sync`。
- `cli/commands/sync.py` 负责策略映射、操作锁和调用 `run()`。
- `cli/commands/verify.py` 的 `verify-card` 走只读路径：
  `app.services.verify_card()` → `build_card_verify_session()` →
  `sync/card_verify.py`，不进入同步流水线，也不写账本/清单/源卡。
- `app/runner.run()` 负责参数校验、配置加载、日志初始化、依赖装配，然后
  交给 `SyncPipeline`。
- `app/runtime.py` 是唯一的“配置 → 组件”映射点：
  `build_ssh_config`、`build_ledger_paths`、`build_uploader`、
  `build_sync_deps`、`build_runtime`。

### 4.2 同步阶段

`SyncPipeline.run()` 先打开本地缓存、清单（按快速跳过开关）和账本客户端，
然后由 `_run()` 按顺序执行：

| 阶段 | 方法 | 职责 |
|---|---|---|
| 1 | `_resolve_mount` | 解析设备名/显式挂载点/候选卷，识别相机卡；udev 模式把非相机卡和挂载点消失视为良性跳过 |
| 2 | `scan_directory` | 扫描 DCIM 下的 JPG/RAW，仅读文件列表和大小 |
| 3 | `_prepare_ledger` | 检查 NAS 主机密钥、推送 outbox、拉取账本、读取已处理哈希与元数据 |
| 4 | `_identify_card` | 读取卡片稳定标识；容量与历史不一致时视为克隆卡并全量哈希；全量哈希过期时告警 |
| 5 | `_build_plan` | 调用 `classify_photos` 做 L0/L1 分类；清单不可用时全部作为候选 |
| 6 | dry-run 出口 | 不哈希、不上传、不写清单，直接返回统计 |
| 7 | `_verify_samples` | 滚动校验 trusted 照片；发现不一致时整卡回退全量哈希 |
| 8 | `_stage_and_upload` | 启用本地缓存时：分批暂存候选照片并内联计算 SHA-256，过滤已处理/重复内容，只为要上传的照片落盘校验，再读 EXIF、上传、写账本、清理缓存 |
| 9 | `_direct_upload` | 关闭本地缓存时：先在卡上计算候选哈希并去重，再直传 |

第 7–9 阶段的具体实现分别在 `sync/verify.py`、`sync/staging.py`、
`sync/hashing.py`、`sync/upload.py`；`SyncPipeline` 中的同名方法只保留薄委托。

统一出口负责：

- 未预期异常转换为 `SyncStatus.ERROR`；
- 已识别到相机卡且不是 dry-run 时，按 `source.eject` 卸载；
- 关闭清单和本地缓存。

`SyncDeps` 通过工厂延迟创建 `LedgerStore`、`LedgerClient` 和
`ManifestStore`，保证非相机卡场景不访问 NAS。

### 4.3 结果与退出码

`core/results.py` 定义 `SyncStatus` 与 `SyncResult`：

| 状态 | 含义 | 退出码 |
|---|---|---|
| `SUCCESS` | 上传成功，或没有新照片 | 0 |
| `NO_PHOTOS` | 卡内没有匹配照片 | 0 |
| `NOT_CAMERA_CARD` | 不是相机卡、未找到候选卷 | 1（udev 为 0） |
| `MOUNT_NOT_FOUND` | 找不到设备挂载点 | 1（udev 为 0） |
| `NAS_UNREACHABLE` | NAS 不可达或账本拉取失败 | 1 |
| `HOST_KEY_MISSING` | known_hosts 缺少主机密钥 | 1 |
| `UPLOAD_FAILED` | 部分或全部照片上传失败 | 1 |
| `ERROR` | 未预期异常 | 1 |

`SyncResult.benign=True` 时退出码强制为 0，用于 udev 的非相机卡、挂载点
消失和锁冲突等良性跳过场景。`watch` 还使用 2（配置/环境错误）、3（等待
超时）、130（Ctrl+C）；详见 [`docs/user/commands.md`](../user/commands.md) 的退出码表和
[`design/watch-mode-design.md`](design/watch-mode-design.md)。

---

## 5. 配置系统

### 5.1 加载与合并

`app/config.py` 的 `Config`：

1. 默认路径 `~/.config/nas-photosync/config.yaml`；也可通过 `--config` 指定。
2. 文件不存在时，写入完整默认配置。
3. 文件存在时，与 `_get_default_config()` 深度合并；缺少的新字段会
   自动补齐。
4. 非字典 YAML 内容按空配置处理。

字段的完整示例和用户说明以 [`docs/user/configuration.md`](../user/configuration.md) 为准，本文不复制
第二份配置清单。

### 5.2 关键派生与校验

- `config.manifest_path`：`state.manifest` 为空时，使用
  `state.database` 同目录下的 `manifest.db`；这样测试或自定义缓存目录不会
  写到默认用户目录。
- `config.lock_path`：`state.ledger_dir` 的父目录下的 `nas-photosync.lock`。
- `watch_settings()`：`poll_interval_sec > 0`、`settle_sec >= 0`、
  `timeout_sec >= 0`；非法值抛出 `ValueError`，`watch` 返回 2。
- `source.eject`：只接受 `auto` / `always` / `never`；非法值
  告警并回退 `auto`。
- `fast_skip.known`：只接受 `auto` / `off`；非法值回退 `auto`。
- `fast_skip.verify_sample`、`full_hash_interval_days`：非负整数；非法值
  告警并回退默认值。
- `transfer.verify.mode`：只接受 `off` / `size` / `hash` / `sample`；非法值
  回退 `size`。
- `transfer.verify.sample_percent`：0–100 的整数；越界回退 `10`。
- `transfer.remote_fsync`：只接受 `auto` / `off`；非法值回退 `auto`。

0.1.x 的 P0 上传安全改造把快速跳过字段从 `performance` 移到 `fast_skip`，
并新增 `upload` 段；旧字段不再读取，也不保留别名。
- `watch --no-eject` 通过 `Config.override_eject_after_sync()` 只修改内存
  配置，不写回文件。

### 5.3 新增配置项

1. 在 `app/config.py::_get_default_config()` 增加默认值。
2. 需要校验时增加 property 或解析函数，明确非法值的回退/异常策略。
3. 在 `app/runtime.py` 或 `sync/pipeline.py` 消费该配置；不要在业务模块
   直接读 YAML。
4. 更新 [`docs/user/configuration.md`](../user/configuration.md) 的字段说明。
5. 在 `tests/app/test_config.py` 增加默认值、非法值、配置合并测试。

---

## 6. CLI 与扩展

### 6.1 命令树

| 命令 | 作用 | 锁 |
|---|---|---|
| `nasphotosync sync [device]` | 同步一张卡；无参数时枚举候选卷 | 非阻塞 |
| `nasphotosync watch` | 等待一张卡并同步一次 | 空闲不持锁，同步时非阻塞 |
| `nasphotosync inspect [path]` | 只读识别诊断 | 不持锁 |
| `nasphotosync status` | 推送 outbox、拉取账本、显示缓存状态 | 阻塞 |
| `nasphotosync ledger pull [--force]` | 拉取账本并显示状态 | 阻塞 |
| `nasphotosync ledger import --from-nas` | 从 NAS 已有照片生成 adopted 事件 | 阻塞 |
| `nasphotosync ledger export --out FILE` | 导出本地账本镜像 | 无锁 |
| `nasphotosync rebuild` | 从本地镜像重建缓存 | 阻塞 |
| `nasphotosync reconcile` | 扫描 NAS 目录，更新 present | 阻塞 |
| `nasphotosync audit [--hash] [--adopt]` | 快速审计或全量 SHA-256 审计 | 阻塞 |
| `nasphotosync restore <hash>` | 允许某个哈希重新上传 | 阻塞 |
| `nasphotosync ignore <hash>` / `--path FILE` | 忽略某个哈希或文件 | 阻塞 |
| `nasphotosync system install-udev` / `uninstall-udev` | 安装/移除 udev 规则与触发服务 | 无 |
| `nasphotosync system install-timers` / `uninstall-timers` | 安装/移除定时维护单元 | 无 |
| `nasphotosync system status` | 查看系统集成安装状态 | 无 |

全局参数：`--version`、`--config`、`--lang`。`sync` / `watch` 共享参数：
`--full-hash`、`--no-fast-path`、`--verify-sample N`、`--dry-run`。
`--config` 可放在子命令之前或之后（`watch` 两种位置都支持）。

`system` 命令只做系统集成：模板位于 `src/nas_photosync/systemd/` 与
`src/nas_photosync/udev/`，渲染与写文件在 `app/system.py`，root/用户解析和
`systemctl`/`udevadm` 调用在 `platforms/systemd.py`；CLI 不直接导入
`platforms`，只通过 `app.system` 访问。

### 6.2 代码分工

- `cli/parser.py`：只定义子命令和参数，不做 I/O。
- `cli/commands/`：按业务域实现命令；不要在 `cli/__init__.py` 堆业务逻辑。
- `cli/output.py`：状态、识别结果的输出格式化。
- `cli/decorators.py`：维护命令的阻塞锁装饰器。
- `cmd_sync` 自己管理非阻塞锁，因为 udev 锁冲突要按良性跳过返回 0。

### 6.3 新增子命令

1. 在 `cli/parser.py` 注册子命令和参数，设置 `func`。
2. 在 `cli/commands/` 对应域模块实现 `cmd_xxx(args)`，返回整数退出码。
3. 需要串行化时使用 `@_locked(blocking=True/False)` 或显式
   `operation_lock`。
4. 需要配置时通过 `Config(args.config)` 加载，再调用 `app.runtime` 的
   构建函数；不要在命令里手工拼装 SSH/账本对象。
5. 在 `tests/cli/` 增加参数与退出码测试；必要时加集成测试。
6. 更新 [`docs/user/commands.md`](../user/commands.md) 的命令说明。

---

## 7. 数据与持久化

### 7.1 账本

- NAS 上的 `destination.ledger_root` 是唯一真相来源，只追加 JSONL 段。
- 每台主机只写 `ledger/<host_id>/`，读取时合并所有主机目录。
- 事件类型：`uploaded`、`adopted`、`ignored`、`forgotten`；状态只有
  `processed` / `forgotten` 两种。
- 本地 `state.ledger_dir` 保存已推送段的镜像，`state.outbox_dir` 保存尚未推送
  的段；NAS 不可用时靠本地镜像支撑 `rebuild` 和部分审计。
- 账本不记录 GPS；EXIF 时间、时区和归一化 UTC 时间会落盘。

完整数据模型、段格式、rev 规则、删除/恢复语义见
[`design/ledger-design.md`](design/ledger-design.md)。

### 7.2 本地 SQLite 缓存

`storage/ledger_store.py` 的 `LedgerStore` 是可删除重建的缓存，主要表：

- `ledger_segments`：已拉取段的路径、大小、SHA-256、拉取时间；
- `photos`：内容哈希、状态、rev、EXIF 元数据；
- `photo_locations`：哈希对应的远端文件名/路径。

缓存损坏时，`storage/sqlite.py` 会备份损坏文件并清掉 WAL/SHM，再重建。

### 7.3 卡片清单

`storage/manifest.py` 的 `ManifestStore` 记录“某张卡上某个相对路径对应哪个
内容哈希”，用于 L0 快速跳过：

- `cards`：卡片标识、容量、首次/最近出现、最近全量哈希时间；
- `card_files`：相对路径、大小、mtime、内容哈希、验证状态。

清单是本地缓存，不是真相来源；删除或损坏只会导致下一次全量哈希。清单中
的哈希必须与账本 `processed` 集合交叉验证后才会被信任。

### 7.4 快速跳过

`sync/fastskip.py` 按三级判定：

- L0：本地清单精确命中（路径、大小、mtime、哈希一致）；
- L1：账本元数据 + 轻量 EXIF 时间匹配；
- L2：完整 SHA-256。

滚动校验发现不一致时整卡回退全量哈希；`--full-hash` /
`--no-fast-path` 强制所有照片走 L2。算法细节、漏传概率和边界见
[`design/fast-skip-design.md`](design/fast-skip-design.md)。

### 7.5 性能与缓存设计

同步性能的核心原则是“先筛选，再缓存”：

1. **扫描**：只读取 SD 卡文件列表，不读文件内容；
2. **筛选**：用本地清单/账本元数据分类，只对候选照片计算 SHA-256；
3. **缓存**：只把新照片复制到本地 SSD，避免对已处理照片做无效 I/O；
4. **处理**：在 SSD 上读取 EXIF，减少 SD 卡随机读取；
5. **上传**：使用 SFTP 批量传输和 SSH 连接复用，减少连接建立开销。

由此带来的行为：

- 没有新照片时，不产生缓存写入和删除；
- 只有少量新照片时，SD 卡内容读取量接近“新照片大小”；
- 全量上传时多一次本地缓存写入，但换来更稳定的上传吞吐；
- SFTP 批量失败时回退到单文件 `scp`，保证可靠性；
- Windows 禁用 SSH 连接复用，单文件使用 `sftp put`，避免盘符冒号歧义。

缓存管理：

- `use_local_cache` 控制是否启用；
- `cache.max_size_gb` 与分区剩余空间取较小值，超过时自动分批；
- `cache.dir` 建议放在 SSD；检测到 HDD 会告警；
- `cache.min_free_gb` 保证复制期间系统仍有可用空间；
- `cache.retention_days` 控制失败/未校验会话的保留天数；
- `cache.cleanup_on_success` 控制成功后是否清理，失败时保留以便重试。

快速跳过的判定与漏传边界见
[`design/fast-skip-design.md`](design/fast-skip-design.md)；上传器的平台差异见
[`design/watch-mode-design.md`](design/watch-mode-design.md) 第 7 节（平台适配）。

---

## 8. 设备与平台适配

### 8.1 相机卡识别

`source/cardcheck.py` 使用内容识别，不依赖读卡器型号：

- 硬门槛：根目录有 `DCIM`，且存在 DCF 子目录（3 位数字 + 5 位字符）；
- 媒体文件：JPG + RAW 扩展名集合；
- EXIF 证据：`Make` / `Model` / `DateTimeOriginal`；
- 三种策略：`strict`、`balanced`、`manual`；RAW EXIF 不可读时允许从
  `strict` 降级为 `balanced`。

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

- Linux：`source/mounts.py` 枚举真实挂载卷，失败时回退到
  `/media/<user>`、`/run/media/<user>`、`/mnt` 的直接子目录。
- Windows：通过 `ctypes` 枚举盘符，结合 `GetDriveTypeW` 与 BusType 判断
  可移动盘/SD/MMC。
- udev 模式按设备名查找挂载点，最多重试 10 秒；
- `--mount-point` 跳过枚举，直接处理指定路径。

### 8.3 Linux 自动触发

- `scripts/99-nas-photosync.rules` 宽匹配 mmc、USB 存储和 `ID_DRIVE_FLASH_SD`；
- udev 触发 `nas-photosync-trigger@<device>.service`；
- 服务执行 `python -m nas_photosync sync --udev %i`；
- 服务模板注入 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`，用户已登录时
  可播放桌面声音并发送通知；未登录时自动降级；
- 桌面端要求卡已被系统挂载；登录界面不会自动挂载，此时服务等待后良性退出；
- 程序内识别相机卡，普通 U 盘静默退出，不访问 NAS、不响铃；
- 已有任务持锁时，新进程输出 WARNING 后退出 0，不排队。

### 8.4 Windows watch 与平台差异

| 能力 | Linux | Windows |
|---|---|---|
| 文件锁 | `fcntl.flock` | `msvcrt.locking` 字节范围锁 |
| 挂载点发现 | 真实卷枚举 + 目录回退 | 盘符枚举 + BusType |
| 卸载 | `udisksctl`；`always` 可回退 `sudo umount` | 不操作 |
| 提示音 | 桌面音频（`pw-play`/`paplay`/`aplay`）优先，蜂鸣器回退；通知使用 `notify-send`/`gdbus` | `winsound.Beep`，不可用静默降级 |
| 桌面通知 | `notify-send`，缺失时 `gdbus` | PowerShell WinRT Toast，失败回退 `NotifyIcon` 气泡 |
| SSD 检测 | `findmnt` / sysfs | 无可靠信息时保守返回 `True` |
| SSH 连接复用 | `ControlMaster` / `ControlPath` / `ControlPersist` | 禁用 |
| 单文件上传 | `scp` | `sftp put`，避免 `C:\...` 冒号歧义 |

> 声音与系统通知的实现细节、配置字段和降级规则见
> [`design/audio-notification-design.md`](design/audio-notification-design.md)。

`watch` 的单次流程、稳定等待、锁、卸载策略、Ctrl+C 和 Windows 前置条件见
[`design/watch-mode-design.md`](design/watch-mode-design.md)。

---

## 9. 测试与质量

### 9.1 目录与命名

测试目录镜像源码包：

```text
tests/
├── conftest.py
├── test_entrypoint.py
├── app/
├── cli/
├── core/
├── source/
├── integration/
├── ledger/
├── media/
├── platforms/
├── target/
├── storage/
└── sync/
```

约定：

- 一个源码模块对应一个 `test_<module>.py`；
- 边缘用例放在同目录的 `test_<module>_edge.py`，不再使用全局
  `test_edge_cases.py`；
- 类名对应被测类或函数组；
- 集成测试放在 `tests/integration/`；
- pytest 使用 `--import-mode=importlib` 与 `pythonpath = ["src"]`，不要修改
  `sys.path`。

### 9.2 依赖注入与替身

- `SyncPipeline` 通过 `SyncDeps` 注入 detector、scanner、uploader、notifier、
  renamer、resolver、存储/账本/清单工厂；测试不需要 patch 模块全局变量。
- `watch_once` 提供 `sync_func` 注入点，测试可替换同步函数。
- `tests/integration/test_watch_flow.py` 使用临时目录模拟 SD 卡和本地模拟
  NAS，覆盖 watch 端到端流程、status 并发和退出码。

### 9.3 测试分层

| 层级 | 位置 | 重点 |
|---|---|---|
| 单元测试 | `tests/<package>/` | 纯函数、边界、异常分支、平台分支 |
| 集成测试 | `tests/integration/` | watch 流程、锁、退出码、模拟 NAS |
| 脚本/部署 | `tests/integration/test_scripts.py` | shell、systemd、udev、Windows 配置、安装/卸载冒烟 |
| 实机测试 | 手工 / 脚本 | udev、真实读卡器、真实 NAS、Windows |

平台分支测试要显式设置 `IS_WINDOWS` 或使用平台专属文件，避免在 Linux 上
误跑 Windows 分支；涉及真实盘符的测试要隔离候选卷。

### 9.4 脚本与实机验收

脚本分为面向用户的 `scripts/` 与项目根目录仅开发使用的 `devtools/`；
清单和分发约定见 [`scripts/README.md`](../../scripts/README.md) 与
[`devtools/README.md`](../../devtools/README.md)。`devtools/` 不随 sdist
分发；原先依赖生产 NAS 配置、已与 v2 配置/输出不匹配的
`scripts/e2e-test.sh` 已移除，端到端流程由
`tests/integration/test_watch_flow.py` 使用模拟卡和本地目标覆盖。

```bash
# Linux udev 安装与诊断（源码目录）
sudo scripts/install-udev.sh
sudo scripts/diagnose-udev.sh

# 脚本静态检查（bash/systemd/udev/PowerShell 配置）
uv run pytest tests/integration/test_scripts.py -q --no-cov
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
| Linux 桌面声音与系统通知 | 已实机验证（watch 与 udev 登录态；未登录受挂载限制） |
| Windows 声音与桌面通知 | 已实机验证（2026-12-11；Toast 未注册 AUMID 时自动回退气泡） |
| 蜂鸣器硬件 | 本机 `winsound.Beep` 可听；专用蜂鸣器设备仍待验证 |
| 快速跳过与滚动校验 | 已实机验证（Windows 真实卡 L0 1790 命中） |
| 自动卸载、操作锁冲突 | 已实机验证（Windows 不自动卸载属预期） |
| Windows `watch` | 已实机验证（2026-12-11，R-01–R-36；2026-12-15 补充 Python 3.12/3.13/3.14） |
| NAS Docker 部署（fnOS） | 已实机验证（2026-12-14，D-01–D-21） |
| 容器内 fast-skip 与热插拔 | 已实机验证（`/run/udev` + `rslave`） |
| Python 3.12 / 3.13 | Linux 全量测试通过；Windows 11 实机全量测试通过（2026-12-15，3.12.10/3.13.17/3.14.10） |
| PyPI 发布与安装 | 0.5.1 已于 2026-12-15 发布到 PyPI；本机 `uv tool install` 与干净 venv 验证通过；Windows 3.12/3.13/3.14 的 TestPyPI 安装验证通过；Linux `pipx` 与正式 PyPI 后的补充验证待补 |
| `system` 系统集成 | Windows 上返回 2 已验证；单元测试与 `--dry-run` 通过；真实 Linux udev/timer 安装待实机验收 |
| 外部命令钩子 | 单元测试与集成测试通过；支持无头通知脚本与同步后集成 |
| 其他 NAS 厂商、ARM64 镜像 | 待验证 |
| 真实 RAW-only 卡 | 待实机验证（Windows 合成/复制 NEF 已补充验证） |
| 纯 HEIF-only / 视频-only 卡 | 待实机验证（Windows 合成样本已补充验证） |
| 多张相机卡同时插入告警 | 待实机验证 |
| 多卡队列 | 未实现，见 [`design/multi-card-queue-design.md`](design/multi-card-queue-design.md) |

识别验收明细见
[`design/card-detection-design.md`](design/card-detection-design.md) 第 18 节；Windows
`watch` 明细见
[`design/watch-mode-design.md`](design/watch-mode-design.md) 第 14.2 节；
NAS Docker 明细见
[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) 第 4 节。

---

## 10. 构建、发布与部署

### 10.1 构建

```bash
uv build
```

产物在 `dist/`：wheel 与 sdist。项目使用 `uv_build` 后端；
`[project.scripts]` 注册 `nasphotosync = "nas_photosync:main"`。

wheel 只包含运行所需内容：`nas_photosync/**`、`locales/**`、`py.typed`、
`systemd/**` 与 `udev/**` 模板。sdist 通过
`[tool.uv.build-backend] source-include` 额外包含 `docs/`、面向用户的
`scripts/`、`tests/` 和 `docker/`，用于源码审查、用户脚本和独立构建；
`devtools/**` 在 `source-exclude` 中排除，不会进入对外分发的 sdist。

```bash
# 检查 wheel 内容
unzip -l dist/nas_photosync-*.whl

# 检查 wheel 内容与 metadata（CI 使用）
uv run python devtools/check-wheel.py dist/*.whl

# 检查 sdist 必需内容并排除过程文档、缓存与敏感文件（CI 使用）
uv run python devtools/check-sdist.py dist/*.tar.gz
uvx twine check dist/*
```

### 10.2 版本号

- `pyproject.toml` 的 `version` 是唯一事实来源；
- `src/nas_photosync/core/version.py` 的 `__version__` 必须与之一致，
  `nas_photosync.__version__` 与 CLI `--version` 都从该模块读取；
- Git tag 使用 `v<version>`；
- `devtools/check-version.py` 在 CI 和发布前校验三者一致性；
- 发布流程见 [`release.md`](release.md)。

发布前保持版本一致，并更新 `docs/user/` 中受影响的安装/兼容性说明。

### 10.3 发布

PyPI 发布由 [`.github/workflows/release.yml`](../../.github/workflows/release.yml)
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
| `scripts/install-udev.sh` | 安装 udev 规则与 systemd 服务模板 |
| `scripts/uninstall-udev.sh` | 移除 udev 规则与服务 |
| `scripts/diagnose-udev.sh` | 静态检查 udev 安装状态，或实时监控设备事件 |
| `scripts/install-timers.sh` | 安装每日对账/每周审计 timer |
| `scripts/uninstall-timers.sh` | 移除 timer，不删除数据 |
| `scripts/nas-photosync-watch.sh` | Linux 桌面 watch 启动脚本 |
| `scripts/nas-photosync-watch.cmd` | Windows watch 启动脚本 |

`install-udev.sh` 与 `install-timers.sh` 都会按当前项目路径、`SUDO_USER`
及其主目录/主组渲染单元模板，不再把开发机路径原样复制到 `/etc`。
两者共用 `scripts/_install-common.sh` 中的 root 检查、用户解析和单元渲染
函数。安装后仍建议运行 `sudo scripts/diagnose-udev.sh` 确认规则命中。

PyPI 安装用户没有仓库目录，应使用 `nasphotosync system install-udev` /
`install-timers`；模板随 wheel 分发，渲染逻辑在 `app/system.py`，
`platforms/systemd.py` 负责 root/用户解析与 `systemctl`/`udevadm` 调用。
`scripts/` 下的 shell 安装脚本保留给源码运行和兼容旧流程；开发、CI 与
发布校验脚本统一放在 `devtools/`，不随 sdist 分发。

### 10.5 容器镜像

镜像结构与运行时契约见
[`design/docker-deployment-design.md`](design/docker-deployment-design.md)；
实机验收步骤见
[`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md)。

```bash
# 本地构建（网络受限时加 --network host 与代理 build-arg）
docker build -t nas-photosync:0.5.1-local .

# 离线导出 / 目标机导入
scripts/export-image.sh -t nas-photosync:0.5.1-local
gunzip -c nas-photosync-0.5.1-local.tar.gz | docker load

# 容器内诊断（示例路径）
docker run --rm --user 1000:1001 --group-add 1000 \
  -v ./config:/config:ro -v ./state:/state -v ./cache:/cache \
  -v ./photos:/photos -v ./ledger:/ledger \
  nas-photosync:0.5.1-local --config /config/config.yaml doctor --offline --json
```

约定：

- 本地补丁镜像使用 `-local` 等后缀，不覆盖发布 tag；
- 发布镜像由 [`.github/workflows/docker.yml`](../../.github/workflows/docker.yml)
  在推送 `v*` 标签时构建并推送到 GHCR（当前仅 `linux/amd64`）；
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
  照片内容或完整 EXIF 字典。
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
- 用户文档保持中英双语：中文是事实来源，英文镜像放 `docs/user/en/` 同名文件；
  开发文档、设计文档和测试计划只保留中文。规则见
  [`../README.md`](../README.md) 第 9 节。
- 开发流程、模块职责、扩展方式变化：更新本文。
- 数据格式、算法、恢复语义变化：更新对应设计文档。
- 验收结论变化：更新 card-detection 第 18 节或 watch-mode 第 14.2 节，
  其他文档只链接，不复制。
- 每篇文档头部保留“文档类型 / 状态 / 最后更新 / 相关文档”。
- 不把阶段计划、会话日志或临时进度快照写入仓库。
- 修改文档后运行 `pytest tests/test_docs_links.py -q --no-cov`，确保相对链接有效
  且中英文档配对完整。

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
[`roadmap.md`](roadmap.md)，本页不再重复列表，避免两处漂移。

- 项目定位与非目标：[`design/project-positioning.md`](design/project-positioning.md)
- 平台支持矩阵：[`design/platform-support.md`](design/platform-support.md)
- 媒体格式范围：[`design/media-support.md`](design/media-support.md)
- 相册集成策略：[`design/library-integration.md`](design/library-integration.md)
- 竞品参照：[`design/competitive-reference.md`](design/competitive-reference.md)

路线图是方向性说明，不代表已承诺的版本时间。

---

## 13. 参考文档

- [`docs/user/README.md`](../user/README.md)：用户安装、配置、使用、FAQ。
- [`docs/README.md`](../README.md)：文档索引与单一事实来源。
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
- [`design/watch-mode-design.md`](design/watch-mode-design.md)：`watch` 流程、平台差异、
  Windows 验收。
- [`design/audio-notification-design.md`](design/audio-notification-design.md)：声音提示、
  桌面通知、会话探测与降级链。
- [`multi-card-queue-design.md`](design/multi-card-queue-design.md)：多卡队列草案。
- [`windows-test-plan.md`](test-plans/windows-test-plan.md)：Windows 实机验收指南。
