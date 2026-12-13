# 媒体格式与识别范围

> 文档类型：媒体支持设计
> 状态：草案（方案已确认，HEIF/视频尚未实现）
> 最后更新：2026-12-13
> 读者：维护者、贡献者、需要判断某张卡是否会被识别的用户
>
> 相关文档：
> [`project-positioning.md`](project-positioning.md)（定位与非目标）、
> [`card-detection-design.md`](card-detection-design.md)（卡识别实现）、
> [`../roadmap.md`](../roadmap.md)（实现优先级）、
> [`../../user/supported-cards.md`](../../user/supported-cards.md)（用户侧识别说明）

---

## 1. 范围

本工具只处理**相机卡上的媒体文件**，并把原始文件上传到 NAS：

- 照片：JPG/JPEG/JPE、常见 RAW、HEIF/HEIC（传输级支持）；
- 视频：常见消费级 MP4/MOV/M4V/MTS/M2TS；
- 不处理：手机/PTP/MTP、专业电影格式、HEIF 解码/转换、RAW 处理。

「传输级支持」的意思是：识别、哈希、上传、记账、审计；不做解码、缩略图、
HDR 色调映射、格式转换。

---

## 2. 照片格式

### 2.1 JPG

- 扩展名：`.jpg`、`.jpeg`、`.jpe`；
- 时间：EXIF `DateTimeOriginal`，缺失时回退 mtime；
- 文件头校验：`FF D8 FF`。

### 2.2 RAW

当前支持的扩展名见 `src/nas_photosync/media/formats.py`，包括 NEF/NRW、CR2/CR3、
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

不把 HEIF 放进 `JPG_EXTENSIONS`，而是新增独立集合：

```python
HEIF_EXTENSIONS = frozenset({".hif", ".heic", ".heif"})
MEDIA_EXTENSIONS = JPG_EXTENSIONS | RAW_EXTENSIONS | HEIF_EXTENSIONS
```

行为：

- 扫描、哈希、上传、账本与 JPG/RAW 相同；
- 账本 `kind` 仍为 `photo`；
- 时间优先 `exiftool`（可选外部命令），不能读取时回退 mtime，并记录
  `time_source=mtime`；
- 不做解码、缩略图、HDR 色调映射、HEIF 序列/深度图处理；
- 不做 HEIF → JPG 转换。

#### 卡片识别影响

- HEIF-only 卡不能依赖 `exifread` 读取 Make/Model/DateTimeOriginal；
- 需要增加文件头校验：`ftyp` 品牌（如 `heic`、`heix`、`mif1` 等）；
- strict 策略下，HEIF-only 卡可以按「DCIM/DCF 结构 + HEIF 文件头」接受，
  不强制 EXIF；
- `inspect` 输出 `heif_count`，并在无法读取 EXIF 时说明原因。

---

## 3. 视频

### 3.1 计划支持的格式

默认支持：

- `.mp4`
- `.mov`
- `.m4v`
- `.mts`
- `.m2ts`

可通过配置扩展；不默认支持 `.avi`、`.mkv`、`.mxf`、`.crm`、`.braw`、`.r3d`
等专业/非相机常见格式。

### 3.2 卡片目录

除了 `DCIM`，视频可能位于：

- `PRIVATE/M4ROOT/CLIP`（Sony XAVC）
- `PRIVATE/AVCHD/BDMV/STREAM`（AVCHD）
- `MP_ROOT`（较老机型）

需要排除厂商系统目录：

- `AVF_INFO`
- `FFDB`
- `CANONMSC`
- `MISC`

### 3.3 时间来源

待定，候选顺序：

1. `ffprobe` 的 `format_tags=creation_time`（通常为 UTC）；
2. `exiftool` 的 `MediaCreateDate`/`CreateDate`；
3. 文件名模式；
4. 文件 mtime。

实现前先确定顺序和时区处理；账本 `time_source` 预留 `ffprobe`/`exiftool`/`mtime`
等值。视频功能可以先按 mtime 落地，后续替换时间来源，不影响卡识别/上传/账本。

### 3.4 大文件

- 上传超时已改为按文件大小动态计算，配置与公式见
  [`upload-safety-design.md`](upload-safety-design.md) 第 6 节；
- 本地缓存需要 `cache_min_free_gb` 和单文件上限；超过阈值时直接上传或明确失败；
- 传输阶段已有耗时/吞吐日志；实时进度仍待后续评估；
- `audit --hash` 需要 `--media photos|videos`、`--since`、`--max-size` 等过滤，
  避免每周把大视频全部读一遍。

### 3.5 账本

- 新增可选 `kind: video`；旧事件默认 `photo`；
- `time_source` 增加视频来源值；多机需要一起升级，避免旧版本拒绝新值；
- `name` 使用相对路径（月度目录后为 `2026/03/...MP4`）；
- 视频与照片共用 SHA-256 身份、去重、`restore/ignore/audit` 语义。

---

## 4. 未知文件与辅助文件

- 卡上可能存在 XML、THM、LRV、IDX、DAT、BIN 等辅助文件；
- 默认不复制辅助文件，但必须在 `inspect`/`sync` 输出中统计并告警，不能静默丢弃；
- 如果用户需要侧车文件，未来可加 `include_sidecars` 配置，默认关闭；
- 普通 U 盘/非相机目录继续拒绝，不触发 NAS 访问、响铃或通知。

---

## 5. 明确不做

| 项目 | 原因 |
|---|---|
| HEIF 解码/缩略图/HDR 色调映射 | 超出拷卡+账本范围；交给相册/编辑器 |
| HEIF 序列/深度图/多图容器 | 相机静帧通常单图；不做复杂容器解析 |
| RAW 解码/预览/转换 | 只保存原始文件 |
| 专业视频格式（MXF/CRM/ProRes RAW/BRAW/R3D） | 专业 DIT 场景；交给 ingesto/offloadmaster 等 |
| PTP/MTP 直连相机/手机 | 只支持块设备/读卡器 |
| 视频转码/代理/缩略图 | 交给后期工具 |

---

## 6. 验收清单

### HEIF

- [ ] `inspect` 能识别 HEIF-only 卡并输出原因；
- [ ] 混合 JPG/RAW/HEIF 卡能扫描、哈希、上传、记账；
- [ ] `.hif`/`.heic`/`.heif` 大小写不敏感；
- [ ] `exiftool` 可用时读取时间；不可用时回退 mtime 并记录来源；
- [ ] 月度目录按时间归入正确月份；
- [ ] 重复插卡不重传；删片不重传。

### 视频

- [ ] 纯视频卡（DCIM 与 Sony `PRIVATE`）能识别；
- [ ] MP4/MOV/MTS/M2TS 能上传、哈希、记账；
- [ ] 大文件不因 300 秒超时失败；
- [ ] `audit --hash --media videos` 可单独运行；
- [ ] 删除视频后不重传；`restore` 可显式恢复。

---

## 7. 相关实现位置

- 扩展名常量：`src/nas_photosync/media/formats.py`
- 扫描：`src/nas_photosync/media/scanner.py`
- 卡识别：`src/nas_photosync/device/cardcheck.py`
- 账本事件：`src/nas_photosync/core/events.py`
- 上传：`src/nas_photosync/sync/upload.py`、`remote/uploader.py`
