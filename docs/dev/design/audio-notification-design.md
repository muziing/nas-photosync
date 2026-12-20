# NAS PhotoSync 声音与桌面通知设计

> 文档类型：功能设计
> 状态：当前（Linux 桌面与 udev 登录态实测通过；Windows 声音与通知 2026-12-11 实机验证）
> 最后更新：2026-12-20
> 适用平台：Linux 桌面、无头 Linux、Windows（声音与 watch 通知）
> 相关文档：
> [`docs/user/README.md`](../../user/README.md)（用户文档入口）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）、
> [`development.md`](../development.md)（开发手册）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch` 生命周期）、
> [`card-detection-design.md`](card-detection-design.md)（相机卡识别与 udev）、
> [`command-hooks-design.md`](command-hooks-design.md)（外部命令钩子）

本文定义 NAS PhotoSync 声音提示与桌面通知的设计与实现。旧实现
`platforms/audio.py` 已拆分为 `platforms/sound.py`、`notify.py`、`session.py`
和 `feedback.py`；当前配置位于 `feedback.sound` 与 `feedback.notifications`。
（历史 v1 配置的顶层 `sound` / `notifications` 会在内存中迁移到 `feedback.*`，
见用户配置文档的迁移表。）

---

## 1. 背景与问题

### 1.1 改造前实现

改造前的提示音链路：

```text
pipeline.play_success() / play_failure()
  └─ platforms/audio.py: AudioNotifier
       ├─ Linux: beep -f <Hz> -l <ms>
       │    └─ 失败: 向 /dev/console 写 BEL
       └─ Windows: winsound.Beep
```

配置只有：

```yaml
audio:
  use_pc_speaker: true
  success_pattern: rising     # 代码中未生效
  failure_pattern: falling    # 代码中未生效
```

这套设计面向无头 Ubuntu 服务器：主板蜂鸣器不依赖音频会话，机器没有声卡或
用户未登录也能发声。但桌面端和普通无头机器都可能失败，这也是本次改造的
起点。

### 1.2 桌面端失效的实测证据

2026-12-11 在开发机（Ubuntu 24.04 桌面）上检查：

| 检查项 | 结果 | 影响 |
|---|---|---|
| `pcspkr` / `snd_pcsp` | 被 `/etc/modprobe.d/blacklist.conf` 黑名单 | 蜂鸣器设备不存在 |
| `/dev/console` | `crw------- root root` | 普通用户写 BEL 失败 |
| `beep` 命令 | 未安装 | 走 `FileNotFoundError` 分支 |
| `/sys/class/input/*/name` | 无 `PC Speaker` 设备 | 硬件层面没有蜂鸣器 |
| udev 服务环境 | `User=<运行用户>`，但无 `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS` | 通知与桌面音频连不上会话 |
| `pw-play` / `paplay` / `aplay` / `notify-send` | 均存在 | 桌面方案工具链可用 |
| 注入 `XDG_RUNTIME_DIR=/run/user/1000` + `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus` | `notify-send`、`canberra-gtk-play`、`pw-play` 均返回 0 | udev 场景可补救 |

`_beep` 的 `FileNotFoundError` 分支只写 `logger.debug`，`/dev/console`
回退也失败，因此用户看到的是“静默完成”，日志里没有明显告警。

### 1.3 设计目标

- 桌面端默认能听到成功/失败提示，并能看到文字结果；
- 无桌面、无音频会话、通知守护缺失时自动降级，不改变同步结果与退出码；
- 保留主板蜂鸣器作为最后回退，服务无头服务器与静音桌面；
- `watch` 模式优先落地，`udev` 模式随后覆盖；
- 配置字段面向用户语义，而不是实现细节。

### 1.4 非目标

- 不做托盘图标、常驻 GUI、开机自启；
- 不做 Windows Toast 的 AUMID 注册与自定义应用图标，使用系统默认样式，
  不可用时回退气泡通知；
- 不做 TTS 语音播报；
- 不修改系统蜂鸣器黑名单、`/dev/console` 权限等系统级配置；
- 不引入新的 Python 运行时依赖。

---

## 2. 方案选择

| 方案 | 可行性 | 结论 |
|---|---|---|
| 修 Ubuntu 蜂鸣器配置 | 低：需要解除黑名单、安装 `beep`、放开 `/dev/console`，且大量机器无蜂鸣器 | 只作为回退保留，不作为主方案 |
| 桌面音频播放 | 高：`pw-play` / `paplay` / `aplay` 可用，声音即时 | 采用 |
| 桌面系统通知 | 高：`notify-send` 基于 freedesktop 标准，可带文字与原因 | 采用 |
| 终端响铃 `\a` | 低：GNOME Terminal 默认关闭响铃，systemd 下无 TTY | 仅保留为潜在回退，不单独实施 |
| `wall` 广播 | 会污染所有登录终端 | 不采用 |
| `zenity` 对话框 | 模态阻塞，无人值守会卡住流程 | 不采用 |
| ntfy / Webhook / 邮件 | 引入网络依赖与隐私配置 | 由独立外部命令钩子接入，不内置适配 |

最终采用分层反馈：

```text
结果通知（文本）  → 桌面通知：成功、失败、无照片
即时声音（音频）  → 桌面音频优先，蜂鸣器兜底
```

声音和通知是独立开关：可以静音但保留通知，也可以关闭通知但保留声音。

---

## 3. 配置模型

### 3.1 当前配置

旧的 `audio` 段整体删除，不保留兼容别名；v2 配置为：

```yaml
feedback:
  sound:                        # 本地即时反馈
    mode: auto                  # auto / desktop / buzzer / off
    volume: 0.8                 # 0.0–1.0，仅桌面音频生效
    success_pattern: rising     # rising / falling / double / none
    failure_pattern: falling    # rising / falling / double / none

  notifications:                # 文本反馈
    mode: auto                  # auto / always / off
    timeout_sec: 6              # 通知停留时间；0 表示使用桌面默认
    notify_started: true        # 开始同步时通知
    notify_no_photos: true      # “没有新照片”是否通知
    notify_ejected: true        # 自动卸载 SD 卡后通知
    show_mount_point: true      # 正文是否显示挂载点
```

> 用户配置示例以 [`docs/user/configuration.md`](../../user/configuration.md) 为权威来源；本节给出字段语义
> 与默认值。YAML 会把未加引号的 `off` 解析为布尔 `false`，配置中建议写成
> `"off"`；实现同时接受解析出的 `false` 并按 `off` 处理。

### 3.2 `feedback.sound.mode`

| 值 | 桌面音频 | 主板蜂鸣器 | 说明 |
|---|---|---|---|
| `auto` | 优先 | 桌面音频不可用或播放失败时 | 默认，桌面/无头自适应 |
| `desktop` | 只用 | 不用 | 已确认桌面音频可用 |
| `buzzer` | 不用 | 只用 | 服务器、无桌面，或需要硬件级提示 |
| `off` | 不用 | 不用 | 完全静音，通知仍可独立工作 |

`auto` 是“桌面优先、蜂鸣器兜底”，同一事件不会同时响两次。

### 3.3 `feedback.sound.volume`

- 只影响桌面音频：合成 WAV 时按振幅缩放，不依赖播放器音量参数；
- 取值 `0.0–1.0`，默认 `0.8`；越界时回退默认值并记录 WARNING；
- 蜂鸣器无音量概念，忽略该字段。

### 3.4 音调模式

| 值 | 含义 |
|---|---|
| `rising` | 800→1000→1200→1500Hz，默认成功音 |
| `falling` | 1200→1000→800→600Hz，默认失败音 |
| `double` | 两声短促同音（1000Hz、120ms 两声），适合快速确认 |
| `none` | 该事件静音 |

`feedback.sound.success_pattern: none` 表示成功静音但保留失败音，反之亦然；
不需要额外的 `enabled` 开关。

### 3.5 `feedback.notifications.mode`

| 值 | 行为 |
|---|---|
| `auto` | Linux 探测到桌面会话与通知工具才发送；Windows 直接尝试 PowerShell，不可用时降级 |
| `always` | 强制尝试，失败只记日志；用于验收与调试 |
| `off` | 不发送 |

### 3.6 其他通知字段

- `feedback.notifications.timeout_sec`：Linux 传给 `notify-send --expire-time`；
  Windows 用于选择 Toast `short/long` 或气泡停留时间，属于近似值；`0` 表示使用
  平台默认。
- `notify_started`：识别到相机卡并开始同步时通知，避免用户不知道程序已启动。
- `notify_no_photos`：空卡、无新照片时是否提示“没有新照片”。
- `notify_ejected`：同步结束且程序按 `source.eject` 实际卸载 SD 卡后通知，并在
  正文提示关闭自动卸载的配置/参数方式（当前配置字段 `source.eject: "never"` 与
  `--no-eject`），帮助用户保留卡片。无头 `--automount` 的 helper 挂载在程序
  退出后由 systemd 服务清理，不经过程序卸载流程，因此不会发送卸载通知。
- `show_mount_point`：正文是否包含挂载点，便于定位是哪张卡。

良性跳过（普通 U 盘、`NOT_CAMERA_CARD` 等）永远不通知，不做成配置项，
避免误配后每次插入 U 盘都弹窗。

### 3.7 校验与默认值

- 布尔值必须是 YAML bool，数字必须是 number；
- 枚举值非法时回退默认值并记录 WARNING，不中断同步；
- `volume` 越界回退 `0.8`；`timeout_sec` 必须是非负数；
- 与现有 `watch_settings()` 一致，用 frozen dataclass 集中解析（定义在
  `app/config_models.py`）：

```python
@dataclass(frozen=True)
class SoundSettings:
    mode: str  # auto / desktop / buzzer / off
    volume: float
    success_pattern: str
    failure_pattern: str


@dataclass(frozen=True)
class NotificationSettings:
    mode: str  # auto / always / off
    timeout_sec: float
    notify_no_photos: bool
    notify_started: bool
    notify_ejected: bool
    show_mount_point: bool
```

---

## 4. 架构与模块

### 4.1 模块拆分

```text
core/results.py: SyncResult
        ↑
platforms/
  ├─ session.py    # 桌面会话探测
  ├─ sound.py      # WAV 合成、播放命令链、蜂鸣器回退
  ├─ notify.py     # notify-send / gdbus
  └─ feedback.py   # 组合门面：play_success / play_failure / notify_result
        ↑
sync/pipeline.py   # 即时声音
app/runner.py      # 结果通知
```

依赖方向保持现有约束：`platforms/` 只依赖 `core/`，不导入 `app/`、`sync/`。
`feedback.py` 可以使用 `core.results.SyncResult`。

### 4.2 会话探测 `session.py`

```python
@dataclass(frozen=True)
class DesktopSession:
    runtime_dir: Path
    bus_address: str
    env: dict[str, str]


def detect_desktop_session() -> DesktopSession | None: ...
```

规则：

1. 优先使用进程环境里的 `DBUS_SESSION_BUS_ADDRESS` 与 `XDG_RUNTIME_DIR`；
2. `unix:path=...` 指向的套接字必须实际存在；udev 注入的路径在用户注销后
   可能失效，此时忽略环境变量，避免误判为有桌面会话；
3. 缺失时检查 `/run/user/<os.getuid()>/bus` 是否存在；
4. 存在则构造：

   ```text
   XDG_RUNTIME_DIR=/run/user/<uid>
   DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus
   ```

5. 不依赖 `DISPLAY`（Wayland 下没有）；
6. 结果在进程内只探测一次（`build_feedback()` 调用），避免重复查询。

这是 `udev` 服务虽有 `User=<运行用户>` 但缺少会话环境变量时仍能通知/播放的
关键；用户未登录、`/run/user/<uid>/bus` 不存在时仍会降级。

### 4.3 声音后端 `sound.py`

- 用标准库 `wave` + `array` / `struct` 合成 WAV：
  - 44.1kHz、16-bit、单声道；
  - 每个音调 5ms 淡入淡出，避免爆音；
  - 按 `volume` 缩放振幅；
  - 缓存到 `~/.cache/nas-photosync/sounds/`，文件名带参数哈希；
  - 使用临时文件 + `os.replace` 原子写入。
- 播放命令链：

  ```text
  Linux:   pw-play → paplay → aplay -q → beep → /dev/console
  Windows: winsound.Beep
  ```

- `beep` / `/dev/console` 仅作为蜂鸣器后端；`feedback.sound.mode: desktop` 时不使用。
- 播放使用 `subprocess.run(..., timeout=3)`，同步等待：
  - udev 服务是 `Type=oneshot`，主进程退出后 systemd 会回收 cgroup 内残留
    进程，异步 `Popen` 可能被截断；
  - 单次提示音总时长不足 1 秒，同步播放的代价可接受。
- 所有异常只记录日志，绝不影响同步主流程或退出码。

### 4.4 通知后端 `notify.py`

- 首选 `notify-send`（`--` 结束选项解析，避免标题/正文以 `-` 开头被当作选项）：

  ```text
  notify-send --app-name NAS PhotoSync --icon camera-photo \
              --urgency normal|critical --expire-time <ms> -- <标题> <正文>
  ```

- `notify-send` 缺失时回退 `gdbus call --session`，调用
  `org.freedesktop.Notifications.Notify`（方法参数前使用 `--`）；
- 音频播放器（`pw-play`/`paplay`/`aplay -q`）参数前使用 `--` 并传入绝对
  路径，避免路径以 `-` 开头时被当作播放器选项（SEC-08）；
- Windows 不需要 Linux 的 D-Bus 会话：直接使用 PowerShell 的 WinRT
  `ToastNotificationManager` 发送 Toast；失败时回退
  `System.Windows.Forms.NotifyIcon` 气泡通知；
- 依次查找 `powershell`（Windows PowerShell 5.1）与 `pwsh`（PowerShell 7+），
  优先 5.1；PowerShell 7 不支持 `ContentType = WindowsRuntime` 类型加载
  （7.7.1 实测），Toast 会失败并回退气泡，但 `Get-StartApps` 与 WinForms
  可用，`watch` 退出码不受影响；
- Windows Toast 通过 `-EncodedCommand` 传递，标题/正文以 UTF-8 Base64 嵌入，
  避免引号与多行文本破坏 PowerShell 语法；
- Windows `mode: auto` 与 `always` 都会尝试通知；`off` 关闭；
- 不发送 sound hint，避免通知守护再播放一次声音，造成双重提示；
- 标题、正文截断，避免超长；不写入 GPS、完整照片路径等敏感信息；
- `notify-send` / Toast 都是把消息交给系统通知中心后退出，不受 oneshot 回收
  影响。

### 4.5 组合门面 `feedback.py`

```python
class Feedback:
    def play_success(self) -> None: ...
    def play_failure(self) -> None: ...
    def notify_started(self, mount_point: Path) -> None: ...
    def notify_result(self, result: SyncResult, *, dry_run: bool = False) -> None: ...
    def notify_ejected(self, mount_point: Path) -> None: ...
```

- `play_success` / `play_failure`：只负责声音，由 `pipeline.py` 调用；
- `notify_started`：识别到相机卡后、扫描前调用；
- `notify_result`：只负责文本通知，由 `app/runner.py` 在流水线结束后调用一次；
- `notify_ejected`：在 `_maybe_eject_card()` 返回成功卸载后调用；
- 通知不在 `pipeline.py` 的十几个失败分支里重复发送。

### 4.6 装配与调用

- `app/config_defaults.py` / `app/config.py`：
  - 默认配置位于 `feedback.sound.*` / `feedback.notifications.*`，`audio` 不再
    识别；
  - `Config.feedback` 提供分组字典；`Config.sound` / `Config.notifications` 是
    兼容代理属性（返回 `feedback` 下的子字典）；
  - `Config.sound_settings()`、`Config.notification_settings()` 完成校验与回退。
- `app/runtime.py`：
  - `build_feedback()` 用 `SoundSettings` / `NotificationSettings` 构建
    `Feedback`，桌面会话只探测一次；
  - `SyncDeps` 暴露 `feedback`；`build_notifier()` 供 `watch` 控制流通知使用。
- `app/runner.py`：

  ```python
  deps = build_sync_deps(config)
  result = SyncPipeline(deps).run(request)
  deps.feedback.notify_result(result, dry_run=dry_run)
  return result
  ```

- `app/watch.py`：
  - 预检失败（退出码 2）与等待超时（退出码 3）发送通知，受
    `feedback.notifications.mode` 控制；
  - 通过 `notify_func` 注入点保持可测试，与现有 `sync_func` 风格一致；
  - 同步结果仍通过 `runner.run()` 统一发送。
- `sync/pipeline.py`：
  - `deps.notifier.play_success()` → `deps.feedback.play_success()`；
  - 删除未使用的 `play_progress()`，不引入 `progress_pattern`。

---

## 5. 运行时行为

### 5.1 声音选择

| 条件 | `auto` | `desktop` | `buzzer` | `off` |
|---|---|---|---|---|
| 桌面会话可用，播放成功 | 桌面音频 | 桌面音频 | 蜂鸣器 | 无 |
| 桌面会话可用，播放失败 | 蜂鸣器 | 无 | 蜂鸣器 | 无 |
| 无桌面会话 | 蜂鸣器 | 无 | 蜂鸣器 | 无 |
| `pattern: none` | 无 | 无 | 无 | 无 |

### 5.2 通知内容

| 结果 | 标题 | 正文 | 紧急度 |
|---|---|---|---|
| 开始同步 | `NAS PhotoSync：开始同步` | 已检测到相机卡，正在扫描并上传 | `normal` |
| 上传成功 | `NAS PhotoSync：同步完成` | `已上传 N 张照片` + 挂载点 | `normal` |
| 无新照片 / 空卡 | `NAS PhotoSync：没有新照片` | 挂载点 | `normal` |
| 失败 | `NAS PhotoSync：同步失败` | 原因 + 日志路径 | `critical` |
| 自动卸载 | `NAS PhotoSync：SD 卡已自动卸载` | 说明由 NAS PhotoSync 卸载，并提示配置项与 `--no-eject` | `normal` |
| `--dry-run` | `NAS PhotoSync：[dry-run] 扫描完成` | `trusted=…, candidate=…` | `normal` |

### 5.3 通知触发矩阵

| 结果 | `notify_no_photos` | 是否通知 |
|---|---|---|
| `SUCCESS` 且 `uploaded > 0` | 任意 | 是 |
| `SUCCESS` 且无新照片 | `true` | 是 |
| `SUCCESS` 且无新照片 | `false` | 否 |
| `NO_PHOTOS` | `true` | 是 |
| `NO_PHOTOS` | `false` | 否 |
| 失败状态 | 任意 | 是（`critical`） |
| `benign`（普通 U 盘等） | 任意 | 否 |

`sync --dry-run` / `watch --dry-run` 归入成功类通知，标题带 `[dry-run]` 前缀。
`preview` 是独立的本地只读诊断命令，不调用 `Feedback`：不播放声音、不发送
桌面通知、不触发外部钩子。

生命周期通知：

| 事件 | 配置开关 | 触发条件 |
|---|---|---|
| 开始同步 | `notify_started` | 识别到相机卡后、扫描照片前 |
| 自动卸载 | `notify_ejected` | 程序按 `source.eject` 卸载成功；`never`、dry-run、卸载失败或 automount 服务侧清理时不发 |

生命周期通知同样受 `feedback.notifications.mode` 和桌面会话可用性约束；普通 U 盘在
识别阶段就被拒绝，不会收到“开始同步”通知。

`watch` 控制流通知（两个平台一致）：

| 事件 | 条件 | 通知 |
|---|---|---|
| 预检失败 | 缺少 OpenSSH、配置/参数错误，退出码 2 | `NAS PhotoSync：watch 配置错误/参数错误/启动预检失败`，`critical` |
| 等待超时 | `--timeout` 到期仍无卡，退出码 3 | `NAS PhotoSync：等待超时`，`normal` |

`watch` 通知不新增配置开关，由 `feedback.notifications.mode` 统一控制；Ctrl+C
（退出码 130）不发送通知。

### 5.4 udev 服务环境

`src/nas_photosync/systemd/nas-photosync-trigger@.service`（唯一模板，
`scripts/` 源码安装脚本直接读取）包含：

```ini
Environment=XDG_RUNTIME_DIR=/run/user/%U
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
```

- `%U` 随 `User=<运行用户>` 解析为对应 UID；
- 用户未登录且未启用 linger 时 `/run/user/<uid>` 不存在，`session.py`
  返回 `None`，`auto` 自动降级；
- 若启用了 linger，用户 D-Bus 与 PipeWire 可能仍在，声音可能继续播放，
  但 GNOME 通知守护仍会缺失；这类环境应按实际日志判断；
- 用户已登录时，`udev` 服务也能播放桌面声音并发送通知；
- 同步播放避免 oneshot 退出后声音被截断。

桌面端还有一个与声音无关的挂载限制：

- 默认 udev 服务只能同步**已经被系统挂载**的卡；
- Ubuntu 登录界面不会自动挂载可移动介质，用户未登录时插卡，
  `findmnt` 等待约 10 秒后仍找不到挂载点，服务按良性跳过退出；
- 因此桌面端要正常使用 udev 模式，必须在用户登录后插卡，或让卡在注销前
  已经挂载；无头服务器通过系统级挂载方式，或使用
  `system install-udev --automount` 由服务在同步前只读挂载，不受登录状态
  限制（automount 的卸载在进程退出后由服务完成，不发送卸载通知）。

---

## 6. 失败与降级

| 失败点 | 行为 |
|---|---|
| 无桌面会话 | 跳过桌面后端；`auto` 继续尝试蜂鸣器 |
| 音频命令缺失 | 按链回退；`auto` 最终回退蜂鸣器 |
| 音频播放超时/非零退出 | 记录 WARNING（同一后端只记一次），尝试下一后端 |
| 通知命令缺失 | 尝试 `gdbus`；都不可用则静默跳过并记日志 |
| Windows PowerShell 缺失 | 跳过通知并记录警告 |
| Windows Toast 失败 | 回退 `NotifyIcon` 气泡通知；仍失败则记录警告 |
| 通知守护拒绝 | 记录日志，不影响退出码 |
| WAV 生成失败 | 记录 WARNING，回退蜂鸣器 |
| 所有后端失败 | 只影响提示，不影响同步结果与退出码 |

约束：

- `Feedback` 的公开方法不得抛出异常；
- 同一进程内重复失败只记录一次，避免日志刷屏；
- 同步主流程不得因提示操作长时间阻塞；Linux 通知超时 3 秒，Windows Toast
  超时 5 秒，气泡通知异步启动；
- 通知与声音的失败不改变 `SyncResult` 和 `exit_code`。

---

## 7. 测试与验收

### 7.1 单元测试

| 测试文件 | 覆盖点 |
|---|---|
| `tests/platforms/test_session.py` | 环境变量优先、`/run/user` 探测、无会话返回 `None` |
| `tests/platforms/test_sound.py` | WAV 头/时长/音量、缓存复用、命令链顺序、超时与回退 |
| `tests/platforms/test_notify.py` | `notify-send` 参数、`gdbus` 回退、Windows Toast/气泡回退、文本截断、命令缺失 |
| `tests/platforms/test_feedback.py` | 模式选择、`pattern: none`、通知抑制、异常不外抛 |
| `tests/app/test_config.py` | 新字段默认值、非法枚举回退 |
| `tests/sync/test_pipeline.py` | 用假 `Feedback` 断言成功/失败调用 |
| `tests/integration/test_watch_flow.py` | `watch` 流程回归，配置关闭声音与通知 |

测试中不得依赖真实声卡、通知守护或 `beep`；用 monkeypatch 替换
`shutil.which`、`subprocess.run` 和会话探测结果。

### 7.2 手工验收矩阵（历史记录，非当前实现依据）

| 场景 | 期望 |
|---|---|
| GNOME Wayland 已登录，`watch` 同步成功 | 上升音 + 通知“已上传 N 张” |
| NAS 不可达 | 下降音 + `critical` 通知含原因 |
| 系统音量静音 / 音频服务停止 | 通知仍出现；声音回退或记日志；同步不受影响 |
| 目标机未登录桌面（登录界面插卡） | 无法自动挂载，udev 等待后良性退出；无声音/通知 |
| 插入普通 U 盘 | 不响铃、不通知、不访问 NAS |
| `udev` 服务、用户已登录 | 声音完整、通知正常、退出码不变 |
| `udev` 服务、用户未登录且卡未挂载 | 等待约 10 秒后良性退出，无声音/通知 |
| Windows `watch` 同步成功 | 开始通知 + “同步完成”通知（Toast 不可用时回退气泡） |
| Windows `watch` 无新照片 | 开始通知 + “没有新照片”通知 |
| Windows 无 PowerShell | 跳过通知并记录一次警告，同步不受影响 |
| Windows 通知关闭 | 无通知；若 `notify_ejected` 为真也不会有卸载通知（不自动卸载） |
| `watch` 预检失败 | 通知说明配置/参数/OpenSSH 问题 |
| `watch` 等待超时 | 通知说明等待秒数与未检测到卡 |
| `feedback.sound.mode: off` | 无声音，通知仍可独立工作 |
| `success_pattern: none` | 成功静音，失败仍响 |
| `feedback.notifications.mode: off` | 无通知，声音保留 |
| `--dry-run` | 通知标注 dry-run，不上传 |

2026-12-11 开发机实机结果：

- `watch` 无新照片：上升音 + “没有新照片”通知；
- `watch --dry-run`：上升音 + “[dry-run] 扫描完成”通知；
- `watch` NAS 失败：下降音 + `critical` 通知，含原因与日志路径；
- `watch` 真实上传 2 张照片：上升音 + “已上传 2 张”通知；
- `udev` 登录态真实上传：上升音 + “同步完成”通知 + 自动卸载；
- 两轮带新照片的 udev 实机测试：依次看到“开始同步”“同步完成”
  “SD 卡已自动卸载”三条通知，并听到一次成功音；
- 普通 U 盘：udev 静默拒绝、watch 继续等待，无声音/通知；
- `feedback.sound.mode: off`：无声音，通知正常；
- `feedback.notifications.mode: off`：无通知，声音正常；
- 系统静音：无声音，通知正常；
- `watch` 超时与配置错误：Linux 实际触发，分别看到“等待超时”和
  “watch 配置错误”通知；
- 未登录桌面插卡：系统未自动挂载，udev 服务等待约 10 秒后良性退出，
  无声音/通知，无 Traceback；这是 Ubuntu 桌面挂载限制，不是反馈模块故障。

2026-12-11 Windows 11（10.0.26300）实机结果：

- `winsound.Beep` 成功/失败音均由现场人员确认可听；
- `feedback.sound.mode` 为 `auto`/`buzzer` 时调用 Beep，`desktop`/`off` 静音；
  `volume` 0.1 与 0.9 的频率/时长完全一致（Windows Beep 不受该音量影响）；
- 三类结果通知（开始同步 / 没有新照片 / 同步失败）逐条确认可见；
- **关键发现：** 未注册 AUMID 的 Toast 会被 Windows 11 静默丢弃，PowerShell
  退出码仍为 0，导致原回退逻辑不触发。现改为发送前用开始菜单应用列表确认
  `NAS PhotoSync` AUMID 是否注册，未注册时以非零退出触发 `NotifyIcon` 气泡；
- 回退气泡在系统中显示为“Windows PowerShell 5.1”，中文、多行与 `&<>`
  均正常显示（截图与人工确认）；
- 无 PowerShell 时只警告一次，`watch --dry-run` 仍退出 0；
- 等待超时与预检失败（缺 OpenSSH）通知均可见，退出码分别为 3 与 2。

2026-12-11 PowerShell 7.7.1 补充验证（本机同时安装 5.1 与 7）：

- `DesktopNotifier` 仍优先选择 `powershell`（5.1），默认行为不变；
- 临时从 PATH 移除 5.1 后使用 `pwsh`：`Get-StartApps` 可正常枚举（127 个
  应用），WinForms 可用；`ContentType = WindowsRuntime` 类型加载失败，
  Toast 以非零退出，自动回退 `NotifyIcon` 气泡；
- PS7 下 `watch --dry-run` 退出 0，开始/结果气泡均可见；系统显示名为
  “PowerShell”；
- 结论：仅装 PS7 时通知功能仍可用，但 Toast 始终走气泡回退；这与“不做
  AUMID 注册”的现状一致，不影响同步与退出码。

尚未验证：

- 有独立蜂鸣器硬件的 `feedback.sound.mode: buzzer`（本机 `winsound.Beep` 可听，
  但未单独确认硬件蜂鸣器路径）；
- 已注册 AUMID 的 NAS PhotoSync Toast（本机未注册，走气泡回退）。

---

## 8. 实施记录（历史过程记录，非当前实现依据）

- [x] 新增 `platforms/session.py` 与单测；
- [x] 新增 `platforms/sound.py`（WAV 合成 + 播放链）与单测；
- [x] 新增 `platforms/notify.py` 与单测；
- [x] 新增 `platforms/feedback.py`，删除 `platforms/audio.py`；
- [x] 修改 `app/config.py`：新配置段、dataclass、校验；
- [x] 修改 `app/runtime.py`、`app/runner.py`、`sync/pipeline.py`；
- [x] 修改包内服务模板（源码脚本共用同一模板）注入会话环境；
- [x] 增加同步开始与自动卸载通知，支持独立开关；
- [x] 增加 Windows PowerShell Toast 与气泡通知回退；
- [x] 2026-12-11 增加 AUMID 注册检测，修复 Toast 静默失败不回退的问题；
- [x] 2026-12-11 完成 Windows 声音、通知、超时/预检通知实机回归；
- [x] 增加 `watch` 预检失败与等待超时通知；
- [x] 更新 `README.md` 配置示例与 FAQ；
- [x] 更新 `docs/dev/development.md`、`docs/dev/design/watch-mode-design.md` 平台表；
- [x] 完成第 7.2 节 Linux 桌面与 udev 登录态实机验证；
- [x] 验证“开始同步 / 同步结果 / 自动卸载”三条通知与成功音；
- [x] 记录未登录桌面时的自动挂载限制与良性退出行为。

---

## 9. 迁移说明

当前规则以 v2 配置迁移为准（完整映射见
[`../../user/configuration.md`](../../user/configuration.md) 第 3.1 节）：

- 历史 `audio.use_pc_speaker` / `audio.success_pattern` / `audio.failure_pattern`
  已删除，不再读取；
- v1 顶层 `sound.*` / `notifications.*` 会在内存中迁移到
  `feedback.sound.*` / `feedback.notifications.*`；
- 当前文档与配置示例统一使用 `feedback` 分组；
- 旧配置写回时使用 `nasphotosync config migrate`（默认写回；`--write` 为显式写法）。

---

## 10. 待决问题与后续扩展

- `feedback.notifications.timeout_sec` 在 Linux 与 Windows 上都只能近似控制停留时间；
- Windows Toast 在未注册 AUMID 时会被系统静默丢弃（`Show()` 仍成功），
  因此发送前检查注册状态并回退气泡；回退气泡在系统中显示为
  “Windows PowerShell 5.1”（PS7 下为“PowerShell”），不带 NAS PhotoSync 图标；
- 不做 AUMID 注册（需要创建带 `System.AppUserModel.ID` 的开始菜单快捷方式，
  见 1.4 非目标）；通知标题本身已带 “NAS PhotoSync：” 前缀，足以识别来源；
- 是否增加 `nasphotosync feedback-test` 诊断命令，用于现场确认声音/通知是否
  可用；
- 远距离/无头场景通过独立的 `hooks.commands` 外部命令钩子接入 ntfy、Webhook
  等推送，见 [`command-hooks-design.md`](command-hooks-design.md)；不内置服务
  适配器，也不与桌面通知开关共用配置。
