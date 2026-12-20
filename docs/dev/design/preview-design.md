# 本地预览（preview）与离线 dry-run 设计

> 文档类型：功能设计
> 状态：已实现（2026-12-18）
> 最后更新：2026-12-20
> 读者：维护者、贡献者、需要离线预检相机卡的用户
>
> 相关文档：
> [`../roadmap.md`](../roadmap.md)（优先级与候选）、
> [`../development.md`](../development.md)（命令与开发手册）、
> [`../architecture.md`](../architecture.md)（分层与模块）、
> [`ledger-design.md`](ledger-design.md)（账本与本地缓存）、
> [`fast-skip-design.md`](fast-skip-design.md)（L0/L1/L2 分类）、
> [`photo-layout-design.md`](photo-layout-design.md)（目标路径与月度布局）、
> [`card-detection-design.md`](card-detection-design.md)（卡片识别）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch` 生命周期）、
> [`command-hooks-design.md`](command-hooks-design.md)（外部钩子）、
> [`audio-notification-design.md`](audio-notification-design.md)（声音与通知）、
> [`../../user/commands.md`](../../user/commands.md)（用户命令参考）

---

## 1. 背景与问题

现有 `sync --dry-run` 和 `watch --dry-run` 已经能预览候选照片的目标路径，但它们
仍然属于“在线预演”：

- 需要检查 SFTP 主机密钥 / WebDAV 配置；
- 尝试推送本地 outbox（`flush_outbox`）；
- 拉取 NAS 账本（普通 `pull` 还会 `ensure_dir(remote_root)`）；
- 检查 NAS 目标目录是否可写。

因此 NAS 不可达、没有网络或缺少认证文件时，`--dry-run` 会直接失败，无法完成
卡片预检。另一方面，用户又确实需要在线预演——在多机共享账本或准备真正同步前，
读取 NAS 最新账本、确认目标可写是有价值的。

两种需求并存，但行为差异明显。与其让用户组合 `--dry-run --offline` 两个布尔
参数，本设计新增一个职责明确的本地命令：

```bash
nasphotosync preview
```

它和 `inspect` 一样属于本地诊断命令：不访问 NAS、不要求认证/后端依赖、
不上传、不写清单/账本/outbox/缓存、不卸载、不播放声音、不发送通知、不触发
外部钩子。

在线预演仍由 `sync --dry-run` / `watch --dry-run` 承担，但收紧为
**远端零写入**。

---

## 2. 目标与非目标

### 2.1 目标

| 编号 | 需求 |
|---|---|
| FR-1 | 新增 `nasphotosync preview [DEVICE]` 命令，完全不访问目标端/NAS |
| FR-2 | 本地完成挂载点解析、相机卡识别、扫描、L0/L1 分类与 source → target 预览 |
| FR-3 | 只读本地状态：读取已有 `cache.db` 与 `manifest.db`；缺失或损坏时降级，不创建/不修复 |
| FR-4 | 不依赖目标后端实现：不构建 SSH/WebDAV backend，不要求 OpenSSH、`httpx` extra、密码文件或 `known_hosts` |
| FR-5 | 不修改源卡、不卸载、不写清单/账本/outbox/本地缓存业务状态（缓存权限异常时仅写入内部不可信隔离标记；操作锁与日志除外） |
| FR-6 | 不播放声音、不发送桌面通知、不触发 `hooks.commands` |
| FR-7 | 提供人类可读输出与 `--json` 稳定机器输出；退出码可脚本化 |
| FR-8 | 与 `sync --dry-run` 共享路径预览/重命名逻辑，避免两套结果漂移 |
| FR-9 | 明确提示“本地缓存可能过期，分类结果仅为本地估计” |
| FR-10 | 在线 `sync --dry-run` / `watch --dry-run` 不得产生远端写操作 |

### 2.2 非目标

- 不新增 `watch --offline` / `watch --loop --offline`；`watch` 保持现有在线
  预演语义。需要离线查看时由用户显式运行 `preview`；
- 不读取或修复 NAS 上的账本、照片目录和 `.temp`；
- 不进行完整 SHA-256、不写清单、不验证抽样、不上传；
- 不把本地镜像 `state.ledger_dir` 自动回放到 SQLite 缓存（v1 只读现有缓存，
  见 4.3；后续可评估）；
- 不自动在 NAS 不可达时把 `sync --dry-run` 降级为离线模式（避免掩盖配置错误）。

---

## 3. 命令与用户界面

### 3.1 命令形式

```bash
nasphotosync preview [DEVICE] [--mount-point PATH] [--full-hash|--no-fast-path] [--json]
```

规则与 `sync` 的源卡解析保持一致：

| 调用方式 | 识别策略 | 说明 |
|---|---|---|
| `preview` | `strict` | 自动枚举候选卷并识别相机卡 |
| `preview sda1` | `balanced` | 显式设备名，只处理该设备 |
| `preview --mount-point PATH` | `manual` | 显式路径，跳过卷枚举 |

- `DEVICE` 与 `--mount-point` 互斥；同时指定返回 2；
- `--full-hash` / `--no-fast-path` 保留兼容含义：把全部媒体作为候选进行预览
  （不计算哈希），便于检查整张卡的目标路径；
- 不提供 `--verify-sample`、`--udev`、`--no-eject`、`--loop` 等同步/等待参数；
- 全局 `--config`、`--lang` 继续可用。

### 3.2 与现有命令的关系

| 命令 | 访问 NAS | 行为摘要 |
|---|---|---|
| `inspect` | 否 | 只识别卡片与统计媒体数量，不扫描全部媒体 |
| `preview` | 否 | 本地扫描、分类、输出 source → target；不写业务状态（锁/日志除外） |
| `sync --dry-run` | 是（只读） | 在线预演：读取/拉取最新账本、检查目标可写；不哈希/上传/写清单 |
| `verify-card` | 默认是（`--offline` 可本地） | 核验卡片是否已安全备份，只读 |
| `sync` / `watch` | 是 | 真正同步 |

`preview` 与 `sync --dry-run` 输出同类预览信息，差异是数据新鲜度与验证范围。
如果 `sync --dry-run` 因 NAS 不可达、主机密钥缺失或认证失败而失败，日志中应
提示：

```text
For a local-only preview without NAS access, run: nasphotosync preview
```

### 3.3 锁与副作用

- 使用**阻塞操作锁**（与 `verify-card` 等只读卡片命令一致），避免与正在写
  清单/缓存的同步或维护任务并发；
- 不调用 `Feedback`：不播放开始/成功/失败提示音，不发送桌面通知；
- 不调用外部钩子；不产生 `dry_run` 事件；
- 不执行 `source.eject`；
- 记录常规日志（stderr + 配置的日志文件）作为操作日志；人类可读预览结果
  输出到 stdout，日志仍走 stderr，保证 `--json` 的 stdout 纯净。

### 3.4 退出码

| 退出码 | 场景 |
|---:|---|
| `0` | 预览成功（包括没有新照片、空相机卡） |
| `1` | 非相机卡、找不到挂载点、扫描/读取失败等本地错误；锁获取异常（`LockBusyError`）也返回 1。锁被占用时阻塞等待，不视为错误 |
| `2` | 参数冲突、配置加载失败等用法错误 |

`preview` 不会出现 `NAS_UNREACHABLE`、`HOST_KEY_MISSING`、
`TARGET_UNWRITABLE` 等 NAS 相关状态。

---

## 4. 本地数据与分类语义

### 4.1 不访问、不构建目标后端

`preview` 走独立的本地装配路径，不调用 `build_backend()` / `build_uploader()`：

- 不加载 `httpx`（未安装 `[webdav]` extra 也可用）；
- 不读取 WebDAV 密码文件、CA 文件；
- 不检查 OpenSSH 命令、私钥、`known_hosts`；
- 不创建 `LedgerClient`（从而不创建本地镜像/outbox 目录，不创建 host_id 文件）；
- 目标路径由配置的 `config.photo_root`（本地后端为 `destination.local.photos_dir`，
  其他后端为逻辑 `destination.photos_root`）和布局/重命名规则直接推导。

### 4.2 只读读取本地状态

`preview` 读取两类可选本地状态：

1. `state.database`（默认 `cache.db`）：提供 `processed_hashes` 与
   `processed_metadata`，用于 L1 分类和 L0 的 processed 交叉验证；
2. `state.manifest`（默认 `manifest.db`）：提供卡片记录与 L0/L1 条目。

只读约束：

- 数据库不存在：不创建空库，按“无本地状态”处理；
- 数据库损坏/版本过新/不可读：不备份、不重建、不修改原文件，记录 warning 并
  降级为无本地状态；
- 清单不存在或未初始化：不创建，分类回退为候选（与现有 `_open_manifest(create=False)`
  语义一致）；
- 不写 `manifest`、`ledger`、`outbox`、`cache.db` 的业务数据，不更新
  `verified_ts`、`present`、`last_seen_ts` 等字段。

### 4.3 分类含义与降级提示

`preview` 复用 `classify_photos()` 的 L0/L1/L2 规则，但只做分类、不做 L2
哈希与滚动校验（`verify_sample=0`）：

- 本地缓存可用且有 manifest 时，可得到本地视角的 trusted/candidate 列表；
- 缓存或清单缺失、未初始化、不可读时，日志/JSON warnings 明确标注降级，
  所有照片按候选预览；目标路径仍然有效；
- 未拉取 NAS 最新账本，其他主机或上次运行尚未同步的事件不可见，因此候选数
  可能偏多；这不是错误，必须在输出中说明“本地状态估计，非在线确认结果”。

v1 不把 `state.ledger_dir` 中的本地镜像段自动回放到缓存。如果本地镜像比
SQLite 缓存更新，用户可以先用 `rebuild` 等本地方式恢复缓存后再预览（`rebuild`
本身可能需要 NAS，另属维护命令语义）。后续可评估在离线预览中以只读临时库
回放本地镜像。

### 4.4 目标路径预览

复用现有预览规则：

- 候选项按 `PhotoScanner.read_exif_datetime()` 读取 EXIF/容器时间；失败时
  回退文件 `mtime`；
- 通过 `PhotoRenamer`（布局 `flat`/`monthly`、配置时区）生成相对路径；
- `target = posixpath.join(config.photo_root, relative)`；
- 单项读取/命名失败只跳过该项并记录 warning，不中断整次预览；
- 人类输出最多展示 100 条，超出显示 `... and N more candidate(s) not shown`；
  末尾输出目标目录汇总。

---

## 5. 输出设计

### 5.1 人类可读输出（stdout）

示例：

```text
Mount point: /run/media/user/CARD
Card ID: linux-uuid:ABCD-1234
Offline preview: using local cache only (processed=1790, manifest=available)
Fast-skip classification: total=737, trusted=737 (L0=737, L1=0), candidate=0
/run/media/user/CARD/DCIM/100NZ502/DSC_2598.HIF -> /volume1/Photos/2026-12/20261214_001256_000_DSC_2598.HIF
Target directories: 2026-12: 1
```

- 文案走 `tr()`（英文 msgid，中文补 `locales/zh-Hans.json`）；
- 预览行不带时间戳，避免与日志格式混淆；日志仍记录扫描/降级/warning；
- 未拉取 NAS 账本的提示必须可见，不能只写 DEBUG。

### 5.2 机器可读输出（`preview --json`）

stdout 只输出一个 JSON 对象；日志仍写 stderr/日志文件。建议 schema 从 1 开始：

```json
{
  "schema_version": 1,
  "status": "success",
  "exit_code": 0,
  "mount_point": "/run/media/user/CARD",
  "card_id": "linux-uuid:ABCD-1234",
  "card_identity_source": "linux_uuid",
  "card_reliable": true,
  "offline": true,
  "layout": "monthly",
  "local_state": {
    "cache_available": true,
    "processed_hashes": 1790,
    "manifest_available": true,
    "manifest_initialized": true
  },
  "counts": {
    "total": 737,
    "trusted": 737,
    "candidate": 0,
    "l0": 737,
    "l1": 0
  },
  "candidates": [
    {
      "source": "/run/media/user/CARD/DCIM/100NZ502/DSC_2598.HIF",
      "target": "/volume1/Photos/2026-12/DSC_2598.HIF",
      "size": 5675549
    }
  ],
  "warnings": [],
  "detail": ""
}
```

约定：

- `status` 使用现有/明确的稳定值：`success`、`no_photos`、`not_camera_card`、
  `mount_not_found`、`error`；
- `candidates` 包含全部候选（不按人类输出的 100 条截断）；失败时为空数组；
- `warnings` 使用稳定英文代码（例如 `local_cache_missing`、
  `local_cache_unreadable`、`manifest_missing`、`manifest_uninitialized`），
  不翻译；人类输出再映射为本地化文案；
- 字段名、状态值、warning code、退出码永不翻译；非 ASCII 使用
  `json.dumps(..., ensure_ascii=True)` 输出（与现有 `--json` 一致）；
- 不包含 GPS、完整 EXIF 字典或照片内容；`source`/`target` 只包含路径；
- 错误 JSON（如非相机卡、路径不存在）保持相同顶层字段集合，`candidates=[]`，
  `detail` 提供英文诊断；配置加载错误沿用 CLI 的退出 2 文本输出约定。

### 5.3 与 `sync --dry-run` 的关系

- `sync --dry-run` 继续通过 logger 输出 `dry-run: source -> target` 等日志，
  不改其现有用户可见格式；
- 两者共用底层“根据 plan 生成预览条目/目录汇总”的函数，避免 EXIF 回退、布局
  命名和截断规则分叉。

---

## 6. 在线 dry-run 语义收紧

即使保留 `sync --dry-run` / `watch --dry-run` 为在线模式，也必须保证它们不会
向 NAS 写入任何内容：

1. `_prepare_ledger` 收到 `dry_run` 时跳过 `ledger.flush_outbox()`；
2. `LedgerClient.pull()` 在普通（非 strict）路径也遵守 `read_only=True`：
   - 不调用 `backend.ensure_dir(remote_root)`；
   - 不向远端写文件，但本地镜像/缓存仍可能更新；严格拉取（`strict=True,
     read_only=True`）同理，`read_only=True` 只跳过远端目录创建；
3. `_preflight_target` 只做只读检查，不主动写目标目录；
4. 本地镜像/缓存更新仍允许（它们位于本机且可重建），但 dry-run 仍不写
   `manifest`、不上传、不写账本事件、不卸载。

失败提示：在线 dry-run 遇 NAS 不可达 / 主机密钥缺失 / 认证配置错误时，除原有
错误外提示可使用 `nasphotosync preview`。

---

## 7. 架构与模块落点

遵循现有依赖方向，`preview` 需要的核心模型放在 `core/`，本地编排放在
`sync/`，装配与门面在 `app/`，CLI 只在 `cli/`：

| 位置 | 变更 |
|---|---|
| `core/preview.py`（新增） | `PreviewStatus` / `PreviewItem` / `PreviewResult` / warning code 模型，无 I/O |
| `core/results.py` | 复用 `SyncStatus` 或在确认不冲突后复用其状态值；不新增 NAS 状态 |
| `sync/preview.py`（新增） | 本地预览编排：解析卡片、扫描、只读加载状态、分类、EXIF/重命名、目标目录汇总；不导入 `app` |
| `sync/pipeline.py` | dry-run 分支改用共享预览生成函数；`_prepare_ledger` 支持 dry-run 不 flush outbox；调用 `pull(read_only=True)` |
| `sync/discovery.py` | `resolve_mount` 的 `feedback` 改为可选（或提供无反馈调用方式），供 `preview` 复用识别策略而不播放声音 |
| `storage/ledger_store.py`、`storage/manifest.py`、`storage/sqlite.py` | 增加只读打开/读取辅助，缺失或损坏时不创建、不备份、不修改文件 |
| `ledger/client.py` | 普通 `pull()` 尊重 `read_only=True`（跳过 `ensure_dir`） |
| `app/runtime.py` | 新增本地预览装配函数（例如 `build_preview_session()`），只装配 detector/scanner/renamer/resolver/本地存储，不构建 backend/uploader/ledger/host_id |
| `app/services.py` | 新增 `preview_card(config, ...)` 门面，返回 `PreviewResult`（类似 `verify_card`） |
| `app/runner.py` | 可选：不修改 `run()` 的同步行为；`preview` 走独立门面，避免触发 feedback/hooks |
| `cli/parser.py` | 注册 `preview` 子命令及参数 |
| `cli/commands/preview.py`（新增）或 `cli/commands/sync.py` | 实现 `cmd_preview(args)`；负责配置、日志、锁、输出与退出码 |
| `cli/output.py` | 人类可读渲染与 `preview --json` schema 构造 |

依赖约束：

- `sync/preview.py` 不导入 `app`，不访问 `target` 后端或网络；
- `app/runtime.py` 仍是唯一装配点，但预览装配不得实例化任何 `TargetBackend`；
- `cli/` 只通过 `app/services.py` 调用预览服务。

---

## 8. 执行流程

```text
CLI 解析 preview 参数 / 加载配置 / 初始化日志
  ↓
获取阻塞操作锁
  ↓
按 DEVICE / --mount-point / 自动枚举解析挂载点并识别相机卡
  ↓
扫描 DCIM 媒体（PhotoScanner）
  ├─ 没有媒体 → 返回 no_photos（退出 0）
  ↓
只读打开本地 cache.db / manifest.db（缺失/损坏则记录 warning 并降级）
  ↓
读取卡片稳定标识（不写清单；容量/全量哈希过期仅记录提示）
  ↓
L0/L1 分类（不哈希、不滚动校验、不写清单）
  ↓
为候选读取媒体时间 → 生成相对路径与目标路径 → 统计目标目录
  ↓
输出人类报告或 JSON；关闭只读数据库连接；释放锁
```

统一出口只关闭资源，不卸载、不发通知、不写业务状态。

---

## 9. 测试计划

- CLI 解析：`preview` 基本参数、设备与 `--mount-point` 互斥返回 2、
  `--full-hash` / `--no-fast-path`、`--json`、`preview` 不接受
  `--verify-sample`/`--udev`/`--loop`；
- 离线隔离：mock backend / httpx / OpenSSH 不存在时仍可运行；断言不调用
  任何 `TargetBackend`、`LedgerClient`、上传器或网络方法；
- 只读状态：缓存/清单存在时使用其分类；缺失/损坏/只读失败时降级且不创建
  文件；断言不修改数据库内容、mtime 和不写 outbox/manifest；
- 分类与路径：L0/L1 trusted、候选、`flat`/`monthly`、EXIF 缺失回退 mtime、
  单文件 EXIF/重命名异常不中断、目标目录汇总、超过 100 条截断；
- 非相机卡/设备不存在/空卡/多卡提示与退出码输出；锁语义：`preview` 使用阻塞
  操作锁（占用时等待），锁获取异常返回 1；阻塞等待与 `LockBusyError` 分支由
  共享 `@_locked` 装饰器测试与本命令测试共同覆盖；
- 无反馈/无钩子：不播放声音、不发送通知、不触发 hooks、不卸载；
- JSON schema：字段集合、状态值、warning code、退出码、错误路径；
- 在线 dry-run 收紧：不调用 `flush_outbox`；普通 `pull` 传 `read_only=True`
  且不调用 `ensure_dir`；本地镜像/缓存行为不回归；
- 文档链接与中英配对测试；`mkdocs build --strict`。

---

## 10. 现有 dry-run 文档描述同步清单

以下已有描述已在实现时同步更新（2026-12-18）。

| 文件 | 现有描述/问题 | 目标状态 |
|---|---|---|
| `docs/user/commands.md`、`.en.md` | 只有 `sync`/`watch --dry-run`，未说明在线预演仍访问 NAS | 新增 `preview` 命令章节、参数、输出与退出码；明确 `sync --dry-run` 是在线只读预演，`preview` 完全离线；更新命令索引与钩子/退出码说明 |
| `docs/user/daily-use.md`、`.en.md` §2.1、示例 | 写着“dry-run 仍会读取配置、拉取 NAS 账本并检查目标可写性，NAS 不可达会失败”；开头示例用 `watch --dry-run` 做只读预览 | 改写为：`sync --dry-run` 在线预演但仍不写 NAS；离线/无 NAS 预览使用 `nasphotosync preview`；把适合只读预览的示例改为 `preview` |
| `docs/user/README.md`、`.en.md`、根 `README.md`、`README.en.md` | 引导首次同步前使用 `inspect` 和 `watch --dry-run` 只读预览 | 改为 `inspect`（识别）和 `preview`（本地目标路径/分类预览）；保留 `watch --dry-run` 作为在线预演说明 |
| `docs/user/configuration.md`、`.en.md` 钩子/通知章节 | `dry_run` 事件说明只对应 `--dry-run` | 明确 `preview` 不触发 hooks、不发通知、不播放声音；`dry_run` 事件仍只来自 `sync --dry-run` / `watch --dry-run` |
| `docs/user/notifications.md`、`.en.md` | `dry-run` 完成通知表 | 明确该通知仅针对 `sync --dry-run` / `watch --dry-run`；`preview` 为静默本地诊断，不播放声音/不通知 |
| `docs/user/troubleshooting.md`、`.en.md` | 无离线预览入口说明 | 增加“NAS 不可达时如何本地预览”的排障/FAQ 条目（指向 `preview`） |
| `docs/dev/design/card-detection-design.md` §10.1 | `dry-run` 仍读取/拉取账本，“完全离线 dry-run 是后续可优化项” | 更新为已设计 `preview`；说明共享识别策略但本地不再访问 NAS，并更新流程图/入口说明 |
| `docs/dev/design/ledger-design.md` §7、§11.1 | 步骤 8/7.1 写着 dry-run 仍拉取账本并预检；说明不是完全离线 | 区分在线 `sync --dry-run`（拉取时 `read_only=True` 不 ensure_dir/不 flush outbox，但本地镜像/缓存仍可能更新）与 `preview`（只用本地 cache/manifest）；命令列表加入 `preview` |
| `docs/dev/design/photo-layout-design.md` §9、§10 | `--dry-run` 章节写着仍会拉取账本和检查目标；回归项只有 `--dry-run` | 补充 `preview` 使用同一路径/布局规则且完全本地；回归项加入 `preview` |
| `docs/dev/design/watch-mode-design.md` | `--dry-run` 参数表与流程按现有在线 dry-run 描述 | 明确 `watch --dry-run` 仍是在线预演（但远端零写入）；`preview` 不属于 watch 模式，v1 不提供 `watch --offline` |
| `docs/dev/design/audio-notification-design.md` | dry-run 通知/开始通知的行为 | 补充 `preview` 不调用 `Feedback`；现有 dry-run 通知继续适用于 `sync`/`watch --dry-run` |
| `docs/dev/design/command-hooks-design.md` §3、§5 | `dry_run` 事件由 `--dry-run` 触发 | 明确 `preview` 不触发任何钩子；`dry_run` 仅来自 `sync --dry-run` / `watch --dry-run` |
| `docs/dev/design/fast-skip-design.md` 入口与测试说明 | 列出 dry-run 入口/测试 | 增加 `preview` 复用分类器但不写清单；补预览降级说明 |
| `docs/dev/development.md` §4.1、§6.1、§9 | 流水线说明写 dry-run 仍执行 `_prepare_ledger`/`_preflight_target`、不是完全离线；命令树没有 `preview`；测试列表 | 更新流水线阶段（在线 dry-run 只读、preview 独立本地路径）、命令树、代码位置、测试命令 |
| `docs/dev/architecture.md` §2、§4 | 模块清单与同步流程没有 `preview`/本地只读存储 | 加入 `core/preview.py`、`sync/preview.py`、`cli/commands/preview.py`、只读存储辅助与流程说明 |
| `docs/dev/roadmap.md` §1、§3、§4 | 当前未列出 `preview` / 完全离线预览 | 实现后移入已完成功能索引（或待完成列表），并更新“完全离线 dry-run”相关描述 |
| `docs/README.md`、`docs/dev/README.md`、`mkdocs.yml` | 新增设计文档需要登记 | 设计阶段已登记 `preview-design.md`；实现后更新状态表及命令权威来源 |

---

## 11. 验收标准

- [x] `nasphotosync preview` 在无网络、无 NAS、无 OpenSSH/`httpx` extra、无
  `known_hosts`/WebDAV 密码文件的环境下完成本地预览；
- [x] 预览过程不调用任何目标端/账本客户端的方法，不产生任何本地状态写操作
  （日志与锁文件除外）；
- [x] 人类输出和 `--json` 符合第 5 节约定，退出码符合第 3.4 节；
- [x] 缺失/损坏本地缓存或清单时能安全降级并在输出中提示；
- [x] 在线 `sync --dry-run` / `watch --dry-run` 不再 flush outbox、不调用
  `ensure_dir` 创建远端目录，原有预览格式和通知/钩子行为不回归；
- [x] 第 10 节列出的用户/开发文档中英文案已同步，链接检查与站点构建通过；
- [x] 自动化测试覆盖第 9 节，行/分支覆盖率与 docstring/类型/格式化门禁通过。

---

## 12. 后续可评估扩展

- `watch --dry-run --offline` 或 `preview --watch`：等有实际离线等待需求再评估；
- 以只读临时库回放 `state.ledger_dir` 本地镜像，提高无 SQLite 缓存时的离线
  分类准确度；
- `preview --json` 增加分类原因统计（`reasons`）等可选字段；只追加不修改已有字段；
- 结构化预览结果支持 `--verbose` / 自定义预览条数，视用户反馈决定。

---

## 13. 实现记录（2026-12-18，历史过程记录，非当前实现依据）

- 新增 `core/preview.py`、`sync/preview.py`、`cli/commands/preview.py`；
- `app/runtime.py` 增加纯本地 `build_preview_deps()`，不构建目标后端/账本；
- `storage/sqlite.py` 增加 `connect_readonly()`；`LedgerStore` / `ManifestStore`
  支持只读模式，缺失或损坏时不创建、不备份、不修复；
- `sync/discovery.resolve_mount()` 支持无反馈调用，供 `preview` 复用识别策略；
- `sync/pipeline.py` 在线 dry-run 跳过 `flush_outbox()`，并以 `read_only=True`
  拉取账本，失败时提示改用 `preview`；
- `ledger/client.py` 普通 `pull()` 遵守 `read_only=True`，跳过 `ensure_dir`；
- `cli/output.py` 增加 `preview` 人类输出与带 `schema_version: 1` 的 JSON schema；
- 新增 `tests/sync/test_preview.py`、`tests/cli/test_preview.py`、
  `tests/storage/test_read_only.py`、`tests/ledger/test_read_only_pull.py`、
  `tests/sync/test_dry_run_read_only.py`，并同步中英文用户文档与开发设计文档。
