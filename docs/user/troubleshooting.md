# 故障排查

> 文档类型：排障指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

本页按症状组织。先做下面的快速诊断，再跳到对应章节；NAS Docker 容器部署见第 17 节。

---

## 1. 快速诊断三件套

```bash
# 1. 卡片是否被识别？只读、不访问 NAS；退出码 1 表示未识别到相机卡
nasphotosync inspect

# 1.1 不访问 NAS 时预览目标路径和候选数量；完全离线，不写清单
nasphotosync preview

# 2. 账本与缓存状态是否正常？需要 NAS 可达（SFTP 还需 known_hosts）
nasphotosync status

# 3. 查看最近 100 行日志；路径以 logging.file 配置为准
tail -n 100 ~/.local/share/nas-photosync/logs/nasphotosync.log
```

Linux udev 额外看：

```bash
# 查看 udev 触发服务最近 100 行日志；没有输出时确认服务模板是否已安装
sudo journalctl -u nas-photosync-trigger@* -n 100 --no-pager
```

---

## 2. 插卡后没有反应（udev）

按顺序检查：

1. **规则是否安装**

   ```bash
   ls -l /etc/udev/rules.d/99-nas-photosync.rules
   ```

2. **服务模板是否安装**

   ```bash
   ls -l /etc/systemd/system/nas-photosync-trigger@.service
   ```

3. **规则是否匹配**

   ```bash
   sudo "$(command -v nasphotosync)" system status
   # 从源码运行时可改用 sudo scripts/diagnose-udev.sh
   udevadm info --query=property --name=/dev/sda1
   udevadm info --query=property --name=/dev/mmcblk0p1
   ```

   查看触发服务日志：

   ```bash
   sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
   ```

4. **重新加载规则**

   ```bash
   sudo udevadm control --reload-rules
   sudo systemctl daemon-reload
   ```

5. **手动测试规则**

   ```bash
   sudo udevadm test /sys/block/sda/sda1 2>&1 | grep -A5 "99-nas-photosync"
   ```

6. **卡是否已被系统挂载**

   未启用 `--automount` 时，udev 服务只能在卡已被系统挂载时同步；桌面环境需要用户已登录，Ubuntu 登录界面不会自动挂载可移动介质。安装方式与 `--automount` 说明见 [`install-linux-desktop.md`](install-linux-desktop.md) 和 [`install-linux-headless.md`](install-linux-headless.md)；挂载失败见第 5 节。

7. **是否已有任务占锁**

   日志中出现 `Another NAS PhotoSync job is processing a card` 或 `Another NAS PhotoSync job is running` 时，本次插入会被跳过；锁规则见 [`commands.md`](commands.md) 第 13 节。

---

## 3. `watch` 一直等待或超时

| 现象 | 检查 |
|---|---|
| 一直显示等待 | 卡是否已挂载？路径是否在候选范围内？ |
| 指定挂载点也无效 | 路径是否真实存在？是否被识别为普通 U 盘？ |
| `--timeout` 到期返回 3 | 增加超时或先手动挂载；确认卡内容 |
| Windows 找不到盘符 | 用 `--mount-point E:\` 显式指定 |
| 固定盘读卡器 | 显式指定盘符，不要依赖自动枚举 |

先运行：

```bash
# 先确认卡是否被识别以及拒绝原因
nasphotosync inspect
# 再显式指定挂载点等待一次同步；替换为实际路径
nasphotosync watch --mount-point /media/user/SD_CARD
```

如果 `inspect` 也拒绝，问题在识别规则，不在等待逻辑。

---

## 4. 相机卡没有被识别

先运行 `nasphotosync inspect --verbose` 查看三种判定、`balanced` 的拒绝原因和卡片标识；完整三种策略的拒绝原因用 `--json` 查看。哪些设备会被识别、哪些会被拒绝以及三种识别策略的要求见 [`supported-cards.md`](supported-cards.md) 第 3–4 节。自动枚举不到（包括被识别为固定盘的读卡器）时，显式传入挂载点或盘符会按 `manual` 策略检查，但退出码仍按 `balanced` 判定。

---

## 5. 找不到挂载点

日志出现 `Could not find the mount point for device sda1` 时，说明设备没有被系统挂载。

Linux 桌面：

```bash
# 确认桌面挂载服务是否运行；没有运行时可尝试启动 udisks2
systemctl status udisks2
# 手动挂载设备；替换 /dev/sda1 为实际设备名（可用 lsblk 查看）
udisksctl mount -b /dev/sda1
```

Linux 无头（启用 `--automount` 时）：

```bash
# 查看 udev 规则、触发服务和 automount 配置是否完整安装
sudo "$(command -v nasphotosync)" system status
# 查看最近一次触发及自动挂载日志
sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
```

查看 journal 中的英文挂载错误，确认文件系统是 exfat/vfat/ntfs 且设备属于 USB/mmc 可移动候选卷；必要时用 `system status` 检查自动挂载服务是否完整。若使用手工挂载（未启用 automount），检查：

```bash
# 按 /etc/fstab 挂载所有条目；确认没有语法错误
sudo mount -a
# 确认挂载点已挂载并查看来源设备
findmnt /mnt/camera-card
```

确认 `/etc/fstab` 中的 UUID、文件系统类型和挂载点正确。

---

## 6. 连不上 NAS 或认证失败

按顺序检查：

```bash
# 1. 主机和端口：替换 YOUR_NAS_HOST；nc 成功会显示 succeeded/open
ping YOUR_NAS_HOST
nc -vz YOUR_NAS_HOST 22

# 2. 密钥登录：成功只输出 ok；替换用户名、主机和端口
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 3. 确认 known_hosts：找到会打印密钥行，找不到返回非零
ssh-keygen -F "YOUR_NAS_HOST"
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

常见原因：

| 现象 | 原因 |
|---|---|
| `Permission denied (publickey)` | 公钥没有加入 NAS 的 `authorized_keys`，或权限不对 |
| `Host key verification failed` | `known_hosts` 缺少或主机密钥变化 |
| 连接超时 | 主机、端口、防火墙或网络错误 |
| 提示输入密码 | 密钥未被接受（`batch_mode: false` 会被配置校验拒绝，不再允许交互提示） |
| 找不到配置中的私钥 | `key_path` 路径错误，Windows 路径写法不对 |
| `destination.backend 'smb'/'ftp' is not supported` | 原生 SMB/FTP 后端明确不做；NAS 不开 SSH 时用 `backend: webdav`，SMB/NFS 共享用操作系统挂载后配 `backend: local` |

NAS 侧权限：

```bash
# 在 NAS 上执行：收紧 .ssh 目录与 authorized_keys 权限，避免 SSH 拒绝公钥
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

不要通过关闭 `strict_host_key_checking` 来绕过主机密钥问题；显式配置为 `false` 会被 `doctor` 与 `watch` 预检拒绝。

### 必填项为空、旧模板占位符或交互式配置错误

必填项与旧占位符规则见 [`configuration.md`](configuration.md) 第 1.1 节；向导交互、校验与退出码见 [`configuration.md`](configuration.md) 第 1.2 节。

| 现象 | 检查/处理 |
|---|---|
| `doctor`、`watch` 或 `sync` 报某个字段 `is not configured`，并提示运行 `nasphotosync config init --interactive` | 当前后端的必填项为空；运行交互式向导填写，或编辑 `~/.config/nas-photosync/config.yaml` 后重新运行 `nasphotosync doctor` |
| 配置里仍是旧模板的 `YOUR_NAS_HOST` / `YOUR_NAS_USER` / `https://YOUR_NAS_HOST:5006` | 程序把旧占位符视为未配置；用交互式向导重新填写这些字段（向导不会把占位符当作有效旧值） |
| `config init --interactive` 提示需要交互式终端 | 在真实终端（或 SSH 会话）运行；脚本、cron 等非交互环境改用 `nasphotosync config init --profile <name>` 生成模板后手工填写 |
| `--interactive --profile nas-docker` 被拒绝 | Docker 的 `/config` 是只读挂载，向导不适用；在 NAS 宿主机运行 `nasphotosync config init --profile nas-docker` 生成模板并编辑 `config/config.yaml` |
| 向导最后提示连通性检查失败但仍保存了配置 | 这是预期的只读探测警告；按提示运行 `nasphotosync doctor` 检查网络、SSH 密钥或 WebDAV 配置 |
| 向导取消后配置文件没有变化 | `Ctrl+C`、EOF 或拒绝保存都会不写入配置；确认保存时回答 `Y`（或直接回车） |

### WebDAV 连接、证书与权限

先运行 `nasphotosync doctor --offline`（离线）和 `nasphotosync doctor`（在线）；在线检查会报告可达性与脱敏后的错误原因。字段取值与安全约束见 [`configuration.md`](configuration.md) 第 4.3 节。

| 现象 | 检查 |
|---|---|
| 提示缺少 `httpx` / 建议安装 `nas-photosync[webdav]` | 使用带 `[webdav]` 的命令重新安装或升级 |
| `password file permissions are too open` | 执行 `chmod 600 ~/.config/nas-photosync/webdav.pass` |
| `url uses plaintext http://` | 改用 `https://`；确需明文时显式设置 `allow_insecure_http: true` 并接受风险 |
| TLS 证书/主机名校验失败 | 用 `ca_file` 信任导出的 PEM；证书 SAN 只有主机名而 URL 用 IP 时同时设置 `tls_server_name`（例如 `nas-host`） |
| HTTP 401 | 检查用户名、密码文件与 `auth`（默认 `auto` 会按 401 挑战选择 Basic/Digest） |
| HTTP 403 | 检查 NAS 账号对 WebDAV 暴露目录的读写权限 |
| HTTP 405 / 501，或上传时 `MOVE` 不可用 | 服务端可能不支持所需 WebDAV 方法；上传会安全失败，确认服务端支持 `MKCOL`、`PUT`、`MOVE` 与 `Overwrite: F` |
| HTTP 413 / 507 | 文件超过服务端上传限制或 NAS 空间不足；检查服务端限制/可用空间，或改用 `local` / `sftp` |
| 请求被重定向或 URL 404 | 检查 `destination.webdav.url` 是否包含正确的协议、端口和路径前缀 |
| 局域网访问误走代理 | 保持 `use_env_proxy: false`（默认），除非确实需要代理 |
| `audit --hash --adopt` / `ledger import --from-nas` 下载慢或临时磁盘不足 | WebDAV 无服务端哈希/远端 shell，会逐个流式下载候选文件到本地临时文件；确认带宽与临时空间，或改用 `local` / `sftp` |
| 上传/冲突复用比预期慢或流量大 | WebDAV 无服务端 SHA-256；冲突复用、`verify.mode: hash/sample`、`audit --hash` 与账本导入/采纳会下载文件计算哈希 |

不要把密码写进 YAML 或命令行，也不要通过关闭 TLS 校验来绕过证书问题，除非明确接受中间人风险。

---

## 7. 上传失败或中断

1. 查看日志和通知中的错误；
2. 确认 NAS 空间充足；
3. 确认网络稳定；
4. 确认 `destination.photos_root` 可写；
5. 重新运行同步；已成功的照片不会重复上传。

本地缓存默认在上传失败时保留，便于重试。不要急着删除缓存或账本。

如果日志出现“大小不符”“哈希不符”或“无法计算远端 SHA-256”：

- 校验失败的文件不会改名，也不会写账本，可以直接重新同步；
- 先检查 NAS 空间、磁盘健康、网络稳定性和 `transfer.verify.mode`；
- 如果使用 SFTP 且只有 `hash` 模式失败而 `size` 正常，可能是 NAS 缺少 `sha256sum` 或哈希超时，可临时改为 `size` 并查看日志；如果使用 WebDAV，检查网络稳定性与下载超时，必要时暂时改用 `size` 并排查服务端限流/超时。

如果日志出现上传或校验超时（如 `上传超时（N 秒）`、`WebDAV ... timed out`）：

- 默认按文件大小和 `transfer.timeout.min_speed_mib_s` 计算超时，大视频不应再固定卡在 300 秒；
- 链路确实很慢时，调低 `min_speed_mib_s` 或调高 `max_sec`，详见 [`configuration.md`](configuration.md) 第 6 节 `transfer`；
- 超时后临时文件会被尽力删除，重新运行即可，不要手工拼接 NAS 上的 `.temp` 文件。

如果日志出现“Remote rename not completed”或“远端改名未完成”：

- 最终放置/改名使用 `transfer.rename.timeout_sec`、`retries` 与 `retry_backoff_sec`；超时或断连后会先探测最终/临时文件，确认临时仍在且最终不存在才重试，绝不覆盖已有最终文件；
- 慢 NAS 可适当增大 `timeout_sec` 或 `retries`；重试耗尽会尽力清理临时文件并让该照片失败（不写账本），下次同步重新上传；若远端最终文件实际已存在，则通过冲突复用或哈希后缀恢复，不会丢数据；
- 若日志显示无法确认远端改名结果，先检查网络和 NAS 可达性，再重新运行同步。

如果怀疑 NAS 照片目录里还有上次中断留下的临时文件：

- 下次进入上传阶段时会立即清理 journal 记录的未完成 `.temp`；没有 journal 记录的陈旧 `.temp` 按 `transfer.temp.max_age_hours` 清理；
- 本地 journal 位于状态目录下的 `journal/`，成功批次不会保留，失败批次约 14 天后自动删除；
- 不要在同步进行中手工删除 `.temp`，先确认没有正在运行的任务。

如果提示“无法写入 NAS 目标目录”：

- 检查 `destination.photos_root` 是否存在、SFTP/WebDAV 使用的 NAS 账号是否有写权限；
- 目标目录不存在时，程序会检查其父目录是否可写，并由上传阶段创建；
- 这是同步失败，udev 模式也会返回非零退出码，不会按普通 U 盘良性跳过。

如果提示“同步过程中源卡发生变化”：

- 单张文件变化时只跳过该文件，其他照片仍会继续上传；
- 上传前发现整张卡被拔出或替换时，本次同步会停止；
- 检查卡是否插稳、是否正在被相机或电脑写入；重新插卡后再同步。

如果日志提示不支持的扩展名或侧车文件（例如 `.TXT`、`.AVI`、`.xml`）：

- 当前版本同步 JPG/JPEG/JPE、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内的 MP4/MOV/M4V/MTS/M2TS；`DCIM` 外的视频、侧车文件和其他格式不会上传；
- 告警只用于提醒卡里还有未处理的内容，不会中断同步。

NAS PhotoSync 对源卡只读：不会写入、删除、重命名或格式化卡片。同步后的自动卸载是操作系统卸载，不是擦除。如果怀疑程序改动了卡，请先检查其他软件或相机，并保留日志。

如果提示账本推送失败，事件会保留在本地 `outbox`，下一次会重试。

---

## 8. 重复上传或怀疑漏传

### 重复上传

正常情况下，内容哈希和确定性文件名会避免重复。若观察到重复：

- 确认使用的是同一份 NAS 账本和 `destination.ledger_root`；
- 确认没有多台机器使用不同账本目录；
- 运行 `nasphotosync status` 查看 `processed` 数量；
- 检查日志中是否出现 `forgotten` 或 `ignored` 事件。

### 怀疑漏传

```bash
# 强制全量哈希，不影响账本语义；适合怀疑快速跳过漏传时
nasphotosync sync --full-hash

# 更新 present/missing 状态；只列目录，不读文件内容
nasphotosync reconcile
# 重新计算 NAS 照片哈希并与账本核对；WebDAV 会流式下载，耗时较长
nasphotosync audit --hash
```

如果照片曾被显式忽略（`ignored`）或已恢复（`forgotten`），用 `restore` 恢复，而不是删除账本。

### `verify-card` 结论不是 `safe`（人类输出为 `NOT SAFE` / 不安全或 `INCOMPLETE` / 不完整）

先看报告里的分类，不要直接格式化：

| 状态 | 处理 |
|---|---|
| `not_uploaded` | 运行 `nasphotosync sync` 上传新文件 |
| `forgotten` | 运行 `nasphotosync sync`；必要时先 `restore` |
| `missing_on_nas` | NAS 文件被删除或改名；`restore` 后重新同步，或用 `audit --hash --adopt` 修复位置 |
| `remote_size_mismatch` | NAS 文件可能截断/被替换；运行 `nasphotosync audit --hash` 检查 |
| `out_of_scope` | 文件在 `DCIM` 外（如 Sony `PRIVATE/M4ROOT`），本工具不会自动同步；先手工复制或移入同步范围 |
| `ignored` | 默认放行；如需严格检查，加 `--strict-ignored`，或 `restore` 该文件 |
| `unreadable` / `changed_during_scan` | 重新插卡、停止写入后重试；反复出现应怀疑卡故障 |
| `unverified` | `--quick` 缺少可信清单；去掉 `--quick` 重新核验 |
| `presence_unknown` | `--offline` 缺少本地存在性信息；联网运行 `verify-card` 或先 `reconcile` |
| `empty` | 0 字节媒体文件；检查源文件是否损坏 |
| `unknown` | 查看问题详情或日志后重新核验 |
| `incomplete` + `nas_unreachable` | 检查网络；SFTP 检查 `known_hosts`，WebDAV 检查 URL、证书/密码与 extra；或先运行 `status` |
| `incomplete` + `ledger_incomplete` | 账本段不完整或本地镜像异常；先运行 `ledger pull --force`/`status` |

只有 JSON `status` 为 `safe`（人类结论为 `SAFE TO FORMAT` / 中文“可以格式化”）且退出码为 0 才格式化卡片。`verify-card` 本身不会上传或修复，修复后需要重新运行。

---

## 9. 时间、时区或文件名不对

- 优先使用与 EXIF 时间标签配套的 `OffsetTime*` 显式偏移；
- 其次用 GPS UTC 时间与本地拍摄时间之差推导偏移；
- 安装可选 `nas-photosync[timezone]` 后，可用 GPS 坐标查询时区并换算为偏移；
- 再依次尝试同相机相邻会话继承和配置中的默认 `timezone`；
- 账本保存本地时间、UTC 偏移和 UTC 绝对时刻，不保存 IANA 时区名；
- 文件名格式：`YYYYMMDD_HHMMSS_mmm_原文件名`。

写入 NAS 前，原始文件名会按统一规则做跨平台安全规范化：

- 包含控制字符（换行、回车、NUL、ESC 等）、非法 UTF-8 字节（文件系统解码为 surrogateescape 代理项）或路径分隔符（`/`、`\`）的文件会在扫描时跳过并记录告警，不会被上传；
- Windows 不允许的可打印字符（`: < > " | ? *`）以及方括号（`[`、`]`）替换为 `_`，尾随空格和点会被去掉；Windows 保留设备名（如 `CON`、`NUL`、`COM1`）前会加 `_`；
- 超过 255 字节的文件名按 UTF-8 字节截断，保留扩展名并追加摘要后缀以尽量保持可区分；
- 源卡上的文件不会被重命名或修改，这些规则只影响 NAS 目标文件名；含特殊字符的原始文件名仍以扫描到的安全名称写入账本 `src`。

终端输出、日志和 JSON 会对不可信文本做安全转义：

- 人类可读输出与日志中的控制字符显示为可见转义，普通路径保持可读；
- `--json` 输出始终是合法 JSON，字段名、状态值和 warning code 不翻译；
- 日志不会输出 GPS 坐标、序列号、所有者、作者或版权等敏感 EXIF 字段。

如果时区不对：

```yaml
timezone: "Asia/Shanghai"   # 改为默认 IANA 时区；其他偏移来源都缺失时使用
```

GPS 只在内存中使用，不写入账本和日志。V1 账本不会被新版本直接读取，升级前需按 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 3.2 节用一次性迁移工具转换并重建本地缓存。

---

## 10. 没有声音

先运行 `nasphotosync feedback-test --sound` 查看声音通道的模式、状态、实际后端和失败原因；只想检查配置/会话/命令而不播放时加 `--check-only`。该命令不访问 NAS、不读写账本、不获取操作锁，参数与退出码见 [`commands.md`](commands.md) 第 20 节。请记住诊断成功只表示测试已交给所选后端，不保证你一定实际听到。

同时检查 `feedback.sound.mode` 不是 `"off"` 或 `"desktop"`（Windows 下 `desktop` 不播放），并查看日志中的音频失败或降级信息；后端选择、命令降级链和完整排查见 [`notifications.md`](notifications.md) 第 5 节。

---

## 11. 没有通知

先运行 `nasphotosync feedback-test --notification` 查看通知通道的模式、状态、实际后端和失败原因；只想检查配置/会话/命令而不发送时加 `--check-only`。命令参数与退出码见 [`commands.md`](commands.md) 第 20 节。诊断成功只表示测试已交给所选后端或后端可用，不能保证屏幕一定显示，Windows Toast/通知中心尤其如此。

同时检查 `feedback.notifications.mode` 和事件开关；普通 U 盘、Ctrl+C 与无头 `--automount` 的自动清理不会发送通知，属于预期行为。模式、事件开关、Windows Toast 回退和钩子排查见 [`notifications.md`](notifications.md) 第 5 节。

---

## 12. 同步后卡片没有卸载

各策略的跨平台卸载行为见 [`daily-use.md`](daily-use.md) 第 5 节，字段取值见 [`configuration.md`](configuration.md) 第 5 节。常见原因：Linux `auto` 依赖 udisks2，缺失时失败；`always` 回退 `sudo umount` 需要权限；Windows 不自动卸载。

使用 `system install-udev --automount` 时，服务创建的挂载由 systemd 在退出时自动卸载，建议设置 `source.eject: "never"`，并查看 `journalctl -u 'nas-photosync-trigger@*'` 中的卸载日志；具体安装方式见 [`install-linux-headless.md`](install-linux-headless.md)。也可手动检查：

```bash
# 手动卸载设备；替换 /dev/sda1 与挂载点
udisksctl unmount -b /dev/sda1
# 确认挂载点已消失（无输出且退出码 1 表示已卸载）
findmnt /media/user/SD_CARD
```

---

## 13. 锁被占用

日志或终端出现下列消息时，说明已有任务在运行：

- `Another NAS PhotoSync operation is running`：维护命令的阻塞锁被占用；
- `Another NAS PhotoSync job is processing a card`：udev 插卡触发被良性跳过；
- `Another NAS PhotoSync job is running`：手动 `sync` 或并发被拒绝。

锁规则、阻塞/非阻塞行为与并发限制见 [`commands.md`](commands.md) 第 13 节。操作锁由系统文件锁实现，进程退出后自动释放，不要手动删除锁文件。

---

## 14. 重置本地状态

先停止正在运行的同步。缓存与清单的备份、删除和重建步骤见 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 7 节；不要删除 NAS 上的账本目录、本地 `outbox`、私钥或 `known_hosts`。

---

## 15. 日志与退出码

日志位置、日志规则与 journal 查看方式见 [`commands.md`](commands.md) 第 14 节；各命令退出码与语义见 [`commands.md`](commands.md) 第 12 节及各命令章节。Windows 上的中文乱码与编码问题见第 15.1 节。

### 15.1 Windows 中文乱码与编码

1. **配置保存为 GBK/ANSI 或 UTF-16，提示“不是合法的 UTF-8”**：程序返回退出码 2 并提示另存为 UTF-8。用记事本打开配置，选择“另存为”，把编码改为 UTF-8（可带 BOM，推荐无 BOM），或在 PowerShell 中转换：

   ```powershell
   $path = "$env:USERPROFILE\.config\nas-photosync\config.yaml"
   Get-Content -LiteralPath $path -Encoding Default | Set-Content -LiteralPath $path -Encoding UTF8
   ```

   转换前请先备份原文件；`config init --force` 与 `config migrate` 遇到非法编码也不会覆盖原文件，详见 [`configuration.md`](configuration.md) 第 1 节。

2. **PowerShell 5.1 管道/重定向后中文输出乱码**：推荐使用 PowerShell 7，或在运行前设置 UTF-8 编码：

   ```powershell
   $env:PYTHONUTF8 = '1'
   [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
   [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
   $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
   ```

   供程序读取结果时优先使用 `nasphotosync ... --json`。完整说明见 [`install-windows.md`](install-windows.md) 第 5.1 节。

3. **hook 脚本解析中文 JSON 失败**：stdin 是 UTF-8 JSON，含中文时可能显示为 `\uXXXX` 转义，这是正常现象。PowerShell 脚本应使用 `ConvertFrom-Json`，Python 使用 `json.load`，不要在脚本中手工截取字符串；hook 输出诊断建议使用 UTF-8。用法见 [`configuration.md`](configuration.md) 第 9.3 节。

4. **Windows 查看日志乱码**：用 `Get-Content -Encoding UTF8 -Tail 100 -Wait "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log"` 查看；不要依赖旧式工具的默认 ANSI 编码。

5. **通知显示正常但终端中文乱码**：两者互不影响；终端乱码不代表通知失败。

---

## 16. 安装、升级与 PATH

安装、升级与卸载步骤见 [`quickstart.md`](quickstart.md)；使用 SSH/SFTP 的 NAS 侧准备见 [`install-nas.md`](install-nas.md)，各平台准备与配置见 [`install-linux-desktop.md`](install-linux-desktop.md)、[`install-linux-headless.md`](install-linux-headless.md)、[`install-windows.md`](install-windows.md) 和 [`install-nas-docker.md`](install-nas-docker.md)。

### 16.1 提示 `nasphotosync: command not found`

`uv tool` 和 `pipx` 默认把命令装到用户目录，该目录可能不在 `PATH` 中：

```bash
# 查看实际安装位置；确认 ~/.local/bin 是否在 PATH 中
uv tool dir --bin
# 重新生成 shell 配置并重开终端；也可手动把输出目录加入 PATH
uv tool update-shell
```

也可以手动把 `~/.local/bin`（Windows 为 `%USERPROFILE%\.local\bin`）加入 `PATH`。确认：

```bash
# 能输出版本号说明 PATH 已生效；仍找不到则重新打开终端或检查 PATH
nasphotosync --version
```

### 16.2 `uv tool install nas-photosync` 失败

依次检查：

1. `python --version` 是否至少为 3.12；
2. `uv --version` 是否可用；
3. 网络能否访问 PyPI；必要时配置镜像或代理；
4. 是否把 `uv` 的默认 index 指向了不包含该包的私有源。

可以先单独验证解释器：

```bash
# 先让 uv 安装/确认 Python 3.12，再用它安装程序（其它版本也可，需 >=3.12）
uv python install 3.12
uv tool install --python 3.12 nas-photosync
```

### 16.3 `system` 命令提示需要 root 或找不到命令

- `system install-*` / `system uninstall-*` 需要 root；`--dry-run` 和 `system status` 不需要；
- `sudo` 可能重置 `PATH`，请使用：

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev
  ```

  无头服务器需要自动挂载/卸载时加 `--automount`：

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev --automount
  ```

- 直接以 root 登录且没有 `SUDO_USER` 时，用 `--user YOUR_USER` 指定服务用户；不能把服务安装到 root 下；
- 源码安装脚本提示路径不可信时，按提示检查脚本、消息与模板文件的属主和写权限，修正后重试；
- `--automount` 的受管文件会在 `system uninstall-udev` 时一并移除，不影响配置、账本或照片。

---

## 17. Docker / 容器

容器部署（NAS 上 `watch --loop`）先做四件事：

```bash
# 是否 Up 且 healthy；容器名按实际修改
docker ps
# 查看最近 50 行日志；启动失败或配置错误通常在这里
docker logs --tail 50 nas-photosync
# 容器内离线预检；所有检查项应为 ok，退出码 0
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
# 核对宿主机挂载是否按预期进入容器
docker inspect -f '{{json .Mounts}}' nas-photosync
```

容器读不到卡、每次全量哈希、权限拒绝、热插拔失效、`/config` 只读无法运行向导等常见症状的完整对照表见 [`install-nas-docker.md`](install-nas-docker.md) 第 8 节；镜像结构、权限模型与分发方式见 [`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md)
