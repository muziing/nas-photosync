# 声音与桌面通知

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-22

NAS PhotoSync 通过声音和桌面通知告诉你同步结果。它们都是辅助反馈：即使音频服务或通知守护不可用，同步也会正常完成，只在日志中记录降级原因。

配置字段、默认值与取值范围见 [`configuration.md`](configuration.md) 第 9.2 节。通知标题和正文跟随界面语言（`language`、`--lang` 或环境变量），本文示例为中文。

---

## 1. 声音提示

### 1.1 触发时机

| 事件 | 行为 |
|---|---|
| 上传全部成功 | 播放成功音 |
| 上传失败或同步异常 | 播放失败音 |
| 普通 U 盘等良性跳过 | 不播放 |
| 空卡 / 无照片 | 不保证播放成功音；以通知为准 |

### 1.2 音调模式

| 模式 | 音调 |
|---|---|
| `rising` | 800 → 1000 → 1200 → 1500 Hz |
| `falling` | 1200 → 1000 → 800 → 600 Hz |
| `double` | 两声短音 |
| `none` | 不播放 |

### 1.3 后端选择

| `feedback.sound.mode` | Linux | Windows |
|---|---|---|
| `auto` | 有桌面会话时优先桌面音频，失败后回退蜂鸣器 | `winsound.Beep` |
| `desktop` | 只用桌面音频；不可用时静音 | 不播放 |
| `buzzer` | 只用 `beep` / `/dev/console` | `winsound.Beep` |
| `off` | 静音 | 静音 |

Linux 桌面音频命令按优先级尝试：

```text
pw-play → paplay → aplay
```

无桌面或命令不可用时回退：

```text
beep → /dev/console
```

---

## 2. 桌面通知

### 2.1 通知事件

| 事件 | 标题 | 说明 |
|---|---|---|
| 识别到相机卡 | `NAS PhotoSync：开始同步` | 由 `notify_started` 控制，处理前发送 |
| 上传成功 | `NAS PhotoSync：同步完成` | 显示上传数量 |
| 没有新照片 | `NAS PhotoSync：没有新照片` | 由 `notify_no_photos` 控制 |
| 同步失败 | `NAS PhotoSync：同步失败` | 使用 `critical` 紧急度，带原因和日志路径 |
| 自动卸载卡片 | `NAS PhotoSync：SD 卡已自动卸载` | 仅程序按 `source.eject` 实际卸载后发送，由 `notify_ejected` 控制；无头 `--automount` 由服务在进程退出后清理挂载，不触发此通知 |
| `watch` 预检失败 | `NAS PhotoSync：watch 启动预检失败` | 缺少 OpenSSH 或环境不完整 |
| `watch` 等待超时 | `NAS PhotoSync：等待超时` | `--timeout` 到期 |
| `dry-run` 完成 | `NAS PhotoSync：[dry-run] 扫描完成` | `sync/watch --dry-run` 在线只读预演完成；`preview` 不发送通知也不播放声音 |

不会发送通知的情况：

- 普通 U 盘等良性跳过；
- 用户按 Ctrl+C 中断；
- 通知后端不可用或发送失败（只记录日志）。

### 2.2 模式

| `feedback.notifications.mode` | 行为 |
|---|---|
| `auto` | Linux：有桌面会话才发送；Windows：通过 PowerShell 发送 |
| `always` | 强制尝试发送 |
| `off` | 不发送 |

### 2.3 平台差异

**Linux**：

- 优先 `notify-send`，不可用时回退 `gdbus`；
- 没有桌面会话时，`auto` 跳过；
- 失败通知使用 `critical` 紧急度。

**Windows**：

- 通过 PowerShell 发送 WinRT Toast，优先使用 Windows PowerShell 5.1，找不到时尝试 `pwsh`；PowerShell 7 下 WinRT Toast 类型可能不可用，会自动回退气泡通知；
- 标题/正文支持中文、多行文本与 emoji，不依赖控制台代码页；异常控制字符会被安全清理，不会导致通知丢失；终端乱码不代表通知文字损坏；
- 如果 NAS PhotoSync 的 AUMID 未注册（例如没有开始菜单快捷方式），Windows 11会静默丢弃 Toast，程序自动回退为气泡通知，系统里可能显示为「Windows PowerShell 5.1」；
- 不依赖 D-Bus；
- Windows 不自动卸载卡片，因此不会出现卸载通知；
- Linux 无头的 `--automount` 由 systemd 服务在程序退出后卸载挂载，程序已退出，不会发送卸载通知。

只想减少通知条数或完全关闭通知时，见第 4 节常见组合；各开关默认值见[`configuration.md`](configuration.md) 第 9.2 节。

---

## 3. 外部命令钩子（无头通知）

没有桌面会话、或希望把结果推送到手机/其他系统时，使用顶层 `hooks.commands`调用外部命令。它与声音、桌面通知相互独立；关闭桌面通知不会关闭钩子。把包装脚本配置为 `hooks.commands` 中的一条 argv 列表并订阅需要的事件即可；配置块、字段取值、校验规则与命令执行语义见 [`configuration.md`](configuration.md) 第 9.3 节，完整 JSON 契约见[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

### 3.1 事件与载荷

`hooks.commands` 支持同步结果事件 `success`、`no_photos`、`partial`、`failure`，在线预演事件 `dry_run`，以及生命周期事件 `started`（已识别相机卡、开始扫描前）和 `ejected`（程序实际成功自动卸载后）。`started` 也适用于空卡、`sync --udev`、`watch` 与 `watch --loop`；dry-run、非相机卡、普通 U 盘良性跳过、锁冲突、`source.eject: never` / `--no-eject`、卸载失败、Windows 与无头 `--automount` 服务退出后的清理都不会触发对应生命周期事件。`preview` 不触发任何钩子。每次匹配时命令从 stdin 收到一个 UTF-8 JSON 对象，并带有 `NASPHOTOSYNC_*` 环境变量；事件名、JSON 字段和环境变量名不随界面语言翻译，适合脚本稳定解析。同一同步的钩子顺序为 `started` → 同步结果事件 → `ejected`（仅实际卸载成功时），`started` 钩子持锁执行，过长脚本会推迟扫描开始。完整事件条件、载荷字段、环境变量列表与执行语义见 [`configuration.md`](configuration.md) 第 9.3 节和[`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

### 3.2 ntfy 接入示例

先在手机安装 ntfy App，并订阅一个**随机长主题**（公共 `ntfy.sh` 上主题名视同凭据；也可在 NAS Docker 中自建 ntfy 后替换 URL）。

创建包装脚本，例如 `/usr/local/bin/nas-photosync-notify`：

```sh
#!/bin/sh
set -eu
topic="${NTFY_TOPIC:?set NTFY_TOPIC}"
level="default"
[ "$NASPHOTOSYNC_EVENT" = "failure" ] && level="high"
body="event=$NASPHOTOSYNC_EVENT status=$NASPHOTOSYNC_STATUS \
uploaded=$NASPHOTOSYNC_UPLOADED failed=$NASPHOTOSYNC_FAILED"
curl -fsS \
  -H "Priority: $level" \
  -H "Title: NAS PhotoSync $NASPHOTOSYNC_EVENT" \
  -d "$body" \
  "https://ntfy.sh/$topic"
```

```bash
# 确保脚本属主是服务运行用户，并具有可执行权限（例如 700）
sudo chown "$USER:$(id -gn)" /usr/local/bin/nas-photosync-notify
chmod 700 /usr/local/bin/nas-photosync-notify
```

在交互终端测试时可直接 `export NTFY_TOPIC='替换为随机长主题'`；但如果要在udev 触发服务里使用，systemd 不会继承 shell 配置，需要把环境变量写入受保护的环境文件并在 drop-in 中引用，例如：

```ini
# /etc/systemd/system/nas-photosync-trigger@.service.d/10-notify-env.conf
[Service]
EnvironmentFile=/etc/nas-photosync/notify.env
```

```bash
sudo install -d -m 700 /etc/nas-photosync
(umask 077; printf 'NTFY_TOPIC=%s\n' '替换为随机长主题' | sudo tee /etc/nas-photosync/notify.env >/dev/null)
sudo chown root:root /etc/nas-photosync/notify.env
sudo systemctl daemon-reload
```

**不要**把 token/主题直接写进 `hooks.commands[].command` 参数，避免出现在进程列表和日志里。脚本可以只读取需要的字段；不希望外部服务看到挂载点时不要发送`NASPHOTOSYNC_MOUNT_POINT`。

自建 ntfy 时把脚本中的 `https://ntfy.sh` 换成自己的服务地址，并按需要配置访问令牌（同样通过环境变量或受保护配置文件提供）。

其他服务（Home Assistant webhook、Discord webhook、Bark、邮件等）都可以用同样的包装脚本方式接入；本项目不内置第三方服务适配器。

---

## 4. 常见组合

### 桌面用户：有声音、有通知，但只在成功和失败时提醒

```yaml
feedback:
  sound:
    mode: "auto"
  notifications:
    mode: "auto"
    notify_started: false
    notify_ejected: false
    notify_no_photos: false
```

### 只在失败时响铃

```yaml
feedback:
  sound:
    mode: "auto"
    success_pattern: "none"
    failure_pattern: "falling"
```

### 无头服务器：只用蜂鸣器，不发桌面通知

```yaml
feedback:
  sound:
    mode: "buzzer"
  notifications:
    mode: "off"
```

### 完全静音

```yaml
feedback:
  sound:
    mode: "off"
  notifications:
    mode: "off"
```

---

## 5. 排查

声音或通知没有反应时，先运行本地诊断命令（不访问 NAS、不读写账本、不扫描卡片、不获取操作锁、不触发外部钩子）：

```bash
nasphotosync feedback-test                # 实际测试声音与桌面通知
nasphotosync feedback-test --check-only   # 只检查配置、会话与后端可用性
nasphotosync feedback-test --sound --json
nasphotosync feedback-test --notification --json
```

`--check-only` 不播放、不发送、不生成 WAV 缓存，只探测配置、桌面会话、命令/设备是否存在。实际测试或探测成功只表示测试已交给所选后端（或后端看起来可用），**不能保证你一定听到或看到了提示**，尤其是 Windows Toast/通知中心；仍应以实际听感/屏幕和日志为准。参数、退出码 0/1/2 与固定 JSON schema 见 [`commands.md`](commands.md) 第 20 节。

### 没有声音

1. 运行 `nasphotosync feedback-test --sound`，查看声音通道的 `mode`、`status`、`backend` 与 `detail`（`disabled` 表示配置为 `off` 或 `success_pattern` 为 `none`）；
2. 检查 `feedback.sound.mode` 是否被设为 `"off"` 或 `"desktop"`；`desktop` 模式在无桌面会话或播放器不可用时不会回退蜂鸣器；
3. Linux 桌面确认命令存在：`command -v pw-play paplay aplay beep`；无桌面或桌面失败时确认 `beep` 可用或 `/dev/console` 可写；
4. Windows 确认使用 `auto` 或 `buzzer`，`desktop` 在 Windows 下不播放；确认 `winsound` 可用；
5. 查看日志中的音频失败或降级信息。

### 没有通知

1. 运行 `nasphotosync feedback-test --notification`，查看通知通道的 `mode`、`status`、`backend` 与 `detail`（例如 Linux `auto` 且无桌面会话会报告 `unavailable` / `no desktop session`）；
2. 检查 `feedback.notifications.mode` 是否为 `"off"`；
3. Linux 确认桌面通知守护正在运行，`notify-send "test" "hello"` 可测试；`notify-send` 不可用时程序会尝试 `gdbus`；
4. 检查对应事件开关，例如 `notify_started`、`notify_no_photos`；
5. Windows 11 未注册 AUMID 时 Toast 会回退气泡（可能显示为 PowerShell），属于已知行为；`feedback-test` 报告成功后仍以屏幕实际显示为准；
6. 普通 U 盘和 Ctrl+C 不会发送通知，这是预期行为。

### 外部命令钩子没有执行

1. 运行 `nasphotosync doctor` 查看 `hooks` 检查项；非法条目会被禁用并给出 warning；
2. 确认配置里订阅了对应事件，例如 `dry_run` 必须显式订阅，良性跳过不会触发；`started` 不会在 dry-run/非相机卡/锁冲突时触发，`ejected` 只在实际卸载成功后触发；
3. 检查日志中是否有 `Hook #...` 的 warning（超时、非零退出、命令不存在等）；
4. 手动执行包装脚本并检查权限，确保命令位于 udev/systemd 服务的 `PATH` 中；
5. 需要调试输出时把日志级别临时调为 `DEBUG`，但仍不要向 stdout 打印 token。

其他同步、NAS 或卡识别问题见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
