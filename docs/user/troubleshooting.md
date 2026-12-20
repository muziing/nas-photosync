# 故障排查

> 文档类型：排障指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-20

本页按症状组织。先做下面的快速诊断，再跳到对应章节。

---

## 1. 快速诊断三件套

```bash
# 1. 卡片是否被识别？不访问 NAS
nasphotosync inspect

# 1.1 离线时预览目标路径和候选数量？不访问 NAS
nasphotosync preview

# 2. 账本与缓存状态是否正常？
nasphotosync status

# 3. 日志里有什么？
tail -n 100 ~/.local/share/nas-photosync/logs/nasphotosync.log
```

Linux udev 额外看：

```bash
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

   使用 `install-udev --automount` 时由服务自己在同步前只读挂载候选卡分区；
   未启用 automount 时，udev 服务只能在卡已被系统挂载时同步。桌面环境需要
   用户已登录；Ubuntu 登录界面不会自动挂载可移动介质。

7. **是否已有任务占锁**

   日志中出现 `Another NAS PhotoSync job is processing a card` 或
   `Another NAS PhotoSync job is running` 时，本次插入会被跳过。

无头环境还需要确认挂载可用：使用 `system install-udev --automount` 时运行
`system status` 检查自动挂载配置并查看 journal 中的英文错误；使用 `/etc/fstab`
或 systemd mount 时确认挂载能在约 10 秒内完成。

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
nasphotosync inspect
nasphotosync watch --mount-point /media/user/SD_CARD
```

如果 `inspect` 也拒绝，问题在识别规则，不在等待逻辑。

---

## 4. 相机卡没有被识别

常见原因：

- 根目录没有 `DCIM`；
- `DCIM` 下没有 DCF 目录（3 位数字 + 5 位字符）；
- DCF 目录中没有受支持的媒体文件（JPG/RAW/HEIF 或 `DCIM` 内视频）；
- 只有空 `DCIM` 的普通 U 盘；
- 手机 `DCIM/Camera` 结构；
- strict 模式读不到相机 EXIF；
- 读卡器被识别为固定盘，自动枚举不到；
- PTP/MTP 相机，不是磁盘。

处理：

```bash
nasphotosync inspect --verbose
```

根据输出的 `原因` 判断。必要时显式指定挂载点/盘符，使用 `manual` 策略。

详见 [`supported-cards.md`](supported-cards.md)。

---

## 5. 找不到挂载点

日志出现 `Could not find the mount point for device sda1` 时，说明设备没有被系统挂载。

Linux 桌面：

```bash
systemctl status udisks2
udisksctl mount -b /dev/sda1
```

Linux 无头（启用 `--automount` 时）：

```bash
sudo "$(command -v nasphotosync)" system status
sudo journalctl -u 'nas-photosync-trigger@*' -n 100 --no-pager
```

查看 journal 中的英文挂载错误，确认文件系统是 exfat/vfat/ntfs 且设备属于
USB/mmc 可移动候选卷；必要时用 `system status` 检查自动挂载服务是否完整。
若使用手工挂载（未启用 automount），检查：

```bash
sudo mount -a
findmnt /mnt/camera-card
```

确认 `/etc/fstab` 中的 UUID、文件系统类型和挂载点正确。

---

## 6. 连不上 NAS 或认证失败

按顺序检查：

```bash
# 1. 主机和端口
ping YOUR_NAS_HOST
nc -vz YOUR_NAS_HOST 22

# 2. 密钥登录
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 3. 确认 known_hosts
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
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

不要通过关闭 `strict_host_key_checking` 来绕过主机密钥问题；显式配置为 `false`
会被 `doctor` 与 `watch` 预检拒绝。

### 必填项为空、旧模板占位符或交互式配置错误

| 现象 | 检查/处理 |
|---|---|
| `doctor`、`watch` 或 `sync` 报某个字段 `is not configured`，并提示运行 `nasphotosync config init --interactive` | 当前后端的必填项为空字符串；运行 `nasphotosync config init --interactive` 填写，或编辑 `~/.config/nas-photosync/config.yaml` 后重新执行 `nasphotosync doctor` |
| 配置里仍是旧模板的 `YOUR_NAS_HOST` / `YOUR_NAS_USER` / `https://YOUR_NAS_HOST:5006` | 程序把旧占位符视为未配置；用交互式向导重新填写这些字段（向导不会把占位符当作有效旧值） |
| `config init --interactive` 提示需要交互式终端 | 在真实终端（或 SSH 会话）运行；脚本、cron 等非交互环境改用 `nasphotosync config init --profile <name>` 生成模板后手工填写 |
| `--interactive --profile nas-docker` 被拒绝 | Docker 的 `/config` 是只读挂载，向导不适用；在 NAS 宿主机运行 `nasphotosync config init --profile nas-docker` 生成模板并编辑 `config/config.yaml` |
| 向导最后提示连通性检查失败但仍保存了配置 | 这是预期的只读探测警告；按提示运行 `nasphotosync doctor` 检查网络、SSH 密钥或 WebDAV 配置 |
| 向导取消后配置文件没有变化 | `Ctrl+C`、EOF 或拒绝保存都会不写入配置；确认保存时回答 `Y`（或直接回车） |

### WebDAV 连接、证书与权限

先运行 `nasphotosync doctor --offline`（离线）和 `nasphotosync doctor`（在线）；
在线检查会报告可达性与脱敏后的错误原因。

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

不要把密码写进 YAML 或命令行，也不要通过关闭 TLS 校验来绕过证书问题，除非
明确接受中间人风险。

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
- 如果使用 SFTP 且只有 `hash` 模式失败而 `size` 正常，可能是 NAS 缺少
  `sha256sum` 或哈希超时，可临时改为 `size` 并查看日志；如果使用 WebDAV，
  检查网络稳定性与下载超时，必要时暂时改用 `size` 并排查服务端限流/超时。

如果日志出现上传或校验超时（如 `上传超时（N 秒）`、`WebDAV ... timed out`）：

- 默认按文件大小和 `transfer.timeout.min_speed_mib_s` 计算超时，大视频不应再
  固定卡在 300 秒；
- 链路确实很慢时，调低 `min_speed_mib_s` 或调高 `max_sec`，详见
  [`configuration.md`](configuration.md) 第 6 节 `transfer`；
- 超时后临时文件会被尽力删除，重新运行即可，不要手工拼接 NAS 上的
  `.temp` 文件。

如果日志出现“Remote rename not completed”或“远端改名未完成”：

- 最终放置/改名使用 `transfer.rename.timeout_sec`、`retries` 与
  `retry_backoff_sec`；超时或断连后会先探测最终/临时文件，确认临时仍在且
  最终不存在才重试，绝不覆盖已有最终文件；
- 慢 NAS 可适当增大 `timeout_sec` 或 `retries`；重试耗尽会尽力清理临时文件并
  让该照片失败（不写账本），下次同步重新上传；若远端最终文件实际已存在，
  则通过冲突复用或哈希后缀恢复，不会丢数据；
- 若日志显示无法确认远端改名结果，先检查网络和 NAS 可达性，再重新运行同步。

如果怀疑 NAS 照片目录里还有上次中断留下的临时文件：

- 下次进入上传阶段时会立即清理 journal 记录的未完成 `.temp`；没有 journal
  记录的陈旧 `.temp` 按 `transfer.temp.max_age_hours` 清理；
- 本地 journal 位于状态目录下的 `journal/`，成功批次不会保留，失败批次约
  14 天后自动删除；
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

- 当前版本同步 JPG/JPEG/JPE、常见 RAW、HEIF/HEIC/HIF，以及 `DCIM` 内的
  MP4/MOV/M4V/MTS/M2TS；`DCIM` 外的视频、侧车文件和其他格式不会上传；
- 告警只用于提醒卡里还有未处理的内容，不会中断同步。

NAS PhotoSync 对源卡只读：不会写入、删除、重命名或格式化卡片。同步后的
自动卸载是操作系统卸载，不是擦除。如果怀疑程序改动了卡，请先检查其他
软件或相机，并保留日志。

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
# 强制全量哈希，不影响账本语义
nasphotosync sync --full-hash

# 检查 NAS 与账本是否一致
nasphotosync reconcile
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

只有 JSON `status` 为 `safe`（人类结论为 `SAFE TO FORMAT` / 中文“可以格式化”）
且退出码为 0 才格式化卡片。`verify-card` 本身不会上传或修复，修复后需要重新运行。

---

## 9. 时间、时区或文件名不对

- 照片有 GPS：按坐标推断拍摄时区；
- 同一天同卡其他照片有 GPS：可继承时区；
- 都没有：使用配置中的 `timezone`；
- 文件名格式：`YYYYMMDD_HHMMSS_mmm_原文件名`。

写入 NAS 前，原始文件名会按统一规则做跨平台安全规范化：

- 包含控制字符（换行、回车、NUL、ESC 等）、非法 UTF-8 字节（文件系统解码为
  surrogateescape 代理项）或路径分隔符（`/`、`\`）的文件会在扫描时跳过并记录
  告警，不会被上传；
- Windows 不允许的可打印字符（`: < > " | ? *`）以及方括号（`[`、`]`）替换为
  `_`，尾随空格和点会被去掉；Windows 保留设备名（如 `CON`、`NUL`、`COM1`）
  前会加 `_`；
- 超过 255 字节的文件名按 UTF-8 字节截断，保留扩展名并追加摘要后缀以尽量
  保持可区分；
- 源卡上的文件不会被重命名或修改，这些规则只影响 NAS 目标文件名；含特殊
  字符的原始文件名仍以扫描到的安全名称写入账本 `src`。

终端输出、日志和 JSON 会对不可信文本做安全转义：

- 人类可读输出与日志中的控制字符显示为可见转义，普通路径保持可读；
- `--json` 输出始终是合法 JSON，字段名、状态值和 warning code 不翻译；
- 日志不会输出 GPS 坐标、序列号、所有者、作者或版权等敏感 EXIF 字段。

如果时区不对：

```yaml
timezone: "Asia/Shanghai"
```

GPS 只在内存中使用，不写入账本和日志。

---

## 10. 没有声音

1. 检查 `feedback.sound.mode` 是否为 `"off"`；
2. Linux 桌面确认命令存在：

   ```bash
   command -v pw-play paplay aplay beep
   ```

3. 确认有桌面会话，或允许写入 `/dev/console`；
4. Windows 使用 `auto` 或 `buzzer`，`desktop` 在 Windows 下不播放；
5. 查看日志中是否有音频命令失败或降级信息。

---

## 11. 没有通知

1. 检查 `feedback.notifications.mode` 是否为 `"off"`；
2. Linux 测试通知守护：

   ```bash
   notify-send "test" "hello"
   ```

3. 检查 `notify_started`、`notify_no_photos`、`notify_ejected` 开关；
4. 普通 U 盘和 Ctrl+C 不会发通知，这是预期行为；无头 `--automount` 由服务在
   程序退出后清理挂载，也不会发送卸载通知；
5. Windows 11 未注册 AUMID 时会回退气泡通知，属于已知行为；
6. 使用 `hooks.commands` 做无头推送时，检查配置事件是否匹配以及日志中的
   `Hook #...` 警告。

---

## 12. 同步后卡片没有卸载

| 平台 / 策略 | 行为 |
|---|---|
| Linux `auto` | 只尝试 `udisksctl unmount`；没有 udisks2 时失败 |
| Linux `always` | 可回退 `sudo umount`，需要权限 |
| Windows | 不卸载 |
| `never` | 不卸载 |

检查：

```bash
udisksctl unmount -b /dev/sda1
findmnt /media/user/SD_CARD
```

使用 `system install-udev --automount` 时，服务创建的挂载由 systemd 在退出时
自动卸载，建议设置 `source.eject: "never"`，并查看
`journalctl -u 'nas-photosync-trigger@*'` 中的卸载日志。未启用 automount 的
无头服务器可设置 `source.eject: "never"` 并手动管理挂载。

---

## 13. 锁被占用

日志或终端出现 `Another NAS PhotoSync operation is running` 或
`Another NAS PhotoSync job is running`：

- 当前版本不支持并发；
- 等待当前同步或维护任务结束；
- 不要手动删除锁文件；操作锁由系统文件锁实现，进程退出后自动释放；
- 确认没有卡住的上传进程。

---

## 14. 重置本地状态

先停止正在运行的同步。缓存与清单的备份、删除和重建步骤见
[`ledger-and-recovery.md`](ledger-and-recovery.md) 第 7 节；不要删除 NAS 上的
账本目录、本地 `outbox`、私钥或 `known_hosts`。

---

## 15. 日志与退出码

日志位置：

```text
~/.local/share/nas-photosync/logs/nasphotosync.log
```

Windows：

```text
C:\Users\<用户名>\.local\share\nas-photosync\logs\nasphotosync.log
```

退出码按命令区分：`sync`/`watch`、`inspect`、`preview`、`verify-card`、
`doctor`、`system` 与维护命令的完整语义和退出码表见
[`commands.md`](commands.md) 第 12 节及各命令章节。

---

## 16. 快速 FAQ

### Q: 普通 U 盘会触发吗？

udev 可能启动一次服务，但程序会拒绝普通 U 盘，不响铃、不访问 NAS。若已有
同步任务在运行，新任务会跳过。

### Q: 换读卡器要改 udev 规则吗？

不需要。规则不依赖读卡器型号；更换内置或 USB 读卡器后直接插卡即可。

### Q: 挂载点名称每次都不同怎么办？

程序会自动枚举真实卷，不需要固定名称。特殊设备可用
`nasphotosync watch --mount-point PATH`。

### Q: 删除 NAS 上的照片会重传吗？

不会。账本仍记录该内容已处理。需要重传用 `nasphotosync restore <hash>`。

### Q: NAS 上为什么出现带 `__哈希` 后缀的文件名？

说明上传时规范文件名已经被另一张内容不同的照片占用。NAS PhotoSync 不会
覆盖已有文件，而是生成 `原名__<内容哈希前 8 位>.扩展名` 的新名字。内容相同的
重复上传会复用已有文件，不会产生新副本。

### Q: 为什么照片进入了 `2026-12` 这样的目录？

说明配置了 `photos.layout: monthly`。目录按照片本地拍摄时间分月，目录名固定为
`YYYY-MM`；切换回 `flat` 会让以后的新照片重新平铺，但不会移动旧文件。

### Q: 为什么切换 `photos.layout` 后旧照片没有移动？

切换布局只影响以后上传，本项目不提供存量布局迁移或重排能力；旧文件会留在
原位，`flat` 与月度目录混存是正常且受支持的状态，不影响同步、去重、对账、
审计和恢复。建议首次使用时确定布局，不要频繁切换，也不要手工移动 NAS 文件
来模拟迁移——账本中的旧位置不会自动更新，`audit` / `reconcile` 可能报告
missing 或 unknown。

### Q: 换电脑后要重新哈希吗？

新电脑没有本地清单，第一次会全量哈希并建立清单；账本仍从 NAS 拉取。

### Q: 可以同时插两张卡吗？

当前不支持多卡队列或并发。`watch` 只处理第一张，udev 遇到已有任务会跳过。

---

## 17. Docker / 容器

容器相关问题先看四件事：

```bash
docker ps                        # 是否 Up 且 healthy
docker logs --tail 50 nas-photosync
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
docker inspect -f '{{json .Mounts}}' nas-photosync
```

常见症状（容器读不到卡、每次全量哈希、权限拒绝、日志增长、热插拔失效）的
完整对照表见 [`install-nas-docker.md`](install-nas-docker.md) 第 8 节；
容器内 `/config` 只读，不能运行 `config init --interactive`，请在 NAS 宿主机用
`config init --profile nas-docker` 生成并编辑配置；
镜像结构、权限模型与分发方式见
[`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.md)。

---

## 18. 安装、升级与 PATH

### 18.1 提示 `nasphotosync: command not found`

`uv tool` 和 `pipx` 默认把命令装到用户目录，该目录可能不在 `PATH` 中：

```bash
# 查看实际安装位置
uv tool dir --bin
# 重新生成 shell 配置并重开终端
uv tool update-shell
```

也可以手动把 `~/.local/bin`（Windows 为 `%USERPROFILE%\.local\bin`）加入
`PATH`。确认：

```bash
nasphotosync --version
```

### 18.2 `uv tool install nas-photosync` 失败

依次检查：

1. `python --version` 是否至少为 3.12；
2. `uv --version` 是否可用；
3. 网络能否访问 PyPI；必要时配置镜像或代理；
4. 是否把 `uv` 的默认 index 指向了不包含该包的私有源。

可以先单独验证解释器：

```bash
uv python install 3.12
uv tool install --python 3.12 nas-photosync
```

### 18.3 升级与卸载

```bash
uv tool upgrade nas-photosync
uv tool uninstall nas-photosync
# 或
pipx upgrade nas-photosync
pipx uninstall nas-photosync
```

升级不会删除配置、缓存、NAS 账本或照片。卸载程序前，如果安装过系统集成，
先移除 udev/systemd 单元：

```bash
sudo "$(command -v nasphotosync)" system uninstall-udev
sudo "$(command -v nasphotosync)" system uninstall-timers
```

### 18.4 `system` 命令提示需要 root 或找不到命令

- `system install-*` / `system uninstall-*` 需要 root；`--dry-run` 和
  `system status` 不需要；
- `sudo` 可能重置 `PATH`，请使用：

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev
  ```

  无头服务器需要自动挂载/卸载时加 `--automount`：

  ```bash
  sudo "$(command -v nasphotosync)" system install-udev --automount
  ```

- 直接以 root 登录且没有 `SUDO_USER` 时，用 `--user YOUR_USER` 指定服务用户；
  不能把服务安装到 root 下；
- 源码安装脚本提示路径不可信时，按提示检查脚本、消息与模板文件的属主和写权限，
  修正后重试；
- `--automount` 的受管文件会在 `system uninstall-udev` 时一并移除，不影响配置、
  账本或照片。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md)
