# 哪些设备会被识别

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

NAS PhotoSync 不依赖读卡器型号，而是根据卡内内容判断是否为相机卡。本页说明识别规则、会接受和会拒绝的设备，以及如何用 `inspect` 排查。

完整规则和实现细节见 [`../dev/design/card-detection-design.md`](../dev/design/card-detection-design.md)。

---

## 1. 识别流程

识别分为四层：

1. 挂载点根目录存在 `DCIM`；
2. `DCIM` 下存在 DCF 目录（3 位数字 + 5 位字母/数字/下划线，例如 `100NIKON`）；
3. DCF 目录中存在 JPG/RAW/HEIF 或 DCIM 内视频文件；
4. 严格模式要求能读到相机 EXIF，或 HEIF/视频具备有效容器头。

识别只读卡内容，不修改文件，也不访问 NAS。

---

## 2. 三种识别策略

| 策略 | 使用场景 | 要求 |
|---|---|---|
| `strict` | udev 自动触发；`sync`/`preview` 无设备自动枚举 | DCF 媒体 + 完整相机 EXIF，或有效 HEIF/视频文件头；RAW 可降级 |
| `balanced` | `watch` 自动枚举；`sync`/`preview` 显式指定 `DEVICE` | DCF 媒体即可；允许只有 DCF 目录的空相机卡 |
| `manual` | 显式 `--mount-point`；配置了 `source.mount_point` 的 `watch` / `watch --loop` | 只要存在 `DCIM` 即可（包括没有 DCF 子目录的空 `DCIM`） |

配置 `source.mount_point` 时跳过自动发现：`sync` / `preview` 按各自默认策略 `strict` 校验，`watch` / `watch --loop` 使用 `manual` 策略。

`inspect` 会同时给出三种策略的结果，方便判断「为什么没有被识别」；其退出码按 `balanced` 判定（0 表示至少一个卷被 `balanced` 识别为相机卡，1 表示未识别），即使 `manual` 为真也可能返回 1。

---

## 3. 会识别的设备

- 内置 mmc/SD 读卡器中的相机卡；
- 任意 USB 读卡器中的相机卡；
- 符合 DCF 结构、包含 JPG/RAW/HEIF 的相机卡；
- `DCIM` 内含 MP4/MOV/M4V/MTS/M2TS 的相机卡或纯视频卡；
- 只有 DCF 子目录的空相机卡（`balanced` / `manual`）；
- 以磁盘形式挂载的读卡器，包括部分被 Windows 识别为固定盘的读卡器（设计上支持，必要时显式指定盘符；此类硬件仍在待实机验收清单中）。

支持的媒体扩展名：

| 类型 | 扩展名 |
|---|---|
| JPG | `.jpg`、`.jpeg`、`.jpe` |
| RAW | `.nef`、`.nrw`、`.cr2`、`.cr3`、`.crw`、`.arw`、`.srf`、`.sr2`、`.orf`、`.rw2`、`.raw`、`.raf`、`.pef`、`.dng`、`.srw`、`.x3f`、`.3fr`、`.fff`、`.iiq`、`.mrw`、`.rwl`、`.erf`、`.mef`、`.mos`、`.kdc`、`.dcr`、`.bay` |
| HEIF | `.hif`、`.heic`、`.heif` |
| 视频（仅 DCIM） | `.mp4`、`.mov`、`.m4v`、`.mts`、`.m2ts` |

相机在 DCF 目录中生成的辅助/侧车文件（`.dat`、`.bin`、`.log`、`.mrk`、`.idx`、`.db`，以及 `.lrv`、`.xml`、`.thm`、`.srt`、`.cpi`、`.mpl`、`.xmp`、`.smi`、`.prv`、`.trv`、`.mpf`）不会导致空卡被拒绝；默认不复制侧车文件，但 `inspect`/`sync` 会统计并告警。

---

## 4. 不会识别的设备

- 普通 U 盘（没有 `DCIM`，或 `DCIM` 下没有 DCF 目录）；
- 只有空 `DCIM`（没有 DCF 子目录）的普通 U 盘：`strict` / `balanced` 不识别；显式 `--mount-point` 的 `manual` 策略会接受；
- DCF 目录中只有 `notes.txt` 等非媒体文件的 U 盘；
- 移动硬盘、网络盘、系统盘；
- 手机 `DCIM/Camera` 等非 DCF 结构目录；
- PTP/MTP 相机协议；
- 只有 `PRIVATE/M4ROOT/CLIP`、AVCHD、`MP_ROOT` 等视频专用目录的卡（当前只处理 `DCIM` 内视频）；
- TIFF、PNG、AVIF 等非 JPG/RAW/HEIF 照片格式。

普通 U 盘在 udev 模式下仍可能启动一次服务，但会被 strict 识别拒绝，静默退出，不响铃、不访问 NAS。如果启用了 `install-udev --automount`，普通 U 盘会先被服务临时只读挂载，识别拒绝后由服务退出清理步骤自动卸载。

---

## 5. 空卡与只有辅助文件的卡

- 有 DCF 子目录、但完全没有照片：`balanced` / `manual` 视为相机卡，进入同步流程并报告「无照片」；
- 只有空 `DCIM` 而没有 DCF 子目录：仅 `manual` 视为相机卡，`strict` / `balanced` 不识别；
- DCF 目录中只有相机辅助文件（`.dat` 等）：同样允许；
- DCF 目录中存在未知文件（例如 `notes.txt`）：`balanced` 不再把空目录视为相机卡，避免普通 U 盘误判。

---

## 6. RAW 支持现状

- 混合 JPG + NEF/CR3 等 RAW 已实测可上传；
- 只有 RAW 的真实卡片仍在等待实机验收；
- 严格识别遇到 RAW EXIF 不可读时，会用文件头校验后降级为 `balanced`；
- HEIF/HEIC/HIF 已支持传输级同步，不做解码或格式转换；
- `DCIM` 内 MP4/MOV/M4V/MTS/M2TS 已支持；MTS/M2TS 时间暂按文件 mtime；
- 混合 JPG/视频/HEIF 卡已在 Nikon Z50 II 实机通过；纯 HEIF-only 或纯视频卡仍待实机验收；
- RAW/视频与其他受支持媒体共用 L0/L1 快速跳过；首次出现或新文件仍走完整 SHA-256。

---

## 7. 用 `inspect` 排查

用只读的 `nasphotosync inspect` 诊断识别结果，不访问 NAS；命令参数、输出字段与退出码见 [`commands.md`](commands.md) 第 4 节和第 12 节。人类可读输出会显示 strict / balanced / manual 三种判定和 `balanced` 的拒绝原因；加 `--verbose` 额外显示卡片标识以及卷标、卷标识、只读状态、系统盘判断与发现来源（设备、传输类型和文件系统默认也会显示），但不会展开另外两种策略的 reason；完整三种策略的拒绝原因请用 `--json` 查看。自动枚举不到（包括被识别为固定盘的读卡器）时，显式传入挂载点或盘符会按 `manual` 策略检查；此时退出码仍按 `balanced` 判定，`manual` 为真但 `balanced` 为假时仍返回 1。卷信息查询失败只显示 `-`，不会影响识别结果或退出码。

---

## 8. 多卡限制

当前版本只支持单卡：

- udev 同时插入多张卡时，已有任务运行会让新任务跳过；
- `watch` 只处理路径排序第一张，其余记录日志后忽略；
- 不支持多卡队列或并发，请不要依赖未来会引入队列。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
