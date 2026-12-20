# 日常使用

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-20

本文说明安装完成后的日常操作：同步流程、快速跳过、缓存、状态与日志、卸载
和并发限制。首次安装、配置与首次同步见 [`quickstart.md`](quickstart.md)；
命令参数见 [`commands.md`](commands.md)，配置字段见
[`configuration.md`](configuration.md)，声音与通知见
[`notifications.md`](notifications.md)。

---

## 1. 正常同步流程

```text
插卡 → 挂载 → 识别相机卡 → 扫描文件列表
     → 快速跳过已处理照片 → 只对新照片计算 SHA-256
     → 复制到本地缓存（可选）→ 上传 NAS
     → 写账本 → 更新清单 → 提示音/通知 → 按策略卸载
```

同步完成后：

- 有新照片：提示音为成功音，并发送「同步完成」通知；
- 没有新照片：按 `notify_no_photos` 决定是否通知；
- 空相机卡：按无照片处理；
- 普通 U 盘：良性跳过，不上传、不响铃、不通知；
- 失败：播放失败音，发送带原因和日志路径的通知。

第一次使用、换电脑或删除本地清单后，第一次同步会对所有照片计算完整
SHA-256 并建立卡片清单；之后同一张卡重复插入会走快速跳过。

`photos.layout` 的目录布局与修改建议见
[`configuration.md`](configuration.md) 第 8.1 节。`nasphotosync preview`
是完全离线的本地预览；它与 `sync --dry-run` / `watch --dry-run` 在线只读预演
的区别见 [`commands.md`](commands.md) 第 19 节和第 3 节。

---

## 2. 快速跳过

默认 `fast_skip.known: auto` 会利用本地卡片清单跳过已处理照片，避免每次完整
读取整张 SD 卡。

用户需要知道的三件事：

1. **新照片仍然走完整 SHA-256**，内容哈希仍是账本中的唯一身份；
2. **清单和缓存可以删除**，删除后下一次会重新全量哈希，不会导致漏传；
3. **需要更严格检查时**，可以显式要求全量哈希。

常用命令：

```bash
# 强制对所有照片计算完整 SHA-256（--no-fast-path 等价别名）
nasphotosync sync --full-hash

# 本次额外滚动校验 200 张 trusted 照片
nasphotosync sync --verify-sample 200
```

长期关闭快速跳过可将 `fast_skip.known` 设为 `"off"`；字段与默认值见
[`configuration.md`](configuration.md) 第 8.3 节。

**信任边界与残余风险**：

- 快速跳过适用于**单用户可信本机 + 正常相机写入的 SD 卡**。新照片和歧义
  路径仍走完整 SHA-256；只有带有效完整哈希确认记录的清单条目才会被信任，
  过期时间窗口可通过 `fast_skip.verified_ttl_days` 限制；
- 若同路径、同大小、同 mtime 的文件被替换成不同内容，快速跳过可能误判为
  旧照片。正常相机不会这样写卡；滚动校验会发现不一致并回退全量哈希；
- 本地清单与账本缓存由当前用户独占，权限或属主异常时程序会拒绝信任、从
  NAS 严格账本重建并禁用本次快速跳过；`doctor` 和 `verify-card --quick`
  会给出对应警告；
- 同一用户账户被攻陷、或被攻陷的 NAS 伪造账本与文件时，本地快速跳过和
  `verify-card` 都不能提供独立的可信备份证明。

建议：

- 准备格式化 SD 卡前先同步，再运行 `nasphotosync verify-card`；只有结论为
  `SAFE TO FORMAT`（中文界面显示“可以格式化”）且退出码 0 才格式化，完整
  规则、参数与结论见 [`commands.md`](commands.md) 第 17 节；
- 如果怀疑漏传或怀疑卡/本机被篡改，运行 `sync --full-hash`（或
  `--no-fast-path`，或长期设置 `fast_skip.known: "off"`），而不是直接删除
  账本。

快速跳过的原理和残余风险见
[`../dev/design/fast-skip-design.md`](../dev/design/fast-skip-design.md)。

---

## 3. 本地缓存与上传后校验

默认 `transfer.strategy: auto` 会先把新照片复制到本地 SSD 缓存再上传，并在
复制时计算 SHA-256，候选文件只从卡上完整读取一次。缓存文件先写临时文件并
落盘校验，再原子改名；已被账本记录或内容重复的照片不保留最终缓存文件；
上传、校验或改名失败时会尽力删除 NAS 临时文件，下次同步也会清理残留。

- 超过 `cache.max_size_gb` 时自动分批，并始终保留 `cache.min_free_gb`；
  清理按批次进行，失败、未校验或源卡变化时保留该批并记录原因；
- 超过 `cache.retention_days` 的旧缓存会在下次同步启动时自动清理；
- NAS 上已有同名文件时不覆盖：内容一致复用已有文件，内容不一致生成带内容
  哈希后缀的新文件名。

缓存目录默认 `~/.cache/nas-photosync`；可把 `cache.dir` 指向另一块 SSD，
或用 `transfer.strategy: direct` 直接从卡上传。字段与默认值见
[`configuration.md`](configuration.md) 第 6 节和第 7 节。

上传后校验默认 `transfer.verify.mode: size`：校验通过才改名并写入账本，失败
不会留下最终文件，下次会重试。需要更强保证时可改为 `hash` 或 `sample`：
`local`/SFTP 在目标端计算哈希，WebDAV 通过流式下载到客户端计算，成本与取值
见 [`configuration.md`](configuration.md) 第 6 节。

---

## 4. 状态、日志、并发与失败重试

| 主题 | 要点 | 详见 |
|---|---|---|
| 状态与日志 | 日志主体以英文为主，界面文案随 `language` 切换；`status` 先推送 outbox 再拉取账本 | [`commands.md`](commands.md) 第 5 节（status 字段）、第 14 节（日志路径与 journal） |
| 并发与多卡 | 当前不支持多卡队列或并发；锁被占用时手动 `sync` 返回 1、udev 良性跳过 | [`commands.md`](commands.md) 第 13 节；多台电脑共用 NAS 见 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 9 节 |
| 失败与重试 | 中断后重跑安全：已上传照片不重传，残留 `.temp` 自动清理；不要急于删除缓存或账本 | [`troubleshooting.md`](troubleshooting.md) 第 7 节；账本与恢复见 [`ledger-and-recovery.md`](ledger-and-recovery.md) |

---

## 5. 卸载 SD 卡

`source.eject` 控制程序同步后的卸载行为，`watch --no-eject` 可覆盖本次运行：

| 取值 | Linux | Windows |
|---|---|---|
| `auto`（默认） | 尝试 `udisksctl unmount`，通常无需 root；无 udisks2 时失败 | 不自动卸载 |
| `always` | 按平台能力尝试，失败时回退 `sudo umount`（需权限） | 不自动卸载 |
| `never` | 不卸载 | 不卸载 |

使用 `system install-udev --automount` 时，挂载和卸载由 systemd 服务生命周期
负责，建议把 `source.eject` 设为 `never`。字段取值见
[`configuration.md`](configuration.md) 第 5 节，平台安装方式见
[`install-linux-headless.md`](install-linux-headless.md) 与
[`install-linux-desktop.md`](install-linux-desktop.md)；卸载失败见
[`troubleshooting.md`](troubleshooting.md) 第 12 节。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
