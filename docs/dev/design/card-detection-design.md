# NAS PhotoSync 相机卡识别与自动触发设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-23
> 适用平台：Linux（udev 自动触发 + `watch`）、Windows（仅 `watch`）
> 读者：维护者、贡献者、需要理解相机卡识别与自动触发边界的开发者
>
> 相关文档：
> [`media-support.md`](media-support.md)（媒体范围与时间来源）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch` 生命周期）、
> [`platform-support.md`](platform-support.md)（平台矩阵与挂载策略）、
> [`../security-hardening.md`](../security-hardening.md)（安全基线）、
> [`../../user/supported-cards.md`](../../user/supported-cards.md)（用户可见识别规则）、
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段）

---

## 0. 速览

- **问题**：读卡器型号、品牌目录和容量门槛无法证明“这是相机卡”，既会漏识别内置/RAW-only 卡，也会让普通 U 盘误触发并访问 NAS。
- **核心决策**：识别对象改为卡内内容；DCF 结构是硬门槛，媒体文件与 EXIF/有效容器头是来源证据；udev 宽匹配、程序内严格过滤；本地识别必须早于任何 NAS 访问。
- **策略与良性处理**：自动触发用 `strict`，`watch` 用 `balanced`；普通 U 盘与空卡静默处理（不访问 NAS、不响铃、不通知）；Windows 只提供 `watch`。
- **当前边界**：只处理单卡，多卡队列未实现；视频只扫描 `DCIM`；不承诺区分完整克隆卡；不做 PTP/MTP。
- **实现与验收**：识别在 `source/cardcheck.py`，卷枚举/卸载在 `source/mounts.py`、`source/detector.py`、`source/lifecycle.py`，自动挂载 helper 在 `platforms/mounting.py`，系统模板在包内 `udev/` 与 `systemd/`；测试与未覆盖场景见 [`../testing.md`](../testing.md)、[`../test-plans/`](../test-plans/README.md) 与 [`../roadmap.md`](../roadmap.md)。

---

## 1. 背景与问题

早期实现依赖特定 USB 读卡器的 VID/PID、`DSC_*.JPG` 文件名、`DCIM` 目录和 30–256GB 容量门槛。这导致内置 mmc 读卡器无法自动触发，换品牌或 RAW-only 卡会漏检，普通 U 盘只要带 `DCIM` 就可能误判，小卡/大卡被拒绝，插入 U 盘也会先访问 NAS 并播放失败音。品牌目录/文件名白名单永远不完整，也不能证明“这是相机卡”。

本设计把识别对象从“读卡器”改为“相机卡内容”：以 DCF 结构为硬门槛，以媒体文件和 EXIF/有效容器头为来源证据，自动触发宽匹配、程序内严格过滤，并且本地识别必须在任何 NAS 访问之前完成。

---

## 2. 目标、非目标与关键约束

### 2.1 目标

- 识别对象是卡内容，不依赖 USB VID/PID、读卡器型号、内置/外置接口。
- Linux 默认后台自动触发：udev + systemd，不要求桌面环境；同时保留 `watch`。
- Windows 仅提供 `watch`，不设计服务或自动触发。
- 普通 U 盘不误识别：自动触发静默退出，不播放失败音，不访问 NAS。
- 支持 JPG + RAW + HEIF 与 `DCIM` 内常见视频；扫描和上传覆盖这些媒体。
- 不维护品牌白名单；不按品牌目录、文件名前缀、根标记判定。
- 本阶段只支持单卡处理；已有任务运行时，新插入卡触发的进程直接退出并警告。
- 保留现有扫描、SHA-256、快速跳过、缓存、上传、账本和卸载策略。

### 2.2 非目标

- 不支持 PTP/MTP，只支持以磁盘形式挂载的读卡器。
- 不承诺区分“U 盘里完整复制了一张相机卡”的克隆场景。
- 视频只扫描 `DCIM` 内文件；`PRIVATE/M4ROOT`、AVCHD、`MP_ROOT` 暂不支持。
- 不支持 TIFF、PNG、AVIF 等非 JPG/RAW/HEIF 照片格式。
- 不做 Windows 后台服务、自动触发或开机自启。
- 不做多卡队列/并发处理；候选约束见 [`../roadmap.md`](../roadmap.md)。
- 不改变 NAS 账本格式、哈希身份和恢复语义。
- 不引入 `pyudev`、`paramiko`、`psutil` 等新运行时依赖。

### 2.3 关键约束

- 普通 U 盘与 USB 读卡器在协议层都可能是 USB Mass Storage，硬件层无法可靠区分。
- 内置 mmc 读卡器的 `removable` 可能为 `0`，不能只用“可移动盘”过滤。
- 部分 Windows 内置读卡器会把 SD 卡报告为固定盘。
- udev 本身无法读取卡内文件内容，自动触发只能“宽匹配 + 程序内过滤”。
- 严格识别必须本地完成，且必须在任何 NAS 访问之前完成。

---

## 3. 核心设计决策

| 编号 | 决策 | 说明 |
|---|---|---|
| D-01 | 识别对象是“卡内容”，不是“读卡器” | 读卡器型号、USB/内置接口不参与最终判定 |
| D-02 | DCF 结构作为硬门槛 | `DCIM/<3位数字><5位字符>/<媒体文件>` |
| D-03 | 删除品牌文件路径规则 | 不维护品牌目录、文件名前缀、根标记白名单 |
| D-04 | 删除容量与文件名模式配置 | 容量只用于卡片标识/克隆检测，不作为识别条件 |
| D-05 | 自动触发用 `strict`，`watch` 用 `balanced` | 自动触发宁可不做，也不误报；`watch` 优先不漏报 |
| D-06 | Linux 自动触发 + `watch` | udev 宽匹配，程序内严格过滤 |
| D-07 | Windows 仅 `watch` | 不设计 Windows 自动触发 |
| D-08 | 扫描 JPG/RAW/HEIF + DCIM 视频 | 扩展名固定内置，不再暴露 `photo_pattern` |
| D-09 | 非相机卡静默处理 | 自动模式不响失败音、不访问 NAS、退出码 0 |
| D-10 | 本地识别提前到 NAS 操作之前 | 插 U 盘不触发任何网络请求 |
| D-11 | 卸载策略由 `source.eject` 控制 | 完整字段见用户配置文档 |
| D-12 | 本阶段只支持单卡 | 已有任务运行时，新进程输出警告并退出 |
| D-13 | 严格模式要求 EXIF 或有效容器头 | RAW EXIF 不可读时允许有限降级 |
| D-14 | 多卡队列延后 | 当前不实现；候选约束见路线图 |

---

## 4. 识别模型

### 4.1 分层模型

```text
L0 候选卷
  ↓
L1 根目录存在 DCIM
  ↓
L2 DCIM 下存在 DCF 子目录，且其中有受支持媒体文件
  ↓
L3 来源证据：完整相机 EXIF 或 HEIF/视频有效容器头
  ↓
L4 负信号：系统盘、网络盘、loop、非相机目录等
```

| 层级 | 检查内容 | 作用 |
|---|---|---|
| L0 | 可移动卷、mmc/SD、USB 存储、显式 `--mount-point` | 生成候选集 |
| L1 | 根目录存在 `DCIM`（大小写不敏感） | 基础门槛 |
| L2 | `DCIM` 下存在 DCF 目录，且目录内有 JPG/RAW/HEIF/视频 | 强硬门槛 |
| L3 | 样本具备完整 EXIF，或有效 HEIF/视频容器头；纯 RAW 不可读时可降级 | 严格模式来源证据 |
| L4 | 系统盘、网络文件系统、loop、系统目录 | 候选卷枚举阶段排除；显式 `--mount-point` 不经过此层 |

### 4.2 DCF 硬门槛

DCF（Design rule for Camera File system）是数码相机普遍遵循的目录规范：

```text
<挂载点>/DCIM/<3位数字><5位字符>/<媒体文件>
```

识别规则：

1. 挂载点根目录存在名为 `DCIM` 的目录，大小写不敏感。
2. `DCIM` 的直接子目录中，至少有一个名称匹配 `^[0-9]{3}[A-Za-z0-9_]{5}$`，例如 `100NZ502`、`100CANON`、`100MSDCF`、`100_FUJI`、`100GOPRO`。
3. 该子目录中存在至少一个扩展名属于 JPG/RAW/HEIF/视频的普通文件，且不是符号链接。
4. 扫描阶段跳过 0 字节媒体；识别阶段 `strict` 会通过文件头/EXIF 校验拒绝无效零字节样本，`balanced` 统计仍会计数。

说明：不解析 DCF 目录中的品牌含义；不要求目录号为 100，也不要求文件名前缀；不要求品牌根标记；允许多个 DCF 目录；允许相机辅助文件（`.DAT`、`.BIN` 等）存在但不参与扫描。`balanced` 的空卡判定只接受“DCF 目录为空或只含相机辅助文件”的情况；只有 `notes.txt` 等任意文件的 DCF 目录不算空相机卡。

### 4.3 媒体范围

扫描和识别共用同一份内置扩展名集合，大小写不敏感。完整格式范围、时间来源和“明确不做”见 [`media-support.md`](media-support.md)；识别层只关心以下类别：

- JPG 家族：`.jpg`、`.jpeg`、`.jpe`。
- RAW 家族：常见相机 RAW 扩展名，常量集中在 `core/media.py`。
- HEIF 家族：`.hif`、`.heic`、`.heif`，需要有效 `ftyp` 品牌。
- 视频（仅 `DCIM`）：`.mp4`、`.mov`、`.m4v`、`.mts`、`.m2ts`，需要有效 BMFF/MPEG-TS 文件头；是否参与识别由 `media.include_videos` 控制。

约定：只按扩展名和 DCF 目录判定，不按文件名前缀判定；不扫描 `.tif`、`.tiff`、`.png`、`.avif`；不扫描专业视频目录；扩展名集合固定在代码中，不提供用户配置；未来增加格式只改一处常量并补测试。

### 4.4 来源证据：EXIF 或有效容器头

严格模式接受以下任一来源证据：

- 至少一张 JPG/RAW/HEIF 具备可读的相机 EXIF：`Image Make` 非空、`Image Model` 非空、`EXIF DateTimeOriginal` 非空且可解析。
- 至少一个 HEIF 样本具备有效 `ftyp` 品牌。
- 至少一个视频样本具备有效 BMFF/MPEG-TS 文件头（仅在 `media.include_videos: true` 时）。

不校验 Make/Model 是否属于某个品牌白名单。读取策略：

1. 从 DCF 目录中按 JPG/RAW/HEIF/视频分别采集样本，每类最多 3 个。
2. 每个文件只读取文件头附近的数据；EXIF 读取有资源上限，见 [`../security-hardening.md`](../security-hardening.md) SEC-10。
3. 先校验文件头：JPEG 为 `FF D8 FF`，RAW 为 TIFF/厂商容器头，HEIF/视频使用容器品牌或同步字节。
4. JPG/RAW 使用 `exifread` 读取 `Make` / `Model` / `DateTimeOriginal`；HEIF 只在内嵌 Exif item 可读时参与 EXIF 证据。
5. 任意一个照片样本同时具备有效 `Make`、`Model`、`DateTimeOriginal` 即可；否则回退 HEIF/视频文件头证据。
6. `DateTimeOriginal` 解析格式与扫描器一致：`%Y:%m:%d %H:%M:%S`、`%Y-%m-%d %H:%M:%S`、`%Y:%m:%d %H:%M`；非空但无法解析的值视为缺失。
7. 全部样本失败则严格模式拒绝，`watch` 的平衡模式仍可继续。

RAW 降级规则必须同时满足：DCF 结构有效；媒体文件为 JPG/RAW；采样集合中至少有一个 RAW；该 RAW 文件头有效；所有采样文件都没有完整 `Make`/`Model`/`DateTimeOriginal`。满足时自动触发允许本次降级为 `balanced` 并记录 WARNING。没有 RAW 的纯 JPG 缺 EXIF 不降级；任意样本具备完整 EXIF 则按 strict 通过；降级只对本次运行有效，不缓存为 strict 成功；降级后仍要求 DCF + JPG/RAW 结构。品牌信息只用于日志展示，不作为拒绝依据。

### 4.5 为什么删除品牌文件路径规则

明确删除品牌根目录白名单、品牌根标记文件白名单、品牌文件名前缀白名单、品牌 DCIM 子目录名白名单。原因：相机品牌和型号层出不穷，规则永远不完整；同品牌不同型号命名也会变化；用户可以自定义文件名；卡可能被其他设备格式化；品牌路径不能证明“这是相机卡”，U 盘可以复制目录结构；DCF 结构已经是跨品牌标准，足以替代品牌路径枚举。代价是无法从目录名判断品牌，需要依赖 EXIF 或有效容器头作为严格模式来源证据；未知品牌只要符合 DCF + 支持媒体 + 证据，仍可识别。

### 4.6 三种识别策略

| 策略 | 使用场景 | 通过条件 |
|---|---|---|
| `strict` | Linux udev 自动触发、无参数 `sync`/`preview` 自动枚举 | L1 + L2 通过，且具备完整 EXIF 或有效 HEIF/视频文件头；候选卷枚举阶段已排除 L4 负信号 |
| `balanced` | `watch` 自动轮询、显式设备名 | L1 + L2 通过；允许“空卡”仅限 `DCIM` 下存在 DCF 子目录；L3 缺失只记录，不拒绝 |
| `manual` | `--mount-point`；配置了 `source.mount_point` 的 `watch` / `watch --loop` | 用户显式指定路径；仅要求 L1；用于排障和特殊卡 |

`strict` 优先保证“不误报”；`balanced` 优先保证“不漏报”，但不接受“只有一个空 `DCIM`、没有任何 DCF 子目录”的卷；`manual` 只跳过卷枚举，仍要求 `DCIM`，不绕过基本结构检查。三种策略都不使用品牌白名单。

入口策略映射：

| 入口 | 策略 |
|---|---|
| 无参数 `nasphotosync sync` / `preview` | `strict` |
| `sync sda1` / `preview sda1` / 显式设备 | `balanced` |
| `sync --mount-point PATH` / `preview --mount-point PATH` | `manual` |
| 配置 `source.mount_point` 的 `sync` / `preview` | `strict`（跳过自动枚举） |
| `watch` 自动枚举 | `balanced` |
| `watch --mount-point PATH` 或配置 `source.mount_point` | `manual` |
| `verify-card`（指定路径或自动枚举） | `balanced`（视频始终参与识别；非相机卡拒绝） |
| udev `sync --udev %i` | `strict` |

### 4.7 判定表

| 场景 | L1 DCIM | L2 DCF+媒体 | L3 证据 | strict | balanced |
|---|---:|---:|---:|---|---|
| 正常相机卡（JPG/RAW/HEIF/视频） | 是 | 是 | 是 | 通过 | 通过 |
| RAW-only 相机卡 | 是 | 是 | 通常可读 | 通过；不可读时降级 | 通过 |
| HEIF-only 相机卡 | 是 | 是 | 有效 HEIF 头 | 通过 | 通过 |
| DCIM 内纯视频卡 | 是 | 是 | 有效视频头 | 通过 | 通过 |
| 纯视频卡，仅 `PRIVATE` | 否 | 否 | 否 | 拒绝 | 拒绝 |
| 空相机卡，只有 `DCIM` | 是 | 否 | 否 | 拒绝 | 拒绝 |
| 空相机卡，有 `DCIM/100XXXX` | 是 | 否 | 否 | 拒绝 | 接受，报告无照片 |
| 普通 U 盘，无 `DCIM` | 否 | 否 | 否 | 拒绝 | 拒绝 |
| U 盘，只有空 `DCIM` | 是 | 否 | 否 | 拒绝 | 拒绝 |
| U 盘，`DCIM/Photos/IMG_0001.JPG` | 是 | 否 | 可能有 | 拒绝 | 拒绝 |
| U 盘，`DCIM/100PHOTOS/IMG_0001.JPG` | 是 | 是 | 可能无 | 拒绝 | 接受（低置信） |
| U 盘，完整复制相机卡 | 是 | 是 | 是 | 通过（无法区分） | 通过（无法区分） |
| 手机卡，`DCIM/Camera/IMG_0001.JPG` | 是 | 否 | 可能有 | 拒绝 | 拒绝 |
| 手机卡，`DCIM/100ANDRO/IMG_0001.JPG` | 是 | 是 | 可能有 | 通过 | 通过 |
| 系统盘/网络盘 | 可能是 | 可能是 | 可能是 | 自动枚举阶段排除 | 自动枚举阶段排除 |

手机卡如果使用 DCF 结构且带 EXIF，本设计不会维护手机黑名单，可能被识别。这是“删除品牌规则”的已知代价。

### 4.8 缓存与性能

`watch` 每秒轮询一次，不能让识别变成每秒遍历整张卡。当前实现位于 `source/cardcheck.py`：

- 每次调用先检查挂载点目录和根目录 `DCIM`；没有 `DCIM` 立即拒绝。
- 以 `(挂载点字符串, policy, include_videos, DCIM mtime_ns, DCIM inode)` 为键缓存 `CardVerdict`，TTL 2 秒，最多 64 项，超限时整体清空。
- 命中缓存时直接返回上次结果；缓存过期或 DCIM 变化才重新枚举 DCF/媒体并读取最多每类 3 个样本的文件头/EXIF。
- 缓存是短周期优化，不做跨进程持久化。

性能目标：空卡/普通 U 盘每次轮询只做目录检查，不读文件内容；正常相机卡识别读取不超过每类 3 个文件头，约几十毫秒到几百毫秒；实际扫描仍由扫描器完成，不在识别阶段遍历全部媒体。

---

## 5. 配置与命令入口

识别相关字段为 `source.mount_point`、`source.scan_roots`、`source.discovery`、`source.card_id`、`source.eject`、`source.watch.*` 与 `media.include_videos`；完整字段、默认值与示例见 [`../../user/configuration.md`](../../user/configuration.md)。不需要配置相机卡容量、文件名模式或固定挂载点；显式挂载点可用 `source.mount_point` 或 `--mount-point`。配置 `source.mount_point` 时跳过自动枚举：`sync` / `preview` 继续按其默认 `strict` 策略校验，`watch` / `watch --loop` 使用 `manual` 策略。`inspect` 与 `verify-card` 的自动枚举固定使用系统候选卷/挂载点，不读取 `source.scan_roots` / `source.discovery` / `source.mount_point`。

命令参数、退出码和 JSON 输出见 [`../../user/commands.md`](../../user/commands.md)。`sync` 无参数时枚举候选卷并用 `strict` 识别：0 张记录日志并返回非零；1 张同步该卡；多张按路径顺序处理第一张有效相机卡，其余相机卡记录 WARNING 后忽略，普通 U 盘在识别阶段跳过。`watch` 枚举到多张有效相机卡时行为相同。`watch --mount-point` 和 `sync --mount-point` 使用 `manual` 策略，只处理指定路径。

---

## 6. Linux 自动触发与 udev

### 6.1 udev 宽匹配

自动触发不再匹配 USB VID/PID，改为匹配“候选存储卷”。唯一规则模板在包内 `src/nas_photosync/udev/99-nas-photosync.rules`，源码安装脚本与 `nasphotosync system install-udev` 共用同一模板。规则覆盖：

- 内置 mmc/SD 读卡器分区；
- 任意 USB 存储分区（读卡器或 U 盘，由程序内严格识别过滤）；
- 被 udisks 标记为 SD 的其他读卡器（`ID_DRIVE_FLASH_SD=1`，PCIe 等）；
- 内置 mmc 与 USB 读卡器中的无分区表 superfloppy 卡。

只匹配 exFAT/vfat/NTFS，避免无关文件系统触发；不匹配 ext4，因为相机卡通常不使用 ext4。重复匹配同一设备时 systemd 会对同一个 unit 去重。udev 无法读取卡内文件，因此规则必然会在普通 U 盘插入时也触发；真正的过滤在程序内完成。

### 6.2 systemd 触发服务

唯一服务模板在包内 `src/nas_photosync/systemd/nas-photosync-trigger@.service`。服务是一次性任务，执行安装后的 `nasphotosync sync --udev %i`，同步主体以普通用户运行。模板不注入 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS`：系统级 unit 的 `%U` 是服务管理器 UID（root 0），并不代表 `User=` 的运行用户；应用会按实际运行 UID 自动探测 `/run/user/<uid>/bus`，用户已登录或启用 linger 时可发现桌面会话并播放桌面声音/发送通知，未登录时自动降级。`TimeoutStartSec=infinity` 避免长同步被 systemd 杀死；运行 `PATH` 固定为系统目录，不包含用户可写目录。

`--udev` 内部模式的行为边界：

- 使用 `strict` 识别；RAW EXIF 不可读时允许有限降级并记录 WARNING。
- 使用非阻塞操作锁：已有任务运行时立即退出，不排队；锁冲突输出英文 WARNING，退出码 0，避免 systemd 把“多卡暂不支持”记成服务失败；不播放成功音。
- 允许等待挂载点最多 10 秒；非相机卡记录 INFO/DEBUG 日志、退出码 0、不播放失败音；挂载点始终找不到时最终记录一条 WARNING，退出码 0。
- 相机卡但同步失败：退出码 1、播放失败音；成功且实际上传新照片：退出码 0、播放成功音；成功但没有新照片：退出码 0、不播放成功音。
- 识别到相机卡后发送“开始同步”通知；实际卸载后发送“SD 卡已自动卸载”通知，两者可分别关闭。

### 6.3 自动触发流程

```text
udev 检测到候选分区
  ↓
systemd 启动 nasphotosync sync --udev <device>
  ↓
尝试非阻塞操作锁
  ├─ 锁被占用 → WARNING，退出 0，不响铃，不访问 NAS
  ↓
等待挂载点（最多 10 秒）
  ↓
本地 strict 识别
  ├─ 不是相机卡 → INFO/DEBUG 日志，退出 0，不响铃，不访问 NAS
  ↓
扫描 DCIM 下的受支持媒体
  ├─ 没有照片 → 退出 0，不响铃（空卡仍走统一出口尝试卸载）
  ↓
检查目标端主机密钥 / 拉取账本 / 预检目标可写
  ↓
快速跳过分类 / 滚动校验 / 哈希 / 缓存 / 上传
  ↓
写入账本
  ↓
按 source.eject 卸载
  ↓
按结果播放提示音（udev 无新照片静默）
```

关键点：**本地识别和扫描必须在 NAS 操作之前**。这样插 U 盘不会产生任何网络请求。

### 6.4 非相机设备处理

| 情况 | 行为 |
|---|---|
| 普通 U 盘，无 `DCIM` | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 `DCIM` 但没有 DCF 目录 | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘只有空 `DCIM` | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 DCF 目录但没有受支持媒体 | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 DCF 目录和媒体，但没有有效 EXIF/容器头 | 严格模式拒绝，退出 0，不响铃 |
| U 盘有 DCF 目录和 RAW，但 RAW EXIF 不可读 | 降级 balanced，可能继续同步；记录 WARNING |
| U 盘完整复制相机卡 | 严格模式可能通过；已知限制 |
| 相机卡 | 正常同步 |
| 空相机卡 | 严格模式拒绝；没有照片，不需要自动同步 |

### 6.5 可选自动挂载与卸载（`--automount`）

无头系统没有桌面 udisks2 自动挂载，逐张卡写 `/etc/fstab` UUID 条目也无法覆盖新卡。`system install-udev --automount` 提供可选 automount：默认安装仍只安装规则与触发服务；加 `--automount` 后额外安装 root 所有的独立 helper 与 drop-in，在同步前把候选分区只读挂载到 `/run/nas-photosync/mnt/<device>`，在服务退出后清理 helper 自己创建的挂载，做到换卡免配置。

设计边界：

- 同步主体仍以普通用户运行；root 前缀只执行安装到 `/usr/libexec/nas-photosync/` 的 root 所有 helper，使用干净 `PATH`，不执行用户可写 venv/项目目录中的 Python。
- helper 自包含、只依赖标准库和绝对路径系统工具；只按设备名与只读挂载选项操作，不读取卡内文件内容。
- 设备已由 fstab/udisks2 挂载时 helper 跳过挂载；清理时只卸载 helper 自己创建的挂载点，不会误卸载其他管理者挂载。
- 宽匹配下普通 U 盘会临时只读挂载，strict 识别拒绝并退出 0，随后服务自动卸载，不访问 NAS。
- automount 模式下挂载生命周期由服务独占，建议配置 `source.eject: never` 避免程序重复尝试卸载；即使 `source.eject: never`，服务退出时仍会卸载 helper 自己创建的挂载。该卸载发生在程序退出之后，不会触发 `notify_ejected` 通知。
- 不带 `--automount` 重装会检查受管 drop-in；旧不安全 drop-in 自动迁移并保留备份，安全自定义内容保持不变。卸载会移除 drop-in、helper 与空目录。

具体权限模型、设备校验、模板渲染与安装脚本信任边界见 [`../security-hardening.md`](../security-hardening.md) SEC-03/SEC-08；架构落点见 [`../architecture.md`](../architecture.md) 第 4.7 节。本功能不引入 USB VID/PID 白名单，遵守 D-01。

---

## 7. Windows 与平台差异

Windows 只保留 `watch`，不设计服务或自动触发。候选盘符通过 `GetLogicalDrives()`、`GetDriveTypeW()` 与 BusType 判断：可移动盘接受；固定盘只有 BusType SD/MMC/USB 才接受，SATA/NVMe 默认拒绝；系统盘永远排除；无媒体或无法读取卷信息的盘符跳过。部分内置读卡器会把 SD 卡报告为固定盘，BusType SD/MMC 仍可识别；BusType 读取失败时固定盘不进入自动候选，用户可用 `--mount-point` 显式指定。

普通 U 盘会进入候选，但内容层 `balanced` 识别会拒绝，`watch` 忽略后继续等待，不播放失败音，不访问 NAS。Windows 不自动卸载/弹出 SD 卡。`watch` 生命周期、锁、退出码和平台差异见 [`watch-mode-design.md`](watch-mode-design.md)；平台矩阵见 [`platform-support.md`](platform-support.md)。

---

## 8. 卷枚举

卷枚举是识别的候选集来源，权威实现位于 `source/mounts.py`。`watch` 与 `sync` 共用同一套枚举规则；`watch-mode-design.md` 不再重复本节。

`source/mounts.py` 以冻结 dataclass `VolumeInfo` 表示只读卷与设备信息，字段包括 `mount_point`、`discovery`（`lsblk` / `fs` / `windows` / `manual`）、`device`、`transport`、`filesystem`、`label`、`volume_id`、`volume_id_kind`（`uuid` / `serial` / `None`）、`read_only` 与 `system_disk`。`list_candidate_volumes()` 返回完整候选卷信息，`list_candidate_mounts()` 保持原签名并从同一结果提取 `mount_point`，避免两套枚举实现漂移；`describe_volume()` 对显式路径做 best-effort 只读查询。所有元数据查询失败只记录 debug 日志并返回 `None` 字段，不执行挂载、卸载、写入命令或访问 NAS，也不会让调用方失败。

### 8.1 Linux

按 `source.discovery` 工作：

- `auto`：优先 `lsblk --json` 枚举真实挂载卷；失败或无匹配时回退目录扫描。
- `lsblk`：只使用块设备枚举。
- `fs`：只扫描 `source.scan_roots` 或默认根目录的直接子目录。

`lsblk` 读取 `NAME`、`PATH`、`FSTYPE`、`MOUNTPOINT`、`TRAN`、`HOTPLUG`、`RM`、`TYPE`、`LABEL`、`UUID`、`RO`；只保留已挂载、文件系统为 exFAT/vfat/fat/NTFS/ntfs3 的卷；接受 `TRAN=mmc`、`TRAN=usb`、`RM=1`、`HOTPLUG=1`。`VolumeInfo` 将 `PATH`（缺失时回退 `NAME`）作为设备标识、`TRAN` 与 `FSTYPE` 规范化为小写、`UUID` 作为卷标识并标记 `volume_id_kind=uuid`、`RO` 作为只读状态、挂载点命中系统挂载排除集合时标记 `system_disk`；`fs` 目录扫描回退无法获得元数据，字段为 `None` 且 `discovery=fs`。默认目录扫描根为 `/media/<user>`、`/run/media/<user>`、`/mnt`；显式 `source.scan_roots` 存在时也会扫描其直接子目录和根目录本身。目录扫描只扫描直接子目录，不递归；根目录不存在、不是目录或权限不足时跳过；单个目录项读取失败不影响其他候选；结果按挂载点去重（优先保留先出现的块设备元数据）并按字符串排序；不执行 `mount`、`sudo` 或 `findmnt`。`describe_volume()` 复用同一次 `lsblk --json` 节点结构，按挂载点匹配显式路径并保留调用方指定的 `discovery=manual`；匹配不到或查询失败时仅返回挂载点与发现来源。

排除根文件系统、`/boot`、`/home` 等系统挂载，`nfs`/`cifs`/`sshfs` 等网络文件系统，`loop`/`squashfs`/`tmpfs`/`overlay`，以及非可移动的 SATA/NVMe 数据盘（除非用户显式 `--mount-point`）。内置 SD 卡槽的 mmc 设备 `removable` 可能为 0，不能用 `removable` 单独过滤，必须接受 `TRAN=mmc` 或 udev 的 SD 标记。`ID_DRIVE_FLASH_SD` 由 udev 规则使用，不参与 `lsblk` 卷枚举。

### 8.2 Windows

Windows 上 `source.discovery: fs` 只扫描显式 `source.scan_roots`；未配置 `scan_roots` 时记录 warning 并返回空候选，不回退 Linux 默认目录。

通过 `ctypes` 调用 `GetLogicalDrives()` 获取盘符位掩码，`GetDriveTypeW()` 获取盘符类型：`DRIVE_REMOVABLE` 接受；`DRIVE_FIXED` 继续看 BusType；`DRIVE_REMOTE`/`DRIVE_CDROM`/`DRIVE_RAMDISK`/无效盘拒绝。BusType 通过 `IOCTL_STORAGE_QUERY_PROPERTY` 读取：SD/MMC 接受，USB 接受并由内容层过滤，SATA/NVMe 默认拒绝。永远排除系统盘；无媒体、无文件系统、无法读取卷信息的盘符跳过。候选卷只负责盘符；卡片稳定标识另由 `source/cardid.py` 读取卷序列号、卷标与容量。`VolumeInfo` 在枚举候选时复用 `GetDriveTypeW()`、BusType 与 `GetVolumeInformationW()`：设备标识为盘符（如 `E:`），传输类型由 BusType 映射为小写名称（如 `usb` / `mmc` / `sd` / `sata` / `nvme`），文件系统与卷标来自卷信息并规范化为小写文件系统，卷序列号格式化为 8 位大写十六进制并标记 `volume_id_kind=serial`，`read_only` 取 `FILE_READ_ONLY_VOLUME` 标志，系统盘通过 `SystemDrive` 判断。卷信息 API 不可用或失败时相关字段为 `None`，不影响盘符枚举；`describe_volume()` 对显式盘符执行同样的 best-effort 查询，非盘符路径或 API 失败时字段为 `None`。

### 8.3 回退策略

任何平台枚举失败时：如果用户传入 `--mount-point` 或配置 `source.mount_point`，直接使用该路径；Linux `auto` 模式记录 debug 日志并回退到 `source.scan_roots` / 默认目录扫描，`source.discovery: fs` 可显式只走目录扫描；Windows 枚举失败返回空候选，用户使用 `--mount-point` 指定；udev 自动触发不使用目录扫描，只按设备名查找挂载点并重试。

---

## 9. 扫描边界

默认只扫描 `<挂载点>/DCIM`，不从挂载点根目录递归整张卡。原因：相机照片按 DCF 规范位于 `DCIM`；避免扫描品牌目录、系统卷信息等无关目录；减少 U 盘/大容量卡上的无效 I/O；与识别层的 DCF 硬门槛保持一致。

边界约定：

- `DCIM` 必须是挂载点根目录的直接子目录；识别阶段只检查 `DCIM` 的直接子目录是否符合 DCF 命名。
- 扫描阶段从 `DCIM` 起最多递归 3 层；不跟随符号链接。
- 如果根目录同时存在多个大小写变体的 `DCIM`，按名称排序取第一个并记录 WARNING。
- 只接受普通文件，文件大小必须大于 0；扫描记录 size/mtime_ns/inode/device 快照，后续复制或哈希时以 `O_NOFOLLOW` 打开并用 `fstat` 复核，防止扫描后源路径被替换。
- 排序稳定，便于测试和日志复现；`media.include_videos: false` 时跳过视频并汇总告警。
- 已知侧车（LRV/THM/XML/SRT/CPI/MPL/XMP 等）不复制，但统计并告警；`.dat`/`.bin` 等相机辅助文件不参与扫描也不告警。
- 跳过 `System Volume Information`、`$RECYCLE.BIN`、`.Trashes`、`LOST.DIR`、`found.000` 等目录。

媒体格式、时间来源和账本 `kind`/`time_source` 见 [`media-support.md`](media-support.md) 与 [`ledger-design.md`](ledger-design.md)。快速跳过仍按路径、大小、mtime、媒体时间工作，RAW/HEIF/视频不需要特殊分支。

---

## 10. 主流程顺序

当前同步主流程把本地识别提前到 NAS 操作之前：

```text
查找挂载点（必要时重试）
  ↓
本地识别相机卡（strict / balanced / manual）
  ├─ 不是相机卡 → 直接返回
  ↓
扫描 DCIM 下的照片
  ├─ 没有照片 → 直接返回
  ↓
检查目标端主机密钥 / 拉取账本 / 预检目标可写
  ↓
快速跳过 / 哈希 / 缓存 / 上传
  ↓
写账本
  ↓
按策略卸载与反馈
```

收益：插 U 盘不访问 NAS；空卡不访问 NAS；自动触发失败时不会因为 NAS 不可达而误报。`sync/watch --dry-run` 是在线只读预演：读取/拉取 NAS 最新账本并检查目标可写性，但不哈希、不上传、不写清单，也不向 NAS 写入；完全离线时使用独立的 `preview` 命令，共享同一套卡片识别、扫描与分类规则，但完全不访问 NAS，只读本地缓存/清单并输出目标路径预览，不播放声音、不发送通知、不触发钩子。语义见 [`preview-design.md`](preview-design.md)。

---

## 11. `inspect` 与日志

`inspect` 是只读诊断命令，复用生产识别逻辑，但不扫描全部照片、不计算哈希、不访问 NAS、不写账本、不修改卡内容。它输出卷与设备元数据、结构与媒体统计、EXIF 摘要、三种策略的接受/拒绝及原因、卡片标识与容量；命令形式、参数、退出码和 JSON 字段以 [`../../user/commands.md`](../../user/commands.md) 为准。

卷与设备元数据通过 `app/services.py` 门面调用 `source/mounts.py` 的 `describe_volume()`（显式路径）或 `list_candidate_volumes()`（自动枚举）。JSON 在保留 `mount_point` 与 `strict` / `balanced` / `manual` 原有结构的前提下，在每个卷对象顶层追加 `volume` 对象，包含 `discovery`、`device`、`transport`、`filesystem`、`label`、`volume_id`、`volume_id_kind`、`read_only`、`system_disk`；字段缺失统一为 `null` 且不省略 key，字段名与取值不翻译，只追加不改变既有字段语义。人类可读输出在 `Volume:` 后增加简要元数据行（设备、传输、文件系统），`--verbose` 额外显示卷标、卷标识、只读状态、系统盘判断与发现来源；缺失值显示 `-`，所有路径、卷标和元数据字符串都经 `escape_control_characters()` 转义。每个卷只计算一次卡片标识与容量，再复用于三种策略判定，减少重复外部命令；查询失败只记 debug 日志，不改变退出码或识别结果。

`inspect` 的非目标：不扫描全部照片；不计算 SHA-256；不读取账本；不上传；不修改卡、清单或数据库；不显示 GPS；不替代 `status` / `audit`。设备路径、传输类型、文件系统、UUID/卷标、只读状态与系统盘判断作为只读诊断信息提供，但不改变卷枚举或识别策略。

日志约定：识别成功记录 INFO（挂载点、策略、原因、媒体数量）；非相机卡记录 DEBUG 原因，`watch` 轮询命中时只记一次，避免每秒刷屏；不记录 GPS 坐标、照片内容或完整 EXIF 字典。详细 DCF/EXIF 由 `inspect` 输出。

---

## 12. 误识别边界与安全

### 12.1 普通 U 盘与空卡

普通 U 盘（无 `DCIM`、无 DCF 目录、无受支持媒体）会被稳定拒绝。`watch` 的 `balanced` 只接受“`DCIM` 下至少有一个 DCF 子目录”的空卡，同步后报告“无照片”，退出 0；只有空 `DCIM`、没有 DCF 子目录的卷在 `balanced` 下也拒绝。自动触发的 `strict` 不接受没有媒体文件的卡；空卡没有照片，不需要自动同步。

### 12.2 完整克隆卡

如果 U 盘里完整复制了相机卡并保留 EXIF，任何纯内容识别都无法区分它与真卡。这是已知限制，不是实现缺陷。可选缓解措施（当前均不实现）：维护已知卡片白名单；只在 mmc/SD 硬件路径上自动触发；用户手动忽略某个卷。“首次见卡确认”已明确暂不考虑。

### 12.3 手机卡、行车记录仪、运动相机

手机 `DCIM/Camera/...` 不是 DCF 子目录，会被拒绝；手机 `DCIM/100ANDRO/...` 若带 EXIF，可能被识别。行车记录仪/运动相机如果使用 DCF 且写 JPG/视频，会被识别。只有 `DCIM` 内视频的卡会被识别；只有 `PRIVATE` 视频目录的卡仍被拒绝。

### 12.4 宽触发安全

udev 宽匹配意味着任何 U 盘都可以启动一次 `nasphotosync sync --udev`。为此：程序必须在访问 NAS 之前完成本地识别；非相机卡静默退出；不播放失败音；不写账本；不修改卡内容；服务同步主体以普通用户运行；`--automount` 的 root 前缀只执行 root 所有 helper，不执行用户可写目录中的 Python。

仍需注意：如果攻击者构造一张符合 DCF + 受支持媒体 + EXIF/容器头的恶意卡，自动模式会把它当作相机卡上传。本阶段接受该风险；更高安全性场景建议使用 `watch` 手动确认，或只在可信硬件路径上启用自动触发。文件名、媒体内容与远端输入的安全控制见 [`../security-hardening.md`](../security-hardening.md)。

---

## 13. 测试与验收入口

自动化测试覆盖识别策略、DCF/EXIF/容器头证据、RAW 降级、HEIF/视频、空卡、普通 U 盘、大小写、零字节、符号链接、系统盘/网络盘排除、卷枚举、udev 良性跳过、锁冲突、`inspect` 只读输出等；测试分层与门禁见 [`../testing.md`](../testing.md)，本文不维护测试文件清单或测试数量。

实机验收结论：Linux 内置 mmc/USB 读卡器识别、udev 自动触发、普通 U 盘拒绝、自动卸载、快速跳过已验收；Windows `watch` 与内置/USB 读卡器已回归；混合卡 HEIF/视频已实机通过；`--automount` 主链路与 SEC-03/SEC-08 加固后复验已完成。详细步骤、环境与结果见 [`../test-plans/`](../test-plans/README.md) 与 [`../roadmap.md`](../roadmap.md)；尚未完成的物理场景（纯 RAW-only、纯 HEIF-only、纯视频-only、多张物理卡同时插入、Windows 固定盘 BusType 失败）统一跟踪在路线图。

---

## 14. 已知限制与后续

- 完整复制相机卡的 U 盘在内容上无法与真卡区分。
- 手机卡如果使用 DCF 结构且带 EXIF，可能被识别。
- 普通 U 盘也会触发 udev 服务，但会被静默拒绝。
- `source.eject: auto` 成功后卡片会卸载，继续使用需重新插拔或手动挂载。
- Windows 固定盘读卡器在 BusType 读取失败时不进入自动候选，需要显式 `--mount-point`。
- 当前只处理单卡；多卡顺序队列是未实现候选，关键约束见 [`../roadmap.md`](../roadmap.md)。
- 专业视频目录、侧车复制、更多媒体格式属于独立范围扩展，见 [`media-support.md`](media-support.md) 与路线图。

核心原则：**自动触发可以宽，最终识别必须严；识别必须在 NAS 操作之前完成。本阶段只保证单卡正确性；多卡并发明确拒绝，不静默排队。**
