# NAS PhotoSync 相机卡识别与自动触发设计

> 文档类型：功能设计
> 状态：已实现（Linux 识别、udev、U 盘、卸载、快速跳过已验收；Windows
> `watch` 与两种读卡器已于 2026-12-11 回归；HEIF 与 DCIM 内视频已于
> 2026-12-14 在 Nikon Z50 II 混合卡实机通过；`--automount` 自动挂载/卸载
> 已于 2026-12-18 在无头 Ubuntu 26.04 完成主链路实机验收（见 18.6），并于
> 2026-12-20 完成 SEC-03/SEC-08 加固后的真实 root 复验（见 18.9）；
> 纯 HEIF-only/视频-only、RAW-only、多卡告警待验收）
> 最后更新：2026-12-20
> 适用平台：Linux（udev 自动触发 + `watch`）、Windows（仅 `watch`）
> 相关文档：
> [`docs/user/README.md`](../../user/README.md)（用户文档入口）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](../development.md)（开发手册）、
> [`watch-mode-design.md`](watch-mode-design.md)、
> [`fast-skip-design.md`](fast-skip-design.md)、
> [`ledger-design.md`](ledger-design.md)、
> [`multi-card-queue-design.md`](multi-card-queue-design.md)（下一阶段）

> **阅读提示**
>
> 第 2–4、6–9、11–13、16.2、18 节描述当前目标、识别、路径与验收；第 1 节是
> 改造前背景，第 5、10、14、15、17 节是迁移、实施和评审历史，保留用于追溯，
> 不代表当前任务清单。
> 历史章节中出现的 `storage.eject_after_sync` 等旧字段名属于当时阶段；当前
> v2 字段为 `source.eject`，完整配置以
> [`../../user/configuration.md`](../../user/configuration.md) 为准。
> 当前代码路径以第 16.2 节的“当前路径”表和
> [`development.md`](../development.md) 为准。

---

> **实现记录（2026-12-08，路径已按当前包结构更新）**
>
> - 已新增 `src/nas_photosync/source/cardcheck.py`，实现 DCF/JPG/RAW/EXIF 识别；
> - `source/detector.py`、`media/scanner.py`、`app/config.py`、
>   `source/mounts.py`、`app/runner.py`、`app/watch.py`、`cli/`
>   已完成对应改造；
> - Linux 内置 mmc 读卡器已用当前 Nikon 卡验证：strict 通过，扫描 559 张 JPG；
> - 普通 U 盘、空 `DCIM`、只有 `notes.txt` 的 DCF 目录已在单元测试中验证拒绝；
> - USB 读卡器已实机验证（同一张 Nikon 卡，sda1/usb，strict 通过）；
> - Windows BusType 代码已实现；Windows `watch` 于 2026-12-11 完成当前版本回归，
>   详见
>   [`watch-mode-design.md`](watch-mode-design.md) 第 14.2.1 节；
> - 普通 U 盘已实机验收：两个分区均 no_dcim 拒绝，udev 服务退出 0；
> - USB 读卡器重新插入后 udev 自动触发成功，strict 识别、快速跳过、
>   `udisksctl -b` 卸载均正常。

---

## 1. 背景（改造前）

### 1.1 改造前实现

在内容识别改造之前，NAS PhotoSync 通过两条路径运行：

1. **udev / systemd 自动触发**：udev 规则匹配特定 USB 读卡器的
   `idVendor` / `idProduct`，再由 systemd 启动一次性同步服务；
2. **本地 `watch` 模式**：用户先运行 `nasphotosync watch`，程序轮询候选
   挂载点，识别到相机卡后同步一次并退出。

识别逻辑主要依赖：

- 挂载点根目录存在 `DCIM`；
- `DCIM` 下能找到 `DSC_*.JPG`；
- 容量在 `30GB` 到 `256GB` 之间；
- 自动触发时匹配特定读卡器的 USB VID/PID。

### 1.2 实测：当前开发机的内置读卡器

当前开发机没有使用 USB 读卡器，而是通过主板内置 SD 卡槽读取。系统把卡
挂载为：

```text
设备：/dev/mmcblk0p1
文件系统：exfat
UUID：ABCD-1234
挂载点：/media/user/ABCD-1234
容量：119.2G
传输类型：mmc
```

卡内结构：

```text
/
├── DCIM/
│   └── 100NZ502/
│       ├── DSC_1608.JPG
│       ├── ...
│       └── NC_FLLST.DAT
├── NIKON/
│   └── Z50_2/
│       └── SBSENDLT.BIN
└── NIKON001.DSC
```

样本 EXIF：

```text
Make  = NIKON CORPORATION
Model = NIKON Z50_2
```

udev 关键属性：

```text
MMC_TYPE=SD
ID_DRIVE_FLASH_SD=1
ID_FS_TYPE=exfat
```

没有 `idVendor` / `idProduct`，因为这不是 USB 读卡器。因此：

- 当前 udev 规则中的 `05e3:0749` 永远不会匹配这台机器的内置读卡器；
- 当前 `watch` 模式实际上已经能识别这张卡；
- 当前扫描器只能扫描 `DSC_*.JPG`，换品牌或只有 RAW 时会漏照片。

### 1.3 现有实现的问题

| 问题 | 影响 |
|---|---|
| udev 绑定特定 USB VID/PID | 内置读卡器、其他型号读卡器都无法自动触发 |
| 只认 `DSC_*.JPG` | Canon、Sony、Fuji、Panasonic、Pentax、RAW-only 卡漏检 |
| `DCIM` + 容量作为 watch 判据 | 普通 U 盘只要带 `DCIM` 就可能被误判 |
| 容量 30–256GB 硬限制 | 16GB/32GB 小卡、512GB/1TB 大卡被拒绝 |
| 自动触发前先访问 NAS | 插入 U 盘也会拉账本，产生无意义网络操作 |
| 非相机卡播放失败音 | 用户插 U 盘时听到报错音，体验差 |
| 挂载点配置固定 | 与 udisks2 动态挂载、Windows 盘符变化冲突 |
| 品牌路径规则不可持续 | 相机品牌和型号层出不穷，枚举永远不完整 |

---

## 2. 目标与非目标

### 2.1 目标

- **识别对象从读卡器改为相机卡内容**：不再依赖 USB VID/PID、读卡器型号、
  内置/外置接口。
- **Linux 默认后台自动触发**：通过 udev + systemd 工作，不要求桌面环境；
  同时保留 `nasphotosync watch`。
- **Windows 仅提供 `watch`**：不设计 Windows 服务或自动触发。
- **普通 U 盘不误识别**：普通 U 盘没有相机卡结构时，自动触发应静默退出，
  不播放失败音，不访问 NAS。
- **支持 JPG + RAW + HEIF 与 DCIM 视频**：扫描和上传覆盖 JPEG、常见 RAW、
  HEIF/HEIC/HIF 与 `DCIM` 内常见视频格式。
- **配置简化**：删除 `sd_card` 整段配置，不再要求用户配置容量、文件名
  模式或固定挂载点。
- **不维护品牌白名单**：不按品牌目录、品牌文件名、品牌根标记做判定。
- **本阶段只支持单卡处理**：已有 NAS PhotoSync 任务正在运行时，新插入卡触发的
  进程直接退出，并输出明确警告，提示多卡并发暂不支持。
- **保留现有核心链路**：扫描、SHA-256、快速跳过、本地缓存、上传、账本、
  卸载策略尽量复用现有实现。

### 2.2 非目标

- 不支持 PTP/MTP 相机协议，只支持以磁盘形式挂载的读卡器；
- 不承诺区分“U 盘里完整复制了一张相机卡”的克隆场景；
- 视频只扫描 `DCIM` 内文件；`PRIVATE/M4ROOT`、AVCHD、`MP_ROOT` 暂不支持；
- 不支持 TIFF、PNG、AVIF 等非 JPG/RAW/HEIF 照片格式；
- 不做 Windows 后台服务、自动触发或开机自启；
- 不做多卡队列/并发处理；相关设计移到
  [`multi-card-queue-design.md`](multi-card-queue-design.md)，下一阶段处理；
- 不维护任何相机品牌、型号、目录名、文件名前缀白名单；
- 不改变 NAS 账本格式、哈希身份和恢复语义；
- 不引入 `pyudev`、`paramiko`、`psutil` 等新运行时依赖。

### 2.3 关键约束

- 普通 U 盘与 USB 读卡器在协议层都可能是 USB Mass Storage，硬件层无法
  可靠区分；
- 内置 mmc 读卡器的 `removable` 可能为 `0`，不能只用“可移动盘”过滤；
- 部分 Windows 内置读卡器会把 SD 卡报告为固定盘；
- udev 本身无法读取卡内文件内容，自动触发只能“宽匹配 + 程序内过滤”；
- 严格识别必须本地完成，且必须在任何 NAS 访问之前完成。

---

## 3. 核心设计决策

| 编号 | 决策 | 说明 |
|---|---|---|
| D-01 | 识别对象是“卡内容”，不是“读卡器” | 读卡器型号、USB/内置接口不参与最终判定 |
| D-02 | DCF 结构作为硬门槛 | `DCIM/<3位数字><5位字符>/<媒体文件>` |
| D-03 | 删除品牌文件路径规则 | 不维护品牌目录、文件名前缀、根标记白名单 |
| D-04 | `sd_card` 配置整段删除 | 容量、`photo_pattern`、`mount_point` 不再配置 |
| D-05 | 自动触发用 `strict`，`watch` 用 `balanced` | 自动触发宁可不做，也不误报 |
| D-06 | Linux 自动触发 + `watch` | udev 宽匹配，程序内严格过滤 |
| D-07 | Windows 仅 `watch` | 不设计 Windows 自动触发 |
| D-08 | 扫描 JPG/RAW/HEIF + DCIM 视频 | 扩展名固定内置，不再暴露 `photo_pattern` |
| D-09 | 非相机卡静默处理 | 自动模式不响失败音、不访问 NAS、退出码 0 |
| D-10 | 本地识别提前到 NAS 操作之前 | 插 U 盘不触发任何网络请求 |
| D-11 | 删除容量门槛 | 容量只用于卡片标识/克隆检测，不作为识别条件 |
| D-12 | 卸载策略由 `source.eject` 控制 | 历史阶段曾使用 `storage.eject_after_sync`，v2 配置统一为 `source.eject` |
| D-13 | 本阶段只支持单卡 | 已有任务运行时，新进程输出警告并退出 |
| D-14 | 严格模式要求 EXIF 或有效容器头 | JPG/RAW 优先完整 EXIF；HEIF/视频可凭有效文件头；RAW EXIF 不可读时允许降级 |
| D-15 | 多卡队列延后 | 设计移入 `docs/dev/design/multi-card-queue-design.md`，下阶段处理 |

---

## 4. 识别模型

### 4.1 分层模型

识别分为五层：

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

各层职责：

| 层级 | 检查内容 | 作用 |
|---|---|---|
| L0 | 可移动卷、mmc/SD、USB 存储、显式 `--mount-point` | 生成候选集 |
| L1 | 根目录存在 `DCIM`（大小写不敏感） | 基础门槛 |
| L2 | `DCIM` 下存在 DCF 目录，且目录内有 JPG/RAW/HEIF/视频 | 强硬门槛 |
| L3 | 样本具备完整 EXIF，或有效 HEIF/视频容器头（纯 RAW 不可读时可降级） | 严格模式来源证据 |
| L4 | 系统盘、网络文件系统、loop、系统目录 | 在候选卷枚举阶段排除；显式 `--mount-point` 不经过此层 |

### 4.2 DCF 硬门槛

DCF（Design rule for Camera File system）是数码相机普遍遵循的目录规范：

```text
<挂载点>/DCIM/<3位数字><5位字符>/<媒体文件>
```

识别规则：

1. 挂载点根目录存在名为 `DCIM` 的目录，大小写不敏感；
2. `DCIM` 的直接子目录中，至少有一个名称匹配：

   ```text
   ^[0-9]{3}[A-Za-z0-9_]{5}$
   ```

   例如 `100NZ502`、`100CANON`、`100MSDCF`、`100_FUJI`、`100GOPRO`；
3. 该子目录中存在至少一个扩展名属于 JPG/RAW/HEIF/视频的普通文件，且不是符号
   链接；
4. 扫描阶段跳过 0 字节媒体；识别阶段 `strict` 会通过文件头/EXIF 校验拒绝无效
   零字节样本，`balanced` 统计仍会计数（空文件不代表可上传内容）。

说明：

- 不解析 DCF 目录中的品牌含义；
- 不要求目录号为 100，也不要求文件名以特定前缀开头；
- 不要求存在 `NIKON001.DSC`、`NIKON/`、`MISC/` 等品牌标记；
- 允许 `DCIM` 下同时存在多个 DCF 目录；
- 允许 `DCIM` 下存在相机生成的 `.DAT`、`.BIN` 等辅助文件，不参与扫描；
- `balanced` 的空卡判定只接受“DCF 目录为空或只含相机辅助文件”的情况；
  只有 `notes.txt` 等任意文件的 DCF 目录不算空相机卡。

### 4.3 媒体文件扩展名

扫描和识别共用同一份内置扩展名集合。扩展名匹配大小写不敏感。

**JPG 家族：**

```text
.jpg  .jpeg  .jpe
```

**RAW 家族：**

```text
.nef  .nrw                         Nikon
.cr2  .cr3  .crw                   Canon
.arw  .srf  .sr2                   Sony
.orf                               OM / Olympus
.rw2  .raw                         Panasonic
.raf                               Fujifilm
.pef  .dng                         Pentax / 通用 DNG
.srw                               Samsung
.x3f                               Sigma
.3fr  .fff                         Hasselblad
.iiq                               Phase One
.mrw                               Minolta
.rwl                               Leica
.erf  .mef                         Epson / Mamiya
.mos  .kdc  .dcr  .bay             其他常见 RAW
```

**HEIF 家族：**

```text
.hif  .heic  .heif
```

**视频（仅 DCIM）：**

```text
.mp4  .mov  .m4v  .mts  .m2ts
```

约定：

- 只按扩展名和 DCF 目录判定，不按文件名前缀判定；
- HEIF 需要有效 `ftyp` 品牌；视频需要有效 BMFF/MPEG-TS 文件头；
- 视频是否参与识别由 `media.include_videos` 控制，默认开启；
- 不扫描 `.tif`、`.tiff`、`.png`、`.avif`；
- 不扫描 `PRIVATE/M4ROOT`、AVCHD、`MP_ROOT` 等视频专用目录；
- 扩展名集合固定在代码中，不提供用户配置；
- 未来如需增加格式，只改一处常量并补测试。

### 4.4 来源证据：EXIF 或有效容器头（品牌无关）

严格模式接受以下任一来源证据：

- 至少一张 JPG/RAW/HEIF 具备可读的相机 EXIF：
  - `Image Make` 非空；
  - `Image Model` 非空；
  - `EXIF DateTimeOriginal` 非空且可解析；
- 至少一个 HEIF 样本具备有效 `ftyp` 品牌；
- 至少一个视频样本具备有效 BMFF/MPEG-TS 文件头（仅在
  `media.include_videos: true` 时）。

不校验 Make/Model 是否属于某个品牌白名单。

读取策略：

1. 从 DCF 目录中按 JPG/RAW/HEIF/视频分别采集样本，每类最多 3 个；
2. 每个文件只读取文件头附近的数据（EXIF 最多 2MB）；
3. 先校验文件头：JPEG 为 `FF D8 FF`，RAW 为 TIFF/厂商容器头，HEIF/视频
   使用容器品牌或同步字节；
4. JPG/RAW 使用 `exifread` 读取 `Make` / `Model` / `DateTimeOriginal`；
   HEIF 只在内嵌 Exif item 可读时参与 EXIF 证据；
5. 任意一个照片样本同时具备有效 `Make`、`Model`、`DateTimeOriginal`
   即可；否则回退 HEIF/视频文件头证据；
6. `DateTimeOriginal` 解析格式与现有 `media/scanner.py` 保持一致：
   - `%Y:%m:%d %H:%M:%S`
   - `%Y-%m-%d %H:%M:%S`
   - `%Y:%m:%d %H:%M`
7. 非空但无法按上述格式解析的值，视为缺失；
8. 全部样本失败则严格模式拒绝，`watch` 的平衡模式仍可继续。

RAW 降级规则：

- 必须同时满足：
  1. DCF 结构有效；
  2. 媒体文件为 JPG/RAW；
  3. 采样集合中至少有一个 RAW 文件；
  4. 该 RAW 文件头有效；
  5. 所有采样文件都没有完整的 `Make` / `Model` /
     `DateTimeOriginal`。
- 满足时自动触发允许本次降级为 `balanced`，记录 WARNING：

  ```text
  严格识别失败：RAW EXIF 不可读，自动模式降级为 balanced
  ```

- 如果采样集合中没有任何 RAW，纯 JPG 缺 EXIF 时不降级，自动触发仍拒绝；
- 如果任意样本具备完整 EXIF，则按 strict 通过，不进入降级；
- 降级只对本次运行有效，不缓存为 `strict` 成功；
- 降级后仍然要求 DCF + JPG/RAW 结构，不允许仅凭 `DCIM` 通过。

品牌信息只用于日志展示，例如：

```text
检测到相机卡: /media/user/ABCD-1234
  DCF 目录: 100NZ502
  媒体文件: 559
  EXIF: NIKON CORPORATION / NIKON Z50_2
```

不因为品牌不是 Nikon/Canon/Sony 而拒绝。

### 4.5 为什么删除品牌文件路径规则

本设计明确删除以下规则：

- 品牌根目录白名单（如 `NIKON/`、`SONY/`）；
- 品牌根标记文件白名单（如 `NIKON001.DSC`）；
- 品牌文件名前缀白名单（如 `DSC_`、`IMG_`、`DSCF`、`P`、`IMGP`）；
- 品牌 DCIM 子目录名白名单（如 `100NZ502`、`100CANON`）。

原因：

1. 相机品牌和型号层出不穷，规则永远不完整；
2. 同品牌不同型号命名也会变化；
3. 用户可以自定义文件名；
4. 卡可能被其他设备格式化；
5. 品牌路径不能证明“这是相机卡”，U 盘可以复制目录结构；
6. DCF 结构已经是跨品牌的标准，足以替代品牌路径枚举。

代价：

- 无法从目录名判断品牌；
- 需要依赖 EXIF 或有效容器头作为严格模式的来源证据；
- 未知品牌只要符合 DCF + 支持媒体 + 证据，仍可识别。

### 4.6 三种识别策略

| 策略 | 使用场景 | 通过条件 |
|---|---|---|
| `strict` | Linux udev 自动触发 | L1 + L2 通过，且具备完整 EXIF 或有效 HEIF/视频文件头（候选卷枚举阶段已排除 L4 负信号） |
| `balanced` | `watch` 自动轮询 | L1 + L2 通过；允许“空卡”仅限 `DCIM` 下存在 DCF 子目录；L3 缺失只记录，不拒绝 |
| `manual` | `watch --mount-point` / `sync --mount-point` | 用户显式指定路径；仅要求 L1；用于排障和特殊卡 |

说明：

- `strict` 是自动触发的默认策略，优先保证“不误报”；
- HEIF/视频没有 EXIF 时，凭有效容器头接受；
- 当卡内存在 RAW 且 EXIF 不可读时，自动触发允许降级为 `balanced`；
- `balanced` 是 `watch` 的默认策略，优先保证“不漏报”；
- `balanced` 不接受“只有一个空 `DCIM`、没有任何 DCF 子目录”的卷，避免
  普通 U 盘的 `DCIM` 目录被当成空相机卡；
- `manual` 只跳过卷枚举，仍然要求 `DCIM`，不绕过基本结构检查；
- 三种策略都不使用品牌白名单。

### 4.7 判定表

| 场景 | L1 DCIM | L2 DCF+媒体 | L3 EXIF（Make/Model/DateTimeOriginal） | strict | balanced |
|---|---:|---:|---:|---|---|
| 当前 Nikon 卡 | 是 | 是 | 是 | 通过 | 通过 |
| Canon/Sony/Fuji 等相机卡 | 是 | 是 | 通常是 | 通过 | 通过 |
| RAW-only 相机卡 | 是 | 是 | 通常可读 | 通过；不可读时降级 | 通过 |
| HEIF-only 相机卡 | 是 | 是 | 可能不可读 | 通过（有效 HEIF 头） | 通过 |
| DCIM 内纯视频卡 | 是 | 是 | 否 | 通过（有效视频头） | 通过 |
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

> 手机卡如果使用 DCF 结构且带 EXIF，本设计不会维护手机黑名单，可能被识别。
> 这是“删除品牌规则”的已知代价。

### 4.8 判定伪代码

```python
def classify(mount, policy):
    # 自动枚举阶段已按 L0/L4 过滤系统盘、网络盘与 loop；
    # 显式 --mount-point 直接进入内容识别，不再回查卷类型
    if not is_accessible_dir(mount):
        return NOT_CARD

    dcim = find_root_entry(mount, "DCIM")  # 大小写不敏感
    if dcim is None:
        return NOT_CARD

    dcf_dirs = [
        entry
        for entry in scandir(dcim)
        if entry.is_dir() and DCF_DIR_RE.match(entry.name)
    ]

    media_files = first_media_files(
        dcf_dirs,
        extensions=PHOTO_AND_VIDEO_EXTENSIONS,
        include_videos=include_videos,
    )

    if not media_files:
        if policy == "manual":
            return EMPTY_CARD
        if policy == "balanced" and dcf_dirs:
            return EMPTY_CARD
        return NOT_CARD

    if policy == "strict":
        samples = media_files[:3]
        if any(read_camera_exif(path) for path in samples):
            return CAMERA_CARD

        # HEIF/视频：有效容器头可作为来源证据
        if has_valid_heif_header(samples) or has_valid_video_header(samples):
            return CAMERA_CARD

        # RAW 降级：结构完整，但 RAW EXIF 不可读
        if has_raw_media(samples) and all(valid_media_header(path) for path in samples):
            return CAMERA_CARD_RAW_FALLBACK  # 本次按 balanced 处理，记录 WARNING

        return NOT_CARD

    return CAMERA_CARD
```

### 4.9 缓存与性能

`watch` 每秒轮询一次，不能让识别变成每秒遍历整张卡。当前实现位于
`source/cardcheck.py`：

- 每次调用先检查挂载点目录和根目录 `DCIM`；没有 `DCIM` 立即拒绝；
- 以 `(挂载点字符串, policy, include_videos, DCIM mtime_ns, DCIM inode)` 为键
  缓存 `CardVerdict`，TTL 2 秒，最多 64 项，超限时整体清空；
- 命中缓存时直接返回上次结果；缓存过期或 DCIM 变化才重新枚举 DCF/媒体并
  读取最多每类 3 个样本的文件头/EXIF；
- 缓存是短周期优化，不做跨进程持久化；测试可通过 `clear_cache()` 清空。

性能目标：

- 空卡/普通 U 盘：每次轮询只做目录检查，不读文件内容；
- 正常相机卡：识别读取不超过每类 3 个文件头，约几十毫秒到几百毫秒；
- 实际扫描仍由 `PhotoScanner` 完成，不在识别阶段遍历全部媒体。

---

## 5. 配置变更（历史迁移记录，已被 v2 配置取代）

> 本节记录 2026-12 早期阶段的配置迁移过程，**不再代表当前配置 schema**。
> 当前配置字段、默认值和示例以
> [`docs/user/configuration.md`](../../user/configuration.md) 为准；旧 v1 字段到
> v2 的映射见该文档第 3.1 节。

### 5.1 删除 `sd_card` 整段

以下配置全部删除：

```yaml
sd_card:
  mount_point: "/media/SD_CARD"
  photo_pattern: "DSC_*.JPG"
  min_size_gb: 30
  max_size_gb: 256
```

删除理由：

- `mount_point`：由卷枚举、udev 设备名、`--mount-point` 替代；
- `photo_pattern`：由内置 JPG/RAW 扩展名集合替代；
- `min_size_gb` / `max_size_gb`：容量不再是识别条件；
- `sd_card` 段本身不再需要；
- 原 `sd_card.eject_after_sync` 的语义保留，历史阶段迁到 `storage.eject_after_sync`，v2 再统一为 `source.eject`，见 5.2。

### 5.2 卸载策略迁移到 `storage`

卸载策略仍然必要，迁移到新建的 `storage` 段：

```yaml
storage:
  eject_after_sync: auto   # auto / always / never
```

语义保持不变：

- `auto`：Linux 只尝试 `udisksctl`，Windows 不操作；
- `always`：Linux 允许回退 `sudo umount`；
- `never`：不卸载；
- `watch --no-eject` 仍然覆盖本次运行。

本阶段只处理一张卡，卸载策略按本次同步结果执行一次。多卡顺序处理时的
卸载语义见下一阶段文档。

### 5.3 `watch` 配置

保留：

```yaml
watch:
  poll_interval_sec: 1.0
  settle_sec: 2.0
  timeout_sec: 0
```

以下字段一并删除：

```yaml
watch:
  mount_roots: []               # Linux 目录扫描根，改为真实卷枚举
  include_fixed_drives: false   # Windows 固定盘开关，改为 BusType 判断
```

理由：

- Linux 通过 `lsblk` 枚举真实挂载卷，失败时回退目录扫描，不再需要
  手工搜索根目录；
- Windows 通过 `GetDriveTypeW` + `BusType` 判断 SD/MMC/USB，不再需要
  “接受所有固定盘”；
- 显式路径仍可用 `--mount-point`；
- 异常环境优先通过 `--mount-point` 处理，不再维护搜索根配置。

### 5.4 历史配置示例

该阶段曾使用顶层的 `nas` / `photos` / `watch` / `storage` / `ledger` /
`database` / `sound` / `notifications` / `performance` 等分组；它们在当前 v2
schema 中已分别归并到 `destination` / `source` / `transfer` / `state` /
`cache` / `feedback` 等领域分组。为避免维护过期示例，本设计不再复制配置清单，
统一以 [`docs/user/configuration.md`](../../user/configuration.md) 为准。

### 5.5 旧配置处理

早期 0.5.x 发布前不提供旧配置向后兼容（这是当时的迁移决策）：

- `sd_card` 段不再读取；
- `watch.mount_roots` / `watch.include_fixed_drives` 不再读取；
- 旧字段如果仍存在，只作为 YAML 中的无关键保留，不影响运行；
- 历史阶段建议直接删除旧 `sd_card` 段；当前 v2 配置迁移与写回规则见
  [`../../user/configuration.md`](../../user/configuration.md) 第 3 节；
- 迁移只在内存中进行，写回需显式执行 `nasphotosync config migrate`。

### 5.6 CLI 变化

保留：

```bash
nasphotosync watch
nasphotosync watch --timeout 600
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --no-eject
nasphotosync sync sda1
```

新增或调整：

```bash
# 无设备名时自动枚举候选卷；恰好一张相机卡则同步
nasphotosync sync

# 显式指定挂载点，跳过卷枚举
nasphotosync sync --mount-point /media/user/SD_CARD

# 诊断命令：只做识别，不访问 NAS、不上传
nasphotosync inspect
nasphotosync inspect /media/user/SD_CARD
```

策略映射：

| 入口 | 识别策略 |
|---|---|
| 无参数 `nasphotosync sync` | `strict` |
| `nasphotosync sync sda1` / 显式设备 | `balanced` |
| `nasphotosync sync --mount-point PATH` | `manual` |
| `nasphotosync watch` | `balanced` |
| `nasphotosync watch --mount-point PATH` | `manual` |
| udev `sync --udev %i` | `strict` |

`sync` 无参数时的行为：

1. 按平台枚举候选卷；
2. 使用 `strict` 策略识别；
3. 0 张：记录日志并返回非零；
4. 1 张：同步该卡；
5. 多张：按路径顺序识别，处理第一张有效相机卡；其余相机卡记录 WARNING
   后忽略。普通 U 盘会在识别阶段跳过，不会被当成“第一张”。

`watch` 枚举到多张有效相机卡时行为相同：只处理路径排序第一张，其余记录
日志后忽略。

`watch --mount-point` 和 `sync --mount-point` 使用 `manual` 策略，只处理
指定路径。

---

## 6. Linux 自动触发与 `watch`

### 6.1 udev 规则

自动触发不再匹配 USB VID/PID，改为匹配“候选存储卷”：

```udev
# 1. 内置 mmc/SD 读卡器（分区）
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", \
  KERNEL=="mmcblk*", ENV{ID_FS_TYPE}=="exfat|vfat|ntfs", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"

# 2. 任意 USB 存储（读卡器或 U 盘，由程序内严格识别过滤）
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", \
  SUBSYSTEMS=="usb", ENV{ID_FS_TYPE}=="exfat|vfat|ntfs", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"

# 3. 被 udisks 标记为 SD 的其他读卡器（PCIe 等）
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", \
  ENV{ID_DRIVE_FLASH_SD}=="1", ENV{ID_FS_TYPE}=="exfat|vfat|ntfs", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"

# 4. 内置 mmc 的无分区表 superfloppy 卡（默认启用；宽匹配，程序内过滤）
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", \
  KERNEL=="mmcblk*", ENV{ID_FS_TYPE}=="exfat|vfat|ntfs", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"

# 5. USB 读卡器中的无分区表 superfloppy 卡（默认启用；宽匹配，程序内过滤）
# 正常带分区表的 USB 盘整盘没有 ID_FS_TYPE，不会命中此条。
ACTION=="add", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", \
  SUBSYSTEMS=="usb", ENV{ID_FS_TYPE}=="exfat|vfat|ntfs", \
  TAG+="systemd", ENV{SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"
```

说明：

- udev 无法读取卡内文件，因此规则必然会在普通 U 盘插入时也触发；
- 真正的过滤在程序内完成；
- 第 2 条是“任意 USB 读卡器”能自动触发的关键；
- 第 1、3 条覆盖内置 mmc 和部分 PCIe 读卡器；
- 第 4、5 条覆盖没有分区表的 superfloppy 卡；
- 重复匹配同一设备时，systemd 会对同一个 unit 去重；
- 只匹配 exFAT/vfat/NTFS，避免无关文件系统触发；
- 不匹配 `ext4`，因为相机卡通常不使用 ext4。

### 6.2 systemd 服务

服务模板保持一次性任务模型（唯一模板在包内
`src/nas_photosync/systemd/nas-photosync-trigger@.service`；
`nasphotosync system install-udev` 与 `scripts/install-udev.sh` 都读取并渲染
该文件）：

```ini
[Service]
Type=oneshot
ExecStartPre=/bin/sleep 2
ExecStart=@CLI_COMMAND@ sync --udev %i
TimeoutStartSec=infinity
WorkingDirectory=@RUN_HOME@
User=@RUN_USER@
Group=@RUN_GROUP@
Environment=HOME=@RUN_HOME@
Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin
Environment=TZ=Asia/Shanghai
Environment=XDG_RUNTIME_DIR=/run/user/%U
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
```

`--udev` 是内部模式，行为：

- 使用 `strict` 识别：JPG/RAW/HEIF 要求完整 EXIF（`Make`/`Model`/
  `DateTimeOriginal`）或有效 HEIF 文件头；视频要求有效容器头；RAW EXIF
  不可读时允许降级为 `balanced`，记录 WARNING；
- 使用**非阻塞**操作锁：如果已有 NAS PhotoSync 任务在运行，立即退出，不排队；
- 锁冲突时输出英文 WARNING（日志固定英文）：

  ```text
  Another NAS PhotoSync job is processing a card; multi-card concurrency is not supported, skipping this insert
  ```

- 锁冲突退出码为 0，避免 systemd 把“多卡暂不支持”记成服务失败；
- 锁冲突不播放成功音；默认只写日志，不播放警告音；
- 允许等待挂载点最多 10 秒；
- 非相机卡：记录 INFO/DEBUG 日志、退出码 0、不播放失败音；
- 挂载点始终找不到：重试期间只记 DEBUG，最终记录一条 WARNING，退出码 0、
  不播放失败音；
- 相机卡但同步失败：退出码 1、播放失败音；
- 相机卡同步成功且实际上传了新照片：退出码 0、播放成功音；
- 相机卡同步成功没有新照片：退出码 0、不播放成功音（`no_new_photos_result`
  在 udev 模式静默）；
- 识别到相机卡后发送“开始同步”通知；实际卸载后发送“SD 卡已自动卸载”
  通知，两者可分别关闭；
- 服务模板已设置 `TimeoutStartSec=infinity`，避免长同步被 systemd 杀死。

### 6.3 自动触发流程

```text
udev 检测到候选分区
  ↓
systemd 启动 nasphotosync sync --udev <device>
  ↓
尝试非阻塞操作锁
  ├─ 锁被占用 → WARNING“多卡并发暂不支持”，退出 0，不响铃，不访问 NAS
  ↓
等待挂载点（最多 10 秒）
  ↓
本地 strict 识别
  ├─ 不是相机卡 → INFO/DEBUG 日志，退出 0，不响铃，不访问 NAS
  ↓
扫描 DCIM 下的受支持媒体（JPG/RAW/HEIF/视频）
  ├─ 没有照片 → 退出 0，不响铃（空卡，仍走统一出口尝试卸载）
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

关键点：**本地识别和扫描必须在 NAS 操作之前**。这样插 U 盘不会产生任何
网络请求。

### 6.4 非相机设备处理

自动模式下：

| 情况 | 行为 |
|---|---|
| 普通 U 盘，无 `DCIM` | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 `DCIM` 但没有 DCF 目录 | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘只有空 `DCIM` | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 DCF 目录但没有受支持媒体 | 忽略，INFO 日志，退出 0，不响铃 |
| U 盘有 DCF 目录和 JPG/RAW/HEIF/视频，但没有有效 EXIF/容器头 | 严格模式拒绝，退出 0，不响铃 |
| U 盘有 DCF 目录和 RAW，但 RAW EXIF 不可读 | 降级 balanced，可能继续同步；记录 WARNING |
| U 盘完整复制相机卡 | 严格模式可能通过；已知限制 |
| 相机卡 | 正常同步 |
| 空相机卡 | 严格模式拒绝；没有照片，不需要自动同步 |

### 6.5 `watch` 流程

`watch` 保持单卡、单次运行语义：

```text
nasphotosync watch
  ↓
启动预检（backend=local 跳过；sftp 检查 OpenSSH/私钥/known_hosts；webdav 检查 extra/离线配置）
  ↓
枚举候选卷
  ├─ 没有有效卡 → 继续等待，直到 timeout
  ├─ 多张有效卡 → 按路径排序取第一张，其余 WARNING 忽略
  ↓
轻量探测 + balanced 深度识别
  ├─ 普通 U 盘 → 忽略，继续等待
  ├─ 空相机卡（有 DCF 子目录）→ 进入同步，报告 NO_PHOTOS
  ↓
等待 settle_sec 后二次确认
  ↓
持锁同步这一张卡
  ├─ 锁被其他任务占用 → WARNING“多卡/并发暂不支持”，退出 1
  ↓
run() 统一出口按 source.eject 卸载（Windows 不操作）
  ↓
退出
```

`watch --loop` 复用同一预检与识别流程，在同步后等待卡移除并循环等待下一张；
细节见 [`watch-mode-design.md`](watch-mode-design.md) 第 5.7 节。

`watch` 不要求照片存在，因此“有 DCF 子目录的空卡”也能被识别并正常
报告“无照片”。同时插入多张卡时不排队处理，只处理第一张并警告。

### 6.6 自动触发与 `watch` 对比

| 维度 | udev 自动触发 | `nasphotosync watch` |
|---|---|---|
| 适用平台 | Linux | Linux + Windows |
| 是否需要 root | 安装 udev/systemd 时需要 | 不需要 |
| 是否后台 | 是 | 前台进程，可自行常驻 |
| 识别策略 | `strict` | `balanced` |
| U 盘插入 | 启动程序但静默退出 | 忽略并继续等待 |
| 空卡 | 不触发 | 识别并报告无照片 |
| 显式路径 | 设备名 `%i` | `--mount-point` |
| 多张卡 | 已有任务时新服务警告退出 | 只处理第一张，其余记录日志后忽略 |
| 常驻 | 每次插入触发一次 | 单次退出；`--loop` 可常驻 |
| 推荐场景 | 无头 Linux、长期自动同步 | 桌面 Linux、Windows、排障 |

### 6.7 可选：udev 自动挂载与卸载（`--automount`）

无头系统没有桌面 udisks2 自动挂载，逐张卡写 `/etc/fstab` UUID 条目也无法
覆盖新卡。自 2026-12-18 起提供可选的 automount 能力（代码、自动化测试与无头
Ubuntu 26.04 主链路实机验收均已完成，见 18.6）：

- 默认 `system install-udev` 保持原有行为（只安装规则与触发服务）；
- `system install-udev --automount` 额外安装 root 所有的独立 helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（目录 0755、文件
  0755，属主 root），并生成 drop-in：

  ```text
  /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
  ```

  内容为：

  ```ini
  [Unit]
  After=dev-%i.device

  [Service]
  ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin @UDEV_HELPER@ mount %i @RUN_USER@ @RUN_GROUP@
  ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin @UDEV_HELPER@ unmount %i
  ```

- systemd 的 `+` 前缀以 root 权限执行挂载/卸载 helper，`ExecStart` 同步主体
  仍以 `@RUN_USER@` 普通用户运行；触发服务模板的 `PATH` 固定为
  `/usr/sbin:/usr/bin:/sbin:/bin`，不包含 `@CLI_BIN_DIR@` 或用户可写目录；
- helper 是包内 `platforms/mounting.py` 的自包含副本，带
  `#!/usr/bin/python3 -I` shebang，只依赖系统 Python 标准库和绝对路径
  `/usr/bin/{lsblk,udevadm,findmnt,mount,umount}`，不导入用户可写 venv、项目
  目录或 site-packages 中的任何代码；子进程环境固定为最小 `PATH`/`LC_ALL`；
- `nasphotosync system udev-mount` / `udev-unmount` 内部 CLI 入口保留用于手工
  诊断与兼容，但 drop-in 不再调用它；底层逻辑仍统一维护在
  `platforms/mounting.py`（helper 即该文件副本）与 `app/udev_mount.py`；
- `udev-mount` 校验设备名、块设备、文件系统（exfat/vfat/ntfs）与候选可移动
  属性（usb/mmc、RM/HOTPLUG 或 `ID_DRIVE_FLASH_SD=1`），将设备只读挂载到
  `/run/nas-photosync/mnt/<device>`；drop-in 传入运行用户/组，helper 解析为
  UID/GID 后使用 `ro,nosuid,nodev,noexec,uid=<uid>,gid=<gid>,umask=077`
  挂载选项，`mount` / `umount` 操作数前使用 `--`；挂载根目录由 helper/root
  所有、权限 `0711`（仅可遍历，运行用户无法创建或替换挂载点），挂载点目录
  由 helper 所有 `0700`，卡内文件权限由 `uid/gid/umask=077` 授权运行用户
  （2026-12-19 SEC-08 审查修正：避免把挂载根 chown 给运行用户后被替换为
  符号链接）；
- 手工兼容入口 `nasphotosync system udev-mount` 未显式提供运行用户时依次使用
  `SUDO_UID`/`SUDO_GID` 与当前进程有效 UID/GID；自动挂载 drop-in 始终显式
  传入运行用户/组，无法解析或权限收紧失败时安全失败；
- 设备已由 fstab/udisks2 挂载时 helper 跳过挂载，且清理时只卸载 helper 自己
  创建的挂载点；不会误卸载其他管理者挂载；
- `ExecStopPost` 在同步成功、无新照片、非相机卡、锁冲突和失败时都会执行；
  设备已拔除或本来未挂载按良性跳过，实际 `umount` 失败返回非零并写 journal；
- 宽匹配下普通 U 盘会临时只读挂载，strict 识别拒绝并退出 0，随后服务自动
  卸载，不访问 NAS；
- automount 模式下挂载生命周期由服务独占，建议配置 `source.eject: never`
  避免程序重复尝试卸载；不使用 `--automount` 时 `source.eject` 语义不变；
  即使 `source.eject: never`，服务退出时仍会卸载 helper 自己创建的挂载；该
  卸载发生在程序退出之后，不会触发 `notify_ejected` 通知；
- 安全前提与安装边界（2026-12-19，SEC-03）：
  - 安装/卸载必须以 root 运行；`system install-udev --automount` 与源码脚本
    安装 helper 时要求目标目录不是符号链接、归安装用户（root）所有，权限为
    0755；已有组/其他可写目录会被收紧，属主不可信则安全失败；
  - Python 与 Shell 模板渲染器拒绝占位符取值中的换行、NUL 和其他控制字符，
    并将字面量 `%` 转义为 `%%`，防止 systemd 指令/说明符注入；临时文件使用
    `mkstemp`/`mktemp` 随机名原子替换；
  - 源码安装/卸载/诊断脚本在 `source` 公共脚本与消息目录之前校验脚本目录、
    全部父目录链（直到 `/`，含 `PROJECT_DIR`）、公共文件、消息目录与模板的
    属主和权限：世界可写、非 root/安装用户所有、或非私有主组可写的路径会被
    拒绝；特权命令使用 `/usr/bin/...` 绝对路径；
  - Shell 渲染器显式按字节检查 ASCII/C1 控制字符、在子 shell `trap EXIT` 中
    清理临时文件，`sed` 失败时输出错误并清理；
  - 脚本运行前设置干净 `PATH=/usr/sbin:/usr/bin:/sbin:/bin`；
- 不带 `--automount` 重装会检查受管 drop-in 内容：若仍包含旧版
  `system udev-mount`/`udev-unmount`、root 前缀引用用户可写 CLI 路径，或
  SEC-03 版本的受保护 helper 调用缺少运行用户/组参数（`mount %i` 结尾），
  则自动安装受保护 helper 并重写 drop-in（CLI 记录英文告警；Python 与 Shell
  安装均备份 `.bak.<时间戳>`）；安全的自定义 drop-in 保持不变；不带该参数
  重装不会删除已有安全 drop-in 与 helper；`uninstall-udev` 同时移除
  drop-in、helper 文件与空目录（目录内存在其他文件时保留目录）；源码卸载脚本
  同样移除 helper；
- 源码安装脚本 `scripts/install-udev.sh --automount` 直接读取并渲染同一包内
  drop-in 模板，并复制同一包内 `platforms/mounting.py` 为受保护 helper；
- 自动挂载与手工挂载/卸载参数的安全边界（2026-12-19，SEC-08）：
  - `source/detector.py` 的 `mount`/`umount`/`findmnt` 参数前使用 `--`，
    挂载点必须为绝对路径、非 `-` 开头且不含控制字符；`umount` 通过
    `findmnt --mountpoint` 只接受精确挂载点并核对 `TARGET` 真实路径，再通过
    `lsblk` 校验 `/dev` 设备属于 USB/mmc、可移动或热插拔候选卷，否则
    安全拒绝且不回退 `sudo umount`；该卸载候选校验只依据 `lsblk` 的
    `TRAN`/`RM`/`HOTPLUG`，不复用 helper 的 `udevadm`
    `ID_DRIVE_FLASH_SD=1` 回退：仅暴露该属性且无 mmc/usb/可移动标记的
    PCIe 读卡器会被 fail-closed 拒绝自动卸载，可手工卸载或改用 automount
    helper 生命周期卸载；
  - helper 只接受简单的内核设备名与运行账户名，挂载前校验设备、文件系统、
    候选可移动属性；挂载根/挂载点创建与收紧全部基于
    `O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC` 打开的目录 fd 执行
    `fstat`/`fchown`/`fchmod`，挂载点相对已校验的挂载根 fd 创建，并在启动
    `mount` 前复核目录 fd 与路径 inode 未被替换；无法解析账户、权限收紧或
    目录被替换时安全失败；
  - 私有 mount namespace 可行性评估：在 helper 进程内部单独 `unshare` 私有
    mount namespace 只会让挂载对 helper 自身可见，无法暴露给同服务的同步
    进程，因此当前不采用；若在触发服务单元上启用 `PrivateMounts=yes`，需要
    确认 `ExecStartPre` 与 `ExecStart` 共享同一私有命名空间并在实机验证
    诊断/卸载行为，属于后续可评估项；当前通过 root helper、root/helper 所有
    `0711` 挂载根（仅可遍历）、helper 所有 `0700` 挂载点、运行用户
    `uid/gid` 与 `umask=077`、只读 `nosuid,nodev,noexec` 限制其他本地用户
    访问；
- 本功能不引入 USB VID/PID 白名单，遵守 D-01（按卡内容而非读卡器识别）；
  后续如需要安全加固，可在此基础上增加可选的读卡器过滤。

---

## 7. Windows `watch`

### 7.1 盘符枚举

Windows 只保留 `watch`，不设计服务或自动触发。

候选盘符来源：

1. `GetLogicalDrives()` 获取所有盘符；
2. `GetDriveTypeW()` 过滤：
   - `DRIVE_REMOVABLE`：接受；
   - `DRIVE_FIXED`：不直接接受，继续看 BusType；
   - `DRIVE_REMOTE` / `DRIVE_CDROM` / `DRIVE_RAMDISK` / 无效盘：拒绝；
3. 通过 `IOCTL_STORAGE_QUERY_PROPERTY` 读取 `BusType`：
   - `BusTypeSd` / `BusTypeMmc`：内置 SD 读卡器，接受；
   - `BusTypeUsb`：USB 读卡器或 U 盘，接受，由内容层过滤；
   - `BusTypeSata` / `BusTypeNvme`：默认拒绝，避免扫描内置数据盘；
4. 永远排除系统盘（`SystemDrive`）；
5. 无媒体、无文件系统、无法读取卷信息的盘符跳过。

候选卷只负责盘符；卡片稳定标识另由 `source/cardid.py` 使用
`GetVolumeInformationW` 读取卷序列号、卷标与容量。

### 7.2 内置读卡器

部分 Windows 内置读卡器会把 SD 卡报告为固定盘。通过 `BusTypeSd` /
`BusTypeMmc` 仍然可以识别，不要求用户打开“扫描所有固定盘”。

如果 BusType 获取失败：

- 仍然接受 `GetDriveTypeW() == DRIVE_REMOVABLE` 的盘符；
- `DRIVE_FIXED` 且无法读取 BusType 的盘符不进入自动候选；
- 用户可以运行：

  ```powershell
  uv run nasphotosync watch --mount-point E:\
  ```

- 文档中记录这一限制，不引入“扫描所有固定盘”的危险开关。

### 7.3 普通 U 盘

普通 U 盘会进入候选（`DRIVE_REMOVABLE` 或 `BusTypeUsb`），但内容层
`balanced` 识别会拒绝：

- 没有 `DCIM`；
- 有 `DCIM` 但没有 DCF 目录；
- 有 DCF 目录但没有 JPG/RAW/HEIF/视频。

`watch` 忽略后继续等待，不播放失败音，不访问 NAS。

### 7.4 平台差异

| 能力 | Linux | Windows |
|---|---|---|
| 自动触发 | udev + systemd | 不支持 |
| `watch` | 支持 | 支持 |
| 自动卸载 | `udisksctl` / 可选 sudo | 不操作 |
| 卷枚举 | `lsblk`；失败回退目录扫描 | `GetLogicalDrives` + BusType |
| 内置读卡器 | mmc/SD 或 USB | 可移动盘或 BusType SD/MMC |
| U 盘过滤 | 内容识别 | 内容识别 |
| 固定盘策略 | 默认排除 SATA/NVMe | 默认排除 SATA/NVMe |

---

## 8. 卷枚举

### 8.1 Linux

优先级：

1. `lsblk --json`：
   - 读取 `NAME`、`PATH`、`FSTYPE`、`MOUNTPOINT`、`TRAN`、`HOTPLUG`、
     `RM`、`TYPE`、`LABEL`、`UUID`；
   - 只保留已挂载、文件系统为 exFAT/vfat/fat/NTFS/ntfs3 的卷；
   - 接受 `TRAN=mmc`、`TRAN=usb`、`RM=1`、`HOTPLUG=1`。
2. `lsblk` 失败或没有匹配卷时，回退到目录扫描：
   - `/media/<user>`；
   - `/run/media/<user>`；
   - `/mnt` 的直接子目录。

`ID_DRIVE_FLASH_SD` 由 udev 规则使用，不参与 `lsblk` 卷枚举。
当前实现没有单独的 `/proc/self/mountinfo` / sysfs 枚举分支；如果后续需要
支持非标准挂载位置，可再增加。

排除：

- 根文件系统、`/boot`、`/home` 等系统挂载；
- `nfs`、`cifs`、`sshfs` 等网络文件系统；
- `loop`、`squashfs`、`tmpfs`、`overlay`；
- 非可移动的 SATA/NVMe 数据盘（除非用户显式 `--mount-point`）。

特别注意：

```text
/sys/block/mmcblk0/removable = 0
```

内置 SD 卡槽的 mmc 设备不是“可移动盘”，不能用 `removable` 单独过滤。
必须接受 `TRAN=mmc` 或 `MMC_TYPE=SD`。

### 8.2 Windows

见第 7 节。核心是：

- 可移动盘直接作为候选；
- 固定盘：`BusTypeSd` / `BusTypeMmc` 接受，`BusTypeUsb` 也接受（可能是
  USB 读卡器或 USB 移动硬盘），由内容层过滤；
- 固定盘：`BusTypeSata` / `BusTypeNvme` 默认拒绝；
- 系统盘永远排除；
- 无媒体盘符跳过。

### 8.3 回退策略

任何平台枚举失败时：

- 如果用户传入 `--mount-point` 或配置 `source.mount_point`，直接使用该路径；
- Linux 上 `auto` 模式记录 debug 日志并回退到 `source.scan_roots` / 默认目录扫描；
  `source.discovery: fs` 可显式只走目录扫描；
- Windows 上枚举失败返回空候选，用户使用 `--mount-point` 指定；
- 自动触发模式（udev）不使用目录扫描，只使用设备名查找挂载点。

---

## 9. 扫描

### 9.1 扫描根

默认只扫描：

```text
<挂载点>/DCIM
```

不再从挂载点根目录递归整张卡。原因：

- 相机照片按 DCF 规范位于 `DCIM`；
- 避免扫描 `NIKON/`、`System Volume Information` 等无关目录；
- 减少 U 盘/大容量卡上的无效 I/O；
- 与识别层的 DCF 硬门槛保持一致。

如果调用方直接传入一个本身包含照片的目录（测试或内部 API），可以按目录
本身扫描；生产流程始终从挂载点进入 `DCIM`。

边界约定：

- `DCIM` 必须是挂载点根目录的直接子目录；
- 识别阶段只检查 `DCIM` 的直接子目录是否符合 DCF 命名；
- 扫描阶段从 `DCIM` 起最多递归 3 层；
- 不跟随符号链接；
- 如果根目录同时存在多个大小写变体的 `DCIM`，按名称排序取第一个并记录
  WARNING。

### 9.2 JPG/RAW/HEIF + DCIM 视频

扫描器使用第 4.3 节的扩展名集合：

- 大小写不敏感；
- 仅接受普通文件；
- 文件大小必须大于 0；
- 不跟随符号链接，避免循环；扫描记录 size/mtime_ns/inode/device 快照，后续
  复制或哈希时以 `O_NOFOLLOW` 打开并用 `fstat` 复核，防止扫描后源路径被替换；
- 排序稳定，便于测试和日志复现；
- `media.include_videos: false` 时跳过视频并汇总告警；
- 已知侧车（LRV/THM/XML/SRT/CPI/MPL/XMP 等）不复制，但统计并告警；
  `.dat` / `.bin` 等相机辅助文件不参与扫描也不告警。

### 9.3 目录过滤

跳过以下目录：

```text
System Volume Information
$RECYCLE.BIN
.Trashes
LOST.DIR
found.000
```

限制递归深度（默认从 `DCIM` 起最多 3 层，`PhotoScanner.max_depth=3`），避免异常
目录结构拖慢扫描。

### 9.4 对现有链路的影响

- `PhotoFile` 增加 `kind`/`time_source`，其余结构保持不变；
- `PhotoRenamer` 不关心扩展名，RAW/HEIF/视频原文件名会保留在重命名结果中；
- `PhotoScanner.read_exif_from_photos()` 对 RAW 可用时读取 EXIF，失败时
  回退文件修改时间；
- 快速跳过（`sync/fastskip.py`）仍按路径、大小、mtime、EXIF 时间工作，RAW
  不需要特殊分支；
- 上传器按文件传输，不关心扩展名；
- 账本记录 SHA-256、相对路径、大小、时间来源/时区与 `kind` 等，详见
  [`ledger-design.md`](ledger-design.md)。

---

## 10. 主流程改造（历史）

### 10.1 本地识别提前

当前 `app.runner.run()` 的顺序是：

```text
检查 known_hosts
  ↓
拉取 NAS 账本
  ↓
查找挂载点
  ↓
识别相机卡
  ↓
扫描照片
```

新顺序：

```text
查找挂载点（必要时重试）
  ↓
本地识别相机卡（strict / balanced / manual）
  ├─ 不是相机卡 → 直接返回
  ↓
扫描 DCIM 下的照片
  ├─ 没有照片 → 直接返回
  ↓
检查 known_hosts
  ↓
拉取 NAS 账本
  ↓
快速跳过 / 哈希 / 缓存 / 上传
  ↓
写账本
  ↓
卸载
```

收益：

- 插 U 盘不访问 NAS；
- 空卡不访问 NAS；
- 自动触发失败时不会因为 NAS 不可达而误报；
- `sync/watch --dry-run` 是**在线只读预演**：读取/拉取 NAS 最新账本并检查
  目标可写性，但不哈希、不上传、不写清单，也不再推送 outbox 或创建远端目录；
- 需要完全离线时使用独立的 `preview` 命令：共享同一套卡片识别、扫描与
  分类规则，但完全不访问 NAS，只读本地缓存/清单并输出目标路径预览，
  不播放声音、不发送通知、不触发钩子；设计见
  [`preview-design.md`](preview-design.md)。

### 10.2 自动流程

```text
udev
  → nasphotosync sync --udev <device>
  → 等待挂载
  → strict 识别
  → 扫描
  → NAS 同步
  → 卸载
  → 提示音
```

### 10.3 `watch` 流程

```text
nasphotosync watch
  → 预检 OpenSSH
  → 枚举候选卷
  → 多张有效卡只取第一张，其余记录日志
  → 轻量探测
  → balanced 识别
  → settle 二次确认
  → 持锁同步这一张卡
  → 卸载
  → 退出
```

### 10.4 退出码与提示音

| 场景 | 退出码 | 提示音 |
|---|---:|---|
| 自动模式：非相机卡 | 0 | 无 |
| 自动模式：挂载点超时未就绪 | 0 | 无 |
| 自动模式：空相机卡 | 0 | 无（无照片可传） |
| `watch`：忽略 U 盘，继续等待 | 不退出 | 无 |
| `watch`：超时未发现相机卡 | 3 | 可选失败音（按现有行为） |
| `watch`：空相机卡（有 DCF 子目录） | 0 | 成功音或静音（按现有行为） |
| `watch` / `sync`：多张有效卡 | 0 或 1 | 只处理第一张，其余记录日志；按第一张结果提示 |
| 已有任务运行，新进程锁冲突 | 0（udev）/ 1（watch、手动） | 默认只写 WARNING，不响铃 |
| NAS 不可达/认证失败 | 1 | 失败音 |
| 手动显式指定路径：不是相机卡 | 1 | 失败音 |
| 相机卡同步失败 | 1 | 失败音 |
| 相机卡同步成功 | 0 | 成功音 |
| Ctrl+C | 130 | 无 |

### 10.5 多卡处理：本阶段不支持

本阶段明确只支持单卡处理：

- 已有 NAS PhotoSync 任务正在运行时，udev 触发的新进程使用非阻塞锁，立即
  输出 WARNING 并退出；
- `watch` 枚举到多张有效卡时，只处理路径排序第一张，其余记录日志后忽略；
- 不排队、不等待、不并行；
- 多卡顺序队列的设计移到
  [`multi-card-queue-design.md`](multi-card-queue-design.md)，作为
  下一阶段任务。

警告文案：

```text
已有 NAS PhotoSync 任务正在处理另一张卡，当前版本不支持多卡并发，已跳过本次插入
```

---

## 11. 日志与诊断

### 11.1 `nasphotosync inspect`

`inspect` 是只读诊断命令，复用生产识别逻辑，但不扫描全部照片、不计算哈希、
不访问 NAS、不写账本、不修改卡内容。

#### 命令形式

```bash
# 不带路径：枚举当前平台的候选卷，逐个输出识别结果
nasphotosync inspect

# 指定挂载点或盘符：只检查该路径
nasphotosync inspect /media/user/ABCD-1234
nasphotosync inspect E:\

# 机器可读输出
nasphotosync inspect --json
nasphotosync inspect --json /media/user/ABCD-1234

# 显示更多细节
nasphotosync inspect --verbose
```

#### 已实现的功能

`inspect` 复用 `source/cardcheck.py::inspect_card` 与
`source/cardid.py::identify_card`，只输出以下字段：

1. **结构与媒体统计**
   - 挂载点；
   - 根目录是否存在 `DCIM`；
   - `DCIM` 下匹配 DCF 正则的子目录；
   - 媒体总数与按类别统计 `jpg` / `raw` / `heif` / `video`；
   - 侧车文件数量（`video_count` 即使被配置关闭也会统计）；
   - `media.include_videos: false` 时的提示。

2. **EXIF 摘要**
   - 从样本中读取 `Make` / `Model` / `DateTimeOriginal`；
   - 不显示 GPS，不输出完整 EXIF 字典；读取失败时不输出逐项原因。

3. **识别结论**
   - 同时显示 `strict` / `balanced` / `manual` 三种策略的接受/拒绝及
     `balanced` 的原因代码；
   - 不输出“样本文件路径”“RAW 降级单独一行”等未实现字段；`raw_fallback`
     在 JSON 中提供。

4. **卡片标识与容量**
   - JSON 中提供 `card_id`、`card_id_source`、`card_id_reliable`、
     `total_bytes`、`free_bytes`；
   - `--verbose` 在人类可读输出中追加 `Card ID` 一行。

5. **退出码**
   - 指定路径且 `balanced` 判定为相机卡：0；
   - 非相机卡或没有候选卷：1；
   - 路径不存在、配置文件加载失败：2；
   - 不带路径时 `list_candidate_mounts()` 枚举所有候选卷并逐个输出三种策略。

6. **只读与非目标**
   - 不扫描全部媒体、不计算 SHA-256、不读取账本、不上传、不写清单/数据库、
     不修改卡、不输出 GPS；
   - 当前实现**不**输出设备路径、传输类型、文件系统、UUID/卷标、只读状态或
     系统盘判断（这些属于后续增强，不应作为现有行为依赖）。

#### 输出示例

```text
Volume: /media/user/ABCD-1234
  DCIM: yes
  DCF directories: 100NZ502
  Media files: 559 (jpg=550, raw=0, heif=5, video=4)
  Sidecar files: 2 (not copied)
  EXIF: NIKON CORPORATION / NIKON Z50_2 / 2026-12-05T15:58:50
  Verdict: strict=accepted balanced=accepted manual=accepted
  Reason: dcf_media
```

#### JSON 输出

`--json` 输出 `{"volumes": [...]}`，每个卷包含 `strict` / `balanced` /
`manual` 三份相同结构的判定对象；字段由 `cli/output.py::_verdict_payload`
构造：

```json
{
  "volumes": [
    {
      "mount_point": "/media/user/ABCD-1234",
      "strict": {
        "mount_point": "/media/user/ABCD-1234",
        "policy": "strict",
        "is_camera": true,
        "reason": "dcf_jpg_raw_exif",
        "has_dcim": true,
        "dcf_dirs": ["100NZ502"],
        "media_total": 559,
        "jpg_count": 550,
        "raw_count": 0,
        "heif_count": 5,
        "video_count": 4,
        "sidecar_count": 2,
        "videos_enabled": true,
        "raw_fallback": false,
        "exif": {
          "make": "NIKON CORPORATION",
          "model": "NIKON Z50_2",
          "datetime_original": "2026-12-05T15:58:50"
        },
        "card_id": "linux-uuid:ABCD-1234",
        "card_id_source": "linux_uuid",
        "card_id_reliable": true,
        "total_bytes": 128000000000,
        "free_bytes": 122000000000
      },
      "balanced": {"is_camera": true, "reason": "dcf_media"},
      "manual": {"is_camera": true, "reason": "dcf_media"}
    }
  ]
}
```

> 示例中 `balanced` / `manual` 省略了重复字段，实际输出三份完整判定对象。

#### 非目标

- 不扫描全部照片；
- 不计算 SHA-256；
- 不读取账本；
- 不上传；
- 不修改卡、清单或数据库；
- 不显示 GPS；
- 不替代 `nasphotosync status` / `nasphotosync audit`。

### 11.2 日志约定

- 识别成功：INFO 记录挂载点、策略、原因与媒体数量
  （`Camera SD card detected: ...`）；详细 DCF/EXIF 由 `inspect` 输出；
- 非相机卡：DEBUG 记录原因（无 `DCIM`、无 DCF、无媒体、EXIF 缺失等），
  `watch` 轮询命中时只记一次，避免每秒刷屏；
- 不记录 GPS 坐标；
- 不记录照片内容；
- 不记录完整 EXIF 字典。

---

## 12. 误识别边界与安全

### 12.1 普通 U 盘

普通 U 盘（无 `DCIM`、无 DCF 目录、无 JPG/RAW）会被稳定拒绝。

### 12.2 完整克隆卡

如果 U 盘里完整复制了相机卡：

```text
DCIM/100NIKON/DSC_0001.JPG
DCIM/100NIKON/DSC_0001.NEF
```

并保留了 EXIF，那么任何纯内容识别都无法区分它与真卡。这是本设计的
已知限制，不是实现缺陷。

可选的缓解措施（本阶段均不实现）：

- 维护已知卡片白名单；
- 只在 mmc/SD 硬件路径上自动触发；
- 用户手动 `ignore` 某个卷。

“首次见卡确认”已明确暂不考虑。

### 12.3 手机卡、行车记录仪、运动相机

- 手机 `DCIM/Camera/...` 不是 DCF 子目录，会被拒绝；
- 手机 `DCIM/100ANDRO/...` 若带 EXIF，可能被识别；
- 行车记录仪/运动相机如果使用 DCF 且写 JPG/视频，会被识别；
- 只有 `DCIM` 内视频的卡会被识别；只有 `PRIVATE` 视频目录的卡仍被拒绝。

### 12.4 空卡

- `watch` 的 `balanced` 只接受“`DCIM` 下至少有一个 DCF 子目录”的空卡，
  同步后报告“无照片”，退出 0；
- 只有空 `DCIM`、没有 DCF 子目录的卷在 `balanced` 下也拒绝，避免普通 U 盘
  被当成空相机卡；
- 自动触发的 `strict` 不接受没有媒体文件的卡；空卡没有照片，不需要自动
  同步。

### 12.5 宽触发安全

udev 宽匹配意味着任何 U 盘都可以启动一次 `nasphotosync sync --udev`。为此：

- 程序必须在访问 NAS 之前完成本地识别；
- 非相机卡静默退出；
- 不播放失败音；
- 不写账本；
- 不修改卡内容；
- 服务同步主体以普通用户运行，不使用 root；
- `--automount` 的 root 前缀只执行安装到 `/usr/libexec/nas-photosync/` 的
  root 所有 helper，使用干净 `PATH`，不执行用户可写目录中的 Python；helper
  仅按设备名与只读挂载选项操作，不读取卡内文件内容。

仍需注意：如果攻击者构造一张符合 DCF + JPG/RAW + EXIF 的恶意卡，自动
模式会把它当作相机卡上传。本阶段接受该风险；更高安全性场景建议使用
`watch` 手动确认，或只在可信硬件路径上启用自动触发。

---

## 13. 测试计划

### 13.1 单元测试

| 用例 | 预期 |
|---|---|
| Nikon 结构 `DCIM/100NZ502/DSC_0001.JPG` + Make/Model/DateTimeOriginal | strict 通过 |
| Canon 结构 `DCIM/100CANON/IMG_0001.CR3` | strict 通过（EXIF 可读时） |
| Sony 结构 `DCIM/100MSDCF/DSC00001.ARW` | strict 通过 |
| Fuji 结构 `DCIM/100_FUJI/DSCF0001.RAF` | strict 通过 |
| Panasonic `DCIM/100_PANA/P1000001.RW2` | strict 通过 |
| Pentax `DCIM/100PENTX/IMGP0001.DNG` | strict 通过 |
| 只有 JPG 的普通相机卡 | balanced 通过 |
| 只有 RAW 的相机卡 | strict/balanced 通过（EXIF 可读；不可读时 strict 降级） |
| HEIF-only 卡，文件头有效 | strict/balanced 通过 |
| HEIF 文件头无效 | strict 拒绝 |
| `DCIM` 内视频-only 卡，文件头有效 | strict/balanced 通过 |
| `media.include_videos=false` 的纯视频 DCF | balanced 按空卡处理，strict 拒绝 |
| 只有 `PRIVATE/M4ROOT` 视频卡 | 拒绝 |
| 空 `DCIM`（无 DCF 子目录） | strict/balanced 均拒绝 |
| `DCIM/100NZ502` 无媒体 | balanced 接受；strict 拒绝 |
| 无 `DCIM` 的 U 盘 | 拒绝 |
| `DCIM/Photos/IMG_0001.JPG` | 拒绝 |
| `DCIM/100NIKON/notes.txt` | 拒绝 |
| 大小写混合 `dcim/100nz502/dsc_0001.jpg` | 通过 |
| 零字节 JPG | 扫描器跳过；strict 头部校验拒绝；balanced 统计计入 |
| 符号链接目录 | 不跟随 |
| 系统盘/网络盘 | 自动枚举排除；显式路径按内容识别 |
| 完整克隆卡 | 通过（记录为已知限制） |
| JPG 有 Make/Model，但无 DateTimeOriginal | strict 拒绝；balanced 通过 |
| JPG 完全无 EXIF | strict 拒绝；balanced 通过 |
| RAW 有 DCF 结构，但 EXIF 不可读 | strict 降级 balanced；记录 WARNING |
| 损坏 JPEG | strict 继续尝试下一个样本 |

### 13.2 集成测试

- 临时目录模拟相机卡：`DCIM/100XXXX/DSC_0001.JPG` + 真实 EXIF 样本；
- 模拟 U 盘：无 `DCIM`、`DCIM/Photos`、`DCIM/100XXXX/notes.txt`；
- `watch` 忽略 U 盘后继续等待；
- 自动模式 `run(--udev)` 对非相机卡退出 0、无提示音、不访问 NAS；
- 自动模式对 RAW EXIF 不可读的卡降级 balanced，并记录 WARNING；
- 早期本地识别失败时不触发 SSH/账本；
- 空卡 `watch` 返回 0、消息为“无照片”；
- RAW 文件进入扫描、哈希、上传链路；
- 快速跳过对 RAW 的路径/大小/mtime 分类正常；
- 两张模拟卡同时存在：`watch` 只处理路径第一张，第二张记录 WARNING 后忽略；
- 已有锁被占用时，`--udev` 新进程输出 WARNING、退出 0、不访问 NAS、不响铃；
- 已有锁被占用时，手动 `sync` 输出 WARNING/错误并退出 1；
- 卡片快速拔出再插入：不被任何去重窗口跳过，能正常处理新照片；
- `--udev` 无新照片时不播放成功音；
- NAS 不可达：单卡同步失败并返回 1；
- `nasphotosync inspect` 同时输出 strict/balanced/manual 判定，且不访问 NAS。

### 13.3 实机验收（计划清单；完成状态见 18.3 与 roadmap）

Linux：

- 内置 mmc 读卡器插入 Nikon 卡：udev 自动触发并同步；
- 同一张卡通过 USB 读卡器插入：自动触发并同步，卡片 ID 不变；
- 普通 U 盘：无提示音、无 NAS 访问、退出 0；
- `nasphotosync watch` 在 U 盘插入后继续等待；
- `nasphotosync watch --mount-point` 处理指定路径；
- 空卡（有 DCF 子目录）：`watch` 报告无照片；
- RAW 卡：能扫描并上传（纯 RAW-only 卡仍待实机验收；混合卡已通过）；
- 同时插入两张相机卡：只处理第一张，第二张输出 WARNING（计划项，待实机验收）。

Windows：

- `nasphotosync watch` 识别 USB 读卡器；
- `nasphotosync watch` 识别内置读卡器（可移动或 BusType SD/MMC）；
- 普通 U 盘被忽略；
- `--mount-point E:\` 处理固定盘读卡器（固定盘读卡器硬件仍 BLOCKED，见 Windows 验收计划）；
- 不自动卸载，符合现有行为。

### 13.4 验收标准

- 不修改配置即可识别当前 Nikon 内置卡；
- 不再依赖 USB VID/PID；
- 普通 U 盘自动模式无提示音、无 NAS 请求；
- JPG 和 RAW 都能扫描；
- 已有任务运行时，新插入卡触发的进程输出 WARNING 并退出，不进入队列；
- 同时插入两张卡时只处理第一张，第二张记录日志后忽略；
- `nasphotosync inspect` 能解释 strict/balanced 判定及拒绝原因；
- 旧 `sd_card` 配置字段不会影响运行；
- 现有账本、快速跳过、缓存、上传测试全部通过；
- README 和设计文档同步更新。

---

## 14. 实施阶段（历史记录）

### Phase 1：识别核心

- 新增 `cardcheck.py` 识别模块（DCF 正则、JPG/RAW 扩展名、EXIF
  Make/Model/DateTimeOriginal、RAW 降级、缓存）；
- 改造 `detector.py`，移除 `require_photos`，统一使用 `policy`；
- 增加 strict / balanced / manual 三种策略；
- 单元测试覆盖 DCF、扩展名、U 盘负例、空卡、RAW、DateTimeOriginal。

### Phase 2：扫描与配置

- 改造 `scanner.py`：DCIM 扫描、JPG+RAW、大小写不敏感、目录过滤；
- 删除 `sd_card` 配置，迁移到 `storage.eject_after_sync`；
- 删除 `watch.mount_roots` / `include_fixed_drives`；
- 不提供旧配置兼容；
- 更新相关测试。

### Phase 3：卷枚举

- Linux：`lsblk`；失败时回退目录扫描；
- Windows：`GetDriveTypeW` + BusType；
- 排除系统盘、网络盘、loop；
- 保留 `--mount-point` 兜底；
- 单元测试使用固定 JSON/文本 fixture，不依赖真实硬件。

### Phase 4：udev + 主流程

- 更新 udev 规则；
- 改造 systemd 服务，增加 `--udev`；
- 主流程本地识别提前；
- 非相机卡静默退出；
- 挂载点重试；
- `--udev` 保持非阻塞锁；锁冲突输出 WARNING 并退出 0；
- 手动 `sync` / `watch` 锁冲突输出警告并退出；
- 多卡同时插入只处理第一张并警告；
- 更新安装/卸载/测试脚本。

### Phase 5：文档与验收

- 更新 README 的触发条件、配置、FAQ；
- 更新 `docs/dev/design/watch-mode-design.md`；
- 新增本文档；
- 实现并文档化 `nasphotosync inspect`；
- Linux/Windows 实机验收；
- 记录验收结果。

---

## 15. 评审结论（历史记录）

以下问题已在评审中确定：

- ✅ 本阶段只做“广泛识别”，只支持单卡；
- ✅ 已有任务运行时，新插入卡触发的进程直接退出并输出 WARNING；
- ✅ `storage.eject_after_sync`；
- ✅ 严格模式要求 `Make` / `Model` / `DateTimeOriginal`；
- ✅ RAW EXIF 不可读时允许自动降级为 `balanced`；
- ✅ 删除 `watch.mount_roots` / `watch.include_fixed_drives`；
- ✅ 实现 `nasphotosync inspect`；
- ✅ 暂不考虑首次见卡确认；
- ✅ 空 `DCIM` 在 `balanced` 下不接受，必须至少有一个 DCF 子目录；
- ✅ RAW 降级采样优先 RAW；只有采样 RAW 文件头有效且没有完整 EXIF 才降级；
- ✅ 显式设备/路径用 `balanced`，无参数自动枚举用 `strict`；
- ✅ Windows BusType 获取失败时只接受可移动盘，固定盘用 `--mount-point`；
- ✅ `DateTimeOriginal` 支持现有三种格式，非法值视为缺失；
- ✅ 识别只查 `DCIM` 直接子目录，扫描最多 3 层，不跟随符号链接；
- ✅ superfloppy udev 规则保留，重复触发由非阻塞锁处理。

### 15.1 暂不实现的功能（决策记录）

| 功能 | 决定 | 原因 |
|---|---|---|
| 多卡顺序队列 | 下一阶段 | 设计移到 [`multi-card-queue-design.md`](multi-card-queue-design.md) |
| recent 标记去重 | 暂不实现 | 会让“快速拔插”被误跳过；当前单卡阶段不需要 |
| udev 跨服务提示音汇总 | 暂不实现 | 需要单 worker/队列协调器，架构改动大 |
| 首次见卡确认 | 暂不实现 | 交互复杂，当前接受克隆卡/恶意卡残余风险 |
| Windows 自动触发 | 不做 | 本阶段 Windows 仅提供 `watch` |
| TIFF/PNG/AVIF 扫描 | 不做 | 当前只支持 JPG/RAW/HEIF 与 DCIM 内视频 |
| Sony XAVC/AVCHD/MP_ROOT 目录 | 暂缓 | 当前视频范围只到 DCIM |

### 15.2 开发前置条件检查

结论：**广泛识别功能已完成首版实现。** 设计层没有剩余的阻塞性决策；
剩余项是平台技术验证和实机验收。

已明确、可以直接开发：

- DCF 硬门槛；
- 不维护品牌白名单；
- JPG/RAW/HEIF 扩展名与 DCIM 内视频；
- strict / balanced / manual 三种策略；
- strict 要求完整 EXIF，或有效 HEIF/视频文件头；
- RAW EXIF 不可读时允许降级；
- 空 `DCIM` 的接受条件；
- 删除 `sd_card`、`watch.mount_roots`、`watch.include_fixed_drives`；
- `storage.eject_after_sync`；
- Linux udev 宽匹配 + 程序内过滤；
- Windows 仅 `watch`，BusType 获取失败时回退可移动盘；
- 非相机卡静默、不访问 NAS；
- 单卡限制：已有任务时新进程 WARNING 退出；
- `nasphotosync inspect` 的功能范围。

已完成的技术验证：

1. Linux 内置/USB 读卡器：`lsblk` / `inspect` 能稳定得到
   mmc/usb、exfat、UUID、挂载点；
2. 同一张 Nikon 卡通过 USB 读卡器：strict 通过；
3. 普通 U 盘（两个分区）：`no_dcim` 拒绝，udev 服务退出 0，无 NAS 请求；
4. udev 规则已安装；U 盘触发 `sda1/sda2` 服务并静默退出；
5. USB 读卡器重新插入后自动触发 `sda1` 服务，strict 识别、快速跳过、
   成功卸载；
6. 操作锁被占用时，`sync --udev` 输出 WARNING 并退出 0；
7. 空 `DCIM`、只有 `notes.txt` 的 DCF 目录在测试中验证拒绝。

待实机验收：

1. Windows 内置读卡器（BusType SD/MMC）与 USB 读卡器；
2. 真实 RAW-only 卡；
3. 多张相机卡同时插入的告警行为。

建议收尾顺序：

1. Windows 实机测试；
2. RAW-only 卡测试；
3. 多卡告警行为测试；
4. 记录验收结果。

---

## 16. 附录

### 16.1 早期实测卡信息（2026-12-08）

```text
内置读卡器：/dev/mmcblk0p1（mmc）
USB 读卡器：/dev/sda1（usb）
文件系统：exfat
UUID：ABCD-1234
容量：119.2G
挂载点：/media/user/ABCD-1234
DCIM：DCIM/100NZ502
媒体：559 个 JPG
EXIF：NIKON CORPORATION / NIKON Z50_2
内置 udev：MMC_TYPE=SD, ID_DRIVE_FLASH_SD=1
USB udev：ID_BUS=usb, ID_FS_TYPE=exfat
```

### 16.2 关键文件影响范围（当前路径）

| 当前路径 | 职责 |
|---|---|
| `src/nas_photosync/source/detector.py` | 识别入口；调用 DCF/EXIF 分类器 |
| `src/nas_photosync/source/cardcheck.py` | DCF 结构、JPG/RAW/HEIF/视频证据、EXIF 判定 |
| `src/nas_photosync/media/scanner.py` | DCIM 扫描、媒体扩展名、侧车统计、大小写不敏感 |
| `src/nas_photosync/media/heif.py` | HEIF 文件头与内嵌 EXIF |
| `src/nas_photosync/media/video_meta.py` | 视频文件头与 `mvhd` 时间 |
| `src/nas_photosync/source/mounts.py` | 卷枚举，Linux/Windows 平台分支 |
| `src/nas_photosync/app/config_defaults.py` / `app/config.py` | 默认配置与 `source.*`（含 `source.eject`、`source.discovery`）校验 |
| `src/nas_photosync/sync/pipeline.py` | 本地识别提前、非相机卡静默处理 |
| `src/nas_photosync/app/watch.py` / `watch_loop.py` | balanced 识别、缓存、U 盘忽略、单卡处理与常驻循环 |
| `src/nas_photosync/cli/` | `sync --mount-point`、`inspect`、`--udev` |
| `src/nas_photosync/udev/99-nas-photosync.rules` | 唯一宽匹配模板（随 wheel/sdist 分发；源码脚本直接读取） |
| `src/nas_photosync/systemd/nas-photosync-trigger@.service` | 唯一 udev 触发服务模板 |
| `src/nas_photosync/systemd/nas-photosync-trigger@.service.d/50-automount.conf` | 唯一可选自动挂载/卸载 drop-in 模板 |
| `src/nas_photosync/platforms/mounting.py` / `app/udev_mount.py` | 自动挂载/卸载设备校验、只读挂载与清理；`mounting.py` 同时作为 root helper 源文件安装到 `/usr/libexec/nas-photosync/nas-photosync-udev-helper` |
| `scripts/install-udev.sh` | 从源码安装 udev 规则与服务，校验源文件属主/权限，读取包内模板并渲染路径/用户；`--automount` 安装受保护 helper 并启用自动挂载 |
| `scripts/diagnose-udev.sh` | 规则静态检查、U 盘静默/内置读卡器事件监控 |

> 早期版本的扁平模块路径（如 `src/nas_photosync/detector.py`、`main.py`、
> `scanner.py`）已迁移到上表对应的子包；历史记录中的旧路径不再代表当前
> 代码位置。

### 16.3 相关配置

识别相关字段为 `source.mount_point`、`source.scan_roots`、
`source.discovery`、`source.card_id`、`source.eject`、`source.watch.*` 与
`media.include_videos`；完整字段、默认值与示例见
[`docs/user/configuration.md`](../../user/configuration.md)。不需要配置相机卡容量、
文件名模式或固定挂载点（显式挂载点可用 `source.mount_point` 或
`--mount-point`）。

---

## 17. 结论（历史记录）

本设计把“读卡器识别”改为“相机卡内容识别”：

- 不再依赖 USB VID/PID；
- 不再依赖品牌路径枚举；
- 以 DCF 结构为硬门槛；
- 以 JPG/RAW 媒体文件和 EXIF 作为内容证据；
- Linux 通过 udev 宽匹配 + 程序内严格过滤实现后台自动触发；
- Windows 只保留 `watch`；
- 普通 U 盘静默忽略，不响铃、不访问 NAS；
- 本阶段只处理单卡；已有任务运行时，新插入卡触发的进程输出 WARNING 后退出；
- 多卡队列设计移到下一阶段文档，不在本阶段实现；
- 配置简化为 `watch` 参数和 `storage.eject_after_sync`。

核心原则：

> **自动触发可以宽，最终识别必须严；识别必须在 NAS 操作之前完成。**
>
> **本阶段只保证单卡正确性；多卡并发明确拒绝，不静默排队。**


---

## 18. 验证记录（2026-12-08）

### 18.1 验证环境

```text
系统：Ubuntu 24.04（当前开发/测试机）
Python：3.12
相机卡：Nikon Z50_2，exfat，UUID=ABCD-1234，119.2G
内容：DCIM/100NZ502，559 张 JPG
读卡器：
  - 内置 mmc 读卡器（mmcblk0p1）
  - USB 读卡器（sda1，USB Mass Storage，05e3:0749）
U 盘：
  - sda1 NTFS，59.8G
  - sda2 vfat，1M
```

### 18.2 已完成验证

| 编号 | 验证项 | 结果 | 证据 |
|---|---|---|---|
| V-01 | 内置 mmc 读卡器 strict 识别 | 通过 | `nasphotosync inspect`：DCF `100NZ502`、559 JPG、NIKON Z50_2 EXIF |
| V-02 | 内置 mmc 读卡器扫描 | 通过 | `nasphotosync sync --dry-run` 扫描 559 张 |
| V-03 | USB 读卡器 strict 识别 | 通过 | 同一 UUID `ABCD-1234`，`sda1`、`transport=usb` |
| V-04 | 内置/USB 读卡器卡片标识一致性 | 通过 | 两者均为 `linux-uuid:ABCD-1234` |
| V-05 | 普通 U 盘拒绝 | 通过 | `sda1`/`sda2` 均 `no_dcim`，`inspect` 退出 1 |
| V-06 | U 盘 udev 静默处理 | 通过 | `nas-photosync-trigger@sda1/sda2` 正常结束，未访问 NAS、未响铃 |
| V-07 | U 盘 `watch` 忽略 | 通过 | `watch --timeout 1` 继续等待并超时退出 3 |
| V-08 | 相机卡 udev 自动触发 | 通过 | 重新插入 USB 读卡器后自动启动 `nas-photosync-trigger@sda1` |
| V-09 | udev strict 识别与快速跳过 | 通过 | 559 张 trusted，candidate=0，滚动校验 50 张一致 |
| V-10 | 自动卸载 | 通过 | `udisksctl unmount -b /dev/sda1` 成功，卡已卸载 |
| V-11 | 操作锁冲突 | 通过 | `sync --udev sda1` 输出 WARNING，退出 0，不处理 |
| V-12 | 空 `DCIM` / `notes.txt` 负例 | 通过 | 单元测试拒绝 |
| V-13 | JPG + RAW 扫描与大小写 | 通过 | 单元测试覆盖 |
| V-14 | 自动化测试 | 通过 | `459 passed, 3 skipped`（2026-12-08 基线，当前数量以实际运行为准） |
| V-15 | 静态检查 | 通过 | `ruff check`、`ruff format --check`、`mypy src/` |

### 18.3 尚未完成或待回归的验证

| 编号 | 待验证项 | 当前状态 | 备注 |
|---|---|---|---|
| P-01 | Windows 内置读卡器 | 已实机验证（2026-12-11） | SDXC / BusType SD，自动枚举 `E:\`，真实上传成功；见 [`watch-mode-design.md`](watch-mode-design.md) 14.2.1 |
| P-02 | Windows USB 读卡器 | 已实机验证（2026-12-11） | 1790 张 / 15.9 GiB 上传成功 |
| P-03 | Windows U 盘拒绝 | 已实机验证（2026-12-11） | 模拟 U 盘目录退出 3，未识别为相机卡 |
| P-04 | 真实 RAW-only 卡 | 未实机验证 | 本轮真实卡含 18 个 NEF，随 JPG 上传成功；仍无 RAW-only 卡 |
| P-05 | 多张相机卡同时插入 | 未实机验证 | 当前单卡；需第二张卡验证“只处理第一张 + WARNING” |
| P-06 | 多卡队列 | 未实现 | 见 [`multi-card-queue-design.md`](multi-card-queue-design.md) |
| P-07 | udev `--automount` 自动挂载/卸载实机验收 | 主链路已实机验收（2026-12-18，无头 Ubuntu 26.04，本地构建 wheel + 测试 venv）：root 安装 drop-in、逐卡 fstab 停用、udevadm trigger 触发、只读挂载、strict 识别、快速跳过、滚动校验、服务退出自动卸载均通过；SEC-03/SEC-08 加固后已于 2026-12-20 完成真实 root 复验（含不同 UUID 卡免 fstab 配置挂载），详见 18.6、18.9 | 普通 U 盘临时只读挂载后清理、同步失败仍卸载由自动化测试覆盖，具备对应物理硬件时可补实机验收 |

### 18.4 已知限制

- 完整复制相机卡的 U 盘在内容上无法与真卡区分；
- 手机卡如果使用 DCF 结构且带 EXIF，可能被识别；
- 普通 U 盘也会触发 udev 服务，但会被静默拒绝；
- `source.eject: auto` 成功后卡片会卸载，继续使用需重新插拔或 `udisksctl mount`；
- Windows 的 BusType 逻辑已在 2026-12-11 用内置 SDXC 与 USB 读卡器实机验证；
  固定盘读卡器（BusType 读取失败）仍无硬件验证。

### 18.5 测试机状态快照（2026-12-11 回归后）

```text
内置读卡器：SDXC（BayHubTech，BusType SD），E:\ 已挂载
测试卡：64GB exFAT，1790 个媒体文件（1772 JPG + 18 NEF），15.9 GiB
USB 读卡器：已拔出
U 盘：未插入
NAS 测试目录：/volume1/.nas-photosync/win-e2e（1797 条照片/账本）
```

### 18.6 udev `--automount` 实机验收（2026-12-18）

#### 18.6.1 环境与准备

```text
无头机：muzing-pc4，Ubuntu 26.04.1 LTS，systemd 259，无桌面会话
测试版本：本地构建 wheel/sdist（含 --automount，版本号仍为 0.5.2）
安装方式：~/nas-photosync-automount-test/venv（系统 Python 3.14.4，
          依赖通过清华镜像源安装）+ 本地 wheel
相机卡：USB 读卡器，/dev/sdb1，exFAT，UUID=DA0C-005E，
        1790 个媒体文件（JPG 1772、NEF 18），15.9 GiB
原系统状态：pipx 安装的 nasphotosync 0.5.2 + 旧触发服务 + 逐卡 fstab
```

测试前先备份 `/etc/fstab`、udev 规则与触发服务到
`~/nas-photosync-automount-test/backup/`，备份用户配置，并临时将
`source.eject` 设为 `never`；测试结束恢复全部文件。

#### 18.6.2 执行步骤与结果（2026-12-18 历史记录；SEC-03 后的 helper 变化见 18.6.5）

下表记录的是 SEC-03 之前 `system udev-mount` / `system udev-unmount` 的调用方式，
用于追溯当时验收；当前 drop-in 使用 root helper，见 18.6.5。

| 步骤 | 命令/操作 | 结果 |
|---|---|---|
| 1. 远端自动化测试 | 从 sdist 运行 `tests/platforms/test_mounting.py`、`tests/app/test_udev_mount.py`、`tests/app/test_system.py`、`tests/cli/test_system.py` 与 `tests/integration/test_scripts.py` | 155 passed, 11 skipped（环境条件跳过）；与本地全量门禁结论一致 |
| 2. 安装新系统集成 | `sudo .../venv/bin/nasphotosync system install-udev --automount --user muzing --executable .../venv/bin/nasphotosync`；此前注释掉 fstab 中的 `UUID=DA0C-005E` 条目 | `unchanged` udev 规则，`update` 触发服务并生成 `.bak`，`create` drop-in；`systemd-analyze verify` 通过 |
| 3. 触发 udev | `sudo udevadm trigger --action=add --sysname-match=sdb1` | 启动 `nas-photosync-trigger@sdb1.service` |
| 4. 挂载 helper | `ExecStartPre=+... system udev-mount %i` | journal：`Mounted /dev/sdb1 (exfat) at /run/nas-photosync/mnt/sdb1 with options ro,nosuid,nodev,noexec` |
| 5. 同步主体 | `ExecStart=... sync --udev sdb1`，以 `muzing` 用户运行 | 找到新挂载点；strict 识别成功（`dcf_jpg_raw_exif`，1790 媒体）；`trusted=1790`、`candidate=0`；滚动校验 50 张通过；结果 `No new photos to upload` |
| 6. 程序卸载策略 | 配置 `source.eject: never` | 日志：`Configuration disables ejecting after sync` |
| 7. 服务退出清理 | `ExecStopPost=+... system udev-unmount %i` | journal：`Unmounted /run/nas-photosync/mnt/sdb1 (via udev helper)`；挂载点与临时目录移除；服务 `Deactivated successfully`、`Finished` |
| 8. 恢复原状 | 运行恢复脚本并核对 | `/etc/fstab` 条目恢复、触发服务路径恢复为 pipx 可执行文件、drop-in 目录移除、`/run/nas-photosync` 清理、`/etc` 备份清理、无遗留挂载；`systemd-analyze verify` 通过 |

#### 18.6.3 安全拒绝路径（非 root 验证）

在不挂载真实设备的前提下，使用真实块设备直接调用底层 helper：

- `/dev/sda2`（ext4 系统盘）被拒绝：`unsupported filesystem type ... ext4`；
- `/dev/sda`（无文件系统）被拒绝；
- `../sda2` 路径穿越被拒绝：`invalid device name`；
- 对 `sda2` 调用 `udev-unmount` 判定为非 helper 挂载，良性跳过，未卸载系统盘；
- 非 root 调用 `system udev-mount` 返回 2 并提示需要 sudo。

#### 18.6.4 覆盖边界

本次实机验收覆盖了“插卡 → udev 触发 → 只读挂载 → 识别同步 → 服务退出
自动卸载 → 系统集成恢复”的主链路。以下物理场景没有对应硬件，由自动化测试
覆盖，后续具备硬件时可补实机确认：

- 更换另一张不同 UUID 的 SD 卡免配置挂载；
- 普通 U 盘临时只读挂载后由 strict 识别拒绝并自动卸载；
- NAS 不可达或上传失败时服务退出仍卸载（`ExecStopPost` 逻辑与单元测试覆盖）。

#### 18.6.5 SEC-03 后的说明（2026-12-19）

上述实机验收记录于 2026-12-19 安全加固之前：当时 drop-in 以 root 调用
`<venv>/bin/nasphotosync system udev-mount`。SEC-03 后 drop-in 改为干净
`PATH` 下调用 root 所有的
`/usr/libexec/nas-photosync/nas-photosync-udev-helper`，其内容就是
`platforms/mounting.py`（挂载校验、只读选项与卸载逻辑未变），并且
`uninstall-udev` 会移除 helper。SEC-08 将挂载根保持为 root/helper 所有、
权限 `0711`（仅可遍历），挂载点收紧为 helper 所有 `0700`，挂载选项追加
`uid/gid/umask=077` 并在 drop-in 中传入运行用户/组；挂载前以 fd/inode 复核
防止替换。自动化测试覆盖了 root 前缀路径、helper 属主/权限、渲染转义与命令
构造（见 18.7/18.8）；2026-12-20 已按用户文档验收清单完成真实 root 安装、
挂载与卸载复验，详见 18.9。

### 18.7 自动挂载 root helper 安全加固验证（2026-12-19，SEC-03）

本次未执行真实系统修改或真实挂载，验证全部由自动化测试与静态检查完成：

- `tests/app/test_system.py`：断言 drop-in 的 `ExecStartPre`/`ExecStopPost`
  使用 `/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin` 与固定 helper 路径、
  不含 `@CLI_BIN_DIR@` 或用户 CLI 路径；默认上下文下 root 前缀不含项目/venv
  路径；渲染拒绝换行、NUL、控制字符与 C1 控制字符并把 `%` 转义为 `%%`；
  helper 目录/目标拒绝符号链接、不可信属主并收紧权限，临时文件使用随机名；
  `uninstall-udev` 清理 helper 与空目录；
- `tests/platforms/test_mounting.py`：断言 `mount`/`umount`/`findmnt`/`lsblk`/
  `udevadm` 均使用 `/usr/bin/...` 绝对路径，`_run` 拒绝相对命令并只传入干净
  最小环境；覆盖 helper 独立 `main()` 与 `#!/usr/bin/python3 -I` shebang；
- `tests/integration/test_scripts.py`：断言 shell 渲染器替换
  `@UDEV_HELPER@`、root 前缀不使用用户路径、`%` 转义、ASCII/C1 控制字符拒绝、
  `sed` 失败清理临时文件、不可信模板/父目录链（`/tmp`）拒绝、旧 drop-in
  检测；mount namespace 冒烟脚本（环境支持时）验证旧 drop-in 迁移、helper
  安装权限/内容与卸载清理；
- `uv run ruff check .`、`ruff format --check`、`mypy src`、
  `check-docstrings.py`、`shellcheck -S warning scripts/*.sh`、文档链接与
  `mkdocs build --strict` 全部通过。

审查修复（2026-12-19）：不带 `--automount` 升级重装会自动检测并迁移旧版
不安全 drop-in；`platforms/systemd.py` 改用 `/usr/bin/systemctl` /
`/usr/bin/udevadm` 绝对路径与最小干净环境（`InstallReport` 展示命令同步）；
Shell 与 Python 安装/展示路径校验覆盖父目录链；Shell 渲染显式检查 C1 控制
字符并用 EXIT trap 清理临时文件。

实机复验建议（具备无头 Linux 与相机卡时执行，不属于自动化门禁）：
`sudo nasphotosync system install-udev --automount` 后确认
`/usr/libexec/nas-photosync/nas-photosync-udev-helper` 属主为 `root:root`、
权限 755，drop-in 根前缀使用干净 `PATH`，插卡仍只读挂载并在服务退出后卸载；
`sudo nasphotosync system uninstall-udev` 后 helper 文件与空目录被移除。
以上建议已于 2026-12-20 在 `muzing-pc4` 实机执行并全部通过，详见 18.9。

### 18.8 外部命令、挂载与脚本参数加固验证（2026-12-19，SEC-08）

本次同样未执行真实挂载或系统安装，验证全部由自动化测试与静态检查完成：

- `tests/source/test_detector.py` 覆盖 `mount --` / `umount --`、
  `-` 开头/相对/控制字符挂载点与设备路径拒绝、含 `&` 与引号的挂载点作为
  单个 argv 操作数、`findmnt --mountpoint` 精确挂载点与 TARGET 匹配（子目录
  拒绝）、非候选系统盘设备拒绝及无法确认 `/dev` 来源时不回退 `sudo umount`；
- `tests/platforms/test_mounting.py` 覆盖挂载根 `0711`/挂载点 `0700` 权限与
  `uid/gid/umask=077` 选项、`--` 操作数、运行账户/组解析、基于目录 fd 的
  `fstat`/`fchown`/`fchmod`、符号链接/非目录拒绝、准备阶段与 mount 前 inode
  复核检测替换竞态、权限收紧失败安全失败与 helper 四参数入口；
- `tests/app/test_system.py`、`tests/integration/test_scripts.py` 覆盖
  drop-in 传入 `@RUN_USER@`/`@RUN_GROUP@`、`%` 转义与控制字符拒绝，以及
  SEC-03 旧 helper 格式（缺少运行用户/组）在不带 `--automount` 重装时自动
  迁移备份；
- `tests/target/test_remote_ssh.py`、`tests/target/test_sftp_safety.py`、
  `tests/sync/test_import_nas.py`、`tests/target/test_remote.py` 覆盖远程
  shell 绝对 POSIX 路径与 `--`、本地 `exiftool` argv 无 shell 调用及危险
  `photo_root` 拒绝；`tests/platforms/test_notify.py`、
  `tests/platforms/test_sound.py` 覆盖通知/音频命令 `--` 与绝对音频路径；
- `tests/integration/test_docker_assets.py` 覆盖 `export-image.sh` 固定
  cleanup、`mktemp` 随机临时文件、`docker`/`mkdir`/`mv` 的 `--` 与路径元字符
  不执行命令、失败清理；
- shellcheck、`tests/integration/test_scripts.py` 与文档链接/mkdocs 严格构建
  全部通过。

### 18.9 SEC-03/SEC-08 加固后 root 自动挂载实机复验（2026-12-20）

#### 18.9.1 环境与范围

```text
无头机：muzing-pc4，Ubuntu 26.04.1 LTS，systemd 259，无桌面会话
测试版本：当前 master（f9d7d61）构建的候选 wheel（版本号标签仍为 0.7.0）
安装方式：~/nas-photosync-automount-sec-test/venv（系统 Python 3.14.4 + 本地 wheel）
相机卡：USB 读卡器，/dev/sdb1，exFAT，UUID=3465-6432，
        1629 个媒体文件，15.16 GiB
原系统状态：pipx 安装 nasphotosync 0.6.0 + 旧触发服务 + 旧 udev 规则，
            无 automount drop-in/helper，fstab 保留旧卡 UUID=DA0C-005E 条目
```

本次用于关闭 SEC-03/SEC-08 加固后“未再做真实 root 安装/挂载复验”的缺口。
测试前备份 `/etc/fstab`、udev 规则、触发服务以及用户配置、状态、缓存，并记录
权限和 SHA-256；临时注释 fstab 卡片条目、将 `source.eject` 设为 `never`。
当前卡 UUID 与原 fstab 条目不同，同时验证了新卡无需逐卡 fstab 配置即可由
helper 挂载。测试结束后恢复全部系统与用户状态。

#### 18.9.2 安装与静态验证

- `system install-udev --automount --user muzing --executable <候选CLI>` 成功：
  更新 udev 规则与触发服务并生成 `.bak.<时间戳>`，创建 helper 与 drop-in；
- `/usr/libexec/nas-photosync` 与 `nas-photosync-udev-helper` 均为
  `root:root 0755`，helper 内容与候选包内 `platforms/mounting.py` 的 SHA-256
  一致，首行为 `#!/usr/bin/python3 -I`；
- drop-in 为 `root:root 0644`，无残留占位符、无 `/home/muzing`/venv/项目路径，
  `ExecStartPre`/`ExecStopPost` 使用干净 `PATH` 与固定 helper 路径并传入
  `muzing muzing`；
- `systemd-analyze verify` 返回 0；
- 非 root 直接安装被拒绝并返回退出码 2；`--dry-run` 不写系统文件。

#### 18.9.3 安全拒绝路径（root 调用已安装 helper）

| 命令 | 结果 |
|---|---|
| `helper mount ../sda2 muzing muzing` | 拒绝：`invalid device name`，exit 1 |
| `helper mount sda2 muzing muzing` | 拒绝：`unsupported filesystem type ... ext4`，exit 1 |
| `helper mount sda muzing muzing` | 拒绝：`unsupported filesystem type ... unknown`，exit 1 |
| `helper unmount sda2` | 良性跳过：`not mounted by the udev helper`，exit 0 |
| 检查系统盘 | `/dev/sda2` 仍挂载在 `/`，未发生误挂载或误卸载 |

#### 18.9.4 真实卡只读挂载与权限

- 以 root 调用已安装 helper 挂载 `/dev/sdb1`：
  `Mounted /dev/sdb1 (exfat) at /run/nas-photosync/mnt/sdb1 with options
  ro,nosuid,nodev,noexec,uid=1000,gid=1000,umask=077`；
- 实际挂载选项包含
  `ro,nosuid,nodev,noexec,uid=1000,gid=1000,fmask=0077,dmask=0077`；
- `/run/nas-photosync/mnt` 为 `root:root 0711`，挂载后的卡根目录为
  `muzing:muzing 0700`（由 exFAT `uid/gid/fmask/dmask` 映射）；
- 以 `muzing` 成功读取卡片文件，写入返回 `Read-only file system`；
- 卸载成功并输出 `Unmounted /run/nas-photosync/mnt/sdb1 (via udev helper)`，
  挂载点目录随之清理。

#### 18.9.5 完整 udev 服务生命周期

- 执行 `udevadm trigger --action=add --sysname-match=sdb1` 启动
  `nas-photosync-trigger@sdb1.service`；
- `ExecStartPre` 以 root helper 只读挂载并写入 journal 日志；
- `ExecStart` 以 `muzing` 用户运行候选 `sync --udev sdb1`，严格识别成功：
  `strict, dcf_jpg_raw_exif, media=1629`；
- 旧版本遗留的 `cache.db`/`manifest.db` 权限 `0644` 被按 SEC-06/SEC-12 判定
  为不可信并隔离重建，本轮按预期禁用快速跳过；完成 1629 个候选（15.16 GiB）
  校验，结果 `0 new, 1629 already processed, 0 duplicate content, 0 source
  changed, 0 failed`，无新上传；
- `source.eject: never` 生效并记录 `Configuration disables ejecting after
  sync`；服务退出时 `ExecStopPost` 仍调用 helper 卸载并记录
  `Unmounted /run/nas-photosync/mnt/sdb1 (via udev helper)`；
- 服务最终 `Result=success`、`ExecMainStatus=0`（wall clock 约 3 分 10 秒），
  结束后无残留挂载，挂载点目录已清理，`/run/nas-photosync/mnt` 保留为
  `root:root 0711`。

#### 18.9.6 卸载与恢复

- `system uninstall-udev` 移除 udev 规则、触发服务、drop-in、helper 文件与空
  目录；既有 audit/reconcile timer 未受影响；
- 从备份恢复后，`/etc/fstab`、触发服务与 udev 规则的 SHA-256 与测试前完全
  一致；用户配置、状态目录与缓存目录和备份 `diff` 无差异，原权限与
  `source.eject` 原值恢复；
- `/etc/systemd/system/nas-photosync-trigger@.service.d`、
  `/usr/libexec/nas-photosync`、`/run/nas-photosync` 均无残留；原 pipx
  `nasphotosync 0.6.0` 正常可用，卡片保持未挂载。

#### 18.9.7 覆盖边界

本次覆盖了 SEC-03/SEC-08 加固后的真实 root 自动挂载主链路与安全边界；以下
项目本次未再用真实硬件/系统修改执行，继续由自动化测试覆盖：

- 旧不安全 drop-in 在不带 `--automount` 重装时的自动迁移备份；
- 源码 `scripts/install-udev.sh --automount` 安装路径；
- 普通 U 盘临时只读挂载后的拒绝与自动卸载；
- 同步失败或 NAS 不可达时 `ExecStopPost` 的卸载清理。
