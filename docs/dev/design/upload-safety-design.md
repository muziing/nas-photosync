# 上传安全设计：落盘、不覆盖与上传后校验

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-13
> 相关文档：
> [`docs/README.md`](../../README.md)（文档索引）、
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

启用本地缓存（`performance.use_local_cache: true`）时，每张照片按下面
顺序写入缓存目录：

```text
写 <name>.part
  → flush
  → os.fsync(file)
  → 重新读取 .part 并计算 SHA-256
  → 与复制时计算的源哈希比较
  → os.replace(.part, <name>)
  → fsync(session_dir)
```

### 2.2 为什么需要二次哈希

复制时计算的哈希来自源文件读取过程，只能证明“读到的字节”；不能证明
这些字节已经完整写到本地磁盘。二次读取临时文件并比较哈希，可以发现：

- 本地磁盘写入错误；
- 文件系统或驱动返回短写；
- 复制过程中源文件被替换（哈希变化）。

失败时删除 `.part`，该照片按缓存失败处理，不进入上传批次。

### 2.3 平台差异

- POSIX：文件和目录都执行 `fsync`；
- Windows：文件执行 `fsync`，目录 fsync 跳过（系统不允许按普通方式
  打开目录同步）；
- 直接上传模式（`use_local_cache: false`）不写本地文件，因此没有本地
  rename 和 fsync；远端校验仍然生效。

实现位置：

- `src/nas_photosync/platforms/fs.py`：`fsync_directory`、`atomic_replace`；
- `src/nas_photosync/sync/cache.py`：`_copy_and_hash`。

---

## 3. 目标文件不覆盖

### 3.1 候选名规则

最终文件名由“拍摄时间 + 原文件名”确定。若规范名已被占用，按下面顺序
寻找可用名字：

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
- 任何情况下都不使用会覆盖目标文件的裸 `mv`；
- 远端改名超时后，根据最终文件与临时文件是否存在判断结果，避免把成功
  误报为失败；
- 最终文件位于 `YYYY-MM` 子目录时，上传前先创建目标目录；临时文件仍放在
  `.temp` 第一层，文件名取最终 basename。

### 3.3 已有文件复用

- 规范名已存在时，先比较文件大小；
- 上传后校验模式为 `hash` / `sample` 时，再比较远端 SHA-256；
- 比较必须使用完整远端路径，不能只用相对名，否则月度目录下会查错位置；
- 一致时视为幂等重试：删除临时文件，直接使用已有名字写账本；
- 不一致时继续尝试哈希后缀候选名；
- 没有内容哈希的调用方遇到冲突时直接失败，拒绝猜测或覆盖。

### 3.4 账本记录

账本 `name` 必须是实际使用的最终相对路径，而不是最初生成的规范名；
月度布局包含 `YYYY-MM/` 前缀。`UploadResult.remote_name` 由上传结果回填，
账本事件据此写入。

### 3.5 已知边界

- `.temp/<最终名>` 在多机并发时仍可能同名竞争；当前按单机运行，后续
  多机 claim 项再解决；
- 冲突候选名上限为 100，超过后该照片失败，不会无限生成名字；
- 校验、改名或传输失败时会尽力删除临时文件；中断残留由下次同步按 journal
  和过期阈值清理，见第 7 节。

---

## 4. 上传后校验

### 4.1 配置

```yaml
upload:
  verify:
    mode: size          # off | size | hash | sample
    sample_percent: 10  # 仅 sample 使用
  remote_fsync: auto    # auto | off
```

- `off`：不校验内容，只依赖传输命令退出码；
- `size`：比较远端文件大小（默认）；
- `hash`：在 NAS 上计算 SHA-256 并与内容哈希比较；
- `sample`：所有文件比较大小，按内容哈希做确定性抽样后对部分文件计算
  SHA-256。

`size` 与 `off` 无法发现“大小相同但内容不同”的损坏；需要强一致性时使用
`hash`。冲突复用同样遵循该模式：`size` 只比较大小，`hash/sample` 还会
比较远端 SHA-256。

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

- 远端使用 `sha256sum -z`，以 NUL 分隔输出，兼容包含空格或换行的文件名；
- 哈希超时按文件大小估算：`size / 20 MiB/s + 60` 秒，下限 300 秒，
  上限 3600 秒；
- `size` 校验使用固定短超时；
- 传输阶段的超时独立配置，见第 6 节。

### 4.4 远端 fsync

- 每批上传后尝试一次 `sync -f`，覆盖本批临时文件；
- NAS 不支持时记录 debug 日志并禁用本次运行后续尝试；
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
| 最终文件重名且内容不同 | 使用哈希后缀新名，不覆盖已有文件 |
| 改名成功但账本未写入 | 下次重试时识别同内容最终文件并复用 |
| 传输或校验失败 | 尽力删除 `.temp` 临时文件，不写账本 |
| 进程中断留下 `.temp` | 下次同步按 journal 精确清理，并按年龄兜底清理 |
| 批次超时 | 记录日志后回退逐文件上传，单文件使用自己的超时预算 |

---

## 6. 大文件超时

### 6.1 配置

```yaml
upload:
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

以下情况都会尽力执行 `rm -f` 删除 `.temp/<最终 basename>`：

- 传输失败或超时；
- 校验失败；
- 原子改名失败；
- finalize 过程中抛异常。

临时文件名固定为最终 basename，不跟随月度子目录；这样 `.temp` 始终是
扁平结构，SFTP 和清理逻辑都不需要处理嵌套目录。

不做字节级续传，因此保留半成品没有价值；保留反而会占用 NAS 空间。删除
失败只记 debug 日志，不影响上传结果。

### 7.2 过期清理

```yaml
upload:
  temp:
    max_age_hours: 72   # 0 关闭
```

- 每次同步在第一批上传前执行一次；
- 远端命令：
  `find <remote>/.temp -maxdepth 1 -type f -mmin +N -print0`；
- 使用 NUL 分隔，兼容空格和换行文件名；
- 只接受 basename，拒绝路径分隔符，避免越界删除；
- `find -mmin` 不可用时记 debug 并跳过，不影响同步；
- 删除按 30 KB 命令长度分块，避免超过远端 shell 限制。

### 7.3 批次 journal

本地只追加 JSONL，位于：

```text
<ledger.local_dir 的上级>/journal/<host_id>/<YYYYMMDDTHHMMSSZ>-<uuid8>.jsonl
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
- journal 是辅助状态：损坏行、权限错误、写入失败只记 WARNING，绝不阻断
  同步，也不是账本真相。

### 7.4 恢复语义

中断后重新同步的保证：

1. 已写账本的照片：快速跳过或账本元数据直接跳过；
2. 已改名但未写账本：内容哈希和确定性候选名让上传器复用最终文件，补写
   `uploaded`；
3. 只到 `.temp` 的照片：本次重新上传，残留先被清理；
4. 本地缓存目录：成功批次清理；失败批次保留，属于 P1 staging 清理范围。

不做的事：

- 字节级续传（`sftp reput`/rsync）；
- 本地 staging 复用（P1“二次读卡”）；
- 多机 claim；当前仍按单机 + 本地锁运行。

---

## 8. 测试

- 本地缓存：`.part` 清理、fsync 顺序、二次哈希不一致、fsync 失败；
- 平台层：POSIX 目录 fsync、Windows 跳过、错误传播；
- 不覆盖与上传后校验：冲突候选、复用、校验模式、失败门控；
- 超时：固定/自动计算、上限、批次汇总、超时回退、吞吐日志、SSH 保活；
- 临时文件：按名称删除、路径拒绝、过期清理、find 不可用、失败即删；
- journal：批次生命周期、中断识别、损坏容错、过期裁剪、批次集成。
