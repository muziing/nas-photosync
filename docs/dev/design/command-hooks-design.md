# 外部命令钩子设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-22
> 读者：维护者、贡献者、需要通过脚本接入通知或相册扫描的开发者
>
> 相关文档：
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段）、
> [`../../user/notifications.md`](../../user/notifications.md)（声音与通知、无头推送示例）、
> [`project-positioning.md`](project-positioning.md)（相册集成边界）、
> [`audio-notification-design.md`](audio-notification-design.md)（桌面反馈）、
> [`../roadmap.md`](../roadmap.md)（路线图）

---

## 1. 目标与背景

NAS PhotoSync 需要一个统一的外部命令机制，同时覆盖两类需求：无头通知（无桌面会话时把同步结果推送到手机、聊天工具或监控系统）和同步后集成（同步结束后触发相册扫描、外部脚本或其他自动化）。此前草案中分别出现过通知命令与 post-sync 命令两个字段，但二者只是默认事件不同，执行语义一致。本设计统一为顶层 `hooks.commands` 列表，不内置任何第三方服务适配器。

非目标：不内置 ntfy、Home Assistant、Discord、Webhook 适配；不做消息模板、重试队列、持久化任务队列；不向脚本传递逐文件路径、文件名或 GPS；不做异步后台执行。相册应用集成边界见 [`project-positioning.md`](project-positioning.md)：本工具只把原始文件上传到 NAS 目录，相册通过 external library/index 发现文件，需要自动触发扫描时用钩子，而不是内置相册 API 适配。

---

## 2. 配置模型边界

完整字段、默认值、示例和非法值处理以 [`../../user/configuration.md`](../../user/configuration.md) 为准。设计需要记住的规则：

- `hooks.commands` 是列表，默认空列表表示关闭。
- 每条命令包含命令本身、订阅事件列表和可选超时；命令推荐 argv 列表，字符串命令使用 shell 风格拆分但默认不经过 shell。
- 不需要管道/重定向时优先使用 argv 列表，Windows 尤其推荐列表；第一版不支持 shell 展开、通配符与命令替换，复杂逻辑写包装脚本。
- 任意字段非法的条目整条禁用并记录 WARNING；非法事件不会回退成默认事件，避免命令在用户未预期的事件上运行。
- 所有条目按配置顺序串行执行，每条独立超时。

---

## 3. 事件模型

### 3.1 同步结果事件

| event | 触发条件 |
|---|---|
| `success` | 同步完成，`uploaded > 0` 且没有失败 |
| `no_photos` | 空卡或没有新照片，`uploaded == 0` 且没有失败 |
| `partial` | 部分成功：`uploaded > 0` 且存在失败 |
| `failure` | 非良性失败且没有上传成功内容 |
| `dry_run` | `sync --dry-run` / `watch --dry-run` 运行结束；`preview` 不触发任何钩子 |

判定顺序：

1. `result.benign == true`：不触发任何事件。
2. `dry_run == true`：事件固定为 `dry_run`，无论内部状态如何。
3. `SUCCESS` / `NO_PHOTOS` 且 `uploaded > 0`：`success`。
4. `SUCCESS` / `NO_PHOTOS` 且 `uploaded == 0`：`no_photos`。
5. 其他状态且 `uploaded > 0`：`partial`。
6. 其他：`failure`。

补充约束：普通 U 盘等良性跳过不触发任何钩子；操作锁冲突不触发钩子；`dry_run` 不会被订阅 success/failure/partial 的命令收到，必须显式订阅；`started`、`ejected` 不会因 dry-run 或良性跳过触发，规则见第 3.2 节。

### 3.2 生命周期事件

| event | 触发条件 | 不触发条件 |
|---|---|---|
| `started` | 已识别到相机卡并取得同步执行权后、开始扫描/同步之前；空卡、`sync --udev`、`watch` 与 `watch --loop` 同样触发 | dry-run、非相机卡、挂载点未找到、普通 U 盘良性跳过、操作锁冲突、watch 配置/预检/等待控制流失败 |
| `ejected` | 程序实际成功自动卸载相机卡之后（`SyncResult.ejected` 为真） | `source.eject: never` / `--no-eject`、dry-run、卸载失败、Windows（不自动卸载）、无头 `--automount` 在服务退出后的清理 |

- 每次同步最多触发一次 `started`、最多一次 `ejected`。
- 订阅者观察到的顺序固定为：`started` → 同步结果事件（`success` / `partial` / `failure` / `no_photos`）→ `ejected`（仅实际卸载成功时）；dry-run 只触发 `dry_run`，订阅 `started` / `ejected` 的命令不会收到。
- `preview`、维护/诊断命令、普通 U 盘良性跳过、操作锁冲突不触发任何生命周期事件。
- 空相机卡识别后也会触发 `started`，随后得到 `no_photos` 结果事件；若卸载成功再触发 `ejected`。

### 3.3 watch 控制流事件

`watch` / `watch --loop` 的配置错误、预检失败、等待超时归入 `failure`，使用 `status` 区分：

| 场景 | event | status | exit_code |
|---|---|---|---:|
| watch 配置或参数无效 | failure | watch_config_error | 2 |
| 环境预检失败 | failure | watch_preflight_failed | 2 |
| 等待超时 | failure | watch_timeout | 3 |

配置加载本身失败时无法读取 hooks 配置，因此不会触发钩子。外部钩子与桌面通知配置独立，关闭桌面通知不会关闭钩子。

---

## 4. 输入载荷契约

### 4.1 stdin JSON

匹配事件时始终向命令 stdin 写入一个 UTF-8 JSON 对象（以 LF 换行结尾，Windows 下也不转换为 CRLF），使用 ASCII 安全序列化（`ensure_ascii=True`，非 ASCII 字段以 `\uXXXX` 转义），保证 Windows PowerShell 5.1 等按 OEM 代码页读取管道的宿主也能用标准 JSON 解析器正确还原中文；脚本必须使用 `ConvertFrom-Json` / `json.load` 解析，不得手工切片。stdout/stderr 按 UTF-8 解码并以替换字符容错，hook 脚本输出诊断建议使用 UTF-8。字段契约：

| 字段 | 说明 |
|---|---|
| `event` | 事件名 |
| `status` | 同步结果使用 `SyncStatus.value`；watch 控制流使用 watch_config_error / watch_preflight_failed / watch_timeout；生命周期事件使用 `started` / `ejected` |
| `exit_code` | 进程退出码 |
| `dry_run` / `benign` | 布尔标志 |
| `uploaded` / `failed` / `verified` / `size_only` | 计数 |
| `verification_mode` | 本次校验模式 |
| `mount_point` / `device` | 可能为 null |
| `detail` | 英文技术细节，可能为空 |
| `host_id` | 账本主机标识 |
| `version` | 项目版本 |
| `time` | UTC 事件时间 |

生命周期事件（`started` / `ejected`）沿用上述完整字段集合，不另造第二套 schema：`event` 与 `status` 同为 `started` 或 `ejected`，`exit_code` 为 0，`dry_run` / `benign` 为 false，`uploaded` / `failed` / `verified` / `size_only` 为 0，`verification_mode` 为 `off`，`detail` 为空字符串，`mount_point` 为实际挂载点，`device` 在请求显式提供设备名时填该设备名、否则为 null，`host_id` 仍来自账本主机标识解析且只在配置了有效钩子时解析/生成。环境变量由同一字段集合自动生成。

事件名与 JSON key 是稳定契约，永不翻译，后续只追加。不包含逐文件路径、文件名、GPS、完整异常堆栈。

### 4.2 环境变量

同时提供带前缀的环境变量：事件、状态、退出码、dry-run、benign、uploaded、failed、挂载点、主机 ID、版本。命令继承进程原有环境变量；布尔值为小写字符串，数值为十进制字符串；无挂载点时挂载点环境变量为空字符串。

---

## 5. 执行语义

- `sync` / 无子命令 / `sync --udev` 在得到同步结果后触发一次结果事件；实际卸载成功时再触发 `ejected`。
- `watch` / `watch --loop` 的同步结果仍由 runner 触发，生命周期事件与 `sync` 相同；控制流失败由 watch 流程触发。
- `started` 在已识别相机卡、取得同步执行锁后、扫描前同步触发；命令仍在同步操作锁内串行执行，最坏耗时为匹配命令超时之和，会推迟扫描开始。订阅 `started` 的命令建议使用较短的 `timeout_sec` 或快速脚本。
- 结果事件先于 `ejected`；结果钩子异常、超时或非零退出不影响后续 `ejected` 触发，也不影响同步结果、退出码、账本写入或卸载。
- `status`、`audit`、`reconcile`、`ledger`、`verify-card`、`preview` 等维护/诊断命令不触发。
- 命令使用子进程同步执行，不经过 shell。
- 匹配事件的命令按配置顺序串行执行，执行期间仍持有同步操作锁。
- 每条命令独立超时；多条命令最坏延迟为超时之和。
- 超时、非零退出码、命令不存在、权限错误或意外异常只记录 WARNING，不影响同步结果、退出码或账本写入。
- stdout/stderr 始终被捕获，不继承主进程 stdout，保证机器输出纯净。
- 日志只记录钩子序号、事件、退出码/超时/启动失败与截断的调试输出，不记录完整命令行参数和完整 JSON 载荷，避免 token / URL 泄露。
- 第一版使用子进程超时终止直接子进程，文档说明后代进程可能残留的风险。

---

## 6. 架构落点

```text
platforms/command.py       # 无 shell 子进程执行器、stdin 文本、环境变量、超时、捕获输出
        ↑
app/hooks.py               # 事件分类、载荷构造、调度器、配置构建；emit_started / emit_ejected
        ↑
sync/pipeline.py           # 定义 LifecycleEventSink 协议，扫描前触发 started，卸载后标记 ejected
app/runtime.py             # build_sync_deps 解析 host_id 后注入 lifecycle_hooks 调度器
app/runner.py              # 同步结果事件，随后按 result.ejected 触发 ejected
app/watch.py               # watch 控制流事件与公共通知封装
app/watch_loop.py          # watch --loop 控制流事件
```

`platforms/command.py` 只依赖标准库；`sync/` 不能导入 `app/`，因此 `sync/pipeline.py` 只依赖最小 `LifecycleEventSink` 协议（仅 `emit_started`）与 `SyncDeps.lifecycle_hooks` 可选注入，不直接导入 `app/hooks.py`。`app/runtime.py::build_sync_deps` 使用已解析的 `host_id` 构建调度器并注入；`app/hooks.py` 的 `HookDispatcher` 提供 `emit_started` / `emit_ejected`，并导出 `emit_ejected_hooks` 辅助函数；`app/runner.py` 在结果事件之后根据内部字段 `SyncResult.ejected`（不加入 `sync --json`）通过独立调度器触发 `ejected`。`started` 钩子异常由 pipeline 捕获，结果与 `ejected` 钩子异常由 runner 分别捕获，均只记录 WARNING。桌面反馈与外部命令钩子互相独立；`doctor` 检查钩子配置是否有效、命令是否可在 PATH 中找到，只告警不执行。

---

## 7. 失败处理与安全边界

| 失败点 | 行为 |
|---|---|
| 配置条目非法 | 禁用该条并记录 WARNING |
| 命令不存在/权限错误 | 记录 WARNING，不影响同步 |
| 命令非零退出 | 记录 WARNING，不影响同步 |
| 命令超时 | 记录 WARNING，不影响同步 |
| stderr 输出 | 仅 DEBUG 记录并截断 |
| 钩子调度异常 | 外层捕获并记录 WARNING，不影响结果 |

安全边界：不把 token 放进命令行参数，使用包装脚本读取环境变量或权限受限的配置文件；日志与机器输出不输出完整命令参数、完整载荷或外部命令 stdout；不传逐文件路径、文件名、GPS；通知内容由用户脚本自行裁剪。完整的 ntfy 包装脚本、配置示例与安全说明统一维护在 [`../../user/notifications.md`](../../user/notifications.md)，设计文档不保留第二份脚本，避免示例漂移。

---

## 8. 测试与后续扩展

自动化测试覆盖无 shell 执行、stdin/env 传递、非零退出、超时与 OSError、事件分类、载荷、顺序执行、失败日志、watch 失败事件、`started` / `ejected` 生命周期事件触发矩阵与结果事件后的顺序、配置默认值与非法条目禁用、doctor 钩子检查、runner/watch 异常隔离；测试入口见 [`../development.md`](../development.md)，本文不维护测试文件清单。

生命周期事件 `started` / `ejected` 已实现，事件顺序、dry-run/良性跳过/锁冲突排除与锁延迟约束见第 3、5 节。后续是否增加更多控制流事件或异步执行形态，需要先评估锁持有时间、失败隔离与日志安全；当前保持同步串行、失败不影响主结果。
