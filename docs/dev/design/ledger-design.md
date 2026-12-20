# NAS PhotoSync 账本与恢复设计

> 文档类型：功能设计 / 数据模型
> 状态：已实现并用于生产
> 最后更新：2026-12-20
> 适用范围：NAS 端账本、本地缓存、删除语义、重建/审计、多机扩展、一次性迁移
>
> 相关文档：
> [`docs/user/README.md`](../../user/README.md)（用户文档入口）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](../development.md)（开发手册）、
> [`fast-skip-design.md`](fast-skip-design.md)
>
> 本文从问题出发说明 NAS PhotoSync 的数据模型和运行流程。阅读本文不需要先读代码；
> 涉及代码时只给出模块名和职责，便于继续查找实现。实现路径以当前
> `src/nas_photosync/` 包结构为准。

---

## 0. 一句话理解

照片文件保存在 NAS 照片目录里；NAS 上的只追加账本记录“每个内容哈希是否处理过”；
本地 SQLite 只是可删除重建的缓存。删除 NAS 照片不会删除账本事件，因此不会重传；
需要重传时，必须显式执行 `restore`。

---

## 1. 要解决的问题

NAS PhotoSync 的目标是：相机 SD 卡插入后，把新照片自动上传到 NAS，并且始终满足下面几件事。

### 1.1 不重复上传

同一张 SD 卡会反复插入。判断“这张照片是否已经上传过”不能只看文件名，因为：

- 文件名可能重复；
- 照片可能在 NAS 上被重命名；
- 同一内容可能以不同文件名出现。

因此 NAS PhotoSync 使用文件内容的 SHA-256 作为照片身份。

### 1.2 删除废片后不重传

用户在 NAS 照片应用里删除一张废片后，文件会从照片目录消失，但 SD 卡上的原文件还在。下一次插卡时，NAS PhotoSync 不能因为“NAS 上找不到这个文件”就重新上传。

### 1.3 本地数据库损坏后可以重建

本地 SQLite 只是加速查询的缓存。它可能损坏、被误删，或者换一台电脑后不存在。重建缓存不能导致已上传照片再次上传。

### 1.4 多台电脑不各自为政

未来可能有多台电脑运行 NAS PhotoSync。每台电脑都应该知道其他电脑已经处理过哪些照片，而不是只依赖自己的本地数据库。

### 1.5 不在账本中保存 GPS

账本是明文、只追加、会被复制到多处的文件。照片的拍摄地点属于敏感信息，不应该因为同步功能而永久留在账本里。

### 1.6 设计目标与非目标

**目标：**

- “是否处理过”是独立、长期保存的历史事实；
- NAS 上的账本是跨机器共享的唯一真相；
- 本地缓存可以随时删除并从账本重建；
- 删除 NAS 照片不会自动触发重传；
- 支持显式恢复和显式忽略；
- 能对 NAS 照片做目录对账和全量内容校验；
- NAS 不需要运行 Python，只需要 SSH 和少量命令行工具，或可访问的 WebDAV 服务。

**非目标：**

- 不负责照片数据集的快照或异地备份，这部分由 NAS 系统管理；
- 不做 NAS → 本地的照片反向同步；
- 当前不管理多个照片根目录；
- 不在账本中保存 GPS 或地图数据；
- 不提供 NAS 端 Web 界面。

---

## 2. 核心模型

### 2.1 三个职责必须分开

一个容易想到但会出问题的做法，是把下面三件事都放进本地 SQLite 的一张 `photos` 表：

| 职责 | 内容 | 能否从其他数据重建 | 要求 |
|---|---|---|---|
| **幂等账本** | 这个内容哈希是否处理过 | 不能 | 长期保存、跨机器共享、只追加 |
| **照片目录现状** | NAS 上现在有哪些文件 | 能 | 每次扫描目录即可得到 |
| **历史与元数据** | 上传时间、原文件名、EXIF | 部分能 | 方便查询，但不是决策依据 |

如果这三件事混在一起，会同时遇到两个问题：

- 本地数据库损坏后，“处理过”的事实丢失，无法可靠恢复；
- 如果重建时改用“扫描 NAS 目录”来恢复，那么已经从 NAS 删除的废片不在目录里，下次插卡必然重传。

NAS PhotoSync 因此把三者拆开：

- **账本**：NAS 上的只追加 JSONL 段，是“处理过”的唯一真相；
- **目录现状**：每次 `reconcile` / `audit` 现场扫描 NAS 得到，不长期保存；
- **历史与元数据**：作为账本事件的附带字段记录，不单独维护。

照片文件本身仍然是 NAS 上的内容真源。账本只回答“这个内容是否处理过”，不复制照片，也不替代照片目录。

### 2.2 核心不变量

> **“处理过”是历史事实，不能从 NAS 目录现状推导。**

这条不变量直接决定了两件事：

1. **删除 NAS 照片不删除账本事件。**
   用户在照片应用里删掉废片后，文件消失，但 `uploaded` 事件仍然存在。插卡时 NAS PhotoSync 看到该哈希已经是 `processed`，因此跳过，不重传。

2. **账本丢失后只能恢复“现存照片”，不能恢复已删除照片的记录。**
   用 NAS 目录重建账本时，只能为当前还在目录里的照片生成事件；已经删除的照片没有文件可供扫描，其“处理过”的记录无法恢复。这是本方案唯一的硬边界，详见 §9.6。

### 2.3 照片字节只做单向同步

- SD 卡 → NAS：上传，单向。
- NAS → 本地：只同步账本和索引，不反向下载照片。
- 如果以后需要把 NAS 照片同步回多台电脑，交给 Syncthing、rsync 等工具，不放进 NAS PhotoSync。

### 2.4 术语

| 术语 | 含义 |
|---|---|
| 内容哈希 | 文件字节的 SHA-256，64 位小写十六进制 |
| 已处理（`processed`） | 该哈希已经上传、已采纳或已被用户忽略，不再上传 |
| 已忘记（`forgotten`） | 用户显式要求重新处理，下一次同步允许上传 |
| 位置（location） | 某个哈希在照片根目录下出现过的文件名 |
| 段（segment） | 一个只追加 JSONL 文件，包含若干账本事件 |
| outbox | 本地尚未成功推送到 NAS 的段 |
| 本地镜像 | 已推送到 NAS 的段的本地副本 |
| `present` | 对账结果：已知位置当前是否存在于 NAS，仅用于报告 |

---

## 3. 总体架构

```text
                    ┌──────────────────────────────┐
                    │ udev / systemd timer / 手动   │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │ CLI + 本地 flock             │
                    │ cli/ / platforms/locking.py  │
                    └──────────────┬───────────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              │                    │                    │
              ▼                    ▼                    ▼
      ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
      │ 扫描与元数据 │    │ 照片上传     │    │ 账本客户端   │
      │ source/      │    │ target/      │    │ ledger/      │
      │ media/       │    │ sync/cache.py│    │ core/events  │
      │              │    │              │    │ storage/     │
      └──────┬───────┘    └──────┬───────┘    └──────┬───────┘
             │                   │                   │
             ▼                   ▼                   ▼
          SD 卡              NAS 照片目录        NAS 账本目录
                                                + 本地镜像/outbox
```

### 3.1 主要模块

| 模块 | 职责 |
|---|---|
| `app/runner.py` + `sync/pipeline.py` | 同步主流程：解析挂载点、扫描、拉账本、识别卡片、快速跳过、上传、写事件、卸载和提示音 |
| `cli/` | 命令行解析、命令分发和输出 |
| `platforms/locking.py` | 跨平台操作锁，串行化同步和维护命令 |
| `source/cardcheck.py` + `source/detector.py` | 相机卡识别、挂载点查找、挂载/卸载 |
| `media/scanner.py` | 扫描媒体、计算 SHA-256、读取 EXIF/容器时间 |
| `media/timezone.py` | 根据 GPS 或同一天照片推断时区；坐标只在内存中使用 |
| `media/renamer.py` | 根据拍摄时间生成确定性的远程文件名 |
| `target/uploader.py` | `UploadEngine`：上传、冲突处理、校验、超时、journal，依赖 `TargetBackend` |
| `target/local.py` / `target/sftp.py` / `target/webdav.py` | 本地目录、SSH/SFTP 与原生 WebDAV 后端 |
| `sync/cache.py` | 可选的本地 SSD 缓存和分批处理 |
| `storage/journal.py` | 上传批次 journal（辅助清理与排障状态） |
| `core/events.py` | 账本事件模型、字段校验、JSON 序列化 |
| `ledger/client.py` | 段拉取、推送、outbox 重试、本地镜像；导入编排在 `sync/import_nas.py` |
| `storage/ledger_store.py` | `LedgerStore`：可删除重建的 SQLite 缓存 |
| `target/contracts.py` | `RemoteFile`、`TargetCapabilities`、后端协议与异常 |
| `target/__init__.py` | `LocalBackend`、`SSHBackend` 与公共导出 |
| `app/runtime.py` | 根据配置组装账本、后端、上传器、反馈等运行时组件 |
| `platforms/feedback.py` | 成功/失败提示音与桌面通知 |

### 3.2 运行时数据流

一次上传的核心数据流是：

```text
SD 卡文件
  → SHA-256（内容身份）
  → 与本地 processed 集合比较
  → 新照片
  → EXIF 时间 + 时区
  → 确定性远程文件名
  → 上传到 NAS 照片目录
  → 追加 uploaded 事件到账本
  → 本地缓存更新
```

账本同步和照片上传是两条独立的访问路径：

- 照片通过当前 `TargetBackend`（SFTP、本地目录或原生 WebDAV）写入照片根；
- 账本通过同一后端写入账本根，照片应用不会索引账本目录。

### 3.3 目标端依赖

NAS PhotoSync 不在 NAS 上安装 Python 或 agent；依赖随后端不同：

| 场景 | 依赖 |
|---|---|
| `backend: local` | 不需要 SSH 命令；照片与账本目录在本机可读写 |
| SFTP 正常同步 | 远端 `ssh`、`sftp`、`find`、`mkdir`、`cat`、`mv` |
| SFTP `reconcile` / `audit --hash` | `find`、`sha256sum`；可选 `nice`、`ionice` |
| SFTP `ledger import --from-nas` / `audit --hash --adopt` | 额外需要 `exiftool` |
| `backend: webdav` | 可访问的 NAS WebDAV 服务与客户端可选依赖 `httpx`；无远端 shell，`audit --hash`/冲突复用需流式下载计算哈希；`ledger import --from-nas` / `audit --hash --adopt` 同样流式下载到本地临时文件，由客户端解析元数据，需容纳最大单文件的临时空间 |

SFTP 的 `list_files` 使用 `find -printf`，因此需要 GNU find；账本目录和照片目录都必须是执行 SSH 的用户可读写的路径。本地后端在进程内完成文件操作（`ledger import` 依赖本机提供的解析能力，见用户文档）。WebDAV 后端通过 `PROPFIND Depth: 1` 递归列目录、`PROPFIND`/`HEAD` 读取元数据，账本段使用临时文件 `PUT` + `MOVE Overwrite: T` 原子替换；账本目录和照片目录都必须是 WebDAV 账号可读写的路径。

---

## 4. 存储布局

### 4.1 NAS

```text
/volume1/
├── .nas-photosync/                         # 账本根，位于照片目录之外
│   └── ledger/
│       ├── host-a/
│       │   ├── 20261205T100552Z-3f9a2c1b.jsonl
│       │   └── 20261205T100552Z-3f9a2c1b.jsonl.sha256
│       └── host-b/
│           └── ...
└── Photos/
    ├── 20261201_171230_000_DSC_1607.JPG         # flat 布局
    └── 2026-12/                                 # monthly 布局
        └── 20261201_171230_000_DSC_1607.JPG
```

规则：

- 账本放在 `/volume1/.nas-photosync/`，**不要**放进照片应用管理的 `Photos/` 里；
- `photos.layout` 决定平铺或 `YYYY-MM` 月度目录；两种布局允许混存；
- 每个主机只写自己的 `ledger/<host_id>/`，读取时合并所有主机目录；
- 段文件一旦推送成功就不再修改；
- 每个段附带一个 `.sha256` 边车文件，内容是该段文本的 SHA-256；
- 单段上限由 `ledger.segment_max_events` 控制，默认 500；
- 账本目录建议权限 `700`，属主为执行同步的用户；
- `CAMERA_PHOTOS_OLD` 等历史人工副本不进入当前账本模型；迁移说明见附录 A。

### 4.2 本地

```text
~/.local/share/nas-photosync/
├── cache.db                 # 账本 SQLite 缓存，可删除重建
├── manifest.db              # 卡片清单 SQLite，默认与 cache.db 同目录
├── ledger/                  # 已推送段的本地镜像
│   ├── host-a/
│   └── host-b/
├── outbox/                  # 尚未成功推送到 NAS 的段
│   └── <host_id>/
├── journal/                 # 上传批次 journal（默认在 ledger 上级）
├── host_id                  # 本机稳定 ID
├── nas-photosync.lock       # 本地操作锁
└── logs/                    # 日志（实际日志路径由配置决定）
```

状态目录、SQLite/清单、账本镜像、outbox、journal 与锁路径由 `state.*` 派生或
覆盖；日志路径由 `logging.file` 控制，`local` 后端的目标目录由
`destination.local.photos_dir` / `ledger_dir` 控制，均不随 `state.dir` 改变。

本地镜像不是装饰：NAS 暂时不可用时，它可以支撑 `rebuild` 和部分审计；同时它也是账本的第二份副本。

在 POSIX 下，状态目录、本地镜像、outbox、journal 与日志目录在初始化时强制为
`0o700`，已有宽松目录会收紧并记录告警；状态目录内的 SQLite（含 WAL/SHM 边车）、
manifest、`host_id`、镜像段与 `.sha256` 边车、outbox 段、journal 与锁文件均为
`0o600`（创建时不受进程 umask 影响）。创建/写入使用 `O_NOFOLLOW`、`O_EXCL` 或
`mkstemp` 随机临时文件并校验普通文件/属主，清理前只删除确认是普通文件的临时
路径，不会跟随预置符号链接写穿目标。

`host_id` 在配置为空时首次生成，格式为 `<主机名>-<8位随机十六进制>`，并写入 `host_id` 文件供后续复用。`host_id` 必须是 `[A-Za-z0-9._-]{1,64}` 且不能为 `.` 或 `..`：配置中显式指定非法值时直接报错（`null` 视为未配置，其他非字符串类型报错）；本地 `host_id` 文件内容非法、为空或不可读时记录告警并重新生成；自动生成时主机名中的非法字符会替换为连字符，长度也会收敛到上限。重新生成会切换到新的 `<host_id>` 目录，旧标识对应的本地镜像、outbox 与 journal 目录**不会自动迁移或删除**，告警会提示用户按需人工确认或清理。

### 4.3 段的命名和原子写入

段文件名形如：

```text
<UTC时间>-<随机后缀>.jsonl
```

本地 outbox 生成过程：

```text
生成完整 JSONL 内容
  → 在 outbox 同目录创建随机临时文件（mkstemp，0600）
  → 写入并 flush + fsync
  → os.replace 原子替换为 <name>.jsonl
  → 尽力 fsync 目录项
```

任何一步失败都会清理临时文件并保留/不创建目标段，不会留下截断的
`*.jsonl`。`append` 写 outbox 失败时不会把这些事件应用到本地缓存。

推送/移出 outbox 过程：

```text
flush_outbox 读取 outbox/<host_id>/<name>.jsonl
  → 严格整段解析：非空、结尾换行、逐行 JSON + LedgerEvent schema 校验
  → 失败：记录 ERROR，段保留在 outbox，不应用、不推送、不移动
  → 通过：应用到本地缓存
  → 通过目标后端写入远端 <name>.jsonl.tmp.<pid>
  → 原子改名为 <name>.jsonl
  → 配置 verify_segments=true 时写入 <name>.jsonl.sha256
  → 移入本地镜像 ledger/<host_id>/
  → 记录 ledger_segments（含 sha256）并写入本地 .jsonl.sha256 边车
  → 删除 outbox 文件（移动完成）
```

读取方只匹配 `*.jsonl`，因此 `.tmp` 文件不会被当成完整段。段先落临时文件再改名，避免读到半个段。
本地镜像拉取/严格拉取的段写入与 `.sha256` 边车同样使用同目录随机临时文件
（0600）+ `fsync` + `os.replace`；清理前确认目标是普通文件。`ledger export` 改为
流式逐行读取并按 `0o600` + 原子替换写出，跳过符号链接段且输出路径为符号链接时
只替换链接本身。
`flush_outbox` 的严格解析在缓存应用和远端推送之前执行，确保截断段不会被
当作有效事件消费，也不会覆盖远端同名段或从 outbox 移出。在读取/解析任何
段之前，先校验主机 outbox 目录不能是符号链接且必须是目录、每个段必须是
常规文件（拒绝符号链接）且解析后仍在 outbox 根内；`append` 在写入 outbox
之前同样复核整段序列化后的 JSONL/schema，失败时不创建段、不应用缓存、不
推送。

本地镜像写入（拉取、推送、重建回放）同时维护 `ledger_segments.sha256` 与
同目录 `<segment>.jsonl.sha256` 边车；旧镜像缺少二者时按兼容路径回放并记录
告警，回放后补记摘要，但摘要/边车存在且不一致时拒绝回放。本地镜像段/边车
读写统一使用 `newline=""`（不做平台换行转换），Windows 写入保持 LF，摘要
与实际落盘字节一致；校验同时接受原始字节、LF 规范化与 CRLF 形式的候选
摘要，以兼容旧 Windows 镜像或远端边车的换行差异。

### 4.4 路径校验与信任边界

远端账本列表被视为不可信输入（被攻陷的 NAS、SFTP 或 WebDAV 服务端可以伪造目录项），本地镜像与 outbox 也按纵深防御做包含性约束：

- `LedgerClient` 统一校验账本段相对路径，只接受形如 `<host_id>/<segment>.jsonl` 的规范化 POSIX 相对路径；拒绝绝对路径、空段、`.`、`..`、NUL/控制字符/代理项、反斜杠、多余层级以及非 `.jsonl` 后缀；段名还必须 ≤255 UTF-8 字节且满足 `core/filenames.py` 的 `sanitize_filename` 跨平台规则（拒绝 Windows 非法字符、保留设备名、尾随空格/点）；
- 普通 `pull`、严格 `_pull_strict`（含 `read_only` 分支）都会校验远端列表中的每个条目：普通拉取对非法条目记录 ERROR 并跳过（不写入本地），严格拉取直接抛出 `LedgerPullError`；拼接本地镜像、临时文件与 outbox 路径后使用 `resolve().is_relative_to(root)` 校验，越界符号链接或路径不会被写入、覆盖或移动；本地写入/替换出现 `OSError` 时普通拉取告警跳过、严格拉取转换为 `LedgerPullError` 并尽力清理临时文件；
- SFTP `list_files` 使用 NUL 分隔的 `find -printf '%P\0%s\0%T@\0'` 输出并以 `surrogateescape` 解码、严格解析，拒绝不完整结构、绝对路径、`..`、反斜杠、含换行/制表符等控制字符、代理项/非法字节或 `U+FFFD` 的条目；WebDAV 与本地后端的列表结果同样在账本客户端校验，`LocalBackend(root=...)` 也会拒绝解析后越出配置根目录的路径；
- `storage/journal.py` 的 `host_dir`、outbox 目录、远端 `<host_id>/` 相对路径以及上传临时文件前缀 `.temp` 使用的都是经过校验的 `host_id`（上传 `run_id` 与 `CardVerifier` 也做防御性校验）；
- 本地镜像、outbox 与 journal 的目录枚举使用 `lstat`/`scandir(follow_symlinks=False)`（`core/fsutil.iter_regular_files`）跳过符号链接目录/文件与非普通文件；`LedgerStore.rebuild_from_mirror`、`LedgerClient._apply_local_mirror`/`_pull_strict` 与 `ledger export` 都不会读取或回放符号链接段；本地镜像段、`.sha256` 边车、outbox 段与文本读取统一经 `core/fsutil.open_regular_file`（`O_NOFOLLOW` + `O_NONBLOCK` + 普通文件校验）打开；只读 SQLite 连接（`preview`）同样校验数据库与 WAL/SHM 边车不是符号链接或非普通文件。

该边界只阻止**路径穿越和越界写入/移动**，不等同于内容完整性保证；内容校验、
事件 schema 与多主机写入边界见 §4.5 与 §5.2。

**本地缓存隔离与 schema 复核**：本地 SQLite 缓存（`cache.db`）权限/属主异常
或 schema 出现预置 trigger/view/未知对象（包括 `sqliteX*` 伪装名称及通过
`writable_schema` 预置的 `sqlite_evil`/`SQLITE_evil`；仅白名单放行真实内部
对象 `sqlite_sequence`、`sqlite_stat1`–`sqlite_stat4` 与
`sqlite_autoindex_` 前缀索引）时，会删除旧数据库与 WAL/SHM/journal
并重建为全新受控 schema，同时写入 `cache.db.untrusted` 持久化标记；标记覆盖只读打开、
dry-run、`verify-card` 与后续所有打开命令，只有严格拉取/重建成功并复核 schema
后才清除。硬路径问题（符号链接/非普通文件/属主不匹配/父目录符号链接）会在
`connect` 抛错前先尝试安全写入标记，且不跟随父目录符号链接。

### 4.5 账本完整性、威胁边界与哈希链/签名评估

本节记录 SEC-05 的信任边界决策与已实现的最小加固方案。

**已实现的完整性检查**

- **事件 schema 严格校验**：远端/本地段逐行按 §5.2 校验；`apply_events`
  在写入 SQLite 前再次校验事件对象，非法事件不会导致 SQLite 绑定崩溃；
  非严格模式跳过并汇总 ERROR 告警，严格模式抛出 `ValueError`。
- **远端段校验**：`pull(strict=True)`（`verify-card` 与严格拉取）**始终**要求
  并校验 `<segment>.jsonl.sha256`，即使配置 `ledger.verify_segments: false`
  也会忽略该开关并记录告警（fail-closed）。普通 `pull` 在开关为 true 时
  校验边车；缺失、格式非法或摘要不一致时记录 ERROR、跳过该段并输出跳过汇总，
  不再静默继续。`verify_segments: false` 只影响普通拉取并会记录告警。
- **本地镜像回放**：`_apply_local_mirror` 与 `pull` 复用本地段前，校验
  `ledger_segments` 中记录的摘要以及同目录 `.sha256` 边车（存在时必须一致）；
  不一致时跳过并尝试从远端重新下载校验；`rebuild_from_mirror` 在清空缓存
  前保存已记录摘要，回放前逐段校验摘要与边车，不一致的段不进入缓存。旧镜像
  既无记录摘要也无边车时记录告警并回放，随后补记摘要。
- **outbox 原子性与严格消费**：见 §4.3；截断或含非法事件的段保留在 outbox，
  不应用、不推送、不移出。
- **本机写入隔离**：`LedgerClient._push_file` 只允许推送路径属于本机
  `ledger.host_id` 的子目录，拒绝写入其他主机目录；每台机器只写自己的
  `ledger/<host_id>/`，读取时合并所有主机目录。
- **段/outbox 资源上限（SEC-10 已实现）**：账本段、outbox 段与单行的读取
  受模块常量约束（默认单段 16 MiB、100,000 行、单行 1 MiB；测试可注入小
  阈值）；`apply_segment_file` 超限时非严格模式记录英文 ERROR 并跳过该段、
  严格模式抛出 `ValueError`，行数超限同样整段跳过，单行超限按非法行处理；
  `LedgerClient._sha256_file_candidates`、`_read_text_exact` 与
  `_parse_outbox_events` 在整文件读取前校验大小，超限 outbox 保留并等待人工
  处理；`storage/journal.py` 改为流式逐行读取并限制文件大小（16 MiB）与行数
  （100,000），超限跳过/停止并记录英文告警；`ledger export` 流式逐行读取并
  限制单段 16 MiB、总量 64 MiB、1,000,000 行与单行 1 MiB，超限返回退出码 1
  并清理临时输出、保留原目标文件。所有后端 `read_text` 均按 16 MiB 账本段
  上限限流（WebDAV/SFTP/Local 统一对齐；`.sha256` 边车使用 4 KiB 更小上限），
  `LedgerClient` 在哈希/写盘前再次校验实际段文本大小与边车 4 KiB 上限；
  `LedgerStore._read_mirror_sidecar` 读取前以 `fstat` 限制边车 4 KiB；WebDAV
  详见 [`webdav-backend-design.md`](webdav-backend-design.md)。
- **rev 上限安全失败**：`LedgerStore.next_rev` 在已缓存 `rev >= MAX_REV`
  时抛出 `RevisionLimitError`（`ValueError` 子类），不再返回越界值；同步
  批次记录 ERROR 并跳过该事件，`restore` / `ignore` 返回退出码 1 并向用户
  报告修订号上限，`ledger import --from-nas` / `audit --hash --adopt` 同样明确失败
  而不是构造非法事件。

**哈希链 / 签名 / HMAC 评估与决策**

| 方案 | 能防御 | 主要代价/限制 | 结论 |
|---|---|---|---|
| 每主机段哈希链 | 段缺失、乱序、局部篡改相对明显 | 需要新字段或特殊事件，破坏现有 v1 段兼容；能写某主机目录的攻击者可重写整条链；多主机需要各自链与本地锚点（TOFU），且旧段无链 | 暂不引入 |
| 非对称签名 | 持有私钥的主机产出不可伪造事件；可隔离多主机写权限 | 需要密钥生成/分发/备份/轮换/吊销与配置，现有段未签名；新增依赖或自行管理密钥文件；多主机共享同一 NAS 账号时仍需权限隔离 | 作为未来候选，暂不引入 |
| 共享密钥 HMAC | 能发现不知道密钥的账本改写 | 仍需跨主机密钥分发/轮换与配置，旧段无法追溯；同一主机上密钥与账本都可能被读到时保护减弱；标准库可实现但需要完整配置迁移设计 | 暂不引入 |
| **选定最小方案**：分段 `.sha256` 边车 + 本地记录摘要/边车 + 严格模式强制校验 + 每主机目录写入隔离 | 传输/存储损坏、截断、部分写入、单文件意外改动、路径伪造、跨主机误写其他主机目录 | 同目录边车与段可被同一写权限者一起替换；不能防御被攻陷的 NAS 或拥有账本写权限的攻击者伪造合法事件/段 | **已实现** |

**威胁边界（明确写入承诺）**

- NAS 上的账本目录、`.sha256` 边车和照片目录都假设由可信同步账号/管理员
  维护；被攻陷的 NAS、拥有账本写权限的本地用户或其他主机可以替换段与边车、
  伪造符合 schema 的事件，甚至伪造照片文件。
- 因此账本完整性加固**不能**提供针对恶意账本写入者的密码学证明；
  `verify-card` 与账本只能证明“按当前可信 NAS 上的账本和文件状态一致”，
  不能作为被攻陷 NAS 场景下的可信备份证明（见 `verify-card-design.md`）。
- 多主机共享同一账本时，应用层已强制每台主机只写自己的 `<host_id>/`
  子目录；若主机之间互不信任，建议在 NAS/文件系统层为每台主机配置独立
  账号/ACL，只授予其对应 `<host_id>/` 目录的写权限（其他主机目录只读），
  以隔离每主机写入权限。当前单机共享账号部署无法仅靠协议区分主机。
- 旧版合法 v1 事件保持兼容：缺失的可选字段（如 `kind`、`size`）按既有规则
  缺省读取；非法字段、越界数值与危险路径会被拒绝。

---

## 5. 账本数据模型

### 5.1 事件类型

账本只追加事件，不修改历史。

| 事件 | 含义 | 带文件名 | 对状态的影响 |
|---|---|---|---|
| `uploaded` | 本机成功上传并确认 | 是 | `processed` |
| `adopted` | 发现 NAS 上已有照片，补登记 | 是 | `processed` |
| `ignored` | 用户明确不想上传 | 可选 | `processed` |
| `forgotten` | 用户明确要求“当作没处理过” | 否 | `forgotten` |

删除照片**不需要事件**。`uploaded` 事件本身就是“处理过”的记录，文件被删除后事件仍然保留。

只有 `uploaded` 和 `adopted` 会向 `photo_locations` 增加位置。`ignored` 即使带有文件名，也不会成为“已知位置”；因此被忽略的照片在 `reconcile` 中通常保持 `present = NULL`。

### 5.2 事件格式

一行一个 JSON 对象，例如：

```json
{
  "v": 1,
  "event": "uploaded",
  "hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "algo": "sha256",
  "rev": 1,
  "host": "host-a",
  "ts": "2026-12-05T10:05:52Z",
  "name": "20261201_171230_000_DSC_1607.JPG",
  "size": 7915202,
  "src": "DSC_1607.JPG",
  "exif_time": "2026-12-01T17:12:30",
  "tz": "Asia/Shanghai",
  "taken_at": "2026-12-01T09:12:30Z",
  "time_source": "exif",
  "kind": "photo"
}
```

字段说明：

| 字段 | 必填 | 说明与严格校验 |
|---|---|---|
| `v` | 是 | schema 版本，必须为非 `bool` 整数且当前为 1 |
| `event` | 是 | `uploaded` / `adopted` / `ignored` / `forgotten` |
| `hash` | 是 | SHA-256，64 位小写十六进制 |
| `algo` | 是 | 当前只能是 `sha256` |
| `rev` | 是 | 该哈希的状态版本号，非 `bool` 整数，范围 `1..1_000_000`，规则见 §5.4 |
| `host` | 是 | 产生事件的主机 ID，`[A-Za-z0-9._-]{1,64}` 且非 `.`/`..` |
| `ts` | 是 | 事件时间，UTC ISO8601（带零偏移时区），≤64 字符 |
| `name` | `uploaded`/`adopted` 必填；`ignored` 可选；`forgotten` 禁止 | 规范相对 POSIX 路径：拒绝绝对路径、空段、`.`/`..`、`\`、`:`、NUL/控制字符/代理项；每段 ≤255 UTF-8 字节，总长 ≤1024 字节 |
| `size` | 否 | 非负整数（排除 `bool`）且 ≤ `2^63-1`；`0` 合法 |
| `src` | 否 | 原始文件名 basename，≤255 UTF-8 字节，拒绝分隔符、`:`、控制字符、`.`/`..` |
| `exif_time` | 否 | 来源拍摄时间；接受 naive ISO 或 EXIF 风格 `YYYY:MM:DD HH:MM:SS`，≤64 字符 |
| `tz` | `uploaded`/`adopted` 必填 | IANA 时区名（字母数字/`_+-`/`/` 分段，≤64 字符，拒绝控制字符与 `..`） |
| `taken_at` | `uploaded`/`adopted` 必填 | 按 `tz` 归一化后的 UTC 时间（带零偏移时区） |
| `time_source` | `uploaded`/`adopted` 必填 | `exif` / `container` / `mtime`；出现时必须为合法字符串 |
| `kind` | 否 | `photo` 或 `video`；旧事件缺省按 `photo` 读取 |
| `note` | 否 | 备注或原因，≤512 字符且无控制字符 |

反序列化不做字符串/整数隐式转换：类型错误、缺失必填字段、越界数值和非法
路径都会被拒绝。旧版合法 v1 事件（省略可选字段或 `kind`）保持兼容。段回放
时，非严格模式跳过非法行并记录逐行 WARNING 与汇总 ERROR；严格模式遇到任意
非法行（或非 UTF-8 段）抛出 `ValueError`。`apply_events` 在写 SQLite 前再次
校验事件对象，非法事件被跳过并汇总告警，不会触发绑定异常。

**兼容边界（SEC-01 之前的旧事件）**：SEC-01 之前写入的 v1 事件如果在
`name` 或 `src` 中含有冒号（Windows ADS/盘符语义）、反斜杠、控制字符、
`..`/绝对路径或其他不符合新路径规则的字符，会被新 schema 拒绝——不在
“现有合法账本”兼容范围内。普通回放会逐行并汇总告警后跳过这些事件，严格
拉取/`verify-card` 会把所在段视为非法并返回失败/`incomplete`；它们不会进入
位置表或状态。确有历史数据需要恢复时，应先人工审查并修正账本（或通过
`audit --hash --adopt` 为现存照片补登记），不能依赖静默接受危险路径。

### 5.3 状态只有两种

对上传决策来说，不需要区分“本机上传的”和“NAS 上本来就有的”。所有事件归并为两种状态：

```text
processed：已经处理过，不再上传
forgotten：用户明确要求重新处理，允许上传
```

- `uploaded`、`adopted`、`ignored` → `processed`；
- `forgotten` → `forgotten`；
- 没有任何记录的哈希 → 未处理，允许上传。

### 5.4 rev 规则

`rev` 表示“状态版本”，不是每条事件都递增：

- 新哈希第一次写入：`rev = 1`；
- 同一状态下的多个位置事件可以共用同一个 `rev`，只增加位置；
- 状态发生变化（`processed` ↔ `forgotten`）：`rev = 当前最大 rev + 1`；
- 合并时取 `rev` 最大的事件决定状态；
- `rev` 相同但状态不同，按 `(ts, host)` 的字典序决定，较晚的事件胜出；
- 位置信息独立合并：所有 `uploaded` / `adopted` 事件的 `(hash, name)` 都会进入位置表，即使该事件不是最终状态事件；
- `rev` 合法范围为 `1..1_000_000`（`MAX_REV`）；达到上限后 `next_rev` 显式
  抛出 `RevisionLimitError`，调用方安全失败（见 §4.5），避免构造越界事件。

这使多机时钟有偏差时，也不会因为事件到达顺序不同而把 `forgotten` 和 `uploaded` 的先后关系搞反。

### 5.5 一个哈希可以有多个位置

当前只管理 `destination.photos_root` 一个照片根。如果同一内容在根目录下出现两次（例如平铺旧文件与月度新文件），账本仍然按哈希去重：

- `photos` 按哈希记录状态；
- `photo_locations` 记录该哈希出现过的所有 `(hash, name)`，`name` 是相对
  `destination.photos_root` 的路径。

因此删除其中一个文件时，`reconcile` 仍可能把该哈希标为 `present = 1`，只要另一个位置还存在。

### 5.6 EXIF 时间、时区与 GPS

账本记录：

- `exif_time`：来源拍摄时间（照片 EXIF 或视频容器时间，按配置时区转为
  本地 naive 时间）；
- `tz`：解析出的 IANA 时区；
- `taken_at`：按 `tz` 归一化后的 UTC 时间；
- `time_source`：`exif` / `container` / `mtime`；
- `kind`：`photo` 或 `video`，旧事件缺省按 `photo` 读取。

时区解析按以下顺序进行：

1. 如果照片有 GPS，根据坐标推断 IANA 时区；
2. 如果照片没有 GPS，但同一天的其他照片已经推断出时区，则继承该时区；
3. 如果仍无法推断，使用配置中的默认 `timezone`。

没有 EXIF 或容器时间时，使用文件修改时间，并把 `time_source` 设为 `mtime`。
MP4/MOV/M4V 的 `mvhd` 是 UTC，写入前按配置时区转换；`container` 来源的
时间在多机部署中要求所有主机同时升级。

**不记录 GPS 坐标。** GPS 只在推断时区时于内存中使用。原因是账本是明文、只追加、会在 NAS、本地镜像、多台机器和备份中复制的文件；坐标一旦写入就很难真正删除。日志同样不打印精确坐标，只记录“已读取 GPS”或“推断失败”。

---

## 6. 本地 SQLite 缓存

### 6.1 定位

`cache.db` 只是可删除、可重建的缓存，不是真相来源。所有状态都能从账本恢复。

### 6.2 表结构

```sql
-- 已应用的段，避免重复回放
CREATE TABLE ledger_segments (
    path        TEXT PRIMARY KEY,   -- 相对本地账本根的路径
    size        INTEGER NOT NULL,
    sha256      TEXT,               -- 段文件校验和
    fetched_at  TEXT NOT NULL       -- 最近拉取时间
);

CREATE TABLE photos (
    hash         TEXT PRIMARY KEY,
    algo         TEXT NOT NULL DEFAULT 'sha256',
    state        TEXT NOT NULL,     -- processed | forgotten
    rev          INTEGER NOT NULL,
    last_event   TEXT NOT NULL,     -- uploaded | adopted | ignored | forgotten
    size         INTEGER,
    src_name     TEXT,
    exif_time    TEXT,
    tz           TEXT,
    taken_at     TEXT,
    time_source  TEXT,              -- exif | container | mtime
    kind         TEXT,              -- photo | video；旧记录为 NULL
    host         TEXT,
    event_ts     TEXT NOT NULL,     -- 胜出事件的 ts
    present      INTEGER,           -- 1 / 0 / NULL
    checked_ts   TEXT
);

CREATE TABLE photo_locations (
    hash    TEXT NOT NULL,
    name    TEXT NOT NULL,
    source  TEXT NOT NULL,          -- uploaded | adopted
    PRIMARY KEY (hash, name)
);

CREATE INDEX idx_photos_state ON photos(state);
CREATE INDEX idx_photos_src_size ON photos(src_name, size);
CREATE INDEX idx_locations_name ON photo_locations(name);
```

旧缓存缺少 `kind` 等新增列时由 `_ensure_columns()` 在本地做简单迁移；数据库
损坏时 `storage/sqlite.py` 会备份并清掉 WAL/SHM 后重建。

### 6.3 热路径

判断是否需要上传时，只需要：

```sql
SELECT hash FROM photos WHERE state = 'processed';
```

结果加载为 Python `set`，扫描 SD 卡时直接查集合。

### 6.4 present 的含义

`present` 表示已知位置当前是否存在，不是账本状态：

- `1`：至少一个已知位置当前存在；
- `0`：所有已知位置都不存在；
- `NULL`：没有位置信息（例如只被 `ignored` 的照片）。

它主要由 `reconcile` 更新；上传成功后新写入的 `uploaded` 事件会先把 `present` 置为 `1`，因为文件刚刚确认写入。`present` 只用于报告和 `restore --missing`，不参与“是否上传”的判断。上传决策始终只看 `state`。

### 6.5 缓存损坏后的处理

```text
删除 cache.db
  → nasphotosync rebuild
```

`rebuild` 会从本地账本镜像回放，并在 NAS 可达时强制拉取远端段、扫描照片目录更新 `present`。

---

## 7. 一次插卡的完整流程

```text
1. CLI 获取本地操作锁（sync 非阻塞；udev 锁冲突按良性跳过返回 0）
2. 读取配置、解析挂载点/候选卷并本地识别相机卡（非相机卡不访问 NAS）
3. 扫描 DCIM 媒体列表；空卡直接返回 NO_PHOTOS（仍走统一出口）
4. 检查目标端主机密钥（本地后端恒通过）
5. 非 dry-run 时 flush 上次遗留的 outbox；从目标端拉取新段并应用到本地缓存（dry-run 以 read_only 方式拉取）
6. 预检目标照片目录可写
7. 读取卡片稳定标识，检查克隆卡与全量哈希提醒
8. 分类 trusted/candidate（L0/L1/L2）；dry-run 在此预览并返回；完全离线预览由 `preview` 使用本地缓存/清单完成，不访问 NAS
9. 滚动校验抽样 trusted；发现不一致则整卡回退全量哈希
10. 暂存候选到本地缓存并内联计算 SHA-256（或直传模式在卡上计算）
11. 过滤已处理/重复内容，读取 EXIF/容器时间，推断时区
12. 生成确定性远程文件名，上传到 NAS 照片目录并校验
13. 为每张真正成功的照片生成 uploaded 事件
14. 写本地 outbox → 应用缓存 → 推送 NAS → 移入本地镜像
15. 统一出口关闭缓存/清单，并按 source.eject 尝试卸载（非 dry-run）
```

### 7.1 顺序保证

- **先本地识别和扫描，再访问 NAS。** 插普通 U 盘或空卡不会产生网络请求。
- **先拉账本，再判断新照片。** 否则可能漏看其他机器或上次运行的事件。
- **先上传并校验通过，再写账本。** 不能提前记录“已上传”；校验失败的文件不写 `uploaded` 事件。
- **先写本地 outbox，再推送 NAS。** 即使推送失败、SD 卡已经拔掉，下次启动也会先重试 outbox。
- **上传成功但事件尚未写入时崩溃。** 下次会重新上传同一张照片；确定性文件名、临时文件和不覆盖改名使重复上传结果幂等：最终名已存在且内容一致时直接复用，不会覆盖已有文件。
- **`sync/watch --dry-run` 是在线只读预演**：会严格拉取账本（`read_only=True` 仅表示不创建远端目录，仍会更新本地镜像与缓存；不可信缓存会先被隔离/清空并在严格拉取成功后恢复信任）并做只读目标可写预检，但不推送 outbox、不创建远端目录、不哈希、不上传、不写清单、不卸载；完全离线、只读本地缓存/清单的预览由 `preview` 命令提供。

### 7.2 锁的行为

- `sync` 使用非阻塞锁：已有任务正在运行时立即失败（udev 为良性跳过退出 0，手动为 1），避免 udev 服务堆积；
- `watch` 空闲等待不持锁，同步阶段使用非阻塞锁（冲突返回 1）；`watch --loop` 遇锁冲突等待下一轮；
- `status`、`ledger pull/import`、`rebuild`、`reconcile`、`audit`、`restore`、`ignore`、`verify-card`、`preview` 使用阻塞锁，等待同步结束后再执行；`preview` 只读本地状态，不触发反馈或钩子；
- `ledger export`、`config`、`doctor`、`inspect`、`system` 不持有操作锁；
- 锁文件默认是 `~/.local/share/nas-photosync/nas-photosync.lock`（可用 `state.lock_path` 覆盖），父目录在加锁时收紧为 `0o700`；锁文件以 `O_NOFOLLOW`/`O_CLOEXEC` 打开并通过 `fstat` 校验为当前用户所有的普通文件，再对已打开 fd 执行 `fchmod(0o600)`，不按路径二次 `chmod`，符号链接锁路径会安全失败；
- 进程退出或崩溃时内核自动释放锁，不需要手工清理“死锁”。

### 7.3 幂等性

- 远程文件名由“拍摄时间 + 原文件名”确定，格式为
  `YYYYMMDD_HHMMSS_mmm_原文件名`；
- 同一毫秒内出现多个同名文件时，会插入三位计数器：
  `YYYYMMDD_HHMMSS_mmm_001_原文件名`；
- 上传先写 `.temp` 临时文件，按 `transfer.verify.mode` 校验后再放到最终名；
- 只有校验通过的传输结果才生成 `uploaded` 事件；
- 最终名已存在时不覆盖：内容一致（比较远端 SHA-256）则复用已有文件，内容不一致时使用
  `YYYYMMDD_HHMMSS_mmm_原名__<hash8>.扩展名`（必要时追加 `_2` 等）；
- 账本事件按 `(rev, ts, host)` 合并，重复应用不会产生重复状态；
- 重复推送同一个段也是安全的，因为事件合并是幂等的。

### 7.4 卸载行为

流程统一出口在已识别到相机卡且不是 dry-run 时按 `source.eject` 尝试卸载，
包括空卡（`NO_PHOTOS`）、无新照片和成功上传；`never` 或 `watch --no-eject`
不卸载，Windows 上调用只会记录不支持提示。卸载失败只记录 WARNING，不改变
同步结果或退出码。

---

## 8. 删除、忽略、恢复

### 8.1 在 NAS 照片应用里删除废片

照片应用通常是原地索引，删除就是删文件：

```text
照片应用删除文件
  → 文件从目录消失
  → 下一次 reconcile 把对应位置标为不存在（present=0）
  → photos.state 仍然是 processed
  → 下次插卡仍然跳过，不重传
```

不需要“删除事件”，也不需要把删除同步到其他机器。其他机器拉取账本后看到 `processed`，同样跳过。

### 8.2 reconcile 的判断

`reconcile` 只扫描文件名，不读取内容：

- 扫描 `destination.photos_root` 得到当前相对路径集合；
- 对每个哈希：
  - 任意一个已知位置存在 → `present = 1`；
  - 所有已知位置都不存在 → `present = 0`；
  - 没有任何位置（例如只被忽略的照片） → `present = NULL`。

它只更新 `present`，不改变 `state`。

### 8.3 显式恢复

```bash
nasphotosync restore <hash>
```

流程：

```text
追加 forgotten 事件（rev = 当前最大 rev + 1；没有记录时为 1）
  → 下一次插卡时允许上传
  → 上传成功后追加 uploaded 事件（rev = 当前最大 rev + 1）
```

批量恢复 `present=0` 的照片：

```bash
nasphotosync restore --missing --yes
```

必须加 `--yes`，避免误操作。

### 8.4 显式忽略

```bash
nasphotosync ignore <hash>
nasphotosync ignore --path /path/to/DSC_1234.JPG
```

写入 `ignored` 事件，状态为 `processed`，以后不再上传。带 `--path` 时会在本地计算 SHA-256，并把文件名写入事件的 `name` 字段；但被忽略的照片不会成为已知位置。

### 8.5 删除与恢复的区别

| 操作 | 是否改变状态 | 是否允许重传 | 典型用途 |
|---|---|---|---|
| 在 NAS 照片应用删除文件 | 否 | 否 | 删除废片 |
| `ignore` | 改为 `processed` | 否 | 明确不想上传 |
| `restore` | 改为 `forgotten` | 是 | 删除后想重新上传 |

---

## 9. 重建、对账与审计

### 9.1 三种操作的成本

| 操作 | 做什么 | 成本 | 是否改变 state |
|---|---|---|---|
| `rebuild` | 清空本地缓存，回放本地账本镜像 | 秒级 | 否 |
| `reconcile` | 扫 NAS 目录，更新 `present` | 只读目录，秒级 | 否 |
| `audit --hash` | 校验远端照片 SHA-256：`local`/SFTP 在目标端计算；WebDAV 流式下载到客户端计算 | local/SFTP 14 GB 约 0.5–2 分钟；WebDAV 取决于带宽 | 否；`--adopt` 会追加事件 |

### 9.2 rebuild

```text
nasphotosync rebuild
  → 清空 photos / photo_locations / ledger_segments
  → 扫描本地 ledger/ 下所有 *.jsonl
  → 回放事件，重建缓存
  → 如果 NAS 可达：强制拉取远端段，扫描照片目录更新 present
```

`rebuild` 不改变账本状态，只是从账本重建本地视图。如果本地镜像不完整，可以先运行 `nasphotosync ledger pull --force`。

### 9.3 reconcile

```text
nasphotosync reconcile
  → 从 NAS 拉取账本
  → 列出 destination.photos_root 下的相对路径
  → 与 photo_locations 比对
  → 更新 photos.present
  → 报告 present / missing 数量
```

不读文件内容，不做哈希，适合每天定时运行。

### 9.4 audit

快速审计：

```bash
nasphotosync audit
```

当前实现会拉取账本、列出段、显示缓存状态。坏行在回放时跳过并告警，坏段会因边车校验失败而跳过；它不读取照片内容，也不会做完整的结构化孤儿检查。

全量审计：

```bash
nasphotosync audit --hash
```

`local`/SFTP 在目标端计算照片的 SHA-256，避免把 14 GB 照片拉回 PC；
`backend: webdav` 无服务端哈希，会流式下载到客户端计算（见第 3.3 节），
耗时与流量取决于带宽。检查结果：

- 已知位置文件缺失 → `missing`；
- 已知位置存在但哈希不同 → `content changed`；
- NAS 上存在但账本没有 → `unknown`；
- 账本有、NAS 全部位置都没有 → 内容已删除（正常，仍然跳过）。

全量审计支持 `--media photos|videos|all`、`--since DATE`、`--max-size SIZE`
过滤（过滤同时作用于远端哈希和账本位置比较）。它不改变状态，也不更新
`present`；需要更新目录现状时运行 `reconcile`。

### 9.5 adopt

```bash
nasphotosync audit --hash --adopt
```

在发现 `unknown` 文件后，可以扫描 NAS 照片目录、计算哈希、生成 `adopted` 事件，把未登记文件补入账本。这个操作会追加事件，不会删除或改写已有事件。

`local` 在进程内哈希并以 argv 列表调用本机 `exiftool`（无 shell），`sftp`
通过远端 shell 调用 `sha256sum` 与 `exiftool`（绝对路径 + `--`）；无远端 shell
的 `webdav` 在 `--hash --adopt` 时合并为单次流式扫描：每个候选文件只下载一次，
所有文件计算 SHA-256，仅账本未知路径额外解析元数据并生成 adopted 事件，避免
二次下载整个照片库。认证/权限/网络错误中止且不写事件；单独消失的 404 文件跳过
并记录日志；本地临时文件逐个删除。

### 9.6 账本丢失后的恢复边界

```bash
nasphotosync ledger import --from-nas
```

可以从 NAS 现存照片重建账本：

- 扫描照片根目录；
- 计算 SHA-256；
- 读取 EXIF；
- 生成 `adopted` 事件；
- 推送新段；
- 更新本地缓存。

但它**无法恢复已经删除的照片记录**。因此：

- 账本在 NAS 和本地各保留一份，互为副本；
- 照片数据集的 ZFS 快照、异地备份等由 NAS 系统管理，**不在 NAS PhotoSync 范围**；
- 如果 NAS 和本地镜像同时丢失，只能重建“现存照片”的账本，已删除照片可能被重新上传。

这是本方案唯一的硬边界。

---

## 10. 单照片根与多机扩展

### 10.1 单照片根

当前只管理一个目录：

| 路径 | 角色 |
|---|---|
| `/volume1/Photos` | 唯一上传目标 |

规则：

- `destination.photos_root` 固定为这个目录；
- 不引入 `photo_roots` 多根配置；
- 账本事件只记录相对 `destination.photos_root` 的 `name`，不记录 `root`；
- 如果未来确实需要多个照片库，再在 schema v2 中引入 `root` 字段。

### 10.2 多机

当前先按单机运行，但格式和目录结构已经为多机留好：

- 每台机器有稳定的 `host_id`，只写自己的 `ledger/<host_id>/`；
- 启动时拉取所有主机的段，合并到本地缓存；
- 上传使用确定性文件名、临时文件和不覆盖改名；重复传输时内容一致则复用，
  内容不一致时生成哈希后缀新名，不会覆盖已有文件；
- `rev` 按状态版本合并，多机并发修改同一哈希时按 `(rev, ts, host)` 确定性合并；
- 同一张物理卡不会同时插入两台机器；典型部署是每次只把一张卡插入其中一台
  机器，前一跳账本同步到 NAS 后，后一跳会直接跳过已处理内容；
- 多台机器同时同步不同的卡，或同一张卡在前一跳账本段尚未推送时换到另一台
  机器，可能重复传输相同内容并产生重复事件，但不会产生两条不同状态；配置
  一致时相同内容会复用已有最终文件，代价是额外的读取和传输时间；
- 如果两台机器的 `timezone` 配置不同，同一张照片可能生成不同文件名，产生两份内容相同的文件。多机部署时应统一时区配置；必要时可以以后用 `claim` 目录做原子占位。

`claim` 原子占位目前尚未实现，属于后续可选增强，只用于减少多机并发时的
重复工作，不是数据正确性的前提。

---

## 11. CLI、配置与运维

### 11.1 命令

用户命令、参数和退出码以 [`docs/user/commands.md`](../../user/commands.md)、
[`docs/user/daily-use.md`](../../user/daily-use.md) 和
[`docs/user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md) 为准。
与账本直接相关的命令包括：

- `nasphotosync preview`：完全离线的本地预览，只读本地缓存/清单，不访问 NAS；
- `nasphotosync status`：推送 outbox、拉取账本并显示缓存状态；
- `nasphotosync ledger pull` / `--force`：拉取账本，`--force` 重新下载所有段；
- `nasphotosync ledger import --from-nas`：从 NAS 已有照片生成 `adopted` 事件；
- `nasphotosync ledger export --out FILE`：导出本地账本镜像；
- `nasphotosync rebuild`：从本地镜像重建缓存；
- `nasphotosync reconcile`：扫描 NAS 目录，更新 `present`；
- `nasphotosync audit` / `--hash` / `--adopt`（可用 `--media` / `--since` / `--max-size` 过滤）：快速审计、全量哈希审计、采纳未登记文件；
- `nasphotosync restore` / `ignore`：写入 `forgotten` / `ignored` 事件；
- `nasphotosync verify-card`：只读备份核验，不改写账本或缓存业务状态。

`python -m nas_photosync` 在无参数时等价于 `sync`；传设备名请使用显式
`sync <device>`。systemd/udev 模板使用安装后的可执行文件：

```ini
ExecStart=nasphotosync sync --udev %i
```

`python -m nas_photosync` 同样会把 CLI 返回码通过 `SystemExit` 传给
systemd/udev，失败不会被伪装成成功。命令实现位置和新增命令步骤见
[`development.md`](../development.md) 第 6 节。

### 11.2 配置

字段的完整示例、默认值和用户说明以
[`docs/user/configuration.md`](../../user/configuration.md) 为准；实现侧的默认值、
深度合并、路径派生和校验规则见 [`development.md`](../development.md) 第 5 节。

与账本语义直接相关的字段：

- `destination.photos_root`：唯一照片根；
- `photos.layout`：`flat` 或 `monthly`，只影响新上传的目标路径；
- `destination.ledger_root`：NAS 账本根，必须位于照片应用管理的目录之外；
- `state.ledger_dir` / `state.outbox_dir`：本地镜像与待推送段；
- `ledger.host_id`：为空时自动生成稳定主机 ID；
- `ledger.verify_segments`：普通拉取是否校验段的 `.sha256`；严格拉取（`verify-card`）始终强制校验并忽略 `false`；
- `ledger.segment_max_events`：单个段的事件上限；
- `state.database`：可删除重建的 SQLite 缓存；
- `audit.nice` / `audit.ionice_class`：NAS 端哈希的资源优先级。

相机卡识别与挂载点由内容识别和真实卷枚举完成，不再要求配置固定挂载点。

### 11.3 安全约定

- SSH 使用固定 `known_hosts`，`destination.sftp.strict_host_key_checking` 与
  `batch_mode` 必须保持 `true`：显式 `false` 会被配置校验直接拒绝（`doctor`
  与 `watch` 预检报错，`SSHConfig` 直接构造同样拒绝），非法/空布尔值回退
  `true` 并告警；主机与用户名禁止以 `-` 开头或包含空白/控制字符，端口必须
  为 1–65535 的整数；POSIX 连接复用控制套接字放在用户专属 `0700` 目录
  （`$XDG_RUNTIME_DIR/nas-photosync`，含 `%C`）；
- `host_id` 只允许 `[A-Za-z0-9._-]{1,64}` 且非 `.`/`..`；远端账本列表与
  本地镜像/outbox 路径都经过校验和包含性检查，不信任远端返回的路径；
- 本地数据目录建议 `700`，数据库、账本段、锁文件建议 `600`；
- 账本不记录 GPS，日志不打印坐标；
- 账本目录放在照片应用管理的目录之外，避免被照片应用索引或误删。

### 11.4 定时维护

定时任务放在 Ubuntu Server 上，NAS 不需要 cron 或 Python。

| 单元 | 时间 | 命令 |
|---|---|---|
| `nas-photosync-reconcile.timer` | 每天 03:00 | `nasphotosync reconcile` |
| `nas-photosync-audit.timer` | 每周一 04:00 | `nasphotosync audit --hash` |

两个 timer 都使用 `Persistent=true`，机器关机错过时间后会在开机后补跑；同时设置随机延迟，避免与其他任务同时启动。

安装、卸载、查看日志和手动触发的具体命令见
[`docs/user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md) 的“定时维护”一节。

设计上的关键点：定时任务和插卡同步共用本地 `flock`。同步遇到其他任务时
快速失败，维护任务等待同步结束，避免与上传争抢 I/O。

---

## 12. 失败模式与保证

| 故障点 | 结果 |
|---|---|
| 上传前崩溃 | 没有事件，下次重新上传 |
| 上传成功、写事件前崩溃 | 下次重新上传同一文件；最终名已存在且内容一致时复用，不覆盖 |
| 上传后校验失败 | 不改名、不写事件；下次重试，已有目标文件不受影响 |
| 写 outbox 后、推送 NAS 前崩溃 | outbox 保留，下次启动先 flush |
| 推送成功、移入本地镜像前崩溃 | 下次从 NAS 拉到该段，重复应用事件是幂等的 |
| NAS 暂时不可达 | 同步在拉账本阶段失败，不上传，播放失败提示音（本地识别与扫描已完成） |
| 某个段损坏 | 严格模式（`verify-card`/`ledger pull` 严格路径）报错并判定不完整；普通模式记录 ERROR/汇总并跳过该段，不会静默消费；坏行逐行+汇总告警 |
| outbox 段截断或含非法事件 | 严格整段解析失败，段保留在 outbox，不应用、不推送、不移出，也不覆盖远端同名段；修复/删除后重试 |
| 本地镜像摘要/边车不一致 | 跳过该段并记录 ERROR；`pull` 尝试从远端重新下载校验，`rebuild` 不把坏段写入缓存 |
| 本地镜像缺少摘要与边车（旧版本） | 记录告警后兼容回放，随后补记摘要与本地边车 |
| 本地缓存损坏 | 删除 `cache.db`，运行 `rebuild` |
| 本地镜像损坏 | 运行 `ledger pull --force` 从 NAS 重新拉取 |
| NAS 和本地镜像同时丢失 | 只能 `ledger import --from-nas` 重建现存照片，已删除记录丢失 |
| 照片应用改名文件 | `reconcile` 报告 missing；`audit --hash` 可按内容识别并通过 `--adopt` 补登记新名字 |
| 两台机器并发同步不同卡，或同一张卡在账本未同步时换机 | 最终文件原子不覆盖，临时文件按 `host_id` + `run_id` 隔离；可能重复传输并产生重复事件，但不会损坏或覆盖已有文件，跨主机协调尚未实现 |

---

## 13. 测试与验证

### 13.1 单元和集成测试

覆盖重点：

- 事件序列化、必填字段、哈希格式、`rev` 和状态合并；
- 严格事件 schema 校验（类型、范围、路径、长度）与非法事件不触发 SQLite 绑定异常；
- 同一哈希多个位置；
- 坏行跳过与汇总告警、非 UTF-8 段、严格模式拒绝；
- outbox 原子写/崩溃清理、截断/非法 outbox 段保留与不覆盖远端段；
- 普通/严格拉取的边车校验、`verify_segments: false` 严格模式、本地镜像摘要/边车与 `rebuild_from_mirror` 校验；
- SHA-256 计算和 EXIF 时间回退；
- `processed` / `forgotten` 状态机；
- `LocalBackend` 模拟 NAS 的集成流程；
- 重复同步、删除后同步、`restore`、`ignore`、`audit --hash`、`rebuild`；
- 本地锁的非阻塞和阻塞行为；
- `python -m nas_photosync` 的退出码透传。

运行：

```bash
uv run pytest
uv run ruff check .
uv run mypy src
uv run pre-commit run --all-files
```

### 13.2 端到端测试

自动化端到端流程由 `tests/integration/test_watch_flow.py` 覆盖：使用临时目录
模拟 SD 卡和本地模拟 NAS，测试首次上传、删除后不重传、`reconcile`、`restore`
后重传、`ignore` 后不上传，以及锁和退出码行为，不读取生产配置或访问真实 NAS。

真实 NAS 与真实读卡器上的验收仍按第 13.3 节和手工验收记录执行；不再维护
依赖生产配置的手工 `scripts/e2e-test.sh`。

### 13.3 真实环境验证

已在真实 SD 卡上验证：

- 真实卡插入后 udev 自动触发；
- 1564 张照片全部扫描，0 张重传；
- 真实卡隔离目录中完成上传、`ignore`、删除后不重传、`restore`、`restore --missing`；
- `audit --hash`、`audit --hash --adopt`、`rebuild`、`ledger pull/export/import`；
- 本地锁在真实进程间生效；
- 测试结束后生产照片数量和测试目录均未受影响。

### 13.4 历史部署基线（截至 2026-12-05，仅作参考）

| 项目 | 数值 |
|---|---:|
| 生产照片 | 1564 张，约 14 GB |
| 账本段 | 4 个 |
| 已处理哈希 | 1564 |
| `present=1` | 1564 |
| `missing` | 0 |
| 未登记 | 0 |

照片数量会随着后续拍摄增长，这些数字只用于说明当前基线。

---

## 14. 关键设计决策

| 决策 | 原因 |
|---|---|
| 使用 SHA-256 | 内容身份需要长期稳定；SHA-256 比 MD5 更适合去重和完整性校验 |
| 账本放 NAS、只追加 | NAS 是跨机器共享点；只追加避免并发改写历史 |
| 本地 SQLite 只做缓存 | 数据库可删除重建，降低损坏和迁移成本 |
| 删除照片不删除事件 | “处理过”是历史事实，删除文件不应触发重传 |
| 恢复必须显式执行 | 避免误删或临时不可见导致自动重传 |
| 单照片根 `destination.photos_root` | 当前范围简单明确；多根留给 schema v2 |
| 账本不记录 GPS | 账本会被复制和长期保存，坐标泄露风险高 |
| 定时任务放 Ubuntu | NAS 不需要 Python/cron；systemd timer 便于查看日志和补跑 |
| 同步快速失败、维护任务等待 | 避免 udev 任务堆积，同时保证审计不与上传抢 I/O |
| 上传使用临时文件 + 不覆盖改名 | 中断不会留下半个目标文件，重复执行幂等且不覆盖已有内容 |
| 照片字节只做单向同步 | 反向同步交给 Syncthing/rsync，避免 NAS PhotoSync 职责膨胀 |
| 不引入账本哈希链/签名/HMAC，采用分段校验与本地摘要/边车 | 保持 v1 段兼容与多主机写入设计；同目录边车无法防御拥有账本写权限的攻击者，威胁边界明确文档化；详见 §4.5 |
| outbox 原子写 + 推送前严格整段校验 | 避免崩溃留下截断段，避免坏段被静默消费或覆盖远端已有事件 |
| 严格拉取忽略 `verify_segments: false` | fail-closed：核验路径不能因误配置跳过完整性校验 |
| 每主机只写自己 `ledger/<host_id>/` | 多主机共享账本时至少隔离本机写入目标；互不信任主机应由 NAS ACL 进一步隔离 |

---

## 附录 A：首次迁移到账本

从旧的 MD5 数据库迁移时，不复用旧哈希，也不逐条转换旧记录。迁移策略是：

```text
扫描 destination.photos_root
  → 计算 SHA-256
  → 读取 EXIF 和时间/时区信息
  → 生成 adopted 事件
  → 按 segment_max_events 分段推送
  → rebuild / reconcile / audit --hash 验证
```

典型命令：

```bash
nasphotosync ledger import --from-nas
nasphotosync rebuild
nasphotosync reconcile
nasphotosync audit --hash
```

迁移注意：

- 旧数据库的 MD5 与新账本不兼容，只作为归档保留；
- 旧数据库的 `original_path` 不可靠，不作为迁移依据；
- 旧数据库中的测试记录不会被采纳；
- `CAMERA_PHOTOS_OLD` 等此前人工上传的副本不扫描、不采纳、不校验；
- 迁移扫描在 SFTP 上使用远端 `sha256sum` 和 `exiftool`，`local` 在进程内哈希并以 argv 列表调用本机 `exiftool`（无 shell、路径前 `--`），远端 shell 路径必须为绝对 POSIX 路径且命令使用 `--`；无远端 shell（WebDAV）时由客户端流式下载文件计算哈希并解析 EXIF/GPS/HEIF/视频容器时间，Ubuntu 端负责时区解析和事件生成；
- 迁移完成后，账本记录的是“现存照片”的集合；已删除的历史照片无法通过扫描恢复。
