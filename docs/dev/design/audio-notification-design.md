# NAS PhotoSync 声音与桌面通知设计

> 文档类型：功能设计
> 状态：当前
> 最后更新：2026-12-22
> 适用平台：Linux 桌面、无头 Linux、Windows（声音与 watch 通知）
> 读者：维护者、贡献者、需要理解反馈降级链与失败隔离的开发者
>
> 相关文档：
> [`watch-mode-design.md`](watch-mode-design.md)（`watch` 生命周期）、
> [`card-detection-design.md`](card-detection-design.md)（相机卡识别与 udev）、
> [`command-hooks-design.md`](command-hooks-design.md)（外部命令钩子）、
> [`../../user/notifications.md`](../../user/notifications.md)（用户可见声音/通知行为）、
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段与默认值）

---

## 1. 背景与问题

改造前的提示音链路面向无头 Ubuntu 服务器：主板蜂鸣器不依赖音频会话，机器没有声卡或用户未登录也能发声。但桌面端和普通无头机器都可能失败：开发机实测中蜂鸣器模块被黑名单、`/dev/console` 普通用户不可写、`beep` 未安装、没有 PC Speaker 设备；udev 服务虽然以运行用户执行，但缺少桌面会话环境变量，通知与桌面音频连不上会话。失败分支只写 debug，用户看到的是“静默完成”，日志里没有明显告警。

设计目标：桌面端默认能听到成功/失败提示，并能看到文字结果；无桌面、无音频会话、通知守护缺失时自动降级，不改变同步结果与退出码；保留主板蜂鸣器作为最后回退，服务无头服务器与静音桌面；配置字段面向用户语义，而不是实现细节。

非目标：不做托盘图标、常驻 GUI、开机自启；不做 Windows Toast 的 AUMID 注册与自定义应用图标，使用系统默认样式，不可用时回退气泡通知；不做 TTS 语音播报；不修改系统蜂鸣器黑名单、`/dev/console` 权限等系统级配置；不引入新的 Python 运行时依赖。

---

## 2. 方案选择

| 方案 | 可行性 | 结论 |
|---|---|---|
| 修 Ubuntu 蜂鸣器配置 | 低：需要解除黑名单、安装 beep、放开 /dev/console，且大量机器无蜂鸣器 | 只作为回退保留，不作为主方案 |
| 桌面音频播放 | 高：常见桌面音频工具可用，声音即时 | 采用 |
| 桌面系统通知 | 高：freedesktop 标准通知可带文字与原因 | 采用 |
| 终端响铃 | 低：常见终端默认关闭响铃，systemd 下无 TTY | 仅保留为潜在回退，不单独实施 |
| wall 广播 | 会污染所有登录终端 | 不采用 |
| zenity 对话框 | 模态阻塞，无人值守会卡住流程 | 不采用 |
| ntfy / Webhook / 邮件 | 引入网络依赖与隐私配置 | 由独立外部命令钩子接入，不内置适配 |

最终采用分层反馈：结果通知（文本）走桌面通知；即时声音走桌面音频优先、蜂鸣器兜底。声音和通知是独立开关：可以静音但保留通知，也可以关闭通知但保留声音。

---

## 3. 配置模型边界

当前配置位于 `feedback.sound` 与 `feedback.notifications`。完整字段、默认值、取值、校验回退和用户示例以 [`../../user/configuration.md`](../../user/configuration.md) 为准；用户可见通知文案、触发结果和开关行为以 [`../../user/notifications.md`](../../user/notifications.md) 为准。设计需要记住的语义：

- `feedback.sound.mode`：`auto` 桌面优先、蜂鸣器兜底；`desktop` 只用桌面音频；`buzzer` 只用蜂鸣器；`off` 完全静音。同一事件不会同时响两次。
- `feedback.sound.volume` 只影响桌面音频：合成 WAV 时按振幅缩放，不依赖播放器音量参数；蜂鸣器无音量概念，忽略该字段。
- 音调模式支持上升、下降、双短音和静音；成功/失败可分别静音，不需要额外 enabled 开关。
- `feedback.notifications.mode`：`auto` 探测到桌面会话与通知工具才发送（Windows 直接尝试 PowerShell，不可用时降级）；`always` 强制尝试，失败只记日志；`off` 不发送。
- 通知开关包括开始同步、无新照片、自动卸载、正文显示挂载点；停留时间属于近似值。良性跳过（普通 U 盘等）永远不通知，不做成配置项，避免误配后每次插入 U 盘都弹窗。
- 历史 `audio` 段已删除；v1 顶层 `sound` / `notifications` 会在内存中迁移到 `feedback.*`，写回使用 `config migrate`。迁移映射见用户配置文档。

---

## 4. 架构与模块

反馈模块位于 `platforms/`，只依赖 `core/`，不导入 `app/`、`sync/`：

```text
core/results.py: SyncResult
core/feedback.py: FeedbackTestResult / FeedbackChannelResult / 状态枚举
        ↑
platforms/
  ├─ session.py    # 桌面会话探测
  ├─ sound.py      # WAV 合成、播放命令链、蜂鸣器回退、探测/结果化测试
  ├─ notify.py     # 桌面通知后端、探测/结果化测试
  └─ feedback.py   # 组合门面：声音与通知、诊断编排
        ↑
sync/pipeline.py   # 即时声音
app/runner.py      # 结果通知
app/watch*.py      # watch 控制流通知
app/services.py    # feedback_test 服务门面
cli/commands/feedback.py  # feedback-test 命令
```

组合门面负责声音与通知的统一入口：成功/失败声音由流水线调用；开始同步通知在识别到相机卡后、扫描前调用；结果通知由 runner 在流水线结束后调用一次；卸载通知在程序实际卸载成功后调用。通知不在流水线的十几个失败分支里重复发送。装配由 `app/runtime.py` 完成，桌面会话只探测一次；watch 控制流通知通过注入点保持可测试。显式诊断命令 `feedback-test` 复用同一套后端构建与降级链，但通过结果化的探测/测试方法返回结构化状态，不改变同步路径上的吞异常行为。

### 4.1 会话探测

会话探测优先使用进程环境中的 D-Bus 会话地址与 XDG 运行目录；`unix:path=...` 指向的套接字必须实际存在，udev 注入的路径在用户注销后可能失效，此时忽略环境变量，避免误判为有桌面会话。缺失时检查 `/run/user/<uid>/bus` 是否存在；存在则构造对应环境变量。不依赖 `DISPLAY`（Wayland 下没有）。结果在进程内只探测一次。这是 udev 服务虽有运行用户但缺少会话环境变量时仍能通知/播放的关键；用户未登录、运行目录不存在时仍会降级。

### 4.2 声音后端

用标准库合成 WAV：固定采样率/位深/单声道，每个音调短淡入淡出避免爆音，按音量缩放振幅，缓存到用户缓存目录，文件名带参数哈希，使用临时文件 + 原子替换。播放命令链：Linux 桌面音频工具优先，蜂鸣器命令/控制台回退；Windows 使用系统蜂鸣 API。蜂鸣器后端只在允许时使用，`desktop` 模式不使用。播放同步等待，因为 udev 服务是一次性任务，主进程退出后 systemd 会回收 cgroup 内残留进程，异步播放可能被截断；单次提示音总时长不足 1 秒，同步播放代价可接受。所有异常只记录日志，绝不影响同步主流程或退出码。

### 4.3 通知后端

Linux 首选标准通知命令，缺失时回退 D-Bus 通知接口；命令参数使用选项终止符，避免标题/正文以 `-` 开头被当作选项。音频播放器参数同样使用选项终止符并传入绝对路径。Windows 不需要 Linux D-Bus 会话：直接使用 PowerShell WinRT Toast；失败时回退 WinForms 气泡通知。优先 Windows PowerShell 5.1，其次 PowerShell 7；PowerShell 7 的 WinRT 类型加载可能失败，Toast 会回退气泡，但开始菜单应用枚举与 WinForms 可用，退出码不受影响。Toast 通过编码命令传递，标题/正文以 UTF-8 Base64 嵌入，避免引号与多行文本破坏 PowerShell 语法。

Windows 11 对未注册 AUMID 的 Toast 会静默丢弃：调用成功但横幅和通知中心都不出现。因此发送前先确认应用是否出现在开始菜单应用列表，未注册时以非零退出触发气泡回退。判定通知是否可见时，以屏幕/通知中心实际显示为准，不能只看退出码。不发送 sound hint，避免通知守护再播放一次声音造成双重提示。标题/正文截断，避免超长；不写入 GPS、完整照片路径等敏感信息。通知命令把消息交给系统通知中心后退出，不受一次性服务回收影响。

Windows 通知的编码与文本清洗：PowerShell 脚本通过 `-EncodedCommand`（UTF-16LE + base64）传递，不经过命令行代码页；Toast XML 与气泡标题/正文分别以 UTF-8 base64 嵌入，由 PowerShell 用 `[Text.Encoding]::UTF8.GetString` 还原，避免控制台代码页与引号/多行文本破坏脚本。发送前 `_sanitize_text()` 统一处理标题/正文：把孤立代理项替换为 U+FFFD、移除 XML 1.0 非法 C0 控制符（保留 `\t`、`\n`、`\r`）与 DEL/C1 控制符、把 U+2028/U+2029 转为换行；`_xml_text()` 转义 XML 特殊字符并把 `\r`/`\n`/`\t` 写成数值实体，确保 Toast XML 可被严格解析。最终 base64 编码仍使用 `errors="replace"` 作为兜底。

### 4.4 反馈诊断命令

`nasphotosync feedback-test [--sound] [--notification] [--check-only] [--json]` 是显式本地诊断命令，只由用户手动运行，不接入 udev/watch/同步自动流程。它不访问 NAS、不读写账本、不扫描卡片、不获取操作锁、不触发外部钩子；默认测试声音与桌面通知两个通道，指定 `--sound` 或 `--notification` 时只测试选中通道。

为避免污染同步反馈“异常只记日志、不外抛”的约束，核心结果模型放在 `core/feedback.py`：

- 通道状态固定为 `ok` / `disabled` / `unavailable` / `failed` / `not_tested`；
- `FeedbackChannelResult` 记录通道名（`sound` / `notifications`）、`selected`、配置 `mode`、`status`、实际 `backend`（如 `desktop:pw-play`、`buzzer:beep`、`buzzer:console`、`windows:winsound`、`notify-send`、`gdbus`、`windows-toast`、`windows-balloon`）与英文 `detail`；
- `FeedbackTestResult` 组合两个通道、`check_only` 与顶层 `status` / `exit_code`；错误时通道保持固定结构，`status: "error"`、`exit_code: 2`。

`platforms/sound.py` 与 `platforms/notify.py` 新增结果化的 `probe()` / `test_pattern()` / `test_notification()` 路径，并复用各自现有播放器链、蜂鸣器/控制台回退与 Linux `notify-send`→`gdbus`、Windows Toast→气泡回退逻辑；现有 `play()` / `notify()` 保持同步行为不变，仍只记录日志、不影响同步结果与退出码。`--check-only` 只检查配置、桌面会话与命令/设备存在性，不播放、不发送、不生成 WAV 缓存；探测成功只表示后端看起来可用，不等于用户一定听到或看到提示。Windows 下 `--check-only` 只确认 PowerShell 可用，Toast 仍需要已注册 AUMID，实际测试可能回退到气泡通知，因此探测结果的 `detail` 会明确提示这一降级可能。

退出码：`0` 表示没有选中的通道处于 `unavailable`/`failed`（允许 `ok`、`disabled`、`not_tested`）；`1` 表示至少一个选中通道为 `unavailable`/`failed`；`2` 表示参数错误、配置加载/校验失败或命令级错误。`--json` 使用固定 schema（`schema_version`、`status`、`exit_code`、`check_only`、`channels`），未选中的通道仍输出且为 `selected: false`、`status: "not_tested"`；字段名、状态值与后端标识永不翻译，错误也输出固定结构 JSON 且 stdout 保持纯净。

---

## 5. 运行时行为边界

声音选择：桌面会话可用且播放成功时，`auto`/`desktop` 使用桌面音频；桌面音频不可用或播放失败时，`auto` 回退蜂鸣器；`buzzer` 只用蜂鸣器；`off` 或音调模式为 none 时静音。无桌面会话时 `auto` 尝试蜂鸣器。

通知触发：开始同步、上传成功、无新照片/空卡、失败、自动卸载、在线 dry-run 完成、watch 预检失败/等待超时。具体标题、正文、紧急度、开关矩阵和用户可见文案以 [`../../user/notifications.md`](../../user/notifications.md) 为准。设计约束：

- 良性跳过永远不通知。
- `sync --dry-run` / `watch --dry-run` 归入成功类通知，标题带 dry-run 前缀；`preview` 是独立本地只读诊断命令，不调用反馈，不播放声音、不发送桌面通知、不触发外部钩子。
- 自动卸载通知只在程序按 `source.eject` 实际卸载成功后发送；`never`、dry-run、卸载失败或 automount 服务侧清理时不发。
- watch 控制流通知不新增配置开关，由通知模式统一控制；Ctrl+C 不发送通知。

### 5.1 udev 服务环境

触发服务模板不注入 XDG 运行目录与 D-Bus 会话地址：systemd 系统级 unit 的 `%U` 表示服务管理器 UID（root 0），并不代表 `User=` 的运行用户。应用在会话探测中按当前进程 UID 查找 `/run/user/<uid>/bus`；用户已登录或启用 linger 时可发现会话，声音可能继续播放，但通知守护仍可能缺失，这类环境应按实际日志判断。用户未登录且未启用 linger 时会话探测返回无会话，auto 自动降级。SSH 控制目录在缺少 `XDG_RUNTIME_DIR` 时回退到按 UID 隔离的 0700 临时目录，不再产生 `/run/user/0` 权限告警。用户已登录时 udev 服务也能播放桌面声音并发送通知。同步播放避免一次性服务退出后声音被截断。

桌面端还有一个与声音无关的挂载限制：默认 udev 服务只能同步已经被系统挂载的卡；登录界面不会自动挂载可移动介质，用户未登录时插卡，等待挂载点超时后服务按良性跳过退出。因此桌面端要正常使用 udev 模式，必须在用户登录后插卡，或让卡在注销前已经挂载；无头服务器通过系统级挂载方式，或使用 `--automount` 由服务在同步前只读挂载，不受登录状态限制。automount 的卸载在进程退出后由服务完成，不发送卸载通知。

---

## 6. 失败与降级

| 失败点 | 行为 |
|---|---|
| 无桌面会话 | 跳过桌面后端；auto 继续尝试蜂鸣器 |
| 音频命令缺失 | 按链回退；auto 最终回退蜂鸣器 |
| 音频播放超时/非零退出 | 记录 WARNING（同一后端只记一次），尝试下一后端 |
| 通知命令缺失 | 尝试 D-Bus 回退；都不可用则静默跳过并记日志 |
| Windows PowerShell 缺失 | 跳过通知并记录警告 |
| Windows Toast 失败 | 回退气泡通知；仍失败则记录警告 |
| 通知守护拒绝 | 记录日志，不影响退出码 |
| WAV 生成失败 | 记录 WARNING，回退蜂鸣器 |
| 所有后端失败 | 只影响提示，不影响同步结果与退出码 |

约束：反馈公开方法不得抛出异常；同一进程内重复失败只记录一次，避免日志刷屏；同步主流程不得因提示操作长时间阻塞；通知与声音的失败不改变同步结果和退出码。Linux 通知与 Windows Toast 有短超时，气泡通知异步启动。

---

## 7. 测试与验收入口

自动化测试覆盖会话探测、WAV 合成/缓存/命令链/超时回退、通知命令与 D-Bus 回退、Windows Toast/气泡回退与 AUMID 检测、文本截断、模式选择、通知抑制、异常不外抛、watch 控制流通知、配置关闭声音/通知，以及 `feedback-test` 的探测/结果化分支、check-only 无副作用、退出码、固定 JSON schema 与错误处理；测试中不依赖真实声卡、通知守护或蜂鸣器，使用替身替换命令查找、子进程与会话探测。测试入口见 [`../development.md`](../development.md)，本文不维护测试文件清单或手工验收矩阵。

Linux 桌面与 udev 登录态、Windows 声音与通知已完成实机验证；Windows 回归结果与 BLOCKED 项见 [`../test-plans/windows-test-plan.md`](../test-plans/windows-test-plan.md)。尚未验证的专用蜂鸣器硬件、已注册 AUMID 的 Toast 等缺口见 [`../roadmap.md`](../roadmap.md)。

---

## 8. 待决问题与后续扩展

- 通知停留时间在 Linux 与 Windows 上都只能近似控制。
- Windows Toast 在未注册 AUMID 时会被系统静默丢弃，因此发送前检查注册状态并回退气泡；回退气泡在系统中显示为 PowerShell 名称，不带 NAS PhotoSync 图标。不做 AUMID 注册（需要创建带应用 ID 的开始菜单快捷方式）；通知标题本身已带项目前缀，足以识别来源。
- 已实现本地反馈诊断命令 `nasphotosync feedback-test`（状态模型、退出码、JSON schema 与 `--check-only` 语义见第 4.4 节，用户用法见 [`../../user/commands.md`](../../user/commands.md) 与 [`../../user/notifications.md`](../../user/notifications.md)）。诊断结果只表示测试已交给所选后端或后端可用，不能保证用户实际看到/听到提示，尤其是 Windows Toast/通知中心；现场排查仍需以屏幕/听感与日志为准。后续如扩展更多通道或审计后端，应保持 JSON 字段只追加、状态值稳定不翻译。
- 远距离/无头场景通过独立的 `hooks.commands` 外部命令钩子接入推送服务，见 [`command-hooks-design.md`](command-hooks-design.md)；不内置服务适配器，也不与桌面通知开关共用配置。
