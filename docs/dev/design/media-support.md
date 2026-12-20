# 媒体格式与识别范围

> 文档类型：媒体支持设计
> 状态：已实现（混合卡 HEIF/视频实机验收通过；纯 RAW/HEIF/视频-only 卡待验收）
> 最后更新：2026-12-19（补充 SEC-10 媒体不可信输入资源上限）
> 读者：维护者、贡献者、需要判断某张卡是否会被识别的用户
>
> 相关文档：
> [`project-positioning.md`](project-positioning.md)（定位与非目标）、
> [`card-detection-design.md`](card-detection-design.md)（卡识别实现）、
> [`../roadmap.md`](../roadmap.md)（实现优先级）、
> [`../../user/supported-cards.md`](../../user/supported-cards.md)（用户侧识别说明）

---

## 1. 范围

本工具处理**相机卡上的媒体文件**，并把原始文件上传到 NAS：

- 照片：JPG/JPEG/JPE、常见 RAW、HEIF/HEIC/HIF（传输级支持）；
- 视频：`DCIM` 内的 MP4/MOV/M4V/MTS/M2TS；
- 不处理：手机/PTP/MTP、专业电影格式、HEIF 解码/转换、RAW 处理。

「传输级支持」的意思是：识别、哈希、上传、记账、审计；不做解码、缩略图、
HDR 色调映射、格式转换。

视频是否参与扫描和识别由 `media.include_videos` 控制，默认 `true`；关闭后
`DCIM` 内视频既不扫描，也不作为卡识别证据。

---

## 2. 照片格式

### 2.1 JPG

- 扩展名：`.jpg`、`.jpeg`、`.jpe`；
- 时间：EXIF `DateTimeOriginal`，缺失时回退 mtime；
- 文件头校验：`FF D8 FF`。

### 2.2 RAW

当前支持的扩展名见 `src/nas_photosync/core/media.py`，包括 NEF/NRW、CR2/CR3、
ARW/SRF/SR2、ORF、RW2、RAF、PEF、DNG、SRW、X3F、3FR、FFF、IIQ、MRW、RWL、
ERF、MEF、MOS、KDC、DCR、BAY 等。

- 时间：优先 RAW 内可读的 EXIF；不可读时回退 mtime；
- 文件头校验：TIFF/CR3 等签名；
- 不做 RAW 解码、预览或转换。

### 2.3 HEIF/HEIC/HIF

#### 是什么

- **HEIF**：High Efficiency Image File Format，ISO/IEC 23008-12，是一个容器格式；
- **HEIC**：HEIF 容器中使用 HEVC 编码的图像，Apple 生态常见；
- **HIF**：相机厂商给 HEIF 静帧使用的扩展名，Canon/Sony/Fujifilm/Nikon/Panasonic
  等都可能使用；
- 常见扩展名：`.hif`、`.heic`、`.heif`；
- 特点：10-bit、HDR（PQ 或 HLG）、体积通常约为 JPEG 的一半；不是 RAW。

#### 哪些相机可能生成

2020 年后的主流无反很多都支持，不是小众格式：

- Canon：EOS R5/R5 II/R6 II/R6 III/R1/R3/R7/R8/R10/R50、1D X Mark III 等；
- Sony：a7S III、a7 IV、a7R V、a7C II、a7 V、a9 III、a1、FX3/FX30 等；
- Nikon：Z8、Zf、Z6 III、Z5 II 等；Z9 的资料存在冲突，以具体机身/固件手册为准；
- Fujifilm：X-H2/X-H2S/X-T5/X100VI、部分 GFX，扩展名 `.HIF`；
- Panasonic：LUMIX S5 II 等；
- iPhone：iPhone 7 起默认 HEIC（手机不在本工具范围）。

本项目的需求来源之一是尼康 Z50 II：菜单中存在 HEIF 选项，色调模式从 SDR 调到
HLG 后会生效。实际文件名以机身写卡结果为准（可能是 `.HIF` 或 `.HEIC`）。

#### 决策：传输级支持

不把 HEIF 放进 `JPG_EXTENSIONS`，而是使用独立集合：

```python
HEIF_EXTENSIONS = frozenset({".hif", ".heic", ".heif"})
PHOTO_EXTENSIONS = JPG_EXTENSIONS | RAW_EXTENSIONS | HEIF_EXTENSIONS
```

行为：

- 扫描、哈希、上传、账本与 JPG/RAW 相同；
- 账本 `kind` 为 `photo`；
- 时间优先解析 HEIF `meta/iinf/iloc` 中的 Exif item；不能读取时回退 mtime，
  并记录 `time_source=mtime`；
- 不做解码、缩略图、HDR 色调映射、HEIF 序列/深度图处理；
- 不做 HEIF → JPG 转换。

#### 卡片识别影响

- HEIF-only 卡不能依赖 `exifread` 读取 Make/Model/DateTimeOriginal；
- 增加 `ftyp` 品牌校验：`heic`、`heix`、`hevc`、`hevx`、`heim`、`heis`、
  `mif1`、`msf1` 等；排除 Canon CR3 的 `crx `；
- strict 策略下，HEIF-only 卡可以按「DCIM/DCF 结构 + 有效 HEIF 文件头」
  接受，不强制 EXIF；
- `inspect` 输出 `heif_count`，并在无法读取 EXIF 时说明原因。

### 2.4 不可信媒体输入的资源上限（SEC-10）

SD 卡或本地目录中的媒体内容可能损坏或被恶意构造；EXIF/HEIF 解析只做只读、
有界、可安全降级的读取：

- **EXIF**：`media/exif.py` 所有读取路径（`read_exif_info`、
  `read_exif_datetime`、`read_photo_exif`）统一只读取前 `MAX_EXIF_BYTES`
  （默认 2 MiB）字节到 `io.BytesIO`，再以 `details=False`、
  `extract_thumbnail=False` 调用 `exifread.process_file`；不把整文件句柄直接
  交给第三方解析器，也不提取缩略图。打开或解析异常被捕获并记录英文日志，
  结果降级为 `None`/空元组，由调用方回退 mtime 或跳过 EXIF。
- **HEIF/HEIC/HIF**：`media/heif.py` 最多检查 `MAX_EXIF_ITEMS_TO_INSPECT`
  （默认 4）个 Exif item；`iinf`/`iloc` 声明的条目数上限为 10000；单个 item
  长度不超过 `MAX_EXIF_ITEM_BYTES`（默认 4 MiB），累计读取不超过
  `MAX_HEIF_TOTAL_READ_BYTES`（默认 8 MiB），预算耗尽立即停止读取。
  `iloc` 只接受单 extent 条目与 construction 0/1，读取前校验 extent 不越出
  文件或 `idat` 负载边界、不与已读取区间重叠；损坏、越界或重叠时提前停止并
  记录英文 debug 日志，解析结果降级为无 EXIF（时间回退 mtime）。
- 上述阈值均为模块级常量，测试可注入小阈值覆盖边界分支，不需要生成大文件；
  这些上限只限制资源消耗，不改变合法相机照片/视频的识别、哈希与上传语义。
- **敏感元数据与异常日志**：`app/logging.py` 的 `ExifGpsFilter` 丢弃
  `exifread` 及其子 logger 中命中 GPS 或序列号、所有者、作者、版权、唯一
  标识（大小写不敏感，包含参数插值后的消息）的日志；`media/exif.py`、
  `media/heif.py`、`media/timezone.py` 以及扫描/预览中的 EXIF 解析与 GPS
  推断异常只记录异常类型，不回显第三方异常文本，避免异常信息带出坐标系或
  敏感标签；所有日志输出再经 `SafeFormatter` 转义控制字符。
- WebDAV / 远端扫描的网络不可信输入上限见
  [`webdav-backend-design.md`](webdav-backend-design.md) 与 `sync/remote_scan.py`
  （单文件实际下载硬上限，不依赖服务端自报大小）。

---

## 3. 视频

### 3.1 支持范围

默认支持：

- `.mp4`
- `.mov`
- `.m4v`
- `.mts`
- `.m2ts`

只扫描 `DCIM` 内的视频。以下目录**当前不支持**，留作后续独立评估：

- `PRIVATE/M4ROOT/CLIP`（Sony XAVC）
- `PRIVATE/AVCHD/BDMV/STREAM`
- `MP_ROOT`

不默认支持 `.avi`、`.mkv`、`.mxf`、`.crm`、`.braw`、`.r3d` 等专业/非相机
常见格式。扩展名集合固定在代码中，不提供用户配置。

### 3.2 文件头

- MP4/MOV/M4V：ISO BMFF `ftyp` 品牌；
- MTS/M2TS：188/192 字节 MPEG-TS 同步字节；
- 文件头无效时不作为 strict 证据，也不应由扫描器上传。

### 3.3 时间来源

实现顺序：

1. MP4/MOV/M4V 解析 `moov/mvhd` 的 creation time（UTC）；
2. 将 UTC 时间转换到配置时区，得到与照片一致的本地 naive 时间；
3. 解析失败、时间戳为 0 或 MTS/M2TS 时回退文件 mtime。

账本 `time_source`：

- `container`：MP4/MOV/M4V 容器创建时间；
- `mtime`：文件修改时间；
- `exif`：照片 EXIF 时间（HEIF 内嵌 EXIF 也记 `exif`）。

### 3.4 大文件

- 上传超时按文件大小动态计算，配置与公式见
  [`upload-safety-design.md`](upload-safety-design.md) 第 6 节；
- 当单个候选文件超过本地缓存有效上限时，本次同步自动改为直传并记录原因；
- 不做实时进度、转码、代理或缩略图；
- `audit --hash` 支持 `--media photos|videos`、`--since`、`--max-size`，
  避免每周把大视频全部读一遍。

### 3.5 账本

- 新增可选 `kind: photo | video`；旧事件缺省按 `photo` 读取；
- `time_source` 增加 `container`；
- `name` 使用相对路径（月度目录后为 `2026/03/...MP4`）；
- 视频与照片共用 SHA-256 身份、去重、`restore/ignore/audit` 语义；
- 多机部署需要一起升级，旧版本会拒绝 `time_source=container`。

---

## 4. 未知文件与辅助文件

- 卡上可能存在 XML、THM、LRV、XMP、SRT、CPI 等已知侧车文件，以及
  IDX/DAT/BIN 等相机辅助文件；
- 默认不复制侧车文件，但 `inspect` 会统计已知侧车数量，`sync` 会汇总告警，
  不能静默丢弃；`.dat`/`.bin` 等辅助文件不参与扫描也不告警；
- 只有侧车/辅助文件的 DCF 目录仍按空相机卡处理；
- 如果用户需要侧车文件，未来可加 `include_sidecars` 配置，默认关闭；
- 普通 U 盘/非相机目录继续拒绝，不触发 NAS 访问、响铃或通知。

---

## 5. 明确不做

| 项目 | 原因 |
|---|---|
| HEIF 解码/缩略图/HDR 色调映射 | 超出拷卡+账本范围；交给相册/编辑器 |
| HEIF 序列/深度图/多图容器 | 相机静帧通常单图；不做复杂容器解析 |
| RAW 解码/预览/转换 | 只保存原始文件 |
| Sony XAVC/AVCHD/MP_ROOT 目录 | 当前范围只到 DCIM；后续独立评估 |
| 专业视频格式（MXF/CRM/ProRes RAW/BRAW/R3D） | 专业 DIT 场景；交给 ingesto/offloadmaster 等 |
| PTP/MTP 直连相机/手机 | 只支持块设备/读卡器 |
| 视频转码/代理/缩略图 | 交给后期工具 |

---

## 6. 验收清单

### HEIF

- [x] `inspect` 能识别 HEIF-only 卡并输出原因；
- [x] 混合 JPG/RAW/HEIF 卡能扫描、哈希、上传、记账；
- [x] `.hif`/`.heic`/`.heif` 大小写不敏感；
- [x] 内置解析 HEIF EXIF；不可用时回退 mtime 并记录来源；
- [x] 月度目录按时间归入正确月份；
- [x] 重复插卡不重传；删片不重传。

### 视频

- [x] `DCIM` 内纯视频卡与混合卡能识别；
- [x] MP4/MOV/MTS/M2TS 能扫描、哈希、上传、记账；
- [x] 大文件不因 300 秒超时失败；
- [x] 缓存不足时自动直传；
- [x] `audit --hash --media videos` 可单独运行；
- [x] 删除视频后不重传；`restore` 可显式恢复。

> 上述勾选表示代码与自动化测试已覆盖；纯 HEIF-only / 纯视频-only 卡仍需
> 补实机验收。

### 6.1 实机记录（2026-12-14，Nikon Z50 II，内置 mmc 读卡器）

环境与样本：

- 设备：`/dev/mmcblk0p1`，exFAT，119.2 GiB，挂载点
  `/run/media/muzing/3465-6432`；
- 样本：混合卡，737 个媒体文件，其中 `DSC_2466.MOV` 897,975,958 字节、
  `DSC_2598.HIF` 5,675,549 字节；
- HEIF 品牌：`heix` / `mif1` / `miaf` / `MiHA` / `jpeg`；
- HEIF EXIF：NIKON CORPORATION / NIKON Z50_2 / 2026-12-14 00:12:56；
- MOV `mvhd`：2026-12-11 09:05:41 UTC（Asia/Shanghai 17:05:41）。

结果：

- `inspect` 统计 `jpg=735, raw=0, heif=1, video=1`，strict/balanced/manual
  三种策略均接受；
- 插入卡时 udev 自动同步新增 2 个文件，0 失败；视频与 HEIF 均通过
  `verify=size`，批次传输 861.8 MiB / 9.2 s（约 93.31 MiB/s）；
- 账本事件：
  - `kind=video`、`time_source=container`、`name=2026-12/20261211_170541_000_DSC_2466.MOV`；
  - `kind=photo`、`time_source=exif`、`name=2026-12/20261214_001256_000_DSC_2598.HIF`；
- 远端 SHA-256 与本地重新计算结果完全一致；
- 再次插卡 dry-run：737 个文件全部 L0 trusted，候选 0，未重复读取整卡；
- `reconcile`：远端 2527 个文件，present=2527，missing=0。

未覆盖项：纯 HEIF-only 卡、纯 `DCIM` 视频-only 卡、`PRIVATE/M4ROOT` 视频卡。

---

## 7. 相关实现位置

- 扩展名常量：`src/nas_photosync/core/media.py`（`media/formats.py` 兼容导出）
- BMFF 盒子解析：`src/nas_photosync/media/bmff.py`
- HEIF 元数据：`src/nas_photosync/media/heif.py`
- 视频容器时间：`src/nas_photosync/media/video_meta.py`
- 统一时间分发：`src/nas_photosync/media/metadata.py`
- 扫描：`src/nas_photosync/media/scanner.py`
- 卡识别：`src/nas_photosync/source/cardcheck.py`
- 账本事件：`src/nas_photosync/core/events.py`
- 上传：`src/nas_photosync/sync/upload.py`、`target/uploader.py`
