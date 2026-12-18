# 照片目录布局设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-18
> 读者：维护者、贡献者、需要判断目标目录行为的用户
>
> 相关文档：
> [`ledger-design.md`](ledger-design.md)（账本与恢复语义）、
> [`upload-safety-design.md`](upload-safety-design.md)（目标路径、临时文件与冲突）、
> [`media-support.md`](media-support.md)（媒体范围与时间来源）、
> [`../roadmap.md`](../roadmap.md)（优先级）

---

## 1. 要解决的问题

早期版本把全部照片平铺在 `destination.photos_root` 下。照片数量增长后，单个目录可能
包含数万甚至更多文件，带来：

- 文件管理器、相册索引和目录扫描变慢；
- 人工查找和迁移困难；
- 某些文件系统或 NAS 应用对单目录文件数敏感。

本设计增加一种可选的按月目录布局，同时保留原有平铺行为作为默认值。

---

## 2. 配置模型

```yaml
destination:
  photos_root: "/volume1/Photos"

photos:
  layout: flat          # flat | monthly
```

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `destination.photos_root` | `/volume1/Photos` | NAS POSIX 路径 | 照片根目录 |
| `photos.layout` | `flat` | `flat` / `monthly` | 目标目录布局 |

当前只读取 v2 字段；v1 → v2 迁移见
[`../../user/configuration.md`](../../user/configuration.md) 第 3.1 节。

非法 `photos.layout` 回退 `flat` 并记录 warning；空
`destination.photos_root` 回退默认值并记录 warning。

---

## 3. 路径规则

### 3.1 flat

```text
<destination.photos_root>/YYYYMMDD_HHMMSS_mmm_原名.ext
```

与 0.3.0 之前完全一致。

### 3.2 monthly

```text
<destination.photos_root>/YYYY-MM/YYYYMMDD_HHMMSS_mmm_原名.ext
```

- 目录名固定为 `YYYY-MM`；
- 目前不提供自定义模板；
- 文件名格式不变；
- 目标目录按需创建，失败时该文件上传失败并记录错误。

---

## 4. 时间来源

月份必须使用媒体的**本地拍摄/创建时间**：

1. JPG/RAW 的 EXIF `DateTimeOriginal`、HEIF 内嵌 EXIF、MP4/MOV/M4V 的
   `mvhd` 容器时间（按配置时区转为本地 naive 时间）；
2. 缺失或不可读时回退文件 mtime；
3. 照片时区由 `TimezoneResolver` 解析（GPS/同日推断/默认时区），视频容器 UTC
   时间按配置时区转为本地 naive 时间；月度目录只取本地 `year/month`。

时间来源和格式范围见 [`media-support.md`](media-support.md)。

不使用账本中的 UTC `taken_at`。例如
`2026-01-01 00:30 +08:00` 必须进入 `2026-01`，而不是 UTC 对应的
`2025-12`。

目录月份和文件名前缀来自同一个 `photo_time`，避免两者不一致。

---

## 5. 账本语义

- 账本事件 `name` 改为**相对 `destination.photos_root` 的 POSIX 相对路径**；
- monthly 示例：`2026-12/20261201_171230_000_DSC_1607.JPG`；
- 旧平铺事件中的 `name` 仍然合法，不需要迁移账本，也不升级 schema；
- `photo_locations` 允许同一哈希同时记录旧平铺位置和新月度位置；
- 上传决策仍只依赖内容哈希和 `state`，不依赖路径。

`reconcile`、`audit`、`ledger import --from-nas` 和
`audit --hash --adopt` 必须递归处理相对路径。

---

## 6. 上传与冲突

- 上传前创建最终文件所在月份目录；
- 临时文件仍放在 `<destination.photos_root>/.temp` 第一层，不跟随 monthly
  子目录；文件名基于规范最终 basename（冲突改名不影响临时名），并在配置了
  `host_id` 时加 `<host_id>-<run_id>-` 前缀隔离；
- journal 同时记录最终相对路径和临时文件名，中断后可精确清理；
- 最终名冲突规则不变：在同一月份目录内使用
  `YYYYMMDD_HHMMSS_mmm_原名__<hash8>.ext`、`..._<hash8>_2.ext` 等候选；
- 冲突复用检查必须使用完整远端路径，不能只用相对名。

---

## 7. 对账与审计

- `list_files()` 和 `hash_files()` 递归扫描，但跳过 `.temp`；
- `reconcile` 使用相对路径更新 `present`；
- `audit --hash` 按相对路径比较已知位置和 NAS 现状；
- `audit --hash --adopt` 生成带相对路径的 `adopted` 事件；
- `restore` 后重新上传时使用当前配置布局，不强制回到旧路径。

---

## 8. 旧文件、切换布局与迁移边界

> 设计决策（2026-12-18）：目录布局是上传时的路径策略，不是照片库的整体整理
> 状态。本项目不提供存量布局迁移或重排工具（包括自动迁移和一次性脚本）。

- `photos.layout` 只影响以后上传的目标路径；
- `flat` 和 `monthly` 可以长期混存，且是受支持的正常状态；
- 切换布局只影响未来上传，不会移动、删除或改写已有文件；
- 用户如希望照片库保持统一布局，应在首次使用时根据预计照片量和相册软件
  习惯选定布局，不要频繁切换；
- 请勿通过手工移动 NAS 文件来模拟迁移：账本中的 `name` 和
  `photo_locations` 是历史位置记录，手工移动不会更新它们，`reconcile` /
  `audit` 会报告 missing 或 unknown。

不提供迁移的设计原因：

1. 账本只追加且当前没有移动/位置失效语义：不能改写已推送段的 `name`，
   `photo_locations` 也不会删除旧位置；新增移动事件需要 schema 兼容设计；
2. 目标后端没有安全的 `move_no_overwrite` 原语，大库批量移动需要可恢复
   journal、备份与冲突处理；
3. 批量改名会影响相册应用、共享链接、hooks 和外部索引，成本超出本工具
   职责；
4. 混存不会影响同步、去重、对账、审计、恢复和核验的正确性。

如果未来重新评估该决策，必须先完成账本位置变更语义（移动事件或当前位置模型）、
后端安全移动原语、可恢复迁移流程及备份/冲突策略，再更新本文档和用户文档。

---

## 9. `--dry-run` 与 `preview`

- `preview` 是完全离线的本地预览：与 `sync --dry-run` 共享 EXIF/容器时间
  回退、重命名与目标路径计算，但只读本地缓存/清单，不访问 NAS、不构建目标
  后端、不播放声音/通知、不触发钩子；逐项输出 `source -> target`，超过
  100 条截断并输出剩余数量，最后输出目标目录汇总；
- `sync/watch --dry-run` 是在线只读预演：读取最新 NAS 账本并检查目标可写性，
  但同样不哈希、不上传、不写清单，且不向 NAS 写入（不推送 outbox、不创建远端
  目录）；两项都只对候选新照片输出预览；
- `preview` 仅依赖已有本地状态；缓存/清单缺失或损坏时按全部候选预览并告警。

---

## 10. 回归检查项

以下项目由现有自动化测试和实机流程覆盖；修改布局逻辑时逐项复查：

- `flat` 默认行为与旧版本一致；
- `monthly` 生成 `<destination.photos_root>/YYYY-MM/...`；
- 月初凌晨按本地时间分月，不出现 UTC 错月；
- EXIF 缺失时按 mtime 分月；
- 同月同名冲突不覆盖已有文件；
- 重复插卡不重传，删除后不重传；
- `reconcile` 能识别月度相对路径；
- `audit --hash` 和 `--adopt` 正确处理相对路径；
- `.temp` 不进入对账、审计和导入结果；
- 中断后月度布局的临时文件可清理；
- `preview` 与 `sync --dry-run` 输出 source -> target 和月份汇总；
- 旧平铺文件与月度目录混存时可正常对账；
- Linux 和 Windows 的 `watch` 流程均通过测试。
