# 竞品参照

> 文档类型：竞品调研快照
> 状态：参考快照（2026-12），不是承诺或排名
> 最后更新：2026-12-15
> 读者：维护者、贡献者、需要理解项目差异的用户
>
> 相关文档：
> [`project-positioning.md`](project-positioning.md)（定位与非目标）、
> [`../roadmap.md`](../roadmap.md)（优先级与借鉴项）

---

## 1. 用途与免责声明

本文记录 2026 年 12 月能查到的、与「相机卡→NAS→校验/去重」相关的开源或免费工具，
用于判断哪些能力已经商品化、哪些仍值得自己做。

- 功能、平台、许可证会变化，本文只是快照；
- 不评价项目质量，不构成推荐；
- 不复制对方代码；如需复用，先检查许可证兼容性；
- 本文只保留事实性差异，详细评分和个人判断放在仓库外的本地笔记。

---

## 2. 高相似工具

| 工具 | 定位/平台 | 与本项目相同 | 它的优势 | 边界/不足 | 可借鉴 |
|---|---|---|---|---|---|
| [dropbay](https://github.com/Davette10/dropbay) | NAS 上 Docker + Web；监听 USB/读卡器 | 自动摄取、哈希校验、跳过已存在、日期目录、通知、可选擦卡 | 部署最简单、全文件类型、规则模板、Web/HA/Discord | 读卡器必须在 NAS；无跨删除账本、adoption/reconcile/audit、多机；无 SSH/无头 Linux 桌面 | 日期模板、只读源、通知、未匹配文件不静默丢弃 |
| [piclift](https://codeberg.org/Bykow/piclift) | Linux CLI/Rust；手动 import→cull→upload→format | 卡→NAS/Immich/PhotoPrism、视频、校验、日期目录、格式化安全门 | 视频、多目标、服务端哈希校验、receipt、只清已验证、AUR/二进制 | 手动多步、无 udev/无头、无账本/删除语义、会格式化卡 | receipt、clean-only-verified、视频、打包 |
| [SD Offload](https://github.com/t0nyz0/SD-Offload) | macOS 菜单栏；自动 SD→NAS | 自动、SHA-256 双跳读回、哈希去重、多卡队列、日期目录、擦卡 | 端到端读回、崩溃 journal、源身份、队列、浏览/AI | macOS only；本地 journal 不是 NAS 账本；会擦卡；无多机/审计 | 读回校验、fsync、journal、源身份、冲突不覆盖 |
| [Bitmatch](https://github.com/BitmatchApp/Bitmatch) | macOS/iOS GUI；多目标 offload | 校验、MHL、队列、报告、safe-to-erase | 多目标、验证档位、ASC MHL、PDF/CSV/JSON、brew/签名 | Apple only；手动；无 NAS 账本/删除语义 | 验证档位、报告、冲突策略、发布/兼容性矩阵 |
| [ingest-station](https://github.com/simoneluconi/ingest-station) | Dell Wyse 3040 appliance；任何源（含 PTP/MTP）→ NFS/SMB | 自动、指纹去重、xxh128、只读源、队列、断 share 继续 | 设备化、任何源、A/B、watchdog、GUI、RAM 系统 | 硬件专用；无 ledger/删除语义；无 PyPI/CLI | 只读挂载、预检、断网继续、队列 |
| [mediaingest](https://github.com/m-krawiec/mediaingest) | 设计阶段；server-side headless，两 tier 存储 | headless、全量不筛选、manifest、checksum、Prometheus | 设计完整、指标、全量不丢文件 | CLI 未实现；无 ledger/dedupe/date | 全量清单、manifest、指标思路 |
| [photo-ingest](https://github.com/fnolting/photo-ingest) | NAS udev + shell + Node Web UI；Lightroom 交接 | 插卡自动、按日目录、卸载、幂等 | 部署轻、EXIF 日期、seal day、Lightroom 一键 | 无哈希账本/读回校验；Lightroom 专用 | 按日目录、udev、卸载、seal 思路 |
| [offloadmaster](https://github.com/rehedon/offloadmaster) | DIT 拷卡 GUI（Electron）；macOS/Windows | 源只读、多目标、队列、断点续传、哈希校验、本地哈希台账、MHL、安全格式化 | 专业拷卡 UX、校验报告、重拷、队列、MHL | DIT/GUI；无 NAS 共享账本；无 Linux/无头 | 不覆盖、队列、断点续传、校验报告 |
| [Rapid Photo Downloader](https://damonlynch.net/rapid/features.html) | Linux 桌面 GUI | 插卡自动、日期目录、多设备、记住已下载 | 成熟、模板、预览、多设备、桌面集成 | GUI；按文件名+EXIF 记忆，不是内容哈希账本；无 headless/audit | 目录预览、模板、多设备 |
| [sd-card-to-immich](https://github.com/dig22/sd-card-to-immich) | macOS app → Immich | 视频（含 Sony 目录）、RAW+JPEG 配对、checksum 去重、日期专辑、safe-to-format、ETA | 视频/配对/安全格式化/进度做得细 | macOS + Immich only；无 NAS 账本/多机/审计 | 视频目录、RAW+JPEG 配对、safe-to-format、进度 |

---

## 3. 相邻/专业/库层

| 工具 | 定位 | 对本项目的意义 |
|---|---|---|
| [ingesto](https://github.com/noar-justedit/ingesto) | 专业视频/音频 DIT，跨平台 | 验证/报告做得好；不是照片增量账本 |
| Stow、Offload、OffShoot（Hedge）、ShotPut Pro、Silverstack、Resolve Clone Tool | 免费/付费验证拷卡、多盘/DIT | 商品化能力；不正面竞争；借 UX/验证/报告 |
| [Immich](https://immich.app/)、[PhotoPrism](https://photoprism.app/) | 自托管相册 | 下游；通过 external library/index 集成，不做直接上传 |
| Synology USB Copy、UGREEN/飞牛 USB 导入 | NAS 厂商自动导入 | 零安装但平台锁定、去重弱、无账本 |
| `udev + exiftool + rsync` 脚本 | DIY | 个人替代品；本项目的价值在账本/校验/恢复/多机 |

---

## 4. 商品化能力与护城河

### 4.1 已经商品化

- 逐文件读回校验、fsync、journal；
- 日期/月度目录、模板、预览；
- 视频支持；
- 多卡队列；
- MHL/CSV/PDF 报告；
- safe-to-format 判定；
- GUI/Web/通知/打包。

这些能力要「做到够用」，但不值得作为核心差异化；竞品已经做得更成熟。

### 4.2 仍然稀缺

- NAS 端只追加账本；
- 删片不重传；
- 本地缓存丢失/换机后从 NAS 重建；
- 多机共享「已处理」状态；
- 快速跳过（不读整卡）；
- `adopt/reconcile/audit/restore/ignore`；
- NAS 零 agent（SSH/挂载即可）；
- 不写卡/不格式化。

---

## 5. 对本项目的含义

1. **不要正面竞争「拷卡」**：验证、日期目录、视频、多卡、报告都已拥挤；
2. **把账本放在第一屏**：README 先讲「删片不重传、换机不丢状态」，再讲自动同步；
3. **借工程细节，不借产品边界**：借 no-overwrite、read-back、journal、预览、
   模板、通知；不做 GUI/MHL/多目标/相册；
4. **保持单卡**：多卡队列暂缓；`watch --loop` 已实现用于 NAS/容器单卡串行常驻，
   接受用户群体更窄；
5. **相册只做下游**：external library/index + 可选 hook，不做直接上传。

---

## 6. 外部参考

- dropbay：<https://github.com/Davette10/dropbay>
- piclift：<https://codeberg.org/Bykow/piclift>
- SD Offload：<https://github.com/t0nyz0/SD-Offload>
- Bitmatch：<https://github.com/BitmatchApp/Bitmatch>
- ingest-station：<https://github.com/simoneluconi/ingest-station>
- mediaingest：<https://github.com/m-krawiec/mediaingest>
- photo-ingest：<https://github.com/fnolting/photo-ingest>
- offloadmaster：<https://github.com/rehedon/offloadmaster>
- Rapid Photo Downloader：<https://damonlynch.net/rapid/features.html>
- sd-card-to-immich：<https://github.com/dig22/sd-card-to-immich>
- ingesto：<https://github.com/noar-justedit/ingesto>
- Immich CLI：<https://docs.immich.app/features/command-line-interface>
- PhotoPrism import：<https://docs.photoprism.app/user-guide/backups/folders>
