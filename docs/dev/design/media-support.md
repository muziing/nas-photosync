# 媒体格式与识别范围

> 文档类型：媒体支持设计
> 状态：已实现
> 最后更新：2026-12-24
> 读者：维护者、贡献者、需要判断媒体范围与时间来源的开发者
>
> 相关文档：
> [`card-detection-design.md`](card-detection-design.md)（卡识别与扫描边界）、
> [`ledger-design.md`](ledger-design.md)（账本事件与时间字段）、
> [`upload-safety-design.md`](upload-safety-design.md)（大文件超时与上传安全）、
> [`../security-hardening.md`](../security-hardening.md)（不可信媒体输入资源上限）、
> [`../../user/supported-cards.md`](../../user/supported-cards.md)（用户可见识别规则）

---

## 1. 范围

本工具处理**相机卡上的媒体文件**，并把原始文件上传到 NAS：

- 照片：JPG/JPEG/JPE、常见 RAW、HEIF/HEIC/HIF（传输级支持）。
- 视频：`DCIM` 内的 MP4/MOV/M4V/MTS/M2TS。
- 不处理：手机/PTP/MTP、专业电影格式、HEIF 解码/转换、RAW 处理。

“传输级支持”的意思是：识别、哈希、上传、记账、审计；不做解码、缩略图、HDR 色调映射、格式转换。视频是否参与扫描和识别由 `media.include_videos` 控制，默认开启；关闭后 `DCIM` 内视频既不扫描，也不作为卡识别证据。用户可见配置见 [`../../user/configuration.md`](../../user/configuration.md)。

---

## 2. 照片格式

### 2.1 JPG

扩展名 `.jpg`、`.jpeg`、`.jpe`；时间优先 EXIF `DateTimeOriginal`，缺失时回退 mtime；文件头校验 `FF D8 FF`。

### 2.2 RAW

当前支持的扩展名常量集中在 `src/nas_photosync/core/media.py`，覆盖 Nikon、Canon、Sony、OM/Olympus、Panasonic、Fujifilm、Pentax/DNG、Samsung、Sigma、Hasselblad、Phase One、Leica、Epson/Mamiya 等常见 RAW。时间优先 RAW 内可读 EXIF，不可读时回退 mtime；文件头校验 TIFF/厂商容器签名；不做 RAW 解码、预览或转换。识别层的 RAW EXIF 降级规则见 [`card-detection-design.md`](card-detection-design.md)。

### 2.3 HEIF/HEIC/HIF

HEIF 是 ISO BMFF 容器格式；HEIC 通常指 HEIF 容器中使用 HEVC 编码的图像；HIF 是相机厂商给 HEIF 静帧使用的扩展名。常见扩展名 `.hif`、`.heic`、`.heif`。它不是 RAW，常见于 2020 年后的主流无反和 Apple 生态；本项目需求来源之一是尼康 Z50 II 的 HEIF 选项。

决策：传输级支持。HEIF 使用独立扩展名集合，不并入 JPG；扫描、哈希、上传、账本与 JPG/RAW 相同；账本 `kind` 为 `photo`；时间优先解析 HEIF `meta/iinf/iloc` 中的 Exif item，不能读取时回退 mtime 并记录 `time_source=mtime`。不做解码、缩略图、HDR 色调映射、HEIF 序列/深度图处理，也不做 HEIF → JPG 转换。

卡片识别影响：HEIF-only 卡不能依赖传统 EXIF 读取路径；strict 策略下可凭“DCIM/DCF 结构 + 有效 HEIF `ftyp` 品牌”接受，不强制 EXIF。`ftyp` 品牌校验接受 `heic`、`heix`、`hevc`、`hevx`、`heim`、`heis`、`mif1`、`msf1` 等，排除 Canon CR3 的 `crx `。`inspect` 会统计 `heif_count`。

### 2.4 不可信媒体输入

SD 卡或本地目录中的媒体内容可能损坏或被恶意构造。EXIF/HEIF 解析只做只读、有界、可安全降级的读取：EXIF 只读取有限头部字节，不提取缩略图；HEIF 限制 Exif item 数量、单 item 大小、累计读取预算和 extent 边界；损坏、越界或重叠时提前停止并降级为无 EXIF。具体阈值与安全控制见 [`../security-hardening.md`](../security-hardening.md) SEC-10。敏感元数据与异常日志不输出 GPS、序列号、所有者、作者、版权、唯一标识或第三方异常文本；所有日志输出再经安全格式化器转义控制字符。

---

## 3. 视频

### 3.1 支持范围

默认支持 `.mp4`、`.mov`、`.m4v`、`.mts`、`.m2ts`，只扫描 `DCIM` 内的视频。以下目录当前不支持，留作后续独立评估：`PRIVATE/M4ROOT/CLIP`（Sony XAVC）、`PRIVATE/AVCHD/BDMV/STREAM`、`MP_ROOT`。不默认支持 `.avi`、`.mkv`、`.mxf`、`.crm`、`.braw`、`.r3d` 等专业/非相机常见格式。扩展名集合固定在代码中，不提供用户配置。

### 3.2 文件头与时间来源

MP4/MOV/M4V 校验 ISO BMFF `ftyp` 品牌；MTS/M2TS 校验 188/192 字节 MPEG-TS 同步字节。文件头无效时不作为 strict 证据，也不应由扫描器上传。

时间来源顺序：MP4/MOV/M4V 解析 `moov/mvhd` 的 creation time（UTC）作为绝对拍摄时刻，再由拍摄时间解析器换算为本地 naive 时间；视频没有 EXIF 偏移与 GPS 时钟来源，最终回退配置默认时区，且其 UTC 绝对时刻不被其他照片的时区推断重新解释。解析失败、时间戳为 0 或 MTS/M2TS 时回退文件 mtime。账本 `time_source` 使用 `container`（MP4/MOV/M4V 容器创建时间）、`mtime`（文件修改时间）或 `exif`（照片 EXIF 时间，HEIF 内嵌 EXIF 也记 `exif`）。

### 3.3 大文件与账本

上传超时按文件大小动态计算，配置与公式见 [`upload-safety-design.md`](upload-safety-design.md)；单个候选文件超过本地缓存有效上限时，本次同步自动改为直传并记录原因。不做实时进度、转码、代理或缩略图。`audit --hash` 支持媒体/时间/大小过滤，避免每周把大视频全部读一遍。

账本 `kind` 为可选字段 `photo | video`，缺省按 `photo` 读取；`time_source` 支持 `container`；`name` 使用相对照片根目录的路径。视频与照片共用 SHA-256 身份、去重、`restore`/`ignore`/`audit` 语义。多机部署需要一起升级，旧版本会拒绝 V2 事件（包括 `time_source=container`）。

---

## 4. 未知文件与辅助文件

卡上可能存在 XML、THM、LRV、XMP、SRT、CPI 等已知侧车文件，以及 IDX/DAT/BIN 等相机辅助文件。默认不复制侧车文件，但 `inspect` 会统计已知侧车数量，`sync` 会汇总告警，不能静默丢弃；`.dat`/`.bin` 等辅助文件不参与扫描也不告警。只有侧车/辅助文件的 DCF 目录仍按空相机卡处理。如果用户需要侧车文件，未来可评估 `include_sidecars` 配置，默认关闭。普通 U 盘/非相机目录继续拒绝，不触发 NAS 访问、响铃或通知。

---

## 5. 明确不做

| 项目 | 原因 |
|---|---|
| HEIF 解码/缩略图/HDR 色调映射 | 超出拷卡+账本范围；交给相册/编辑器 |
| HEIF 序列/深度图/多图容器 | 相机静帧通常单图；不做复杂容器解析 |
| RAW 解码/预览/转换 | 只保存原始文件 |
| Sony XAVC/AVCHD/MP_ROOT 目录 | 当前范围只到 DCIM；后续独立评估 |
| 专业视频格式（MXF/CRM/ProRes RAW/BRAW/R3D） | 专业 DIT 场景；交给专业工具 |
| PTP/MTP 直连相机/手机 | 只支持块设备/读卡器 |
| 视频转码/代理/缩略图 | 交给后期工具 |

---

## 6. 验收入口

混合卡上的 HEIF 与 DCIM 视频已完成实机验收；纯 HEIF-only、纯视频-only、RAW-only 卡仍待补实机验收，缺口统一见 [`../roadmap.md`](../roadmap.md)。自动化测试覆盖格式识别、文件头、时间回退、扫描、账本事件与上传链路；测试入口见 [`../testing.md`](../testing.md)，模块位置见 [`../architecture.md`](../architecture.md)。本文不维护测试清单、实现文件清单或实机日志。
