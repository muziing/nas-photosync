# verify-card 只读卡片备份核验设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2027-01-01
> 读者：维护者、贡献者、需要理解“格式化前是否安全”判定模型的开发者
>
> 相关文档：
> [`ledger-design.md`](ledger-design.md)（账本状态与位置语义）、
> [`fast-skip-design.md`](fast-skip-design.md)（本地清单与可信等级）、
> [`card-detection-design.md`](card-detection-design.md)（卡片识别）、
> [`media-support.md`](media-support.md)（支持的媒体范围）、
> [`upload-safety-design.md`](upload-safety-design.md)（上传与校验）、
> [`../security-hardening.md`](../security-hardening.md)（SEC-05/SEC-12 安全边界）、
> [`../../user/commands.md`](../../user/commands.md)（命令、参数、输出与退出码）、
> [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md)（用户侧账本语义）

---

## 0. 速览

- **问题**：判断“这张卡能否安全格式化”，必须逐文件确认卡上内容已在 NAS；`inspect`、`sync`、`audit` 各自只覆盖一部分，无法给出完整结论。
- **核心决策**：只读、逐文件核验，不写卡、不写账本；full 模式现场计算 SHA-256，`--quick` 复用可信清单只给 `likely_safe`，`--offline` 基于本地缓存给有限结论。
- **判定边界**：只有全部同步范围内文件均为 `backed_up`、无超范围媒体/读取失败/卡变化/未推送 outbox 时才返回 `safe`；被忽略文件默认不阻止 `safe`，可用 `--strict-ignored` 收紧。
- **确认强度**：默认在线只确认 NAS 位置存在与大小一致（`remote_content_not_hashed`），不重新计算远端内容哈希；`safe` 不是独立于受信任 NAS 的密码学备份证明。
- **实现与验收**：只读判定在 `sync/card_verify.py`，不进入同步流水线；测试与验收记录见 [`../testing.md`](../testing.md) 与 [`../test-plans/`](../test-plans/README.md)。

---

## 1. 背景与问题

用户拍完照片后最常见的操作是：插卡 → 同步 → 在相机里格式化。`sync --full-hash` 能补传缺失文件，但不能回答用户真正关心的问题：**这张卡上的每一个文件，是否都已经安全地存在于 NAS 上？**

现有命令各自只覆盖一部分：`inspect` 只读识别卡片，不读账本；`sync --full-hash` 读取卡、计算哈希、上传缺失文件，但不能发现被跳过、被忽略、已从 NAS 删除的文件；`reconcile` 扫描 NAS 目录更新 `present`，不能回答卡上有没有未上传文件；`audit --hash` 校验远端文件哈希，不能回答卡当前内容是否与账本一致；`restore` / `ignore` 只处理显式恢复或忽略。因此需要一个只读、逐文件、给出明确结论的命令：`verify-card`。它不做同步、不写账本、不写卡、不格式化，只回答“根据账本和 NAS 现状，这张卡是否已经安全备份”。

---

## 2. 目标与非目标

目标：只读，不写入/删除/改名/格式化源卡，不追加或改写账本事件；逐文件核验卡上每个受支持媒体文件；默认使用本次现场计算的完整 SHA-256，给出可证明的 `safe`；提供 `--quick` 快速模式，利用已有清单给出 `likely_safe`，不谎报 `safe`；提供 `--offline`，在 NAS 不可达时基于本地缓存给出有限结论；在线模式确认账本位置在 NAS 上真实存在并校验远端大小；识别侧车文件、DCIM 外的受支持媒体、被配置排除的视频，避免“静默安全”；输出稳定的人类可读报告和机器可读结果；读取失败、卡中途变化、NAS 不可达时明确报告“不完整”，不猜测；退出码可脚本化，只有 `safe` 返回 0；不卸载、不格式化、不擦卡；不运行 `reconcile`，不把核验结果写回 `present`、清单验证时间或账本（拉取账本时的缓存回放除外）；不指定路径时只处理唯一一张相机卡，多张卡时报错要求显式指定；视频核验不受 `media.include_videos` 影响；被 `ignore` 的文件默认不阻止 `safe`，需要更严格结论时可加 `--strict-ignored`。

非目标：不格式化、不擦除、不卸载、不删除卡上文件；不自动上传、修复、`restore` / `ignore` / `adopt`；不核验侧车文件是否备份，只统计并提示；不核验专业视频目录的备份，只把它们作为“超出同步范围”报告；默认不重新计算 NAS 端文件哈希（由 `audit --hash` 负责），只校验路径存在与大小；不做多卡队列、GUI、PTP/MTP；不承诺在“人为保留路径、大小、mtime 全部一致”的对抗场景下绝对正确。

---

## 3. 核心定义：什么叫“已安全备份”

### 3.1 单个文件

对卡上的一个受支持媒体文件 `f`，只有同时满足以下条件，才记为 `backed_up`：

```text
1. f 的内容 SHA-256 为 H；
2. 账本中存在 H 的记录，且该记录状态可用；
3. 该记录至少有一个已知位置 L（相对照片根目录的路径）；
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

说明：`ignored` 在账本中也是 `processed`，但只有带 `name` 的 `uploaded` / `adopted` 会进入位置表；因此“被忽略且从未上传”的文件没有位置。如果文件先上传、后被 `ignore`，位置仍然存在，按 `backed_up` 处理。`forgotten` 即使旧位置仍在 NAS 上，也不按安全处理。内容相同的多个卡文件共享同一个哈希；每一个文件都单独报告，任一文件命中同一份已备份内容都算该文件 `backed_up`。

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

`safe` 的范围是“同步范围内的受支持媒体文件已经按账本记录存在于 NAS 上”。它明确不覆盖侧车文件、本工具不支持的格式、`DCIM` 之外的受支持媒体（会报告为 `out_of_scope` 并阻止 `safe`）、NAS 端文件是否逐字节完好（默认只查存在与大小；需要时用 `audit --hash`）。

### 3.3 同步范围与超范围媒体

“同步范围”沿用同步扫描器语义：卡根存在 `DCIM` 时扫描 `DCIM` 子树，最大深度沿用扫描器配置；跳过系统目录、回收站、符号链接和空文件；视频和照片都视为媒体，`media.include_videos: false` 只影响同步，不影响 `verify-card` 的识别范围。

“超出同步范围”指卡上存在受支持媒体扩展名，但不在上述扫描范围内，例如 `PRIVATE/M4ROOT/CLIP/*.MP4`、`PRIVATE/AVCHD/BDMV/STREAM/*.MTS`、`MP_ROOT/...`、`DCIM` 下超过扫描深度的文件、卡根或其他目录中的 JPG/RAW/HEIF/MP4。这些文件不会被 `sync` 上传，因此只要存在就不能给出 `safe`。即使某个超范围文件的内容恰好与账本中的哈希相同，本工具也不为它背书：它没有经过同步路径，位置、命名和元数据语义都不在保证范围内。

### 3.4 信任边界与被攻陷 NAS

`verify-card` 的 `safe` 是与**受信任的 NAS 账本和 NAS 目录状态**一致性的检查，不是独立于 NAS 的密码学备份证明。必须区分两种确认强度：

- **远端大小确认**：当前在线 `verify-card` 实际执行，只确认 NAS 上位置存在、远端大小等于账本记录；对应稳定警告 `remote_content_not_hashed`。
- **内容哈希确认**：当前 `verify-card` 不执行；需要时使用 `audit --hash`（local/SFTP 在目标端计算，WebDAV 流式下载全部内容）。在线 `verify-card` 与 `--quick` 都不会下载全部 NAS 内容做内容哈希校验。

被攻陷的 NAS（或拥有账本/照片目录写权限的攻击者）可以同时伪造符合 schema 的账本事件、边车和同大小照片文件，从而仍让 `verify-card` 给出 `safe`。因此被攻陷的 NAS 不提供可信备份证明。本地账本镜像与 SQLite 缓存同样不是对抗本机恶意写入者的证明，只用于发现损坏/截断和加速。当前未给 `verify-card` 增加远端内容全量哈希开关：代价与 `audit --hash` 相同，且不能提升“被攻陷 NAS”场景的可信度。

---

## 4. 核验模式与可信等级

| 模式 | 卡内容读取 | NAS 访问 | 最高结论 | 适用场景 |
|---|---|---|---|---|
| `full`（默认） | 每个同步范围文件完整读取一次，现场算 SHA-256；卡片识别另读少量样本头部 | 拉账本 + 列目录 + 查大小 | `safe` | 格式化前、最终确认 |
| `quick`（`--quick`） | 逐文件只 `stat`，不读内容；卡片识别另读少量样本头部 | 拉账本 + 列目录 + 查大小 | `likely_safe` | 大卡快速自查 |
| `offline`（`--offline`） | 取决于是否同时 `--quick` | 不访问 NAS，只用本地账本缓存 | `likely_safe` | NAS 不可达、离线排查 |
| `quick + offline` | 逐文件只 `stat` | 不访问 NAS | `likely_safe` | 最快速的自查 |

### 4.1 为什么默认 full

“是否可以格式化”是一个错误方向极不对称的问题：误报“不安全”最多多同步一次，成本低；误报“安全”会导致用户格式化后数据丢失，不可恢复。快速跳过（L0/L1）是为日常同步设计的，接受极低的元数据误判概率；格式化前的最终确认不应该复用这个概率。因此默认 full，现场完整哈希，`safe` 才返回 0；`--quick` 明确降低保证等级，最高只返回 `likely_safe`，退出码仍为 1。

### 4.2 quick 模式的可信来源

`quick` 只信任**曾经完整哈希过、且当前元数据未变化**的清单条目：卡片标识可靠；本地账本缓存与清单数据库/边车/父目录权限、属主正常且不是符号链接；清单卡片记录存在且已初始化；当前相对路径在清单中有条目；条目大小与 mtime_ns 与当前一致；条目内容哈希非空；`verified_ts` 存在、可解析，且未超过 `fast_skip.verified_ttl_days`（配置为 0 时关闭时间窗口）。

`verified_ts` 是“该内容哈希在某个时刻被完整 SHA-256 确认过”的标记；L1 元数据推断产生的条目没有该标记，因此 quick 不会信任 L1。清单/缓存权限、属主或 schema 异常时，本次 quick 拒绝信任，整体记为 `unverified`/`incomplete`，并带稳定警告；可恢复异常会隔离重建为全新空清单/受控缓存，作废伪造条目，当前实例不再写入可信状态。任何一条不满足，该文件记为 `unverified`，整体至少是 `incomplete`；不会自动退回哈希，也不会猜测。同大小、同 mtime 的替换仍可能骗过 quick，这是 quick 只给出 `likely_safe` 的原因之一。

quick 使用的清单由 `sync` 写入；`verify-card` 本身不更新清单，因此刚运行完 full 不会自动让下一次 quick 变成已验证。这是保持只读的代价，报告中会明确说明。

### 4.3 offline 模式

`--offline` 不拉取 NAS 账本、不列 NAS 目录，只使用本地账本缓存：`present=1` 视为已知存在，但只能给 `likely_safe`；`present=0` 为 `missing_on_nas`，`not_safe`；`present=NULL` 为 `presence_unknown`，`incomplete`。无法校验远端大小，报告会提示未做大小核验。本地缓存为空或过旧时，结论最多是 `incomplete`。离线模式仍会装配目标后端并校验其配置（如 WebDAV extra、密码文件），配置非法时返回退出码 2，但不发起网络请求。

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

判定优先级从高到低：`unreadable` / `changed_during_scan` → `out_of_scope` → `empty` → 账本判定（`forgotten` / `backed_up` / `remote_size_mismatch` / `ignored` / `missing_on_nas`）→ `unverified` / `presence_unknown` / `unknown`。`empty` 不阻止 `safe`，因为空文件没有可丢失的内容，但会在报告中计数，避免卡片异常被完全忽略。

### 5.2 整体结论

| 结论 | 条件 | 退出码 |
|---|---|---:|
| `safe` | full + 在线 + 所有文件 `backed_up` + 无阻止项 | 0 |
| `likely_safe` | quick 或 offline，且无 `not_safe`、无 `incomplete` 项 | 1 |
| `not_safe` | 存在任何已确认未备份/不一致/超范围文件 | 1 |
| `incomplete` | 存在无法判定的文件、NAS 不可达、账本不完整、源卡变化、outbox 未推送 | 1 |
| `error` | 无法开始核验：配置、路径、多卡歧义、非相机卡、后端不支持 | 2（用法）/ 1（非相机卡） |

`error` 只表示“还没能开始有效核验”；一旦已经开始逐文件判定，NAS 不可达、账本段不完整、文件读不到都归入 `incomplete`，避免把环境故障和文件缺失混为一谈。优先级：`error > not_safe > incomplete > likely_safe > safe`。只要存在一个已确认缺失的文件，即使还有无法读取的文件，也报告 `not_safe`，因为结论已经明确：不能格式化。

### 5.3 `ignored`、视频与侧车策略

`ignore` 是用户显式“不要上传”的动作，默认视为用户已经接受该文件没有 NAS 副本，因此不阻止 `safe`；只在 `ignored` 且确实无位置时生效。如果该哈希有已存在的位置，本来就按 `backed_up` 处理。`forgotten` 永远阻止 `safe`。报告仍会显示 ignored 数量；`--strict-ignored` 把 ignored 且无位置的文件视为未备份，是更严格的可选模式，不是默认行为。

`verify-card` 始终扫描视频，不受 `media.include_videos` 影响。原因是用户要格式化的是整张卡，不是“当前配置愿意同步的那部分”；如果配置关闭了视频，视频不会被上传，核验时应显示为 `not_uploaded`，而不是静默从统计中消失。报告会附带警告，提示用户要么开启视频同步，要么显式接受视频不备份。

侧车文件（XML/THM/LRV/SRT/XMP 等）默认不复制，`verify-card` 只统计数量和扩展名，并写明侧车不在本工具备份范围内。侧车存在不阻止 `safe`，因为这是项目既定同步契约。未知扩展名只记录数量，不参与结论。若未来需要“侧车也安全才算安全”，再评估严格侧车模式。

---

## 6. 命令、路径与锁边界

命令语法、参数、人类可读输出、JSON schema、警告代码和退出码以 [`../../user/commands.md`](../../user/commands.md) 为准。设计需要记住的边界：

- 提供 `PATH` 时必须存在且是目录，否则用法错误；未提供 `PATH` 时枚举候选挂载点，用 `balanced` 策略识别相机卡（视频始终参与识别），0 张报错，1 张使用，多张要求显式指定。
- 不提供 `--format` / `--erase` / `--eject`：本命令永远不写卡、不卸载；不提供 `--fix` / `--upload` / `--adopt`：修复动作由其他命令负责；不提供 `--full-hash`：默认就是完整哈希。
- 使用本地操作锁并阻塞等待，避免和正在进行的同步同时读取卡、同时改清单/账本缓存。full 模式可能持续较长时间，期间插入的新卡会等待；建议在两次拍摄之间运行。
- 在线模式使用严格拉取：不创建远端账本目录，但会重新下载段并更新本地镜像/缓存；始终强制校验边车，忽略 `ledger.verify_segments: false`。远端账本根不存在且本地镜像也为空时按空账本处理；本地镜像已有段但远端账本根丢失时报告 `incomplete`，不据本地镜像给出 `safe`。
- outbox 非空时警告并至少 `incomplete`，因为远端账本可能缺少本地事件；不自动推送，保持只读。

---

## 7. 详细流程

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

关键步骤边界：

- **扫描卡片**：需要两个范围。同步范围复用同步扫描器规则，保证与 `sync` 的扩展名、大小写、系统目录跳过、深度规则一致；全卡范围遍历整张卡，找出受支持媒体、侧车、未知扩展名，排除已在同步范围中的路径，剩余即为 `out_of_scope`。始终包含视频；不读 EXIF、不读内容，只 stat；不跟随符号链接；全卡遍历跳过系统目录。
- **计算内容身份**：full 模式对每个文件记录大小/mtime 快照，以块读取计算 SHA-256，读取后复核快照；不一致记为 `changed_during_scan`，打开/读取失败记为 `unreadable`。不复制到本地缓存、不暂存、不上传。quick 模式不读内容，只按第 4.2 节条件判断清单条目；不使用 L1 元数据推断，不读 EXIF。
- **对照账本**：一个哈希可能有多个位置，任意一个位置存在且大小匹配即可。大小校验使用账本事件的 `size`；事件没有 `size` 时只校验存在。位置比较默认大小写敏感；后端声明大小写不敏感时按不敏感比较，若出现仅大小写不同的多个远端文件则记为 `unknown` / `incomplete`，不猜测。远端目录列举失败时不把文件判为 `missing_on_nas`，而是整体 `incomplete`，避免把“NAS 暂时不可达”误报成“文件丢失”。
- **复核源卡**：再次检查挂载点存在并识别卡片身份；如果 `card_id` / 容量与开始时不同，或挂载点消失，整体 `incomplete`，不返回 `safe`；不自动重新同步、不自动卸载。
- **汇总输出**：统计各状态数量，按优先级选择结论；机器输出完整结果，人类输出先给摘要再按状态列出有限问题条目；日志固定英文，不污染 stdout。

---

## 8. 边界与失败矩阵

| 场景 | 判定 | 说明 |
|---|---|---|
| 所有文件已上传、NAS 位置存在、大小一致 | `safe` | 默认 full + 在线 |
| 一个文件哈希不在账本 | `not_safe` / `not_uploaded` | 需要 `sync` |
| 一个文件 `forgotten` | `not_safe` / `forgotten` | 需要 `sync` 重新上传 |
| 一个文件 `ignored` 且无位置 | `safe` / `ignored` | 默认放行；`--strict-ignored` 时 `not_safe` |
| NAS 文件被删除，账本仍有 uploaded | `not_safe` / `missing_on_nas` | `restore` 或重新同步 |
| NAS 文件被手工改名/移动 | `not_safe` / `missing_on_nas` | `reconcile` / `audit --hash --adopt` 修复后重试 |
| NAS 同名文件大小不一致 | `not_safe` / `remote_size_mismatch` | 可能截断/替换；需审计 |
| 卡上文件内容变了但同名同大小 | `not_safe` / `not_uploaded` | 新内容未上传 |
| 哈希期间文件被修改 | `incomplete` / `changed_during_scan` | 停止写入后重试 |
| 文件读取失败/权限错误 | `incomplete` / `unreadable` | 可能卡故障；不要格式化 |
| 卡片中途拔出 | `incomplete` / `source_changed` | 重新插入后重试 |
| NAS 不可达 | `incomplete` / `nas_unreachable` | 检查网络/主机密钥，或用 `--offline` |
| 账本段拉取不完整 | `incomplete` / `ledger_incomplete` | 不猜测；修复后重试 |
| NAS 账本根丢失但本地镜像有段 | `incomplete` / `ledger_incomplete` | `detail` 指明远端账本根缺失；账本是真相，先恢复/重建账本 |
| 被攻陷的 NAS 伪造账本、边车与同大小文件 | 可能误报 `safe` | 不提供可信备份证明 |
| outbox 有未推送事件 | `incomplete` / `outbox_pending` | 先运行 `status` 推送 outbox |
| 侧车文件存在 | 警告 | 不阻止 `safe`，但明确不覆盖 |
| 未知扩展名存在 | 警告 | 不参与结论 |
| 0 字节媒体 | 警告 | 不阻止 `safe` |
| 卡外专业视频目录 | `not_safe` / `out_of_scope` | 本工具不同步该目录 |
| `media.include_videos: false` 且有视频 | `not_safe` / `not_uploaded` | 视频未备份，配置需调整 |
| quick 清单缺失/未验证/权限异常 | `incomplete` / `unverified` | 重新运行 full |
| quick 同大小同 mtime 替换 | 可能 `likely_safe` | full 重新哈希后为 `not_uploaded` |
| offline 且 `present=1` | `likely_safe` | 未实际检查 NAS |
| offline 且 `present=NULL` | `incomplete` / `presence_unknown` | 先对账或在线核验 |
| 多张相机卡且未指定路径 | `error` | 要求显式 `PATH` |
| 非相机卡 | `error` | 不对普通 U 盘给安全结论 |
| 空 DCF 卡（识别为相机卡，0 个媒体） | `safe` | 没有可丢失内容 |
| 文件名仅在大小写不同 | 按后端能力处理；歧义 → `incomplete` | 不猜测 |
| 月度目录/平铺混存、多机账本 | 正常 | 位置来自账本，不依赖布局 |
| 事件缺少 `size` / `kind` | 只校验存在 / 按 photo 处理 | 与账本兼容规则一致 |

---

## 9. 性能、资源与安全不变量

full 模式读取整张卡一次，吞吐取决于读卡器；不复制到本地缓存，不写 NAS，不占用额外磁盘空间；内存中只保留文件清单（路径、大小、哈希、状态）；远端目录列举通常远快于哈希；quick 模式只做 stat 和清单查询；full 模式按文件顺序处理，不并行，避免读卡器争用和复杂度。

只读与安全不变量：

1. 源卡只以只读方式打开，绝不写入、删除、改名、格式化。
2. 不调用卸载、弹出、mount/umount。
3. 不追加账本事件，不修改账本段，不删除 outbox。
4. 不运行 `reconcile`，不把核验结果写回 `present`、`checked_ts`、清单 `verified_ts`；拉取账本时按现有事件回放更新本地缓存不在此限。
5. 本地账本镜像、SQLite 缓存可被刷新（这是缓存，不是真相）；quick 模式打开清单时允许 schema 初始化，但不更新清单业务字段。
6. 逐文件核验不读取 EXIF；卡片识别只读取少量样本头部用于判定，不把 GPS 输出到报告或日志。
7. 不把照片内容、GPS、密钥写入日志或机器输出。
8. 任何异常都转换为结构化结果，不把 traceback 直接抛给用户。

full 模式哈希使用独立安全打开与快照复核路径，而不是复用会吞掉异常且不检测文件变化的批量哈希入口；源文件以 `O_NOFOLLOW` 打开并复核扫描快照与读取前后一致性，避免扫描后路径被替换。具体文件安全原语见 [`../security-hardening.md`](../security-hardening.md) SEC-06。

已知残余风险：full 模式哈希的是“读取当时”的内容，读取期间文件若被修改会被捕获，但极端情况下仍可能读到混合内容；默认只校验 NAS 文件存在与大小，不校验远端内容哈希；quick 模式信任清单中曾完整哈希且元数据未变的条目，人为保留 size/mtime 修改内容无法发现；清单权限正常后被同用户恶意改写仍无法仅靠权限位发现；侧车文件不在保证范围内；账本本身若被误删/损坏，核验结论也随之失真；被攻陷的 NAS 或拥有账本写权限者可以伪造账本、边车与照片，`safe` 只在可信 NAS 前提下有意义。

---

## 10. 架构落点与实现入口

`verify-card` 是只读编排，放在 `sync/` 层：它需要 media、source、storage、target、ledger，但不创建配置、不初始化日志、不装配真实组件。注意 `sync/verify.py` 负责同步过程中的滚动校验，与本功能无关；核验流程位于 `sync/card_verify.py`。纯模型在 `core/verify.py`，全卡扫描在 `media/scanner.py`，严格拉取在 `ledger/client.py`，装配在 `app/runtime.py`，CLI 门面在 `app/services.py`，命令与输出在 `cli/commands/verify.py` / `cli/commands/verify_output.py`。完整包结构与依赖方向见 [`../architecture.md`](../architecture.md)；具体函数签名以代码为准。

---

## 11. 决策记录摘要

- 默认 full：误报安全代价不可接受；格式化前值得读一遍卡。
- `likely_safe` 不返回 0：避免脚本把未证明安全当成安全。
- `ignored` 默认不阻止 `safe`：`ignore` 是用户显式决定；需要严格结论时用 `--strict-ignored`。
- 侧车不阻止 `safe`：本工具明确不复制侧车；阻止会让大量卡永远无法安全。
- `out_of_scope` 阻止 `safe`：本工具没有备份这些媒体，不能替用户担保。
- 校验 NAS 远端大小：成本低，能发现截断/替换。
- 默认不校验 NAS 远端哈希：成本高，且不能防御被攻陷 NAS；由 `audit --hash` 负责。
- 不新增 verify-card 远端全量哈希模式：与 `audit --hash` 成本/信任边界相同。
- 扫描整张卡找范围外媒体：专业视频目录必须被发现，否则会误报安全。
- 不更新清单 `verified_ts` / `present`：保持只读。
- 不指定路径时只处理唯一相机卡：降低多卡歧义。
- 不提供一键绕过超范围检查的开关：避免用户绕过最重要的安全检查。
- 机器输出包含全部 issues：机器消费者需要完整清单；人类输出再截断。
- 引入 `schema_version`：新命令 schema 较复杂，便于未来演进。
- 持有阻塞操作锁：与同步/维护命令互斥，避免并发读卡与缓存写入。
- 0 字节媒体警告但不阻止：没有可丢失内容，但提示异常。

---

## 12. 测试与验收入口

自动化测试覆盖 full/quick/offline、账本状态矩阵、远端大小、ignored 策略、超范围媒体、侧车、读取失败、源卡变化、严格拉取错误、只读不变性与 CLI 输出；测试分层与门禁见 [`../testing.md`](../testing.md)。本文不维护测试文件清单、测试数量或覆盖率数字。

实机验收已在真实相机卡上完成 full/quick/offline 主路径，确认只读、不写卡、不写账本；破坏性分支（NAS 删除、卡中途拔出等）由临时目录和自动化测试覆盖，未在真实数据上执行。详细验收缺口与后续硬件场景见 [`../roadmap.md`](../roadmap.md)；用户操作与输出解释见 [`../../user/commands.md`](../../user/commands.md) 和 [`../../user/ledger-and-recovery.md`](../../user/ledger-and-recovery.md)。

---

## 13. 一句话总结

`verify-card` 是“格式化前的只读安检”：默认现场完整哈希卡上每个受支持媒体文件，逐文件对照 NAS 账本与远端位置；只有全部证明存在且一致时才返回 `safe`。它不修复、不上传、不写卡、不写账本，`quick` / `offline` 只提供明确标注的有限结论。在线结论以受信任的 NAS 账本和目录状态为前提，被攻陷的 NAS 不提供可信备份证明。
