# verify-card 只读卡片备份核验设计

> 文档类型：功能设计
> 状态：已实现并实机验收（2026-12-15）
> 最后更新：2026-12-20
> 读者：维护者、贡献者、准备格式化相机卡的用户
>
> 相关文档：
> [`../roadmap.md`](../roadmap.md)（优先级）、
> [`../architecture.md`](../architecture.md)（分层与依赖）、
> [`ledger-design.md`](ledger-design.md)（账本状态与位置语义）、
> [`fast-skip-design.md`](fast-skip-design.md)（本地清单与可信等级）、
> [`card-detection-design.md`](card-detection-design.md)（卡片识别）、
> [`media-support.md`](media-support.md)（支持的媒体范围）、
> [`upload-safety-design.md`](upload-safety-design.md)（上传与校验）、
> [`../../user/commands.md`](../../user/commands.md)（现有命令与退出码）、
> [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md)
> （用户侧账本语义）

---

## 1. 背景与问题

用户拍完照片后，最常见的操作是：插卡 → 同步 → 在相机里格式化。当前
文档给出的建议是“格式化前运行一次 `nasphotosync sync --full-hash`”
（见 [`../../user/daily-use.md`](../../user/daily-use.md)）。这条建议
能补传缺失文件，但不能回答用户真正关心的问题：

> **这张卡上的每一个文件，是否都已经安全地存在于 NAS 上？**

现有命令各自只覆盖了一部分：

| 命令 | 覆盖范围 | 不能回答的问题 |
|---|---|---|
| `inspect` | 只读识别卡片，不访问 NAS、不读账本 | 照片是否已上传 |
| `sync --full-hash` | 读取卡、计算哈希、上传缺失文件 | 是否存在被跳过、被忽略、已从 NAS 删除的文件 |
| `reconcile` | 扫描 NAS 目录，更新 `present` | 卡上有没有未上传的文件 |
| `audit --hash` | 校验远端文件哈希（SFTP/本地在目标端计算，WebDAV 流式下载计算），检查缺失/变化/未登记 | 卡当前内容是否与账本一致 |
| `restore` / `ignore` | 显式恢复或忽略某个哈希 | 整张卡是否可以格式化 |

因此需要一个**只读、逐文件、给出明确结论**的命令：`verify-card`。

它不做同步、不写账本、不写卡、不格式化，只回答“根据账本和 NAS 现状，
这张卡是否已经安全备份”。

---

## 2. 目标与非目标

### 2.1 目标

| 编号 | 需求 |
|---|---|
| FR-1 | 只读：不写入、不删除、不改名、不格式化源卡；不追加或改写账本事件 |
| FR-2 | 逐文件核验卡上每个受支持媒体文件，而不是只给账本总数 |
| FR-3 | 默认使用本次现场计算的完整 SHA-256，给出可证明的 `safe` 结论 |
| FR-4 | 提供 `--quick` 快速模式，利用已有清单给出 `likely_safe`，不谎报 `safe` |
| FR-5 | 提供 `--offline`，在 NAS 不可达时基于本地缓存给出有限结论 |
| FR-6 | 在线模式下确认账本位置在 NAS 上真实存在，并校验远端大小 |
| FR-7 | 识别侧车文件、DCIM 外的受支持媒体、被配置排除的视频，避免“静默安全” |
| FR-8 | 输出稳定的人类可读报告和 `--json` 机器可读结果 |
| FR-9 | 人类文案中英双语；JSON 字段、状态、退出码永不翻译 |
| FR-10 | 读取失败、卡中途变化、NAS 不可达时明确报告“不完整”，不猜测 |
| FR-11 | 退出码可脚本化：只有 `safe` 返回 0 |
| FR-12 | 不卸载、不格式化、不擦卡；不提供 `--format` 之类危险选项 |
| FR-13 | 不运行 `reconcile`，不把核验结果写回 `present`、清单验证时间或账本；拉取账本时的缓存回放除外 |
| FR-14 | 不指定路径时只处理“唯一一张相机卡”；多张卡时报错要求显式指定 |
| FR-15 | 视频核验不受 `media.include_videos` 影响，避免配置关闭后误报安全 |
| FR-16 | 被 `ignore` 的文件默认不阻止 `safe`；需要更严格结论时可加 `--strict-ignored` |

### 2.2 非目标

- 不格式化、不擦除、不卸载、不删除卡上文件；
- 不自动上传、不自动修复、不自动 `restore` / `ignore` / `adopt`；
- 不核验侧车文件（XML/THM/LRV/SRT 等）是否备份，只统计并提示；
- 不核验专业视频目录（Sony `PRIVATE/M4ROOT`、AVCHD、`MP_ROOT`）的备份，
  只把它们作为“超出同步范围”报告；
- 默认不重新计算 NAS 端文件哈希（`audit --hash` 已负责），只校验路径存在
  与大小；
- 不做多卡队列、不做 GUI、不做 PTP/MTP；
- 不承诺在“人为保留路径、大小、mtime 全部一致”的对抗场景下绝对正确；
  这种场景只能靠本次完整哈希或未来的更强内容指纹。

---

## 3. 核心定义：什么叫“已安全备份”

### 3.1 单个文件

对卡上的一个受支持媒体文件 `f`，只有同时满足以下条件，才记为
`backed_up`：

```text
1. f 的内容 SHA-256 为 H；
2. 账本中存在 H 的记录，且该记录状态可用；
3. 该记录至少有一个已知位置 L（相对 destination.photos_root 的路径）；
4. 在线模式下，NAS 上确实存在 L；
5. 账本记录了 size 时，NAS 上 L 的大小与账本 size 一致。
```

“状态可用”的精确规则：

| 账本记录 | 判定 |
|---|---|
| 无记录 | `not_uploaded`：从未上传/采纳 |
| `state=forgotten` | `forgotten`：用户显式要求重新处理，不能视为安全 |
| `state=processed`，有位置且位置存在、大小一致 | `backed_up` |
| `state=processed`，有位置但位置不存在 | `missing_on_nas` |
| `state=processed`，有位置但远端大小不一致 | `remote_size_mismatch` |
| `state=processed`，无位置，`last_event=ignored` | `ignored` |
| `state=processed`，无位置，其他情况 | `missing_on_nas`（账本异常） |

说明：

- `ignored` 在账本中也是 `processed`，但只有带 `name` 的 `uploaded` /
  `adopted` 会进入位置表；因此“被忽略且从未上传”的文件没有位置。
- 如果文件先上传、后被 `ignore`，位置仍然存在；此时内容确实在 NAS 上，
  按 `backed_up` 处理，`ignore` 不额外阻止。
- 如果文件被 `forgotten`，即使旧位置仍在 NAS 上，也不按安全处理：这是
  用户显式表达“不要把它当成已处理”的信号。
- 内容相同的多个卡文件共享同一个哈希；每一个文件都单独报告，任一文件
  命中同一份已备份内容都算该文件 `backed_up`。

### 3.2 整张卡

整张卡只有在以下条件同时满足时才返回 `safe`：

```text
1. 本次运行使用 full 模式（现场完整 SHA-256）；
2. 在线模式，账本严格拉取成功，NAS 目录列举成功；
3. 同步范围内所有受支持媒体文件都是 backed_up；
4. 没有 out_of_scope 的受支持媒体文件；
5. 没有 unreadable / changed_during_scan / unknown 文件；
6. 卡片身份在核验前后一致，卡仍在挂载点；
7. 没有未推送的 outbox 事件（账本可能不完整）。
```

`safe` 的范围是：

> **同步范围内的受支持媒体文件**已经按账本记录存在于 NAS 上。

它明确不覆盖：

- 侧车文件（XML/THM/LRV/SRT 等，本工具默认不复制）；
- 本工具不支持的格式（例如专业视频、手机格式）；
- `DCIM` 之外的受支持媒体（会单独报告为 `out_of_scope`，并阻止 `safe`）；
- NAS 端文件是否逐字节完好（默认只查存在与大小；需要时用
  `audit --hash`）。

### 3.3 同步范围

“同步范围”沿用同步扫描器的语义：

- 如果卡根存在 `DCIM`，扫描 `DCIM` 子树，最大深度沿用扫描器配置；
- 扫描器会跳过系统目录、回收站、符号链接和空文件；
- 视频和照片都视为媒体；`media.include_videos: false` 只影响同步，不影响
  `verify-card` 的识别范围。

“超出同步范围”指：卡上存在受支持的媒体扩展名，但不在上述扫描范围内。
典型例子：

- `PRIVATE/M4ROOT/CLIP/*.MP4`（Sony XAVC）；
- `PRIVATE/AVCHD/BDMV/STREAM/*.MTS`；
- `MP_ROOT/...`；
- `DCIM` 下超过扫描深度的文件；
- 卡根或其它目录中的 JPG/RAW/HEIF/MP4。

这些文件不会被 `sync` 上传，因此只要存在，就不能给出 `safe`。报告会列出
路径和数量，用户可以自行复制或移入同步范围后再核验。即使某个超范围文件的
内容恰好与账本中的哈希相同，本工具也不为它背书：它没有经过同步路径，位置、
命名和元数据语义都不在保证范围内。

### 3.4 信任边界与被攻陷 NAS

`verify-card` 的 `safe` 是与**受信任的 NAS 账本和 NAS 目录状态**一致性的
检查，不是独立于 NAS 的密码学备份证明：

- 必须区分两种确认强度：
  - **远端大小确认**（当前在线 `verify-card` 实际执行）：只确认 NAS 上位置
    存在、远端大小等于账本记录；对应稳定警告 `remote_content_not_hashed`
    与 JSON `remote.content_hashed: false`；
  - **内容哈希确认**（当前 `verify-card` 不执行）：在目标端重新计算并比对
    NAS 文件内容 SHA-256；需要时使用 `audit --hash`（local/SFTP 在目标端
    计算，WebDAV 流式下载全部内容）。在线 `verify-card` 与 `--quick` 都
    **不会下载全部 NAS 内容做内容哈希校验**；
- 在线模式只拉取并校验账本段（`.sha256` 边车）以及确认 NAS 上位置存在、
  大小匹配；它**不会**重新计算 NAS 端文件内容哈希；
- 被攻陷的 NAS（或拥有账本/照片目录写权限的攻击者）可以同时伪造符合
  schema 的账本事件、`.sha256` 边车和同大小照片文件，从而仍让
  `verify-card` 给出 `safe`；因此**被攻陷的 NAS 不提供可信备份证明**；
- 本地账本镜像与 SQLite 缓存同样不是对抗本机恶意写入者的证明，只用于
  发现损坏/截断和加速；
- 在线结果会带稳定警告 `remote_content_not_hashed`，人类可读输出也明确
  提示“NAS 侧只确认文件存在与大小（远端大小确认），未重新计算 NAS 端文件
  内容哈希（未做内容哈希确认）；被攻陷的 NAS 可同时伪造账本与文件”；
- 如果 NAS 可信但希望额外确认内容一致性，可使用现有 `audit --hash`
  （local/SFTP 在目标端计算，WebDAV 流式下载）；它同样不能防御被攻陷的
  NAS，只能是额外的一致性检查。当前未给 `verify-card` 增加远端内容全量
  哈希开关：代价与 `audit --hash` 相同（WebDAV 需下载全部照片），且不能
  提升“被攻陷 NAS”场景的可信度，后续如有可信硬件/远端哈希需求再评估。

---

## 4. 核验模式与可信等级

### 4.1 模式对照

| 模式 | 卡内容读取 | NAS 访问 | 最高结论 | 适用场景 |
|---|---|---|---|---|
| `full`（默认） | 每个同步范围文件完整读取一次，现场算 SHA-256；卡片识别另读少量样本头部 | 拉账本 + 列目录 + 查大小 | `safe` | 格式化前、最终确认 |
| `quick`（`--quick`） | 逐文件只 `stat`，不读内容；卡片识别另读少量样本头部 | 拉账本 + 列目录 + 查大小 | `likely_safe` | 大卡快速自查 |
| `offline`（`--offline`） | 取决于是否同时 `--quick` | 不访问 NAS，只用本地账本缓存 | `likely_safe` | NAS 不可达、离线排查 |
| `quick + offline` | 逐文件只 `stat` | 不访问 NAS | `likely_safe` | 最快速的自查 |

### 4.2 为什么默认 full

“是否可以格式化”是一个**错误方向极不对称**的问题：

- 误报“不安全”：最多多同步一次，成本低；
- 误报“安全”：用户格式化后数据丢失，不可恢复。

快速跳过（L0/L1）是为“日常同步”设计的，它接受极低的元数据误判概率；
但格式化前的最终确认不应该复用这个概率。因此：

- 默认 `full`：现场完整哈希，`safe` 才返回 0；
- `--quick` 明确降低保证等级，最高只返回 `likely_safe`，退出码仍为 1；
- 用户如果坚持快速模式，报告会明确写“这不是最终确认”。

### 4.3 quick 模式的可信来源

`quick` 只信任**曾经完整哈希过、且当前元数据未变化**的清单条目：

```text
card_id 可靠
∧ 本地账本缓存（cache.db/WAL/SHM 与父目录）权限、属主正常且不是符号链接
∧ 清单数据库/边车/父目录权限、属主正常且不是符号链接
∧ 清单卡片记录存在且已初始化
∧ 当前相对路径在清单中有条目
∧ entry.size == 当前 size
∧ entry.mtime_ns == 当前 mtime_ns
∧ entry.content_hash 非空
∧ entry.verified_ts 存在、可解析为 ISO 时间
∧ fast_skip.verified_ttl_days == 0 或 verified_ts 未超过时间窗口
```

`verified_ts` 是清单中“该内容哈希在某个时刻被完整 SHA-256 确认过”的
标记；L1 元数据推断产生的条目没有该标记，因此 `quick` 不会信任 L1。
如果清单、WAL/SHM 边车或父目录的权限/属主异常（例如历史遗留 `0644`/
`0755`、属主不匹配或符号链接），或检测到 trigger/view/未知 schema 对象，
本次 `quick` 拒绝信任清单，整体记为 `unverified`/`incomplete` 并带稳定警告
`manifest_permissions_untrusted`；可恢复异常会隔离重建为全新空清单并作废
伪造 card/entry 条目，当前实例不再写入可信状态，重开也不会恢复伪造的
`verified_ts`/hash 条目。若本地账本缓存（`cache.db`/WAL/SHM）权限或属主异常、
schema 非受控，或存在持久化不可信标记，则给出
`ledger_cache_permissions_untrusted` 并把所有文件记为未验证，避免使用可能
被篡改的 `processed`/位置缓存；`verify-card` 本身不会改写清单业务字段。
缓存打开时会删除旧数据库与 WAL/SHM 重建受控 schema 并持久化不可信标记，
只有在线 full 模式的严格拉取成功并复核 schema 后才清除标记（或后续 sync
严格重建成功）；`--quick` 与 `--offline` 不会恢复该信任标记。

任何一条不满足，该文件记为 `unverified`，整体至少是 `incomplete`；不会
自动退回哈希，也不会猜测。需要最终结论时重新运行默认的 `full`。
同大小、同 mtime 的替换仍可能骗过 `quick`（它只做 `stat` 与清单比对），
这是 `quick` 只给出 `likely_safe` 的原因之一。

`quick` 使用的清单由 `sync` 写入；`verify-card` 本身不更新清单，因此刚运行
完 `full` 不会自动让下一次 `quick` 变成已验证。这是保持只读的代价，报告中
会明确说明。

### 4.4 offline 模式

`--offline` 不拉取 NAS 账本、不列 NAS 目录，只使用本地账本缓存：

- `present = 1`：视为已知存在，但只能给 `likely_safe`；
- `present = 0`：`missing_on_nas`，`not_safe`；
- `present = NULL`：`presence_unknown`，`incomplete`；
- 无法校验远端大小，报告会提示未做大小核验；
- 本地缓存为空或过旧时，结论最多是 `incomplete`。

---

## 5. 逐文件状态与整体结论

### 5.1 逐文件状态

| 状态 | 含义 | 阻止 `safe` | 整体影响 |
|---|---|---:|---|
| `backed_up` | 内容已在账本且 NAS 上有位置 | 否 | — |
| `not_uploaded` | 内容哈希不在账本 | 是 | `not_safe` |
| `forgotten` | 账本状态为 `forgotten` | 是 | `not_safe` |
| `ignored` | 账本 `last_event=ignored` 且无位置 | 否（`--strict-ignored` 时是） | 默认仅计数；严格模式 `not_safe` |
| `missing_on_nas` | 账本有位置，但 NAS 上不存在 | 是 | `not_safe` |
| `remote_size_mismatch` | NAS 文件存在，但大小与账本不符 | 是 | `not_safe` |
| `out_of_scope` | 受支持媒体在同步范围之外 | 是 | `not_safe` |
| `empty` | 受支持扩展名但大小为 0 | 否 | 仅警告 |
| `unreadable` | 打开/读取/哈希失败 | 否 | `incomplete` |
| `changed_during_scan` | 哈希期间 size 或 mtime 变化 | 否 | `incomplete` |
| `unverified` | quick 模式下清单不足/元数据变化 | 否 | `incomplete` |
| `presence_unknown` | offline 且 `present=NULL` | 否 | `incomplete` |
| `unknown` | 无法归类 | 否 | `incomplete` |

判定优先级（从高到低）：

```text
unreadable / changed_during_scan
  → out_of_scope
  → empty
  → 账本判定（forgotten / backed_up / size_mismatch / ignored / missing）
  → unverified / presence_unknown / unknown
```

`empty` 不阻止 `safe`，因为空文件没有可丢失的内容；但会在报告中计数，
避免卡片异常被完全忽略。

### 5.2 整体结论

| 结论 | 条件 | 退出码 |
|---|---|---:|
| `safe` | full + 在线 + 所有文件 `backed_up` + 无阻止项 | 0 |
| `likely_safe` | quick 或 offline，且无 `not_safe`、无 `incomplete` 项 | 1 |
| `not_safe` | 存在任何已确认未备份/不一致/超范围文件 | 1 |
| `incomplete` | 存在无法判定的文件、NAS 不可达、账本不完整、源卡变化、outbox 未推送 | 1 |
| `error` | 无法开始核验：配置、路径、多卡歧义、非相机卡、后端不支持（smb/ftp） | 2（用法）/ 1（非相机卡） |

`error` 只表示“还没能开始有效核验”；一旦已经开始逐文件判定，NAS 不可达、
账本段不完整、文件读不到都归入 `incomplete`，避免把环境故障和文件缺失混为
一谈。

优先级：

```text
error > not_safe > incomplete > likely_safe > safe
```

也就是说，只要存在一个已确认缺失的文件，即使还有无法读取的文件，也报告
`not_safe`，因为结论已经明确：不能格式化。

### 5.3 `ignored` 策略

`ignore` 是用户显式“不要上传”的动作，默认视为用户已经接受该文件没有
NAS 副本，因此不阻止 `safe`：

- 只在 `ignored` 且确实无位置时生效；如果该哈希有已存在的位置，本来就
  按 `backed_up` 处理；
- `forgotten` 不受此策略影响，永远阻止 `safe`；
- 报告仍会显示 ignored 数量，`issues` 中保留对应条目；
- JSON 标记 `strict_ignored: false`，人类可读输出会提示有 ignored 文件。

如果用户希望“所有文件都必须有 NAS 副本，包括显式 ignored 的废片”，可以
加 `--strict-ignored`：此时 `ignored` 按 `not_safe` 处理。这是更严格的
可选模式，不是默认行为。

### 5.4 视频配置

`verify-card` 始终扫描视频，不受 `media.include_videos` 影响。原因是：

- 用户要格式化的是整张卡，不是“当前配置愿意同步的那部分”；
- 如果配置关闭了视频，视频不会被上传，核验时应显示为 `not_uploaded`，
  而不是静默从统计中消失。

报告会附带警告 `videos_disabled_by_config`，提示用户要么开启视频同步，
要么显式接受视频不备份。

### 5.5 侧车与不支持格式

侧车文件（XML/THM/LRV/SRT/XMP 等）默认不复制，`verify-card` 只统计数量
和扩展名，并在报告中写明：

> 侧车文件不在本工具的备份范围内；如果需要保留，请自行复制。

侧车存在**不阻止** `safe`，因为这是项目既定的同步契约。若未来用户需要
“侧车也安全才算安全”，再增加 `--strict-sidecars`，不在本版实现。

未知扩展名（既不是媒体也不是已知侧车）只记录数量，不参与结论；它们不是
本工具的职责。

---

## 6. 命令与参数

### 6.1 语法

```bash
nasphotosync verify-card [PATH] [OPTIONS]
```

示例：

```bash
# 自动识别唯一一张相机卡
nasphotosync verify-card

# 指定挂载点
nasphotosync verify-card /run/media/user/3465-6432

# Windows 盘符
nasphotosync verify-card E:\

# 大卡快速自查（最多 likely_safe）
nasphotosync verify-card --quick

# NAS 不可达时用本地缓存
nasphotosync verify-card --offline

# 严格模式：把显式 ignored 的文件也视为未备份
nasphotosync verify-card --strict-ignored

# 机器可读
nasphotosync verify-card --json
```

### 6.2 参数

| 参数 | 说明 |
|---|---|
| `PATH` | 挂载点或盘符；省略时枚举候选卷并要求恰好一张相机卡 |
| `--quick` | 不读文件内容，只用清单中已完整校验的条目；最高 `likely_safe` |
| `--offline` | 不访问 NAS，只用本地账本缓存；最高 `likely_safe` |
| `--strict-ignored` | 把 `ignored` 且无位置的文件视为未备份，阻止 `safe` |
| `--json` | stdout 只输出一个 JSON 对象；日志仍写 stderr |
| `--verbose` | 人类可读输出列出更多条目；不改变 JSON 结构 |

不提供：

- `--format` / `--erase` / `--eject`：本命令永远不写卡、不卸载；
- `--fix` / `--upload` / `--adopt`：修复动作由 `sync`、`restore`、
  `audit --adopt` 等命令负责；
- `--full-hash`：默认就是完整哈希，无需重复开关。

### 6.3 路径解析与多卡

1. 提供 `PATH`：必须存在且是目录；否则退出码 2。
2. 未提供 `PATH`：
   - 枚举候选挂载点；
   - 用 `balanced` 策略识别相机卡（视频始终参与识别）；
   - 0 张：输出“未找到相机卡”，退出码 1；
   - 1 张：使用它；
   - 多张：列出候选，要求显式指定，退出码 2。
3. 识别为相机卡但目录不可读：退出码 1 / `error`。

### 6.4 锁

与 `audit`、`reconcile` 一致，使用本地操作锁并阻塞等待：

```text
@_locked(blocking=True)
```

原因：

- 避免和正在进行的同步同时读取卡、同时改清单/账本缓存；
- `verify-card` 是用户主动命令，等待比并发读取更安全；
- 锁只在本机生效，跨主机并发仍按现有设计处理；
- full 模式可能持续几十分钟，期间插入的新卡会等待；建议在两次拍摄之间运行。

---

## 7. 详细流程

### 7.1 总览

```text
加载配置、初始化日志、获取操作锁
  → 解析挂载点 / 识别相机卡 / 读取卡片身份
  → 在线：严格拉取账本；offline：跳过
  → 扫描同步范围媒体 + 全卡范围外媒体/侧车
  → full：逐文件完整 SHA-256
    quick：读清单中已验证条目，不读内容
  → 逐文件对照账本状态
  → 在线：列 NAS 照片目录，确认位置存在与大小
  → 复核卡片身份 / 挂载点
  → 汇总判定、输出报告、返回退出码
```

### 7.2 步骤细节

#### 步骤 1：准备

- `get_config(args)`、`setup_logging(config)`；
- 识别卡片：
  - `inspect_card(mount, policy="balanced", include_videos=True)`；
  - 非相机卡 → `error`，退出码 1；
  - `identify_card(mount)` 获取 `card_id` / `reliable` / `total_bytes`；
- 记录挂载点、卡片身份、开始时间。

#### 步骤 2：拉取账本（在线）

- 使用严格拉取（调用参数 `read_only=True` 仅表示不创建远端账本目录；严格拉取
  仍会重新下载段并更新本地镜像与缓存，因此打开缓存时若发现权限异常/不可信
  标记会先隔离并清空，只有严格拉取成功后才恢复信任）：
  - 不创建远端账本目录；
  - 远端账本根不存在时：
    - 本地镜像也为空 → 按“空账本”处理，所有文件得到 `not_uploaded`；
    - 本地镜像已有段 → 说明 NAS 账本可能被删除，报告
      `incomplete` / `ledger_missing_on_nas`，不据本地镜像给出 `safe`；
  - 任一已有远端段读取或校验失败 → `incomplete` / `ledger_incomplete`，
    不继续给出 `safe`；
  - 严格模式还应确认本地镜像中的段与已记录的 `.sha256` 一致；不一致时
    重新下载，仍失败则 `incomplete`；
  - 严格模式始终强制校验边车：`ledger.verify_segments: false` 会被忽略并
    记录告警，边车缺失或损坏时按 `incomplete` 处理，不静默跳过；
  - 使用已实现的 `LedgerClient.pull(strict=True, read_only=True)` 完成严格拉取
    与完整性检查（`read_only=True` 不创建远端目录，但会写本地镜像/缓存）。
- 拉取失败、主机密钥缺失、NAS 不可达：
  - `--offline` 未指定 → `incomplete`，退出码 1；
  - `--offline` 指定 → 跳过，使用本地缓存，最高 `likely_safe`。
- 检查 outbox：
  - `outbox/<host_id>/*.jsonl` 非空 → 警告 `outbox_pending`；
  - 整体至少 `incomplete`，因为远端账本可能缺少本地事件；
  - 不自动推送（保持只读；用户可运行 `status` 或 `ledger pull`）。

#### 步骤 3：扫描卡片

需要两个范围：

1. **同步范围**：复用 `PhotoScanner.scan_directory(mount)` 的结果，保证
   与 `sync` 的扩展名、大小写、系统目录跳过、深度规则一致。
2. **全卡范围**：遍历整张卡，找出受支持媒体、侧车、未知扩展名；排除
   已在同步范围中的路径，剩余即为 `out_of_scope`。

复用已实现的 `PhotoScanner.scan_card(mount)`，返回：

```python
@dataclass
class CardScan:
    photos: list[PhotoFile]  # 同步范围
    out_of_scope: list[PhotoFile]  # 同步范围外的受支持媒体
    sidecars: Counter[str]  # 扩展名 -> 数量
    unknown_extensions: Counter[str]  # 未知/不支持扩展名 -> 数量（不含已知辅助文件）
    empty_media: list[PhotoFile]  # 0 字节媒体
    skipped_videos: int = 0  # 因 include_videos 关闭而跳过的视频数量
```

实现要点：

- 始终 `include_videos=True`；
- 不读 EXIF、不读内容，只 `stat`；
- 不跟随符号链接；
- 全卡遍历不限制深度，但跳过 `System Volume Information`、`$RECYCLE.BIN`
  等系统目录；
- 同步范围与全卡范围的路径统一转换为相对卡根的 POSIX 路径，Windows 下
  按现有规则小写，用于去重和输出。

#### 步骤 4：计算内容身份

**full 模式**：

- 对同步范围内每个文件：
  - `stat` 记录 `size` 与 `mtime_ns`；
  - 以 1 MiB 块读取并计算 SHA-256；
  - 读取后再 `stat`；
  - 若前后 `size` 或 `mtime_ns` 不一致 → `changed_during_scan`；
  - 打开/读取失败 → `unreadable`；
- 进度每 100 个文件记录一次日志（stderr），不写 stdout；当前代码在最后一个
  文件也会记录一次进度；
- 不复制到本地缓存、不暂存、不上传。

**quick 模式**：

- 不读内容；
- 读取清单 `entry`，按第 4.3 节的条件判断；
- 卡片身份不可靠、清单缺失/损坏/未初始化、容量明显不一致 →
  `unverified` / `incomplete`；
- 不使用 L1 元数据推断，不读 EXIF。

#### 步骤 5：对照账本

对每个文件的内容哈希 `H`：

```text
record = store.get_photo(H)
locations = photo_locations[H]

if record is None:
    state = not_uploaded
elif record.state == forgotten:
    state = forgotten
elif record.state == processed:
    if 在线:
        if 任一 location 存在且大小匹配:
            state = backed_up
        elif 任一 location 存在但大小不匹配:
            state = remote_size_mismatch
        elif 有 location（但都不存在）:
            state = missing_on_nas
        elif record.last_event == ignored:
            state = ignored
        else:
            state = missing_on_nas
    else:
        if record.present == 1:
            state = backed_up (仅本地缓存)
        elif record.present == 0:
            state = missing_on_nas
        else:
            state = presence_unknown
```

注意：

- 一个哈希可能有多个位置（平铺/月度、多机、手工改名后 `adopt`）；任意
  一个位置存在且大小匹配即可。
- 大小校验使用账本事件的 `size`；旧事件没有 `size` 时只校验存在。
- 位置比较默认大小写敏感；后端声明 `case_sensitive=False` 时按大小写
  不敏感比较，若出现仅大小写不同的多个远端文件则记为 `unknown` /
  `incomplete`，不猜测。
- 远端目录列举失败 → 不把文件判为 `missing_on_nas`，而是整体
  `incomplete`，避免把“NAS 暂时不可达”误报成“文件丢失”。

#### 步骤 6：复核源卡

- 再次检查挂载点存在；
- 再次 `identify_card`；
- 如果 `card_id` / `total_bytes` 与开始时不同，或挂载点消失：
  - 整体 `incomplete`，`detail=source_changed`；
  - 不返回 `safe`；
- 不自动重新同步、不自动卸载。

#### 步骤 7：汇总与输出

- 统计各状态数量；
- 按 `error > not_safe > incomplete > likely_safe > safe` 选择结论；
- `--json` 输出完整结果；
- 人类可读输出先给摘要，再按状态列出前 20 条问题；
- 返回退出码。

---

## 8. 输出设计

### 8.1 人类可读输出

安全时：

```text
Card: /run/media/user/3465-6432 (linux-uuid:..., reliable)
Mode: full (card content hashed now)
Media: 737 (jpg=735, raw=0, heif=1, video=1)
Backed up: 737
Sidecar files: 3 (not copied by this tool)

Verdict: SAFE TO FORMAT
All 737 supported media files are recorded as processed and present on the NAS.
Scope: sidecar and unsupported files are not covered.
This command never formats or ejects the card.
```

不安全时：

```text
Card: /run/media/user/3465-6432 (linux-uuid:..., reliable)
Mode: full (card content hashed now)
Media: 737 (jpg=735, raw=0, heif=1, video=1)
Backed up: 734
Not uploaded: 2
  DCIM/100NIKON/DSC_9999.JPG
  DCIM/100NIKON/DSC_9998.JPG
Missing on NAS: 1
  DCIM/100NIKON/DSC_0001.JPG
Sidecar files: 3 (not copied by this tool)

Verdict: NOT SAFE
1 file is in the ledger but no longer present on the NAS; 2 files were never uploaded.
Next: run `nasphotosync sync` or `nasphotosync restore` (see the report), then verify again.
```

不完整时：

```text
Verdict: INCOMPLETE
The NAS could not be listed; missing files cannot be confirmed.
Next: check NAS connectivity or rerun with --offline for a limited local result.
```

快捷模式：

```text
Mode: quick (manifest only; content not read)
Verdict: LIKELY SAFE
This is not a final confirmation. Run `nasphotosync verify-card` without --quick
to hash the card content before formatting.
```

输出规则：

- 人类可读文案走 `tr()`，中英双语；
- 问题路径使用相对卡根的 POSIX 路径；
- 不输出 GPS、照片内容、密钥；
- 每类问题最多列 20 条，剩余用 `... and N more`；
- `--verbose` 可提高上限或列出全部，但 JSON 始终完整。

### 8.2 JSON schema

`--json` 时 stdout 只输出一个对象，日志写 stderr：

```json
{
  "schema_version": 1,
  "status": "safe",
  "exit_code": 0,
  "mode": "full",
  "mount_point": "/run/media/user/3465-6432",
  "card_id": "linux-uuid:3465-6432",
  "identity_source": "linux_uuid",
  "card_reliable": true,
  "remote_checked": true,
  "offline": false,
  "strict_ignored": false,
  "counts": {
    "total": 737,
    "backed_up": 737,
    "not_uploaded": 0,
    "forgotten": 0,
    "ignored": 0,
    "missing_on_nas": 0,
    "remote_size_mismatch": 0,
    "out_of_scope": 0,
    "empty": 0,
    "unreadable": 0,
    "changed_during_scan": 0,
    "unverified": 0,
    "presence_unknown": 0,
    "unknown": 0
  },
  "media": {
    "total": 737,
    "jpg": 735,
    "raw": 0,
    "heif": 1,
    "video": 1
  },
  "remote": {
    "checked": true,
    "present": 737,
    "missing": 0,
    "size_mismatch": 0,
    "content_hashed": false
  },
  "manifest": {
    "used": false,
    "verified": 0,
    "unverified": 0
  },
  "sidecars": {
    "total": 3,
    "extensions": {".xml": 2, ".thm": 1}
  },
  "outbox_pending": 0,
  "warnings": ["remote_content_not_hashed"],
  "issues": [],
  "detail": ""
}
```

JSON 使用 `ensure_ascii=True` 序列化，保证 Windows 旧控制台或非 UTF-8
管道下字节安全；解析后仍是原始文本。字段名、状态值和退出码永不翻译。

字段约定：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_version` | int | 本 schema 从 1 开始 |
| `status` | string | `safe` / `likely_safe` / `not_safe` / `incomplete` / `error` |
| `exit_code` | int | 与实际进程退出码一致 |
| `mode` | string | `full` / `quick` |
| `mount_point` | string | 实际核验的挂载点 |
| `card_id` | string \| null | 稳定卡片标识；不可靠时可能为 `null` |
| `identity_source` | string | `linux_uuid` / `windows_volume` / `unknown` |
| `card_reliable` | bool | 卡片标识是否可靠 |
| `remote_checked` | bool | 是否真正列举/校验了 NAS |
| `offline` | bool | 是否使用离线模式 |
| `strict_ignored` | bool | 是否把 ignored 文件视为未备份 |
| `counts` | object | 各逐文件状态计数；`total` 包含同步范围、`out_of_scope` 和 `empty` |
| `media` | object | 同步范围内的媒体分类计数（不含 `out_of_scope`） |
| `remote` | object | 按文件统计的远端位置结果；未检查时计数为 0、`checked=false`；`content_hashed` 目前恒为 `false`，明确只做了远端大小确认而非内容哈希确认 |
| `manifest` | object | quick 模式清单统计；full 模式 `used=false` |
| `sidecars` | object | 侧车文件数量与扩展名分布 |
| `outbox_pending` | int | 未推送的 outbox 段数量 |
| `warnings` | array | 稳定的警告代码，见 8.3 |
| `issues` | array | 所有非 `backed_up` 文件，见 8.4 |
| `detail` | string | 致命错误的英文技术细节；成功时为空 |

### 8.3 警告代码

| 代码 | 含义 |
|---|---|
| `sidecars_present` | 卡上存在侧车文件，未备份 |
| `unsupported_present` | 卡上存在未知/不支持扩展名的文件 |
| `videos_disabled_by_config` | `media.include_videos` 关闭，但卡上有视频 |
| `outbox_pending` | 本地 outbox 有未推送事件，账本可能不完整 |
| `quick_mode_not_authoritative` | 使用了 `--quick`，不是最终确认 |
| `offline_presence_not_checked` | 使用了 `--offline`，未实际检查 NAS |
| `remote_size_not_checked` | 离线模式或账本缺少 size，未校验远端大小 |
| `remote_content_not_hashed` | 在线模式只确认 NAS 位置存在与大小，未重新计算远端内容哈希；被攻陷 NAS 不可信 |
| `empty_media_present` | 存在 0 字节媒体文件 |
| `manifest_missing` | quick 模式没有清单 |
| `manifest_unreliable` | 卡片标识不可靠或清单记录异常 |
| `manifest_permissions_untrusted` | quick 模式检测到清单数据库/边车/父目录权限、属主或类型异常，拒绝信任清单 |
| `ledger_cache_permissions_untrusted` | quick 模式检测到本地账本缓存（`cache.db`/WAL/SHM/父目录）权限、属主或类型异常，回退为未验证 |

警告代码不翻译；人类可读输出再映射成本地化文案。

### 8.4 `issues` 元素

```json
{
  "path": "DCIM/100NIKON/DSC_9999.JPG",
  "size": 12345678,
  "kind": "photo",
  "state": "not_uploaded",
  "hash": "0123...",
  "ledger_state": null,
  "ledger_event": null,
  "nas_names": [],
  "detail": ""
}
```

- `path`：相对卡根的 POSIX 路径；
- `size`：当前卡上大小；
- `kind`：`photo` / `video`；
- `state`：第 5.1 节的状态；
- `hash`：本次计算/清单中的哈希；未读取时为 `null`；
- `ledger_state`：`processed` / `forgotten` / `null`；
- `ledger_event`：`uploaded` / `adopted` / `ignored` / `forgotten` / `null`；
- `nas_names`：该哈希在账本中的已知位置（相对 `destination.photos_root`）；
- `detail`：英文技术细节，例如读取错误。

`issues` 包含所有非 `backed_up` 文件，不截断；人类可读输出才截断。

### 8.5 退出码

| 退出码 | 含义 |
|---:|---|
| 0 | `safe`：可以格式化 |
| 1 | `likely_safe` / `not_safe` / `incomplete` / `error`：不能视为最终安全 |
| 2 | 参数、配置、路径或多卡歧义等用法错误 |
| 130 | 用户中断（Ctrl-C） |

只有 `safe` 返回 0，避免脚本把 `likely_safe` 当成最终安全。

即使结论是 `error`，`--json` 也应尽量输出同一 schema 的对象（`issues=[]`，
`detail` 说明原因）；如果配置本身无法加载、连语言和路径都无法确定，则允许
只在 stderr 报错并返回 2。

### 8.6 日志

- 固定英文，不翻译；
- 开始：挂载点、模式、卡片标识、媒体数量；
- full 哈希进度每 100 个文件一条；
- 每个问题最多 WARNING 一条，避免刷屏；完整清单在报告中；
- 不记录 GPS、照片内容、密钥；
- `--json` 时日志仍只写 stderr 和日志文件，不污染 stdout。

---

## 9. 边界与失败矩阵

| 场景 | 判定 | 说明 |
|---|---|---|
| 所有文件已上传、NAS 位置存在、大小一致 | `safe` | 默认 full + 在线 |
| 一个文件哈希不在账本 | `not_safe` / `not_uploaded` | 需要 `sync` |
| 一个文件 `forgotten` | `not_safe` / `forgotten` | 需要 `sync` 重新上传 |
| 一个文件 `ignored` 且无位置 | `safe` / `ignored` | 默认放行；`--strict-ignored` 时改为 `not_safe` |
| NAS 文件被删除，账本仍有 uploaded | `not_safe` / `missing_on_nas` | `restore` 或重新同步 |
| NAS 文件被手工改名/移动 | `not_safe` / `missing_on_nas` | `reconcile`/`audit --adopt` 修复后重试 |
| NAS 同名文件大小不一致 | `not_safe` / `remote_size_mismatch` | 可能截断/替换；需审计 |
| 卡上文件内容变了但同名同大小 | `not_safe` / `not_uploaded` | 新内容未上传 |
| 哈希期间文件被修改 | `incomplete` / `changed_during_scan` | 重新插卡/停止写入后重试 |
| 文件读取失败/权限错误 | `incomplete` / `unreadable` | 可能卡故障；不要格式化 |
| 卡片中途拔出 | `incomplete` / `source_changed` | 重新插入后重试 |
| NAS 不可达 | `incomplete` / `nas_unreachable` | 检查网络/主机密钥，或用 `--offline` |
| 账本段拉取不完整 | `incomplete` / `ledger_incomplete` | 不猜测；修复后重试 |
| NAS 账本根丢失但本地镜像有段 | `incomplete` / `ledger_missing_on_nas` | 账本是真相；先恢复/重建账本 |
| 被攻陷的 NAS 伪造账本、边车与同大小文件 | 可能误报 `safe` | 不提供可信备份证明；需独立的可信副本或可信存储 |
| outbox 有未推送事件 | `incomplete` / `outbox_pending` | 先运行 `status` 推送 outbox |
| 侧车文件存在 | 警告 `sidecars_present` | 不阻止 `safe`，但明确不覆盖 |
| 未知扩展名存在 | 警告 `unsupported_present` | 不参与结论 |
| 0 字节媒体 | 警告 `empty_media_present` | 不阻止 `safe` |
| 卡外 `PRIVATE/M4ROOT` 视频 | `not_safe` / `out_of_scope` | 本工具不同步该目录 |
| `media.include_videos: false` 且有视频 | `not_safe` / `not_uploaded` | 视频未备份，配置需调整 |
| quick 模式清单缺失/未验证 | `incomplete` / `unverified` | 重新运行 full |
| quick 模式清单权限/属主异常 | `incomplete` / `unverified` + `manifest_permissions_untrusted` | 权限收紧后重试或运行 full |
| quick 模式账本缓存权限/属主异常 | `incomplete` / `unverified` + `ledger_cache_permissions_untrusted` | 权限收紧后重试或运行 full |
| quick 模式同大小同 mtime 替换 | 可能 `likely_safe` | 默认 full 重新哈希后为 `not_uploaded` |
| quick 模式卡片标识不可靠 | `incomplete` | 无法安全匹配清单 |
| offline 且 `present=1` | `likely_safe` | 未实际检查 NAS |
| offline 且 `present=NULL` | `incomplete` / `presence_unknown` | 先 `reconcile`/在线核验 |
| 多张相机卡且未指定路径 | `error`，退出码 2 | 要求显式 `PATH` |
| 非相机卡 | `error`，退出码 1 | 不对普通 U 盘给安全结论 |
| 空 DCF 卡（识别为相机卡，0 个媒体） | `safe`（0 个文件） | 没有可丢失内容 |
| 非空但无媒体、无法识别为相机卡 | `error` / `not_camera_card` | 不对普通 U 盘给安全结论 |
| 文件名仅在大小写不同 | 按后端能力处理；歧义 → `incomplete` | 不猜测 |
| 月度目录/平铺混存 | 正常 | 位置来自账本，不依赖布局 |
| 多机账本 | 正常 | 拉取所有主机段；只要任一位置存在即可 |
| 旧事件没有 `size` | 只校验存在 | 报告 `remote_size_not_checked` |
| 旧事件没有 `kind` | 按 photo 处理 | 与账本兼容规则一致 |

---

## 10. 性能、资源与安全

### 10.1 性能

- full 模式读取整张卡一次，吞吐取决于读卡器；按 80–90 MiB/s 估算：
  - 64 GB ≈ 12–15 分钟；
  - 128 GB ≈ 25–30 分钟；
  - 256 GB ≈ 50–60 分钟。
- 不复制到本地缓存，不写 NAS，不占用额外磁盘空间；
- 内存中只保留文件清单（路径、大小、哈希、状态），几千到几万文件可接受；
- 远端目录列举是一次 `find`/目录遍历，通常远快于哈希；
- quick 模式只做 `stat` 和清单查询，通常秒级到分钟级；
- full 模式按文件顺序处理，不并行，避免读卡器争用和复杂度。

### 10.2 只读与安全不变量

1. 源卡只以 `rb` 打开，绝不写入、删除、改名、格式化；
2. 不调用卸载、弹出、`udisksctl`、`mount`、`umount`；
3. 不追加账本事件，不修改账本段，不删除 outbox；
4. 不运行 `reconcile`，不把核验结果写回 `present`、`checked_ts`、清单
   `verified_ts`；拉取账本时按现有事件回放更新本地缓存不在此限；
5. 本地账本镜像、SQLite 缓存可被刷新（这是缓存，不是真相）；quick 模式
   打开清单时允许 SQLite schema 初始化，但不更新清单业务字段；
6. 逐文件核验不读取 EXIF；卡片识别沿用 `inspect_card`，只读取少量样本
   头部用于判定，不把 GPS 输出到报告或日志；quick 的逐文件判定也不读 EXIF；
7. 不把照片内容、GPS、密钥写入日志或 JSON；
8. 任何异常都转换为结构化结果，不把 traceback 直接抛给用户。

### 10.3 已知残余风险

- full 模式哈希的是“读取当时”的内容；读取期间文件若被修改，会被
  `changed_during_scan` 捕获，但极端情况下仍可能读到混合内容；
- 默认只校验 NAS 文件存在与大小，不校验远端内容哈希；需要时运行
  `audit --hash`（但它也不防御被攻陷的 NAS）；在线结果带
  `remote_content_not_hashed` 警告；
- quick 模式信任清单中曾完整哈希且元数据未变的条目，若有人为保留
  size/mtime 修改内容，无法发现；可用 `fast_skip.verified_ttl_days` 限制
  验证时间窗口，但最终确认仍应运行 full 模式；
- quick 模式在清单权限/属主异常或 `verified_ts` 无效/过期时降级为
  `unverified`，但清单权限正常后被同用户恶意改写仍无法仅靠权限位发现；
- 侧车文件不在保证范围内；
- 账本本身若被误删/损坏，核验结论也随之失真；账本是真相来源；
- 被攻陷的 NAS 或拥有账本写权限者可以伪造账本、边车与照片，`verify-card`
  不能提供独立于 NAS 的可信备份证明；`safe` 只在可信 NAS 前提下有意义。

---

## 11. 模块与实现拆分

### 11.1 分层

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

`verify-card` 是只读编排，放在 `sync/` 层是合适的：它需要 media、source、
storage、target、ledger，但不创建配置、不初始化日志、不装配真实组件。

注意：`sync/verify.py` 已存在，负责“同步过程中的滚动校验”，与本功能
无关。新模块命名为 `sync/card_verify.py`，避免混淆。

### 11.2 文件清单（已实现）

| 文件 | 实现 |
|---|---|
| `src/nas_photosync/core/verify.py` | `VerifyMode`、`VerifyVerdict`、`FileState`、`FileVerdict`、`CardVerifyResult` 等纯模型 |
| `src/nas_photosync/media/scanner.py` | `scan_card()` / `CardScan`，全卡范围统计；复用现有扫描规则 |
| `src/nas_photosync/sync/card_verify.py` | 核验流程、full 哈希、quick 清单匹配、账本/远端对照、汇总判定 |
| `src/nas_photosync/ledger/client.py` | 严格拉取 `pull(strict=True, read_only=True)`（不创建远端目录，仍更新本地镜像/缓存） |
| `src/nas_photosync/app/runtime.py` | `build_card_verify_session()`：装配 verifier、scanner、store、backend、ledger、manifest |
| `src/nas_photosync/app/services.py` | `verify_card()` 门面，CLI 只通过它访问 |
| `src/nas_photosync/cli/parser.py` | 注册 `verify-card` 子命令和参数 |
| `src/nas_photosync/cli/commands/verify.py` | 命令实现、路径解析、人类/JSON 输出 |
| `src/nas_photosync/cli/output.py` | `_verify_card_payload()` / `_verify_card_error_payload()` 构造固定 JSON schema |
| `src/nas_photosync/locales/zh-Hans.json` | 人类可读文案的中文翻译 |
| `tests/sync/test_card_verify.py` | 判定矩阵、full/quick/offline、账本状态、错误分支 |
| `tests/media/test_scanner_card_scan.py` | 同步范围/全卡范围、侧车、深度、视频配置、符号链接 |
| `tests/cli/test_verify_card.py` | 参数、路径解析、多卡、退出码、JSON schema、端到端与只读不变性 |
| `tests/cli/test_verify_output.py` | 状态/结论标签、截断、告警与路径解析分支 |
| `tests/ledger/test_ledger_strict.py` | 严格拉取、校验失败、本地镜像多段 |
| `tests/app/test_runtime_verify.py` | 核验会话的清单/缓存关闭 |

### 11.3 关键接口

```python
# core/verify.py
class VerifyMode(Enum):
    FULL = "full"
    QUICK = "quick"


class VerifyVerdict(Enum):
    SAFE = "safe"
    LIKELY_SAFE = "likely_safe"
    NOT_SAFE = "not_safe"
    INCOMPLETE = "incomplete"
    ERROR = "error"


class FileState(Enum):
    BACKED_UP = "backed_up"
    NOT_UPLOADED = "not_uploaded"
    FORGOTTEN = "forgotten"
    IGNORED = "ignored"
    MISSING_ON_NAS = "missing_on_nas"
    REMOTE_SIZE_MISMATCH = "remote_size_mismatch"
    OUT_OF_SCOPE = "out_of_scope"
    EMPTY = "empty"
    UNREADABLE = "unreadable"
    CHANGED_DURING_SCAN = "changed_during_scan"
    UNVERIFIED = "unverified"
    PRESENCE_UNKNOWN = "presence_unknown"
    UNKNOWN = "unknown"
```

```python
# sync/card_verify.py
class CardVerifier:
    def __init__(
        self,
        *,
        scanner: PhotoScanner,
        store: LedgerStore,
        backend: TargetBackend,
        ledger: LedgerClient | None,
        manifest: ManifestStore | None,
        photo_root: str,
        videos_enabled: bool,
        outbox_dir: Path | None,
        host_id: str,
        case_sensitive: bool,
        verified_ttl_days: int = 0,
    ) -> None: ...

    def verify(
        self,
        mount_point: Path,
        card: CardIdentity,
        *,
        mode: VerifyMode,
        offline: bool,
        strict_ignored: bool,
    ) -> CardVerifyResult: ...
```

```python
# app/services.py
def verify_card(
    config: Config,
    *,
    mount_point: Path,
    mode: VerifyMode,
    offline: bool,
    strict_ignored: bool,
) -> CardVerifyResult: ...
```

### 11.4 哈希实现

`sync/card_verify.py` 内实现了独立哈希函数 `_hash_photo()`，而不是复用
`PhotoScanner.calculate_hashes()`，因为后者会吞掉异常且不检测文件变化：

```python
def _hash_photo(photo: PhotoFile) -> tuple[str | None, str]:
    try:
        before = photo.path.stat()
        digest = hashlib.sha256()
        with open(photo.path, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        after = photo.path.stat()
    except OSError as exc:
        return None, f"read error: {exc}"
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return None, "file changed during scan"
    return digest.hexdigest(), ""
```

- `OSError` / `PermissionError` → `unreadable`；
- 进度由调用方每 100 个文件记录；
- 不修改 `PhotoFile` 之外的状态。

---

## 12. 测试与验收

### 12.1 自动化测试矩阵

| 用例 | 期望 |
|---|---|
| 全部已上传、位置存在、大小一致 | `safe`，退出 0 |
| 一个文件不在账本 | `not_safe` / `not_uploaded`，退出 1 |
| 一个文件 `forgotten` | `not_safe` / `forgotten` |
| 一个文件 `ignored` 无位置 | `safe`，报告仍显示 ignored |
| 同上 + `--strict-ignored` | `not_safe` / `ignored` |
| NAS 位置不存在 | `not_safe` / `missing_on_nas` |
| NAS 位置大小不一致 | `not_safe` / `remote_size_mismatch` |
| 卡内容与账本不同 | `not_safe` / `not_uploaded` |
| 文件读取失败 | `incomplete` / `unreadable` |
| 哈希期间文件变化 | `incomplete` / `changed_during_scan` |
| 卡片中途拔出/身份变化 | `incomplete` / `source_changed` |
| NAS 不可达 | `incomplete`，不误报 missing |
| 账本段拉取不完整 | `incomplete` / `ledger_incomplete` |
| outbox 非空 | `incomplete` / `outbox_pending` |
| quick 模式清单完整已验证 | `likely_safe`，退出 1 |
| quick 模式清单缺失/未验证 | `incomplete` / `unverified` |
| quick 模式清单权限异常 | `incomplete` + `manifest_permissions_untrusted` |
| quick 模式账本缓存权限异常 | `incomplete` + `ledger_cache_permissions_untrusted` |
| quick 模式同大小同 mtime 替换 | `likely_safe`；full 模式 `not_safe` / `not_uploaded` |
| offline + `present=1` | `likely_safe` |
| offline + `present=NULL` | `incomplete` / `presence_unknown` |
| offline + `present=0` | `not_safe` / `missing_on_nas` |
| 侧车文件存在 | 警告，仍可 `safe` |
| 未知扩展名 | 警告，不影响结论 |
| `PRIVATE/M4ROOT` 视频 | `not_safe` / `out_of_scope` |
| `media.include_videos=false` 且有视频 | `not_safe` / `not_uploaded` |
| 0 字节媒体 | 警告，不阻止 `safe` |
| 重复内容多个文件 | 每个文件都 `backed_up` |
| 月度目录/平铺混存 | 正常 |
| 多机账本 | 正常 |
| 多张卡未指定路径 | 退出 2 |
| 非相机卡 | 退出 1 |
| `--json` schema/字段/转义 | 稳定，中英文一致 |
| 全流程不写卡、不写账本、不写清单业务字段 | 文件树/账本段不变；full 模式不打开清单，quick 只允许 schema 初始化 |

### 12.2 只读不变性测试

在临时卡目录上：

1. 记录所有文件的 `st_size`、`st_mtime_ns`、内容哈希；
2. 运行 `verify-card`；
3. 再次记录；
4. 断言完全一致；
5. 记录 NAS 账本段哈希与数量，断言不变；
6. 记录 `manifest.db` 的 mtime（full 模式不应打开写）；
7. 断言没有调用 `unmount` / `eject`（monkeypatch）。

### 12.3 实机验收场景（计划清单；实际执行记录见第 16.1 节）

1. Nikon Z50 II 混合卡（JPG/RAW/HEIF/视频）同步后运行 full：
   - `safe`，退出 0；
   - 报告计数与 `inspect` 一致；
   - 卡片内容未被读取两次以上（按日志/IO 估算，非硬断言）。
2. 在 NAS 上删除一张照片：
   - `not_safe` / `missing_on_nas`；
   - `restore` + `sync` 后再次核验 → `safe`。
3. 卡上新增一张未同步照片：
   - `not_safe` / `not_uploaded`；
   - `sync` 后 → `safe`。
4. `ignore --path` 一个卡上文件：
   - 默认 `safe`，报告中仍显示 ignored；
   - `--strict-ignored` → `not_safe` / `ignored`。
5. 带侧车文件的卡（Sony XML/THM/LRV）：
   - 侧车计数正确；
   - 受支持媒体 `safe`；
   - 警告 `sidecars_present`。
6. 构造 `PRIVATE/M4ROOT/CLIP` 视频（复制到测试卡）：
   - `not_safe` / `out_of_scope`。
7. 设置 `media.include_videos: false`：
   - 视频显示 `not_uploaded`，`not_safe`。
8. `--quick`：
   - 同步后 `likely_safe`，退出 1；
   - 删除清单后 `incomplete`。
9. `--offline`：
   - 有缓存 `present=1` → `likely_safe`；
   - 删除本地缓存 → `incomplete`。
10. Windows 盘符 + local 后端：
    - 路径大小写、反斜杠、JSON 转义正常；
    - 不写卡、不自动弹出。
11. SFTP 后端：
    - 远端列举、大小校验、主机密钥缺失路径正常。
12. NAS Docker + local 后端：
    - 卡只读 bind mount，`verify-card` 能完成核验且不写卡；
    - `/run/udev` 缺失时 full 仍可用，quick 按不可靠卡片标识返回
      `incomplete`。
13. 卡中途拔出：
    - `incomplete`，不返回 `safe`。

### 12.4 覆盖率与静态检查

按项目门禁：

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run python devtools/check-docstrings.py
uv run pytest
uv run python devtools/check-coverage.py
uv run pre-commit run --all-files
```

覆盖率目标：行/分支均 ≥ 99%。新增模块、状态分支、错误路径都要有真实用例；
不要用无意义测试堆覆盖率。

---

## 13. 文档同步（实现完成后已完成）

实现完成后已更新：

| 文档 | 变更 |
|---|---|
| [`../../user/commands.md`](../../user/commands.md) + `en/commands.md` | 新增 `verify-card` 命令、参数、退出码、JSON schema |
| [`../../user/daily-use.md`](../../user/daily-use.md) + `en/daily-use.md` | 把“格式化前运行 `sync --full-hash`”补充为“sync 后运行 verify-card” |
| [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md) + `en/ledger-and-recovery.md` | 说明 `missing/ignored/forgotten` 对核验结论的影响 |
| [`../../user/troubleshooting.md`](../../user/troubleshooting.md) + `en/troubleshooting.md` | 增加“verify-card 报 not safe/incomplete 怎么办” |
| [`../roadmap.md`](../roadmap.md) | 状态已同步为“已实现并实机验收” |
| [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) / `README.en.md` | 如作为卖点，加入“格式化前只读确认” |
| 本设计文档 | 更新状态、验收记录、与实现差异 |

文档链接检查：

```bash
uv run pytest tests/test_docs_links.py -q --no-cov
```

---

## 14. 实施顺序（历史记录）

建议拆成三个可独立评审的提交：

### 阶段 1：核验内核（full 模式）

- `core/verify.py` 模型；
- `media/scanner.py` 的 `scan_card()`；
- `sync/card_verify.py` 的 full 哈希、账本对照、本地/远端存在检查；
- `app/runtime.py` / `app/services.py` 装配；
- 单元测试覆盖状态矩阵。

### 阶段 2：CLI、输出与在线校验

- `cli/parser.py`、`cli/commands/verify.py`；
- 人类可读输出、`--json`、i18n；
- 严格账本拉取（`read_only=True` 不创建远端目录，仍更新本地镜像/缓存）、outbox 检测、远端大小校验；
- CLI/集成测试。

### 阶段 3：quick / offline 与实机验收

- `--quick` 清单匹配；
- `--offline` 本地缓存判定；
- `--strict-ignored`；
- Windows、SFTP、实卡验收；
- 用户文档中英同步。

不建议先做 quick 再做 full：full 是安全基线，quick 只是加速；先保证
`safe` 的语义正确，再增加“有限保证”的模式。

---

## 15. 决策记录

以下决策已确认并用于当前实现：

| 问题 | 推荐 | 理由 |
|---|---|---|
| 默认是否 full | 是 | 误报安全代价不可接受；格式化前值得读一遍卡 |
| `likely_safe` 是否返回 0 | 否，返回 1 | 避免脚本把未证明安全当成安全 |
| `ignored` 是否默认阻止 `safe` | 否 | 已确认：`ignore` 是用户显式决定；需要严格结论时用 `--strict-ignored` |
| 侧车是否阻止 `safe` | 否，仅警告 | 本工具明确不复制侧车；阻止会让大量卡永远无法安全 |
| `out_of_scope` 是否阻止 `safe` | 是 | 本工具没有备份这些媒体，不能替用户担保 |
| 是否校验 NAS 远端大小 | 是 | 成本低，能发现截断/替换 |
| 是否默认校验 NAS 远端哈希 | 否 | 成本高（WebDAV 需下载全部内容），且不能防御被攻陷 NAS；由 `audit --hash` 负责 |
| 是否新增 verify-card 远端全量哈希模式 | 本次不新增 | 与 `audit --hash` 成本/信任边界相同；在线结果以 `remote_content_not_hashed` 和文档明确边界 |
| 是否扫描整张卡找范围外媒体 | 是 | Sony/AVCHD 等目录必须被发现，否则会误报安全 |
| 是否更新清单 `verified_ts` | 否 | 保持只读；full 模式下次仍会重新哈希 |
| 是否更新 `present` | 否 | 保持只读；在线检查在内存中完成 |
| 是否支持 `--device` | v1 先只支持 `PATH` + 自动识别 | 降低解析歧义；后续按需增加 |
| 是否提供 `--allow-out-of-scope` | v1 不提供 | 避免用户一键绕过最重要的安全检查 |
| `--json` 是否包含全部 issues | 是 | 机器消费者需要完整清单；人类输出再截断 |
| 是否引入 `schema_version` | 是，从 1 开始 | 新命令 schema 较复杂，便于未来演进 |
| `verify-card` 是否持有操作锁 | 是，阻塞 | 与同步/维护命令互斥，避免并发读卡与缓存写入 |
| 卡上 0 字节媒体 | 警告，不阻止 | 没有可丢失内容，但提示异常 |

---

## 16. 实现记录（2026-12-15）

已实现：

- `core/verify.py`：结论、状态与计数模型；
- `media/scanner.py`：`CardScan` / `scan_card()`，区分同步范围、超范围媒体、
  侧车、未知扩展名和空文件；
- `sync/card_verify.py`：full/quick/offline、账本状态对照、远端位置与大小、
  源卡复核、outbox 检查；
- `ledger/client.py`：`pull(strict=True, read_only=True)`，重新下载并校验
  远端段，拒绝本地镜像多出的段；`read_only=True` 仅跳过远端目录创建，仍更新
  本地镜像与缓存；
- `app/runtime.py` / `app/services.py`：`build_card_verify_session()` 与 CLI 门面；
- `cli/commands/verify.py`、`cli/parser.py`、`cli/output.py`：命令、参数、
  人类可读输出和 JSON schema；
- 中英文用户文档、路线图和架构文档同步。

自动化测试覆盖 full/quick/offline、账本状态、远端大小、ignored 策略、
超范围媒体、侧车、读取失败、源卡变化、严格拉取错误和 CLI 输出。

### 16.1 实机验收记录（2026-12-15）

- 设备：`/dev/mmcblk0p1`，Nikon Z50 II，59.6 GiB exFAT，挂载点
  `/run/media/muzing/DA0C-005E`，以只读方式挂载；
- 样本：1790 个媒体文件（1772 JPG + 18 RAW），DCIM 约 17 GB；
  另有根目录 `NIKON001.DSC` 等非媒体文件；
- `--quick`：1790/1790 清单条已验证且 NAS 位置/大小一致，
  `likely_safe`，退出码 1；18 个账本段严格校验通过；
- full：`safe`，退出码 0；1790/1790 已备份，无读取错误、无
  `missing_on_nas`、无 outbox；17 GB 耗时 3 分 15 秒，约 87 MB/s；
- `--offline`：1790/1790 本地缓存为 present，`likely_safe`，退出码 1，
  警告 `offline_presence_not_checked` / `remote_size_not_checked`；
- 不指定路径时自动识别唯一相机卡成功；
- `unsupported_present` 来自根目录 `NIKON001.DSC`，只警告，不阻止 `safe`；
- 卡片保持 `ro` 挂载；未执行 sync、未删除/改名/上传/格式化任何文件。
  破坏性分支（NAS 删除、卡中途拔出等）由临时目录和自动化测试覆盖，
  未在真实数据上执行。

## 17. 一句话总结

`verify-card` 是“格式化前的只读安检”：默认现场完整哈希卡上每个受支持
媒体文件，逐文件对照 NAS 账本与远端位置；只有全部证明存在且一致时才返回
`safe`。它不修复、不上传、不写卡、不写账本，`quick` / `offline` 只提供
明确标注的有限结论。在线结论以受信任的 NAS 账本和目录状态为前提，被攻陷的
NAS 不提供可信备份证明。

## 18. 安全加固记录（SEC-05、SEC-12）

- 严格拉取始终忽略 `ledger.verify_segments: false` 并强制校验段
  `.sha256` 边车；缺失/损坏边车返回 `incomplete` / `ledger_incomplete`；
  `read_only=True` 只表示不创建远端目录，本地镜像/缓存仍会被更新；
- 在线核验结果带稳定警告 `remote_content_not_hashed`，明确远端只做大小确认、
  未重新计算 NAS 内容哈希；不新增远端内容哈希模式，保留 `audit --hash` 作为
  可信 NAS 前提下的内容一致性检查；
- `--quick` 仅信任带合法 `verified_ts`（且未超过 `fast_skip.verified_ttl_days`）
  的清单条目；清单/缓存权限或属主异常时分别输出
  `manifest_permissions_untrusted` / `ledger_cache_permissions_untrusted` 并
  回退为 `unverified`/`incomplete`，不可信清单会被隔离重建；
- 被攻陷 NAS 可同时伪造账本、边车与同大小文件，`safe` 不提供独立于 NAS 的
  可信备份证明。最终实现摘要见 [`../security-hardening.md`](../security-hardening.md)。
