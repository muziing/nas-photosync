# 上传安全设计：落盘、不覆盖与上传后校验

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-20
> 相关文档：
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](../development.md)（开发手册）、
> [`ledger-design.md`](ledger-design.md)（账本与恢复语义）、
> [`fast-skip-design.md`](fast-skip-design.md)（源卡滚动校验）

---

## 1. 要解决的问题

NAS PhotoSync 的同步目标是“可信拷贝”，而不是“命令返回 0 就算成功”。
下面三类问题必须在写 `uploaded` 事件之前解决：

1. **本地缓存可能没有真正落盘**：断电或内核崩溃后，最终缓存文件可能是
   零长度或部分内容；
2. **远端同名文件可能被覆盖**：`mv` 默认覆盖最终文件，一旦内容不同就是
   数据丢失；
3. **只看传输命令退出码**：网络、远端文件系统或磁盘错误可能在命令成功
   返回后仍然造成内容损坏。

三者共同构成“上传安全底线”，任何一项失效都可能导致账本记录的内容与
NAS 上实际文件不一致。

---

## 2. 本地 staging 落盘

### 2.1 写入顺序

启用本地缓存（`transfer.strategy: stage` 或 `auto`）时，照片分两步写入缓存
目录。第一步只复制并计算哈希，第二步才落盘：

```text
stage（候选照片，含已处理照片）：
写 <seq>-<basename>.part → flush
  → 复制过程中内联计算 SHA-256
  → 用哈希过滤已处理/重复内容
  → 不需要上传：直接删除 .part（不 fsync、不读回）

commit（确认要上传的照片）：
os.fsync(file)
  → 重新读取 .part 并计算 SHA-256
  → 与复制时计算的源哈希比较
  → os.replace(.part, <seq>-<basename>)
  → fsync(session_dir)
```

这样候选照片只从源卡完整读取一次，复制阶段得到的哈希直接用于去重、清单、
账本和上传校验；被过滤掉的照片不会 commit 为最终缓存对象，也不做 fsync 或
读回校验，临时 `.part` 会直接删除。

`<seq>` 是会话内递增的固定宽度序号。相机卡允许不同 DCIM 子目录出现同名
文件（如 `100CANON/IMG_0001.JPG` 与 `101CANON/IMG_0001.JPG`，或拍摄 9999
张后目录编号滚动）。会话目录是扁平的，若直接用 basename，后一个文件会
覆盖前一个的暂存内容，导致缓存对象记录的哈希与实际字节不一致，甚至把
错误哈希写进账本。序号前缀保证落盘名唯一；原始 basename 仍保留在
缓存对象的 `filename` 字段中，供重命名、账本 `src` 和 journal 使用。

### 2.2 为什么需要二次哈希

复制时计算的哈希来自源文件读取过程，只能证明“读到的字节”；不能证明
这些字节已经完整写到本地磁盘。commit 阶段重新读取临时文件并比较哈希，
可以发现：

- 本地磁盘写入错误；
- 文件系统或驱动返回短写；
- 本地副本与读取到的源内容不一致。

读回校验只对确认要上传的照片执行：已处理照片的数据可能停留在页缓存中
就被删除，没有必要为它支付落盘和读回成本。

源文件在同步期间被替换或截断，由 2.4 节的 stat 快照检查处理。

失败时删除 `.part`，该照片按缓存失败处理，不进入上传批次。

本地缓存与敏感状态文件的安全约束（SEC-06）：缓存根目录与会话目录为 `0o700`，
`.part` 与最终缓存照片为 `0o600`；`.part` 以 `O_CREAT|O_EXCL|O_NOFOLLOW` 打开，
预置符号链接不会写穿目标；源文件与暂存副本以 `O_NOFOLLOW` 打开并校验为普通
文件，清理前只删除确认是普通文件的临时路径。

### 2.3 平台差异

- POSIX：文件和目录都执行 `fsync`；
- Windows：文件执行 `fsync`，目录 fsync 跳过（系统不允许按普通方式
  打开目录同步）；
- 直接上传模式（`transfer.strategy: direct`，或单个超大候选自动回退直传）
  不写本地文件，因此没有本地 rename 和 fsync；远端校验仍然生效。

实现位置：

- `src/nas_photosync/platforms/fs.py`：`fsync_directory`、`atomic_replace`；
- `src/nas_photosync/sync/cache.py`：`stage_photo`、`commit_staged`、`discard_staged`。

### 2.4 源卡中途变化

相机卡正常写卡时，文件在拔卡前已经写完；但同步过程中仍可能发生：

- 文件被相机或外部工具继续写入；
- 文件被截断或删除；
- 卡被拔出，甚至换了一张卡挂到同一挂载点。

处理分三层：

1. **扫描与打开源文件前/后**：扫描阶段记录 `size`/`mtime_ns`/`inode`/`device`
   快照；`stage_photo`、`PhotoScanner.calculate_hashes` 与 `verify-card` 的
   `_hash_photo` 均以 `O_NOFOLLOW` 打开源文件，并通过已打开 fd 的 `fstat`
   校验快照（大小、mtime、inode、device）与读取前后一致性；不一致或源路径
   被替换为符号链接时拒绝该文件，删除 `.part`，不写账本；
2. **直传模式上传前**：`upload_direct` 的 `_source_unchanged` 以
   `O_NOFOLLOW` 打开源文件并用 `photo_stat_mismatch` 校验 size/mtime/
   inode/device 与扫描快照一致；不一致、符号链接或无法读取的文件跳过并计入
   失败；候选哈希读取失败时整次同步返回 `upload_failed`，不会当作“没有新照片”
   静默成功；
3. **直传传输与最终放置前**：`UploadItem` 通过 `O_NOFOLLOW` 记录
   size/mtime/inode/device 快照，`_finalize_item` 再次用 `O_NOFOLLOW` 校验，
   变化时删除远端临时文件，不放置最终文件；WebDAV 从已校验 fd 流式 PUT 并在
   请求后复核同一 fd 的元数据快照，SFTP 在传输前后以 `O_NOFOLLOW` 复核源
   快照并拒绝符号链接或传输期间被替换的本地源文件。

卡片身份在上传前再次识别：`card_id` 或容量/卷标变化时返回
`SOURCE_CHANGED`，不开始上传；上传完成后再次识别变化只记录 WARNING，
已校验成功的文件仍按成功处理。

单文件变化按“单文件失败、继续其他文件”处理；只有上传前确认换卡才中止
整次同步。该检查能发现正常的写入/截断/换卡，不承诺对抗“人为保留
size/mtime 的原地修改”，后者属于 fast-skip 已声明的对抗性边界。

### 2.5 缓存空间与保留策略

有效缓存上限取配置上限与剩余空间中的较小值：

```text
min(cache.max_size_gb, 可用空间 - cache.min_free_gb)
```

- `cache.max_size_gb` 限制单次同步的峰值占用，超出时自动分批；
- `cache.min_free_gb` 保证复制期间系统始终留有可用空间；
- 结果不大于 0 时返回 `local_cache_full`，在复制前失败，不创建暂存文件。

清理时机按批次判断，必须同时满足：

- 本批全部上传成功；
- 每个成功文件都通过 `size` 或 `hash` 校验（`transfer.verify.mode: off`
  视为未校验）；
- 暂存没有失败，源卡没有变化；
- `cache.cleanup_on_success: true`。

任一条件不满足就保留该批 session，并在日志中记录原因。启动下一次同步时，
超过 `cache.retention_days` 的旧 session 会被删除（`0` 关闭
自动清理）；当前 session 永不删除；清理失败只记 WARNING。清理只处理符合
会话命名模式（`<YYYYMMDD_HHMMSS>[-<uuid8>][-batch<NNN>]`）的子目录，避免
`cache.dir` 误配到主目录等位置时删除无关目录。

直传模式（`transfer.strategy: direct`）不会创建 staging 目录。

---

## 3. 目标文件不覆盖

### 3.1 候选名规则

最终文件名由“拍摄时间 + 规范化后的原文件名”确定。原文件名先经过
`core/filenames.py` 的统一安全规范化：

- 含控制字符（换行、回车、NUL、ESC 等）、非法 UTF-8 字节（surrogateescape
  代理项）或路径分隔符（`/`、`\`）的卡片文件在扫描入口跳过并告警，不进入
  缓存或上传；直接调用重命名器/缓存入口时同样拒绝（fail-closed）；
- Windows 非法可打印字符（`: < > " | ? *`）与 glob 通配符方括号（`[`、`]`）
  替换为 `_`，去掉尾随空格和点；Windows 保留设备名（`CON`、`NUL`、`COM1`
  等）前加 `_`；
- 超长原名按 UTF-8 字节截断，保留扩展名并追加 8 位摘要后缀；为重命名前缀
  与冲突计数器预留 24 字节，确保最终单个文件名不超过 255 字节；
- 缓存暂存名同样经过规范化并预留 `.part` 后缀长度，避免暂存路径携带
  控制字符或超过文件系统限制。

不可信文本进入终端或日志前统一转义（SEC-11）：

- `core/filenames.py` 的 `escape_control_characters` 把 `\n`、`\r`、`\t`
  转义为可见的 `\n`/`\r`/`\t` 文本序列，把其他 C0/C1/DEL 控制字符、
  Unicode 行分隔符、代理项与 `Cf` 格式控制字符（如双向文本覆盖符）转义为
  `\xNN`/`\uNNNN`/`\UNNNNNNNN`；普通路径（包括 Windows 反斜杠路径与中文）
  保持原样可读；
- `preview`、`verify-card`、`inspect`、`status`、`reconcile`、`audit`、
  `restore`、`ignore`、`system`、`doctor`、`config`、`ledger` 等人类可读
  输出与 udev helper 输出在打印前转义文件名、路径、DCF/EXIF 文本、卡标识
  与错误信息；所有 `--json` 输出保持合法 JSON（标准 `\uXXXX`/`\n` 转义），
  解析后仍是原始文本；
- `app/logging.py` 的 `SafeFormatter` 转义消息参数、异常与堆栈文本中的
  控制字符（堆栈换行同样转义，只保留 logging 自身的结构分隔）；CLI 入口
  在配置加载前还为 `logging.lastResort` 安装同一安全格式化器，避免锁冲突等
  早期错误日志输出原始控制字符；
- `ExifGpsFilter` 丢弃 `exifread` 及其子 logger 中命中 `gps`、`serial`、
  `owner`、`artist`、`copyright`、`uniqueid`（大小写不敏感，含参数插值）
  的记录；`media/exif.py`、`media/heif.py`、`media/timezone.py` 以及扫描/预览
  中的 EXIF/GPS 异常日志只记录异常类型，不拼接第三方异常文本，避免带出坐标
  或敏感字段。

SFTP 批处理构造不再拼接未转义字符串：`put`/`get` 参数先拒绝控制字符、
双引号、反斜杠、glob 通配符与 `..` 段，再用双引号引用；`run_sftp_batch`
额外拒绝空行或含控制字符的命令。所有平台的文件上传统一使用 `sftp put`，
不再使用旧版 OpenSSH `scp` 的远端 shell 路径语义。SFTP 其他远端 shell
命令统一强制绝对 POSIX 路径并使用 `--`（如 `mkdir -p --`、`find --`、
`rm -f --`、`mv -f --`）；本地 `exiftool` 导入改用 argv 列表并加 `--`，
移除 `LocalBackend.run_shell`（SEC-08）。

若规范名已被占用，按下面顺序寻找可用名字：

```text
YYYYMMDD_HHMMSS_mmm_原名.ext
YYYYMMDD_HHMMSS_mmm_原名__<内容哈希前 8 位>.ext
YYYYMMDD_HHMMSS_mmm_原名__<内容哈希前 8 位>_2.ext
...
```

内容哈希后缀是确定性的：同一内容重复上传时总是得到同一组候选名，因此
“上传成功但账本未写”的崩溃恢复可以复用已有文件，而不会不断生成新名字。

### 3.2 原子不覆盖

- 优先使用 `ln temp final && rm temp`：硬链接创建是原子的，目标存在时
  返回失败，没有“先检查再改名”的竞态窗口；
- 文件系统不支持硬链接时回退 `mv -n`，并检查临时文件是否消失；
- WebDAV 后端先 `PROPFIND` 检查最终路径是否存在，再用绝对 `Destination` +
  `MOVE Overwrite: F`；目标存在返回 `412` 视为已存在；服务端不支持 MOVE 时
  安全失败，不退化为覆盖式放置；
- 任何情况下都不使用会覆盖目标文件的裸 `mv` 或覆盖式最终放置；
- 远端改名超时/断连/5xx 后，根据最终文件与临时文件是否存在判断结果并按
  配置安全重试，见 3.8 节；
- 最终文件位于 `YYYY-MM` 子目录时，上传前先创建目标目录；临时文件仍放在
  `.temp` 第一层；
- 临时文件名在配置了 `ledger.host_id` 时为
  `<host_id>-<run_id>-<最终 basename>`，`run_id` 每次上传器实例随机生成；
  两台机器同时上传同名目标时不会共用同一个 `.temp` 文件；
- basename 过长时使用 SHA-256 截断，保证不超过常见文件系统的文件名限制。

### 3.3 已有文件复用

- 规范名已存在时，先比较文件大小；
- **冲突复用始终比较远端 SHA-256**，不再依赖 `transfer.verify.mode`；默认
  `size` 模式下也不会把同大小不同内容误判为同一张；
- 目标端 SHA-256（SFTP 为远端 `sha256sum`，本地后端为进程内计算，WebDAV 为
  流式 GET 到客户端计算）不可用、超时或失败时拒绝复用，继续尝试哈希后缀；
- 比较必须使用完整远端路径，不能只用相对名，否则月度目录下会查错位置；
- 一致时视为幂等重试：删除临时文件，直接使用已有名字写账本；
- 不一致时继续尝试哈希后缀候选名；
- 没有内容哈希的调用方遇到冲突时直接失败，拒绝猜测或覆盖。

### 3.4 账本记录

账本 `name` 必须是实际使用的最终相对路径，而不是最初生成的规范名；
月度布局包含 `YYYY-MM/` 前缀。`UploadResult.remote_name` 由上传结果回填，
账本事件据此写入。

### 3.5 多主机并发边界

- 最终文件通过原子不覆盖放置，两台机器并发写同一目标不会覆盖已有文件；
- 相同内容会复用已有目标，不同内容会生成哈希后缀；冲突复用始终比较内容
  哈希，不依赖默认 `size` 模式；
- 远端临时文件按 `host_id` + `run_id` 隔离，不会互相覆盖；
- 当前**没有跨主机锁/claim**：同一张物理卡不会同时插入两台机器，真实并发
  通常是多台机器各自同步不同的卡，或同一张卡在前一跳账本段尚未同步到 NAS
  时转移到另一台机器；这些情况可能重复传输相同内容并追加重复的 `uploaded`
  事件，但不会覆盖已有文件；配置一致时相同内容会复用同一个最终路径，只有
  时区或目录布局等配置不一致时才可能生成内容相同、路径不同的文件；账本按
  `(rev, ts, host)` 合并，状态不会被破坏；
- 因此当前承诺是“不损坏、不误复用”，不是“跨主机去重”；跨主机锁/claim
  只能减少额外读取、传输和重复事件，不是正确性前提，当前作为低优先级候选；
- 冲突候选名上限为 100，超过后该照片失败，不会无限生成名字；
- 校验、改名或传输失败时会尽力删除临时文件；中断残留由下次同步按 journal
  和过期阈值清理，见第 7 节。

### 3.6 目标目录可写预检

在拉取账本之后、计算照片哈希之前，上传器检查 NAS 照片根目录：

- 目录存在：检查自身是否可写；
- 目录不存在：向上找到最近的已存在祖先目录并检查其是否可写，因为上传器会
  用 `mkdir -p` 创建完整路径；
- 远端明确不可写：返回 `TARGET_UNWRITABLE`，退出码 1，发送 critical
  通知；udev 模式同样按失败处理，不按良性跳过；
- 无法判断（SFTP 命令失败/输出异常、WebDAV 权限集查询失败或服务端未返回
  `current-user-privilege-set`）：只记录 WARNING 并继续，避免受限 shell、
  临时网络错误或服务端能力差异造成误判，真正上传时仍会再次失败。

### 3.7 源卡只读契约

程序对源卡只读：

- 不写入、不截断、不删除、不重命名源文件；
- 不修改源文件权限或时间戳；
- 不格式化、不擦卡；同步后的“卸载”是操作系统卸载，不是擦除。

该契约由 `tests/integration/test_read_only_card.py` 用受保护的
`open`/`io.open` 和卡内文件快照验证；扫描、EXIF 读取、卡片识别和本地
缓存复制都不得以写模式打开源卡路径。

### 3.8 远端改名超时与重试

配置：

```yaml
transfer:
  rename:
    timeout_sec: 60        # 单次改名尝试超时（秒）
    retries: 1             # 首次失败后的额外重试次数；0 表示不重试
    retry_backoff_sec: 1.0 # 每次重试前的固定等待（秒）
```

字段规则：

- `timeout_sec` 必须为正数，默认 `60`；
- `retries` 必须为非负整数，默认 `1`（总共最多尝试 2 次）；
- `retry_backoff_sec` 必须为非负数，默认 `1.0`，允许 `0`；
- 非法值回退默认值并记录 warning；配置装配为上传引擎的 `RenamePolicy`。

实现范围仅限照片最终放置 `place_no_overwrite`；账本段
`write_text_atomic`（`Overwrite: T` / `mv -f`）仍沿用后端默认超时和既有
outbox 重试机制，不在本策略内。

#### 3.8.1 后端单次尝试与状态分类

`place_no_overwrite(temp, final, timeout=...)` 返回四种状态：

| 状态 | 含义 |
|---|---|
| `new` | 确认最终文件由本次操作创建，临时文件已消费 |
| `exists` | 确认最终文件存在且未覆盖；交给上层冲突复用或哈希后缀 |
| `retry` | 不确定错误后探测确认：临时文件存在且最终文件不存在，可安全重试 |
| `error` | 明确失败或状态无法判断，不自动重试 |

SFTP 与 WebDAV 对“结果不确定”的错误（超时、连接中断、SFTP 传输级非零
退出、HTTP 408/429/5xx）执行短超时探测（10 秒级）；探测并不把“探测失败”
当成“不存在”：

| 最终文件 | 临时文件 | 分类 |
|---|---|---|
| 存在 | 不存在 | `new`（改名实际成功，记录 warning） |
| 存在 | 存在 | `exists`（不覆盖，转冲突复用/哈希后缀） |
| 不存在 | 存在 | `retry` |
| 不存在 | 不存在 | `error`（不猜测成功） |
| 探测失败 | — | `error`（不重试） |

401/403、405/501、412、400/409、413/507、重定向等明确响应直接返回
`exists` 或 `error`，不执行探测与重试；Local 后端的硬链接操作立即完成，
忽略超时且不会返回 `retry`。

#### 3.8.2 上传引擎重试与幂等边界

`UploadEngine._try_place_no_overwrite` 按 `RenamePolicy` 循环：

1. 每次尝试把 `timeout_sec` 传给后端；
2. 收到 `new` / `exists` / `error` 立即返回；
3. 收到 `retry` 且仍有次数时记录英文 warning（目标路径、尝试次数、超时、
   原因），等待 `retry_backoff_sec` 后重试同一临时文件；
4. 次数耗尽返回 `error`，消息包含总尝试次数与最后一次原因。

安全边界：

- 每次重试仍只使用 `ln` / `mv -n` / `MOVE Overwrite: F`，绝不覆盖最终文件；
- 只有探测确认“临时文件仍在、最终不存在”才重试；最终文件存在时坚决不覆盖；
- 重试不重新上传字节；
- 探测失败或两者都不存在时立即失败；即使实际已成功，下一次同步也会
  通过确定性候选名 + 完整 SHA-256 冲突复用安全恢复；
- 最坏耗时约为
  `尝试次数 × timeout_sec + 探测耗时（每次最多约 20 秒）+
  (尝试次数 - 1) × retry_backoff_sec`，默认配置约 161 秒。

---

## 4. 上传后校验

### 4.1 配置

```yaml
transfer:
  verify:
    mode: size          # off | size | hash | sample
    sample_percent: 10  # 仅 sample 使用
  remote_fsync: auto    # auto | off
```

历史值 `auto` 已废弃：配置加载时记录告警并回退默认的 `size`，不再按 `off`
静默处理。

- `off`：不校验内容，只依赖传输命令退出码；
- `size`：比较远端文件大小（默认）；
- `hash`：校验远端文件 SHA-256 并与内容哈希比较（`local`/SFTP 在目标端计算，
  WebDAV 无服务端哈希时流式下载到客户端计算）；
- `sample`：所有文件比较大小，按内容哈希做确定性抽样后对部分文件计算
  SHA-256（WebDAV 抽中文件同样通过流式下载计算）。

`size` 与 `off` 无法发现“大小相同但内容不同”的损坏；需要强一致性时使用
`hash`。冲突复用不受该模式限制：目标已存在时始终比较远端 SHA-256，
`size` 模式也不会把同大小不同内容误判为同一张。

### 4.2 校验时机

```text
上传到 .temp
  → 可选远端 sync -f
  → 校验临时文件（大小/哈希）
  → 原子不覆盖改名
  → 写 uploaded 事件
```

校验在改名前完成，因此最终目录里不会出现“已改名但未验证”的文件。
任一步失败都不写账本，下次重试。

### 4.3 哈希命令与超时

- SFTP 远端使用 `sha256sum -z`，以 NUL 分隔输出，兼容包含空格或换行的
  文件名；WebDAV 使用流式 GET 在客户端计算 SHA-256，`audit --hash` 的
  元数据查询与流式下载还受客户端固定连接/读空闲超时约束；
- 哈希超时按文件大小估算：`size / 20 MiB/s + 60` 秒，下限 300 秒，
  上限 3600 秒（上传后校验与冲突复用调用后端 `sha256()` 时使用同一预算）；
- `size` 校验使用固定短超时；
- 传输阶段的超时独立配置，见第 6 节。

### 4.4 远端 fsync

- 每批上传后尝试一次 `sync -f`，覆盖本批临时文件；
- NAS 不支持时记录 debug 日志并禁用本次运行后续尝试；
- WebDAV 后端没有 fsync 原语，`sync_paths()` 为空操作并记录 debug 日志；
  落盘持久性由服务端负责，属于该后端的已知能力差异；
- 远端 fsync 失败不影响上传结果；读回校验才是最终兜底。

### 4.5 账本门控

`_events_from_results()` 只接受 `success and verified` 的上传结果。
`off` 模式的成功结果也会标记为 `verified=True`、`verification="none"`，
表示“没有内容校验但允许记账”。`SyncResult` 分别统计：

- `verified`：通过 SHA-256 校验；
- `size_only`：仅通过大小校验；
- `failed`：传输或校验失败；
- `verification_mode`：本次使用的模式。

---

## 5. 失败模式

| 故障点 | 结果 |
|---|---|
| 本地缓存写入失败或 fsync 失败 | 该照片不进入上传批次，无账本事件 |
| 本地副本二次哈希不一致 | 删除 `.part`，该照片失败，无账本事件 |
| 远端临时文件校验失败 | 不改名、不记账本，下次重试 |
| 改名超时/断连/5xx，探测确认临时仍在且最终不存在 | 按 `transfer.rename.retries` 重试，仍不覆盖最终文件 |
| 改名探测失败或结果无法判断 | 立即返回错误、不猜测成功；下次同步靠冲突复用或哈希后缀恢复 |
| 改名重试耗尽 | 该照片失败并尽力清理临时文件，不写账本 |
| 最终文件重名且内容不同 | 使用哈希后缀新名，不覆盖已有文件 |
| 改名成功但账本未写入 | 下次重试时识别同内容最终文件并复用 |
| 传输或校验失败 | 尽力删除 `.temp` 临时文件，不写账本 |
| 进程中断留下 `.temp` | 下次同步按 journal 精确清理，并按年龄兜底清理 |
| 批次超时 | 记录日志后回退逐文件上传，单文件使用自己的超时预算 |

---

## 6. 大文件超时

### 6.1 配置

```yaml
transfer:
  timeout:
    mode: auto            # auto | fixed
    base_sec: 300
    min_speed_mib_s: 2.0
    max_sec: 21600
```

### 6.2 单文件计算

```text
fixed: base_sec
auto:  min(max_sec, base_sec + size / (min_speed_mib_s × 1 MiB))
```

- `auto` 是默认值；8 GiB 视频在 2 MiB/s 下约 4396 秒；
- `max_sec` 小于 `base_sec` 时自动抬高到 `base_sec`；
- `min_speed_mib_s <= 0` 时退化为只使用 `base_sec`，避免除零；
- 配置解析层负责非法值回退，上传器只消费已校验的
  `UploadTimeouts`。

### 6.3 批次超时

批量 SFTP 在一个进程里传输全部文件：

```text
batch_timeout = max(600, int(1.2 × Σ单文件超时 + 120))
```

批次超时后记录文件数、总大小和超时值，再回退逐文件上传；回退会重复传输
部分已完成的临时文件，这是失败路径上的可接受代价。

### 6.4 日志

- 批次开始：文件数、总 MiB、批次超时、超时模式与参数；
- 批次成功：总耗时和平均 `MiB/s`；
- 单文件回退成功：文件名、MiB、耗时、平均 `MiB/s`；
- 单文件失败/超时：文件名、耗时、大小、超时预算和错误；
- 不输出实时进度条；逐文件 finalize 使用 debug 日志，避免大批次刷屏。

### 6.5 连接保活

SSH 公共选项启用 `ServerAliveInterval=15`、`ServerAliveCountMax=4`，
链路假死约 60 秒内判定失败，避免在小时级超时里空等。

---

## 7. 临时文件与中断恢复

### 7.1 失败即删

以下情况都会尽力执行 `rm -f` 删除本次运行的远端临时文件：

- 传输失败或超时；
- 校验失败；
- 原子改名失败；
- finalize 过程中抛异常。

临时文件名不跟随月度子目录，始终放在 `.temp` 第一层；配置 `host_id` 时
使用 `<host_id>-<run_id>-<最终 basename>`，这样 `.temp` 仍是扁平结构，
SFTP 和清理逻辑不需要处理嵌套目录，同时多主机不会共用同一个临时文件。

不做字节级续传，因此保留半成品没有价值；保留反而会占用 NAS 空间。删除
失败只记 debug 日志，不影响上传结果。

### 7.2 过期清理

```yaml
transfer:
  temp:
    max_age_hours: 72   # 0 关闭
```

- 每次同步在第一批上传前执行一次；
- SFTP 后端命令：
  `find -- <remote>/.temp -maxdepth 1 -type f -mmin +N -print0`；使用 NUL
  分隔，兼容空格和换行文件名；`find -mmin` 不可用时记 debug 并跳过；
- `local` 后端直接遍历 `.temp` 目录并按文件 mtime 清理，不需要远端 `find`；
- 只接受 basename，拒绝路径分隔符，避免越界删除；
- SFTP 删除按 30 KB 命令长度分块，避免超过远端 shell 限制。

### 7.3 批次 journal

本地只追加 JSONL，默认位于 `state.journal_dir`（缺省为
`<state.ledger_dir 的上级>/journal`）下：

```text
<journal_dir>/<host_id>/<YYYYMMDDTHHMMSSZ>-<uuid8>.jsonl
```

```json
{"v":1,"type":"batch_start","batch":"...","remote":"/volume1/Photos","items":[{"id":0,"src":"DSC_0001.JPG","name":"2026-12/20261201_171230_000_DSC_0001.JPG","temp":"20261201_171230_000_DSC_0001.JPG","size":123,"hash":"...","cached":"/cache/..."}]}
{"v":1,"type":"item","id":0,"state":"uploaded","remote_name":"...","verify":"hash","existing":false,"error":null}
{"v":1,"type":"item","id":1,"state":"failed","error":"..."}
{"v":1,"type":"batch_end","uploaded":1,"failed":1,"seconds":30.2}
```

规则：

- `batch_start` 在上传前写入，记录初始远端相对路径和扁平临时文件名；
- 每张照片完成后追加 `item`；
- 本批全部成功时写 `batch_end` 并删除 journal；有失败时保留；
- 启动时读取所有 journal，未标记 `uploaded` 的项对应的临时文件名交给
  上传器精确删除；旧 journal 没有 `temp` 字段时回退使用 `name`；
- 超过 14 天的 journal 自动裁剪；
- journal 根目录与 `<host_id>/` 目录为 `0o700`，journal 文件为 `0o600`；
  journal 写入与读取使用 `O_NOFOLLOW` 并拒绝符号链接/非普通文件，删除前确认
  目标是普通文件；
- journal 是辅助状态：损坏行、权限错误、写入失败只记 WARNING，绝不阻断
  同步，也不是账本真相。

### 7.4 恢复语义

中断后重新同步的保证：

1. 已写账本的照片：快速跳过或账本元数据直接跳过；
2. 已改名但未写账本：内容哈希和确定性候选名让上传器复用最终文件，补写
   `uploaded`；
3. 只到 `.temp` 的照片：本次重新上传，残留先被清理；
4. 本地缓存目录：成功且校验通过的批次立即清理；失败、未校验或源卡变化
   时保留，超过 `cache.retention_days` 由下次同步启动时清理（见 2.5 节）。

不做的事：

- 字节级续传（`sftp reput`/rsync）；
- 多机 claim；当前仍按单机 + 本地锁运行。

---

## 8. 测试

- 本地缓存：只暂存不落盘、commit 的 fsync 顺序、二次哈希不一致、fsync 失败、
  同名文件唯一化、丢弃后无残留；
- 暂存阶段：候选只读一遍源卡、已处理/重复内容过滤、批次切分、失败计数、
  缓存保留与清理、清单记录；
- 缓存策略：有效上限与保留空间、空间不足提前失败、旧 session 按天数清理、
  未校验上传保留缓存、直传模式不创建缓存目录；
- 平台层：POSIX 目录 fsync、Windows 跳过、错误传播；
- 不覆盖与上传后校验：冲突候选、复用、校验模式、失败门控；
- 文件名安全：控制字符/路径分隔符拒绝、Windows 非法字符与保留名、尾随
  空格/点、超长截断、暂存 `.part` 长度限制、SFTP 批处理单条命令断言；
- 输出与日志安全：人类可读输出、JSON 输出、日志 formatter 对
  `\x1b`/`\r`/`\n`/代理项/格式控制字符的转义，以及 GPS/敏感 EXIF 日志过滤
  与异常文本不回显；
- 超时：固定/自动计算、上限、批次汇总、超时回退、吞吐日志、SSH 保活；
- 改名超时与重试：配置默认/非法回退、SFTP/WebDAV 四象限探测、探测失败不重试、
  `retry -> new/exists`、重试耗尽、退避等待、`retry -> exists` 冲突复用；
- 临时文件：按名称删除、路径拒绝、过期清理、find 不可用、失败即删；
- journal：批次生命周期、中断识别、损坏容错、过期裁剪、批次集成。
