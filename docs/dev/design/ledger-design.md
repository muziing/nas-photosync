# NAS PhotoSync 账本与恢复设计

> 文档类型：功能设计 / 数据模型
> 状态：已实现
> 最后更新：2026-12-24
> 适用范围：NAS 端账本、本地缓存、删除语义、重建/审计、多机扩展
> 读者：维护者、贡献者、需要理解账本不变量与恢复语义的开发者
>
> 相关文档：
> [`fast-skip-design.md`](fast-skip-design.md)（快速跳过与本地清单）、
> [`upload-safety-design.md`](upload-safety-design.md)（上传安全与不覆盖）、
> [`verify-card-design.md`](verify-card-design.md)（只读备份核验）、
> [`../security-hardening.md`](../security-hardening.md)（安全基线）、
> [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md)（用户侧账本与恢复操作）、
> [`../../user/commands.md`](../../user/commands.md)（命令与退出码）

---

## 0. 速览

**一句话**：照片文件保存在 NAS 照片目录里；NAS 上的只追加账本记录“每个内容哈希是否处理过”；本地 SQLite 只是可删除重建的缓存。删除 NAS 照片不会删除账本事件，因此不会重传；需要重传时，必须显式执行 `restore`。

- **问题**：重复插卡不重传、删片不回流、本地缓存损坏或换机可重建、多机共享“已处理”状态、账本不保存 GPS。
- **核心模型**：幂等账本（NAS 上只追加，唯一真相）、照片目录现状（每次扫描）、历史与元数据（事件附带字段）三者分离；状态只有 `processed` 与 `forgotten`。
- **数据路径**：SD 卡 → SHA-256 → 与本地 `processed` 集合比较 → 上传照片到 NAS 照片目录 → 追加事件到账本 → 更新缓存；事件先写本地 outbox，再推送到 `ledger/<host_id>/`，本地镜像只是已推送段的副本。
- **恢复边界**：删除 NAS 照片不删除账本事件；账本丢失后只能从现存 NAS 照片恢复，已删除照片的记录不可恢复；多机各自写入但不做跨主机并发协调，`claim` 仍未实现。
- **实现与验收**：`ledger/client.py`、`storage/ledger_store.py`、`core/events.py`、`sync/import_nas.py`、`sync/remote_scan.py`；测试与实机验收见 [`../testing.md`](../testing.md)、[`../test-plans/`](../test-plans/README.md) 与 [`../security-hardening.md`](../security-hardening.md)。

---

## 1. 要解决的问题

### 1.1 不重复上传

同一张 SD 卡会反复插入。判断“这张照片是否已经上传过”不能只看文件名：文件名可能重复，照片可能在 NAS 上被重命名，同一内容可能以不同文件名出现。因此 NAS PhotoSync 使用文件内容的 SHA-256 作为照片身份。

### 1.2 删除废片后不重传

用户在 NAS 照片应用里删除一张废片后，文件会从照片目录消失，但 SD 卡上的原文件还在。下一次插卡时，不能因为“NAS 上找不到这个文件”就重新上传。

### 1.3 本地数据库损坏后可以重建

本地 SQLite 只是加速查询的缓存。它可能损坏、被误删，或者换一台电脑后不存在。重建缓存不能导致已上传照片再次上传。

### 1.4 多台电脑不各自为政

多台电脑运行 NAS PhotoSync 时，每台电脑都应该知道其他电脑已经处理过哪些照片，而不是只依赖自己的本地数据库。

### 1.5 不在账本中保存 GPS

账本是明文、只追加、会被复制到多处的文件。照片的拍摄地点属于敏感信息，不应该因为同步功能而永久留在账本里。

### 1.6 设计目标与非目标

目标：“是否处理过”是独立、长期保存的历史事实；NAS 账本是跨机器共享的唯一真相；本地缓存可以随时删除并从账本重建；删除 NAS 照片不会自动触发重传；支持显式恢复和显式忽略；能对 NAS 照片做目录对账和全量内容校验；NAS 不需要运行 Python，只需要 SSH、可访问的 WebDAV 服务或一个可写挂载目录。

非目标：不负责照片数据集的快照或异地备份；不做 NAS → 本地的照片反向同步；当前不管理多个照片根目录；不在账本中保存 GPS 或地图数据；不提供 NAS 端 Web 界面。

---

## 2. 核心模型

### 2.1 三个职责必须分开

一个容易想到但会出问题的做法，是把三件事都放进本地 SQLite 的一张 `photos` 表：

| 职责 | 内容 | 能否从其他数据重建 | 要求 |
|---|---|---|---|
| **幂等账本** | 这个内容哈希是否处理过 | 不能 | 长期保存、跨机器共享、只追加 |
| **照片目录现状** | NAS 上现在有哪些文件 | 能 | 每次扫描目录即可得到 |
| **历史与元数据** | 上传时间、原文件名、EXIF | 部分能 | 方便查询，但不是决策依据 |

如果三者混在一起，本地数据库损坏后“处理过”的事实会丢失；如果重建时改用“扫描 NAS 目录”来恢复，已经从 NAS 删除的废片不在目录里，下次插卡必然重传。因此拆开：账本是 NAS 上的只追加 JSONL 段，是“处理过”的唯一真相；目录现状每次 `reconcile` / `audit` 现场扫描得到，不长期保存；历史与元数据作为账本事件的附带字段记录。照片文件本身仍然是 NAS 上的内容真源，账本只回答“这个内容是否处理过”。

### 2.2 核心不变量

> **“处理过”是历史事实，不能从 NAS 目录现状推导。**

这条不变量直接决定两件事：删除 NAS 照片不删除账本事件，插卡时看到该哈希仍是 `processed`，因此跳过；账本丢失后只能恢复“现存照片”，不能恢复已删除照片的记录，这是本方案唯一的硬边界。

### 2.3 照片字节只做单向同步

SD 卡 → NAS：上传，单向。NAS → 本地：只同步账本和索引，不反向下载照片。如果以后需要把 NAS 照片同步回多台电脑，交给 Syncthing、rsync 等工具，不放进 NAS PhotoSync。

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

## 3. 总体架构与数据流

账本相关模块职责：`ledger/client.py` 负责段拉取、推送、outbox 重试与本地镜像；`storage/ledger_store.py` 是可删除重建的 SQLite 缓存；`core/events.py` 是事件模型与严格校验；`sync/import_nas.py` 与 `sync/remote_scan.py` 负责从 NAS 已有照片生成账本；`target/` 提供统一后端契约。完整包结构与依赖方向见 [`../architecture.md`](../architecture.md)。

一次上传的核心数据流：

```text
SD 卡文件
  → SHA-256（内容身份）
  → 与本地 processed 集合比较
  → 新照片
  → EXIF/容器时间 + 时区
  → 确定性远程文件名
  → 上传到 NAS 照片目录
  → 追加 uploaded 事件到账本
  → 本地缓存更新
```

账本同步和照片上传是两条独立访问路径：照片通过当前 `TargetBackend` 写入照片根；账本通过同一后端写入账本根，照片应用不会索引账本目录。存储职责关系：

```text
SD 卡（只读）
  └─扫描/哈希──► 同步流水线 ──上传/校验──► NAS 照片目录
                       │                          ▲
                       ├─ 追加事件 → outbox ──推送─┼──► NAS 账本根（只追加段，唯一真相）
                       ├─ 本地镜像 / SQLite 缓存 ─┘（可删除重建，只用于加速）
                       └─ 卡片清单（L0 快速跳过，需与账本 processed 交叉验证）
```

目标端依赖随后端不同：

| 场景 | 依赖 |
|---|---|
| `backend: local` | 不需要 SSH 命令；照片与账本目录在本机可读写 |
| SFTP 正常同步 | 远端 `ssh`、`sftp`、`find`、`mkdir`、`cat`、`mv` |
| SFTP `reconcile` / `audit --hash` | `find`、`sha256sum`；可选 `nice`、`ionice` |
| SFTP `ledger import --from-nas` / `audit --hash --adopt` | 额外需要 `exiftool` |
| `backend: webdav` | 可访问的 NAS WebDAV 服务与客户端可选依赖 `httpx`；无远端 shell，审计/导入/采纳通过流式下载在客户端计算哈希与解析元数据 |

SFTP 的 `list_files` 使用 NUL 分隔输出，因此需要 GNU find；账本目录和照片目录都必须是执行 SSH 的用户可读写路径。WebDAV 通过 `PROPFIND Depth: 1` 递归列目录，账本段使用临时文件 `PUT` + `MOVE Overwrite: T` 原子替换。后端能力差异见 [`backend-architecture.md`](backend-architecture.md)。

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

规则：账本放在照片应用管理的目录之外；`photos.layout` 决定平铺或月度目录，两种布局允许混存；每个主机只写自己的 `ledger/<host_id>/`，读取时合并所有主机目录；段文件一旦推送成功就不再修改；每个段附带 `.sha256` 边车；单段上限由 `ledger.segment_max_events` 控制；账本目录建议权限 `700`，属主为执行同步的用户。

### 4.2 本地

```text
~/.local/share/nas-photosync/
├── cache.db                 # 账本 SQLite 缓存，可删除重建
├── manifest.db              # 卡片清单 SQLite，默认与 cache.db 同目录
├── ledger/                  # 已推送段的本地镜像
├── outbox/                  # 尚未成功推送到 NAS 的段
├── journal/                 # 上传批次 journal（辅助状态）
├── host_id                  # 本机稳定 ID
├── nas-photosync.lock       # 本地操作锁
└── logs/                    # 日志（实际路径由配置决定）
```

状态目录、SQLite/清单、账本镜像、outbox、journal 与锁路径由 `state.*` 派生或覆盖；日志路径由 `logging.file` 控制；`local` 后端目标目录由 `destination.local.*` 控制，不随 `state.dir` 改变。本地镜像不是装饰：NAS 暂时不可用时，它可以支撑 `rebuild` 和部分审计，也是账本的第二份副本。

本地敏感文件权限、`O_NOFOLLOW`、原子写与符号链接防护统一由 `core/fsutil.py` 提供，安全基线见 [`../security-hardening.md`](../security-hardening.md) SEC-06。`host_id` 在配置为空时首次生成，格式为 `<主机名>-<8位随机十六进制>`，并写入 `host_id` 文件供后续复用；必须满足 `[A-Za-z0-9._-]{1,64}` 且非 `.`/`..`。配置显式非法值直接报错；本地文件非法/为空/不可读时告警并重新生成。重新生成会切换到新目录，旧标识对应的本地镜像、outbox 与 journal 不会自动迁移或删除。

### 4.3 段的命名和原子写入

段文件名形如 `<UTC时间>-<随机后缀>.jsonl`。本地 outbox 生成过程：

```text
生成完整 JSONL 内容
  → 在 outbox 同目录创建随机临时文件（0600）
  → 写入并 flush + fsync
  → 原子替换为 <name>.jsonl
  → 尽力 fsync 目录项
```

任何一步失败都会清理临时文件并保留/不创建目标段，不会留下截断的 `*.jsonl`。`append` 写 outbox 失败时不会把这些事件应用到本地缓存。

推送/移出 outbox 过程：

```text
flush_outbox 读取 outbox/<host_id>/<name>.jsonl
  → 严格整段解析：非空、结尾换行、逐行 JSON + 事件 schema 校验
  → 失败：记录 ERROR，段保留在 outbox，不应用、不推送、不移动
  → 通过：应用到本地缓存
  → 通过目标后端写入远端临时文件
  → 原子改名为 <name>.jsonl
  → 配置 verify_segments=true 时写入 <name>.jsonl.sha256
  → 移入本地镜像 ledger/<host_id>/
  → 记录 ledger_segments（含 sha256）并写入本地边车
  → 删除 outbox 文件
```

读取方只匹配 `*.jsonl`，因此临时文件不会被当成完整段。段先落临时文件再改名，避免读到半个段。本地镜像拉取/严格拉取的段写入与边车同样使用同目录随机临时文件 + `fsync` + 原子替换。`ledger export` 流式逐行读取并按私有权限原子写出，跳过符号链接段。`flush_outbox` 的严格解析在缓存应用和远端推送之前执行，确保截断段不会被消费，也不会覆盖远端同名段。

本地镜像写入同时维护 `ledger_segments.sha256` 与同目录边车；旧镜像缺少二者时按兼容路径回放并记录告警，回放后补记摘要，但摘要/边车存在且不一致时拒绝回放。本地镜像段/边车读写统一使用 `newline=""`，Windows 写入保持 LF，摘要与实际落盘字节一致；校验兼容原始字节、LF 规范化与 CRLF 形式的候选摘要，以兼容旧 Windows 镜像或远端边车的换行差异。

### 4.4 路径校验与信任边界

远端账本列表被视为不可信输入，本地镜像与 outbox 也按纵深防御做包含性约束：

- `LedgerClient` 统一校验账本段相对路径，只接受形如 `<host_id>/<segment>.jsonl` 的规范化 POSIX 相对路径；拒绝绝对路径、空段、`.`、`..`、NUL/控制字符/代理项、反斜杠、多余层级以及非 `.jsonl` 后缀；段名还必须 ≤255 UTF-8 字节并满足跨平台文件名规则。
- 普通 `pull` 对非法条目记录 ERROR 并跳过；严格拉取直接失败。拼接本地镜像、临时文件与 outbox 路径后做包含性检查，越界符号链接或路径不会被写入、覆盖或移动。
- SFTP `list_files` 使用 NUL 分隔输出并严格解析，拒绝不完整结构、绝对路径、`..`、反斜杠、控制字符、代理项/非法字节或 `U+FFFD` 条目；WebDAV 与本地后端的列表结果同样在账本客户端校验。
- 本地镜像、outbox 与 journal 的目录枚举跳过符号链接目录/文件与非普通文件；段与边车统一经安全普通文件打开原语读取。

该边界只阻止路径穿越和越界写入/移动，不等同于内容完整性保证。本地 SQLite 缓存的权限/属主/schema 异常会触发隔离重建与持久化不可信标记，只有严格拉取/重建成功并复核 schema 后才清除；细节见 [`../security-hardening.md`](../security-hardening.md) SEC-05/SEC-06/SEC-12。

### 4.5 账本完整性与威胁边界

已实现的完整性检查：

- **事件 schema 严格校验**：远端/本地段逐行按第 5.2 节校验；写入 SQLite 前再次校验事件对象。非严格模式跳过非法行并汇总告警，严格模式失败。
- **远端段校验**：严格拉取始终要求并校验 `.sha256` 边车，即使配置 `ledger.verify_segments: false` 也会忽略该开关并记录告警（fail-closed）。普通拉取在开关为 true 时校验边车；缺失、格式非法或摘要不一致时记录 ERROR、跳过该段并输出汇总。
- **本地镜像回放**：复用本地段前校验记录摘要与同目录边车；不一致时跳过并尝试从远端重新下载校验；`rebuild` 不把坏段写入缓存。
- **outbox 原子性与严格消费**：截断或含非法事件的段保留在 outbox，不应用、不推送、不移出。
- **本机写入隔离**：只允许推送路径属于本机 `ledger.host_id` 子目录，拒绝写入其他主机目录。
- **资源上限**：账本段、outbox、单行、边车、journal 与导出均有大小/行数上限，超限安全失败或跳过，不静默截断继续；具体阈值见安全基线 SEC-10。
- **rev 上限安全失败**：达到 `MAX_REV` 后显式抛出修订号上限错误，调用方安全失败，不构造越界事件。

哈希链/签名/HMAC 评估与决策：

| 方案 | 能防御 | 主要代价/限制 | 结论 |
|---|---|---|---|
| 每主机段哈希链 | 段缺失、乱序、局部篡改相对明显 | 破坏现有段兼容；能写某主机目录的攻击者可重写整条链；多主机需要各自链与本地锚点 | 暂不引入 |
| 非对称签名 | 持有私钥的主机产出不可伪造事件 | 需要密钥生成/分发/备份/轮换/吊销；旧段未签名；多主机共享账号仍需权限隔离 | 未来候选 |
| 共享密钥 HMAC | 发现不知道密钥的账本改写 | 仍需跨主机密钥分发/轮换；旧段无法追溯；同主机密钥与账本都可被读到时保护减弱 | 暂不引入 |
| **选定最小方案**：分段边车 + 本地摘要/边车 + 严格模式强制校验 + 每主机目录写入隔离 | 传输/存储损坏、截断、部分写入、单文件意外改动、路径伪造、跨主机误写 | 同目录边车与段可被同一写权限者一起替换；不能防御被攻陷 NAS 或拥有账本写权限的攻击者 | 已实现 |

威胁边界：NAS 上的账本目录、边车和照片目录都假设由可信同步账号/管理员维护。被攻陷的 NAS、拥有账本写权限的本地用户或其他主机可以替换段与边车、伪造符合 schema 的事件，甚至伪造照片文件。因此账本完整性加固不能提供针对恶意账本写入者的密码学证明；`verify-card` 与账本只能证明“按当前可信 NAS 上的账本和文件状态一致”。多主机互不信任时，建议在 NAS/文件系统层为每台主机配置独立账号/ACL，只授予其对应 `<host_id>/` 目录写权限。账本只接受 v2 事件；非法字段、越界数值与危险路径会被拒绝，V1 兼容由一次性迁移工具处理。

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

删除照片不需要事件。`uploaded` 事件本身就是“处理过”的记录，文件被删除后事件仍然保留。只有 `uploaded` 和 `adopted` 会向位置表增加位置；`ignored` 即使带有文件名，也不会成为“已知位置”。

### 5.2 事件格式

一行一个 JSON 对象，例如：

```json
{
  "v": 2,
  "event": "uploaded",
  "hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "algo": "sha256",
  "rev": 1,
  "host": "host-a",
  "ts": "2026-12-05T10:05:52Z",
  "name": "20261201_171230_000_DSC_1607.JPG",
  "size": 7915202,
  "src": "DSC_1607.JPG",
  "captured_local": "2026-12-01T17:12:30",
  "captured_at_utc": "2026-12-01T09:12:30Z",
  "utc_offset_minutes": 480,
  "time_source": "exif",
  "offset_source": "exif_offset",
  "kind": "photo"
}
```

字段说明：

| 字段 | 必填 | 说明与严格校验 |
|---|---|---|
| `v` | 是 | schema 版本，必须为非 `bool` 整数且当前为 2 |
| `event` | 是 | `uploaded` / `adopted` / `ignored` / `forgotten` |
| `hash` | 是 | SHA-256，64 位小写十六进制 |
| `algo` | 是 | 当前只能是 `sha256` |
| `rev` | 是 | 状态版本号，非 `bool` 整数，范围 `1..1_000_000` |
| `host` | 是 | 主机 ID，`[A-Za-z0-9._-]{1,64}` 且非 `.`/`..` |
| `ts` | 是 | UTC ISO8601（带零偏移时区），≤64 字符 |
| `name` | `uploaded`/`adopted` 必填；`ignored` 可选；`forgotten` 禁止 | 规范相对 POSIX 路径：拒绝绝对路径、空段、`.`/`..`、`\`、`:`、NUL/控制字符/代理项；每段 ≤255 UTF-8 字节，总长 ≤1024 字节 |
| `size` | 否 | 非负整数（排除 `bool`）且 ≤ `2^63-1`；`0` 合法 |
| `src` | 否 | 原始文件名 basename，≤255 UTF-8 字节，拒绝分隔符、`:`、控制字符、`.`/`..` |
| `captured_local` | `uploaded`/`adopted` 必填 | 用于展示和命名的本地 naive ISO 时间；拒绝带时区的字符串 |
| `captured_at_utc` | `uploaded`/`adopted` 必填 | 归一化后的 UTC 绝对拍摄时刻 |
| `utc_offset_minutes` | `uploaded`/`adopted` 必填 | 拍摄当时相对 UTC 的分钟偏移，范围 `-720..840`；与本地和 UTC 时间必须一致 |
| `time_source` | `uploaded`/`adopted` 必填 | `exif` / `container` / `mtime` |
| `offset_source` | `uploaded`/`adopted` 必填 | `exif_offset` / `gps_clock` / `timezonefinder` / `session` / `user_rule` / `default` / `legacy_v1` |
| `kind` | 否 | `photo` 或 `video`；缺省按 `photo` 读取 |
| `note` | 否 | 备注或原因，≤512 字符且无控制字符 |

反序列化不做字符串/整数隐式转换：类型错误、缺失必填字段、越界数值和非法路径都会被拒绝。V2 事件不再保存 IANA 时区名；旧程序会拒绝 V2，新程序也明确拒绝 V1。段回放时，非严格模式跳过非法行并记录逐行 WARNING 与汇总 ERROR；严格模式遇到任意非法行或非 UTF-8 段失败。

兼容边界：SEC-01 之前写入的旧事件如果在 `name` 或 `src` 中含有冒号、反斜杠、控制字符、`..`/绝对路径或其他不符合新路径规则的字符，会被新 schema 拒绝，不在“现有合法账本”兼容范围内。普通回放会告警后跳过，严格拉取/`verify-card` 会把所在段视为非法。确有历史数据需要恢复时，应先人工审查并修正账本，或通过 `audit --hash --adopt` 为现存照片补登记，不能依赖静默接受危险路径。

### 5.3 状态只有两种

对上传决策来说，不需要区分“本机上传的”和“NAS 上本来就有的”。所有事件归并为两种状态：`processed`（已经处理过，不再上传）和 `forgotten`（用户明确要求重新处理，允许上传）。`uploaded`、`adopted`、`ignored` → `processed`；`forgotten` → `forgotten`；没有任何记录的哈希 → 未处理，允许上传。

### 5.4 rev 规则

`rev` 表示“状态版本”，不是每条事件都递增：

- 新哈希第一次写入：`rev = 1`。
- 同一状态下的多个位置事件可以共用同一个 `rev`，只增加位置。
- 状态发生变化（`processed` ↔ `forgotten`）：`rev = 当前最大 rev + 1`。
- 合并时取 `rev` 最大的事件决定状态。
- `rev` 相同但状态不同，按 `(ts, host)` 字典序决定，较晚的事件胜出。
- 位置信息独立合并：所有 `uploaded` / `adopted` 事件的 `(hash, name)` 都会进入位置表，即使该事件不是最终状态事件。
- `rev` 合法范围为 `1..1_000_000`；达到上限后显式安全失败。

这使多机时钟有偏差时，也不会因为事件到达顺序不同而把 `forgotten` 和 `uploaded` 的先后关系搞反。

### 5.5 一个哈希可以有多个位置

当前只管理一个照片根。如果同一内容在根目录下出现两次（例如平铺旧文件与月度新文件），账本仍然按哈希去重：`photos` 按哈希记录状态；`photo_locations` 记录该哈希出现过的所有 `(hash, name)`，`name` 是相对照片根目录的路径。删除其中一个文件时，`reconcile` 仍可能把该哈希标为 `present = 1`，只要另一个位置还存在。

### 5.6 EXIF 时间、时区与 GPS

账本以 `captured_local`、`utc_offset_minutes`、`captured_at_utc` 三个一致性字段描述拍摄时间，并分别用 `time_source` 和 `offset_source` 记录时间与偏移的来源。IANA 时区名只存在于配置的默认推断策略和可选 Timezone Finder 的内部计算中，不写入账本，避免时区数据库更新改变历史绝对时刻。

偏移来源优先级：显式 EXIF `OffsetTime*` → GPS UTC 时间与本地的时钟差 → 可选扩展 `nas-photosync[timezone]` 提供的 Timezone Finder → 同相机相邻会话继承 → 配置默认 `timezone`。没有 EXIF 或容器时间时使用文件 mtime，并记录 `time_source=mtime`；视频容器的 `mvhd` 是绝对 UTC，不因其他照片的时区推断而重解释。

**V1 → V2 迁移。** 项目仍处于 0.x，不保留 V1/V2 双读取层。一次性工具 `devtools/migrations/migrate_ledger_v1_to_v2.py`（不随发行包分发，只作用于本地挂载目录）读取 V1 账本根（可选 outbox），校验段边车，将 `taken_at` 原样保留为 `captured_at_utc`、`exif_time` 转为 `captured_local`，从两者之差推导偏移并把 `offset_source` 标为 `legacy_v1`。工具默认只做 dry-run，`--apply` 时保留时间戳 V1 备份并原子切换 V2 目录；本地 SQLite 缓存可直接删除重建。

**不记录 GPS 坐标。** GPS 只在推断时区时于内存中使用。账本是明文、只追加、会在 NAS、本地镜像、多台机器和备份中复制的文件；坐标一旦写入就很难真正删除。日志同样不打印精确坐标。

---

## 6. 本地 SQLite 缓存

### 6.1 定位

`cache.db` 只是可删除、可重建的缓存，不是真相来源。所有状态都能从账本恢复。

### 6.2 表结构

```sql
CREATE TABLE ledger_segments (
    path        TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    sha256      TEXT,
    fetched_at  TEXT NOT NULL
);

CREATE TABLE photos (
    hash         TEXT PRIMARY KEY,
    algo         TEXT NOT NULL DEFAULT 'sha256',
    state        TEXT NOT NULL,     -- processed | forgotten
    rev          INTEGER NOT NULL,
    last_event   TEXT NOT NULL,     -- uploaded | adopted | ignored | forgotten
    size         INTEGER,
    src_name     TEXT,
    captured_local     TEXT,
    captured_at_utc    TEXT,
    utc_offset_minutes INTEGER,
    time_source        TEXT,
    offset_source      TEXT,
    kind         TEXT,
    host         TEXT,
    event_ts     TEXT NOT NULL,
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

同版本旧缓存缺少新增列时由本地简单迁移补齐；检测到 V1 时间列（`tz` 或 `taken_at`）时丢弃旧缓存并提示从 V2 账本重建；数据库损坏时由统一 SQLite 层备份并重建。权限/属主/schema 异常时的隔离重建与不可信标记见安全基线 SEC-12。

### 6.3 热路径与 `present`

判断是否需要上传时只需要 `SELECT hash FROM photos WHERE state = 'processed'`，结果加载为 Python 集合。`present` 表示已知位置当前是否存在，不是账本状态：`1` 至少一个已知位置存在；`0` 所有已知位置都不存在；`NULL` 没有位置信息。它主要由 `reconcile` 更新；上传成功后新写入的 `uploaded` 事件会先把 `present` 置为 1。`present` 只用于报告和 `restore --missing`，不参与“是否上传”的判断。

### 6.4 缓存损坏后的处理

删除 `cache.db` 后运行 `nasphotosync rebuild`。`rebuild` 会从本地账本镜像回放，并在 NAS 可达时强制拉取远端段、扫描照片目录更新 `present`。

---

## 7. 一次插卡的完整流程

```text
1. CLI 获取本地操作锁（sync 非阻塞；udev 锁冲突按良性跳过返回 0）
2. 读取配置、解析挂载点/候选卷并本地识别相机卡（非相机卡不访问 NAS）
3. 扫描 DCIM 媒体列表；空卡直接返回 NO_PHOTOS（仍走统一出口）
4. 检查目标端主机密钥（本地后端恒通过）
5. 非 dry-run 时 flush 上次遗留的 outbox；从目标端拉取新段并应用到本地缓存
6. 预检目标照片目录可写与后端能力
7. 读取卡片稳定标识，检查克隆卡与全量哈希提醒
8. 分类 trusted/candidate（L0/L1/L2）；dry-run 在此预览并返回
9. 滚动校验抽样 trusted；发现不一致则整卡回退全量哈希
10. 暂存候选到本地缓存并内联计算 SHA-256（或直传模式在卡上计算）
11. 过滤已处理/重复内容，读取媒体时间，解析拍摄时间偏移
12. 生成确定性远程文件名，上传到 NAS 照片目录并校验
13. 为每张真正成功的照片生成 uploaded 事件
14. 写本地 outbox → 应用缓存 → 推送 NAS → 移入本地镜像
15. 统一出口关闭缓存/清单，并按 source.eject 尝试卸载（非 dry-run）
```

顺序保证：先本地识别和扫描，再访问 NAS；先拉账本，再判断新照片；先上传并校验通过，再写账本；先写本地 outbox，再推送 NAS。上传成功但事件尚未写入时崩溃，下次会重新上传同一张照片；确定性文件名、临时文件和不覆盖改名使重复上传结果幂等。`sync/watch --dry-run` 是在线只读预演，不推送 outbox、不创建远端目录、不哈希、不上传、不写清单、不卸载；完全离线预览由 `preview` 提供。

锁的行为：`sync` 使用非阻塞锁，udev 冲突良性跳过，手动冲突失败；`watch` 空闲不持锁，同步阶段非阻塞；维护/诊断命令多数阻塞等待；`ledger export`、`config`、`doctor`、`inspect`、`system` 不持锁。进程退出或崩溃时内核自动释放锁。锁文件安全打开与权限收紧见安全基线 SEC-06。

幂等性：远程文件名由“拍摄时间 + 原文件名”确定；同一毫秒内多个同名文件插入计数器；上传先写临时文件，校验后再放到最终名；只有校验通过的传输结果才生成 `uploaded` 事件；最终名已存在时不覆盖，内容一致则复用，内容不一致则使用哈希后缀候选名；账本事件按 `(rev, ts, host)` 合并，重复应用/重复推送安全。

卸载行为：统一出口在已识别相机卡且非 dry-run 时按 `source.eject` 尝试卸载，包括空卡、无新照片和成功上传；`never` 或 `--no-eject` 不卸载；Windows 不操作；卸载失败只记录 WARNING，不改变同步结果或退出码。

---

## 8. 删除、忽略、恢复

### 8.1 在 NAS 照片应用里删除废片

照片应用删除文件后，文件从目录消失；下一次 `reconcile` 把对应位置标为不存在（`present=0`），但 `photos.state` 仍然是 `processed`，下次插卡仍然跳过。不需要“删除事件”，也不需要把删除同步到其他机器；其他机器拉取账本后看到 `processed`，同样跳过。

### 8.2 reconcile 的判断

`reconcile` 只扫描文件名，不读取内容：扫描照片根得到当前相对路径集合；任意一个已知位置存在 → `present=1`；所有已知位置都不存在 → `present=0`；没有任何位置 → `present=NULL`。它只更新 `present`，不改变 `state`。

### 8.3 显式恢复与忽略

`restore <hash>` 追加 `forgotten` 事件（状态版本递增），下一次插卡允许上传；上传成功后追加 `uploaded` 事件。批量恢复 `present=0` 的照片使用 `restore --missing --yes`，必须加 `--yes` 避免误操作。`ignore <hash>` 或 `ignore --path FILE` 写入 `ignored` 事件，状态为 `processed`，以后不再上传；带 `--path` 时会在本地计算 SHA-256，并把文件名写入事件的 `name` 字段，但被忽略的照片不会成为已知位置。

| 操作 | 是否改变状态 | 是否允许重传 | 典型用途 |
|---|---|---|---|
| 在 NAS 照片应用删除文件 | 否 | 否 | 删除废片 |
| `ignore` | 改为 `processed` | 否 | 明确不想上传 |
| `restore` | 改为 `forgotten` | 是 | 删除后想重新上传 |

用户命令、参数与退出码见 [`../../user/commands.md`](../../user/commands.md) 和 [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md)。

---

## 9. 重建、对账与审计

### 9.1 三种操作的成本

| 操作 | 做什么 | 成本 | 是否改变 state |
|---|---|---|---|
| `rebuild` | 清空本地缓存，回放本地账本镜像 | 秒级 | 否 |
| `reconcile` | 扫 NAS 目录，更新 `present` | 只读目录，秒级 | 否 |
| `audit --hash` | 校验远端照片 SHA-256 | local/SFTP 在目标端计算；WebDAV 流式下载，取决于带宽 | 否；`--adopt` 会追加事件 |

### 9.2 rebuild

`rebuild` 清空本地缓存表，扫描本地镜像下所有 `*.jsonl`，回放事件重建缓存；如果 NAS 可达，强制拉取远端段并扫描照片目录更新 `present`。它不改变账本状态，只是从账本重建本地视图。本地镜像不完整时，可先运行 `ledger pull --force`。

### 9.3 reconcile

`reconcile` 从 NAS 拉取账本，列出照片根下的相对路径，与位置表比对，更新 `present` 并报告 present/missing 数量。不读文件内容，不做哈希，适合每天定时运行。

### 9.4 audit

快速审计 `audit` 拉取账本、列出段、显示缓存状态；坏行在回放时跳过并告警，坏段会因边车校验失败而跳过；它不读取照片内容。全量审计 `audit --hash` 校验远端照片 SHA-256：local/SFTP 在目标端计算，避免把照片拉回 PC；WebDAV 无服务端哈希，会流式下载到客户端计算。检查结果：已知位置文件缺失 → `missing`；已知位置存在但哈希不同 → `content changed`；NAS 上存在但账本没有 → `unknown`；账本有、NAS 全部位置都没有 → 内容已删除（正常，仍然跳过）。全量审计支持媒体/时间/大小过滤，不改变状态，也不更新 `present`。

### 9.5 adopt

`audit --hash --adopt` 在发现 `unknown` 文件后，只为审计判定为未登记且通过过滤条件的相对路径生成 `adopted` 事件，把未登记文件补入账本；已登记路径不会重复追加事件。这个操作会追加事件，不会删除或改写已有事件。local/SFTP 复用审计阶段已计算的哈希，只对未知路径解析元数据并生成事件；local 以 argv 列表调用本机 `exiftool`，SFTP 通过远端 shell 调用 `exiftool`。WebDAV 无远端 shell 时合并为单次流式扫描：每个候选文件只下载一次，所有文件计算 SHA-256，仅账本未知路径额外解析元数据并生成 adopted 事件。`ledger import --from-nas` 仍执行照片根全量重建，与 `audit --hash --adopt` 的仅未知路径语义不同。认证/权限/网络错误中止且不写事件；单独消失的 404 文件跳过并记录日志；本地临时文件逐个删除。

### 9.6 账本丢失后的恢复边界

`ledger import --from-nas` 可以从 NAS 现存照片重建账本：扫描照片根、计算 SHA-256、读取媒体时间、生成 `adopted` 事件、推送新段、更新本地缓存。但它无法恢复已经删除的照片记录。因此账本在 NAS 和本地各保留一份，互为副本；照片数据集的 ZFS 快照、异地备份等由 NAS 系统管理，不在 NAS PhotoSync 范围。如果 NAS 和本地镜像同时丢失，只能重建“现存照片”的账本，已删除照片可能被重新上传。这是本方案唯一的硬边界。

---

## 10. 单照片根与多机扩展

当前只管理一个照片根：`destination.photos_root` 固定为唯一上传目标；不引入多根配置；账本事件只记录相对照片根的 `name`，不记录 `root`。如果未来确实需要多个照片库，再在后续 schema 版本中引入 `root` 字段。

多机格式和目录结构已经预留：每台机器有稳定 `host_id`，只写自己的 `ledger/<host_id>/`；启动时拉取所有主机段并合并到本地缓存；上传使用确定性文件名、临时文件和不覆盖改名；`rev` 按状态版本合并，多机并发修改同一哈希时按 `(rev, ts, host)` 确定性合并。同一张物理卡不会同时插入两台机器；典型部署是每次只把一张卡插入其中一台机器，前一跳账本同步到 NAS 后，后一跳会直接跳过已处理内容。多台机器同时同步不同卡，或同一张卡在前一跳账本段尚未推送时换机，可能重复传输相同内容并产生重复事件，但不会产生两条不同状态；配置一致时相同内容会复用已有最终文件。如果两台机器的默认时区或目录布局等配置不同，同一张照片可能生成不同文件名，产生两份内容相同的文件；多机部署应统一这类配置。

`claim` 原子占位目前尚未实现，属于后续可选增强，只用于减少多机并发时的重复工作，不是数据正确性的前提。

---

## 11. CLI、配置与运维边界

用户命令、参数和退出码以 [`../../user/commands.md`](../../user/commands.md)、[`../../user/daily-use.md`](../../user/daily-use.md) 和 [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md) 为准。与账本语义直接相关的配置字段：`destination.photos_root`、`photos.layout`、`destination.ledger_root`、`state.ledger_dir` / `state.outbox_dir`、`ledger.host_id`、`ledger.verify_segments`、`ledger.segment_max_events`、`state.database`、`audit.nice` / `audit.ionice_class`。完整字段、默认值和迁移映射见 [`../../user/configuration.md`](../../user/configuration.md)；实现侧加载、合并、派生与校验见 [`../development.md`](../development.md)。

安全约定：SSH 主机密钥校验与批处理模式必须保持启用，显式关闭会被拒绝；`host_id` 与远端列表路径严格校验；本地数据目录私有权限；账本不记录 GPS，日志不打印坐标；账本目录放在照片应用管理目录之外。完整安全基线见 [`../security-hardening.md`](../security-hardening.md)。

定时维护放在运行 NAS PhotoSync 的机器上，NAS 不需要 cron 或 Python。默认 timer：每日 `reconcile`，每周 `audit --hash`；使用 `Persistent=true` 与随机延迟，错过时间后补跑并避免与其他任务同时启动。定时任务和插卡同步共用本地操作锁：同步遇到其他任务时快速失败，维护任务等待同步结束，避免与上传争抢 I/O。安装、卸载、查看日志和手动触发见用户账本恢复文档。

---

## 12. 失败模式与保证

| 故障点 | 结果 |
|---|---|
| 上传前崩溃 | 没有事件，下次重新上传 |
| 上传成功、写事件前崩溃 | 下次重新上传同一文件；最终名已存在且内容一致时复用，不覆盖 |
| 上传后校验失败 | 不改名、不写事件；下次重试，已有目标文件不受影响 |
| 写 outbox 后、推送 NAS 前崩溃 | outbox 保留，下次启动先 flush |
| 推送成功、移入本地镜像前崩溃 | 下次从 NAS 拉到该段，重复应用事件是幂等的 |
| NAS 暂时不可达 | 同步在拉账本阶段失败，不上传，播放失败提示音 |
| 某个段损坏 | 严格模式报错并判定不完整；普通模式记录 ERROR/汇总并跳过该段，不会静默消费 |
| outbox 段截断或含非法事件 | 严格整段解析失败，段保留在 outbox，不应用、不推送、不移出，也不覆盖远端同名段 |
| 本地镜像摘要/边车不一致 | 跳过该段并记录 ERROR；`pull` 尝试从远端重新下载校验，`rebuild` 不把坏段写入缓存 |
| 本地镜像缺少摘要与边车（旧版本） | 记录告警后兼容回放，随后补记摘要与本地边车 |
| 本地缓存损坏 | 删除 `cache.db`，运行 `rebuild` |
| 本地镜像损坏 | 运行 `ledger pull --force` 从 NAS 重新拉取 |
| NAS 和本地镜像同时丢失 | 只能 `ledger import --from-nas` 重建现存照片，已删除记录丢失 |
| 照片应用改名文件 | `reconcile` 报告 missing；`audit --hash` 可按内容识别并通过 `--adopt` 补登记新名字 |
| 两台机器并发同步不同卡，或同一张卡在账本未同步时换机 | 最终文件原子不覆盖，临时文件按 `host_id` + `run_id` 隔离；可能重复传输并产生重复事件，但不会损坏或覆盖已有文件 |

---

## 13. 关键设计决策摘要

- 使用 SHA-256：内容身份需要长期稳定，比 MD5 更适合去重和完整性校验。
- 账本放 NAS、只追加：NAS 是跨机器共享点；只追加避免并发改写历史。
- 本地 SQLite 只做缓存：数据库可删除重建，降低损坏和迁移成本。
- 删除照片不删除事件：“处理过”是历史事实，删除文件不应触发重传。
- 恢复必须显式执行：避免误删或临时不可见导致自动重传。
- 单照片根：当前范围简单明确；多根留给后续 schema 版本。
- 账本不记录 GPS：账本会被复制和长期保存，坐标泄露风险高。
- 同步快速失败、维护任务等待：避免 udev 任务堆积，同时保证审计不与上传抢 I/O。
- 上传使用临时文件 + 不覆盖改名：中断不会留下半个目标文件，重复执行幂等且不覆盖已有内容。
- 照片字节只做单向同步：反向同步交给专用工具，避免职责膨胀。
- 不引入账本哈希链/签名/HMAC：保持 V2 段与多主机写入设计；同目录边车无法防御拥有账本写权限的攻击者，威胁边界明确文档化。
- outbox 原子写 + 推送前严格整段校验：避免崩溃留下截断段，避免坏段被静默消费或覆盖远端已有事件。
- 严格拉取忽略 `verify_segments: false`：核验路径不能因误配置跳过完整性校验。
- 每主机只写自己的 `ledger/<host_id>/`：多主机共享账本时至少隔离本机写入目标；互不信任主机应由 NAS ACL 进一步隔离。

---

## 14. 测试与验收入口

自动化测试覆盖事件序列化与严格 schema、状态机、rev 合并、多位置、坏行/坏段、outbox 原子性与严格消费、边车校验、本地镜像回放、缓存损坏重建、删除后不重传、restore/ignore/audit/rebuild、锁行为与端到端模拟 NAS 流程；测试分层与门禁见 [`../testing.md`](../testing.md)。本文不维护测试文件清单、测试数量或历史部署基线。

真实 SD 卡与 NAS 隔离目录上的账本上传、删除后不重传、恢复、忽略、审计、导入/导出、重建与锁行为已验证；详细实机步骤与结果见 [`../test-plans/`](../test-plans/README.md) 和对应设计文档。尚未完成的硬件/环境缺口见 [`../roadmap.md`](../roadmap.md)。
