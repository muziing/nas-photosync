# 外部命令钩子设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-18
> 读者：维护者、贡献者、需要通过脚本接入通知或相册扫描的用户
>
> 相关文档：
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段）、
> [`../../user/notifications.md`](../../user/notifications.md)（声音与通知）、
> [`library-integration.md`](library-integration.md)（相册集成策略）、
> [`audio-notification-design.md`](audio-notification-design.md)（桌面反馈）、
> [`../roadmap.md`](../roadmap.md)（路线图）

---

## 1. 目标与背景

NAS PhotoSync 需要一个统一的外部命令机制，同时覆盖两类需求：

- **无头通知**：无桌面会话时把同步结果推送到手机、聊天工具或监控系统；
- **同步后集成**：同步结束后触发相册扫描、外部脚本或其他自动化。

此前设计草案中分别出现过 `feedback.notifications.command` 与
`hooks.post_sync_command` 两个字段，但二者只是默认事件不同，执行语义一致。
本设计统一为顶层 `hooks.commands` 列表，不内置任何第三方服务适配器。

非目标：

- 不内置 ntfy、Home Assistant、Discord、Webhook 适配；
- 不做消息模板、重试队列、持久化任务队列；
- 不向脚本传递逐文件路径、文件名或 GPS；
- 第一版不提供 `started`、`ejected` 事件；
- 不做异步后台执行。

---

## 2. 配置模型

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10

    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

| 字段 | 类型 | 必需 | 默认值 | 说明 |
|---|---|---:|---|---|
| `command` | string 或 string[] | 是 | 无 | 要执行的命令；推荐 argv 列表 |
| `events` | string[] | 是 | 无 | 订阅的事件；非空且只能使用受支持事件名 |
| `timeout_sec` | number | 否 | `10` | 单次执行超时秒数；必须是有限正数 |

规则：

- 字符串命令使用 `shlex.split` 拆分，默认不经过 shell；
- 不需要管道/重定向时优先使用 argv 列表，Windows 尤其推荐列表；
- 第一版不支持 shell 展开、通配符与命令替换；复杂逻辑写包装脚本；
- 任意字段非法的条目会**整条禁用并记录 WARNING**；非法 `events` 不会
  回退成默认事件，避免命令在用户未预期的事件上运行；
- `hooks.commands: []` 为默认值，表示关闭；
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

1. `result.benign == true`：不触发任何事件；
2. `dry_run == true`：事件固定为 `dry_run`，无论内部状态如何；
3. `SUCCESS` / `NO_PHOTOS` 且 `uploaded > 0`：`success`；
4. `SUCCESS` / `NO_PHOTOS` 且 `uploaded == 0`：`no_photos`；
5. 其他状态且 `uploaded > 0`：`partial`；
6. 其他：`failure`。

补充约束：

- 普通 U 盘等良性跳过不触发任何钩子；
- 操作锁冲突不触发钩子；
- `dry_run` 不会被订阅 `success`/`failure`/`partial` 的命令收到，必须显式
  订阅 `dry_run`；
- `started`、`ejected` 为未来保留名称，当前配置中出现视为未知事件。

### 3.2 watch 控制流事件

`watch` / `watch --loop` 的配置错误、预检失败、等待超时归入 `failure`，
使用 `status` 区分：

| 场景 | event | status | exit_code |
|---|---|---|---:|
| watch 配置或参数无效 | `failure` | `watch_config_error` | 2 |
| 环境预检失败 | `failure` | `watch_preflight_failed` | 2 |
| 等待超时 | `failure` | `watch_timeout` | 3 |

配置加载本身失败时无法读取 hooks 配置，因此不会触发钩子。外部钩子与桌面
通知配置独立，`feedback.notifications.mode: "off"` 不会关闭钩子。

---

## 4. 输入载荷

### 4.1 stdin JSON

匹配事件时始终向命令 stdin 写入一个 UTF-8 JSON 对象（以换行结尾）：

```json
{
  "event": "partial",
  "status": "upload_failed",
  "exit_code": 1,
  "dry_run": false,
  "benign": false,
  "uploaded": 2,
  "failed": 1,
  "verified": 2,
  "size_only": 0,
  "verification_mode": "size",
  "mount_point": "/run/media/user/CARD",
  "device": null,
  "detail": "1 source file(s) changed during sync",
  "host_id": "host-a1b2c3d4",
  "version": "0.7.0",
  "time": "2026-12-15T12:00:00Z"
}
```

字段约定：

- 同步结果的 `status` 使用 `SyncStatus.value`；watch 控制流使用
  `watch_config_error` / `watch_preflight_failed` / `watch_timeout`；
- `mount_point`、`device` 可能为 `null`；
- 不包含逐文件路径、文件名、GPS、完整异常堆栈；
- `detail` 为英文技术细节，可能为空；
- 事件名与 JSON key 是稳定契约，永不翻译，后续只追加；
- `host_id` 使用现有账本主机标识，`version` 使用 `core.version.__version__`。

### 4.2 环境变量

同时提供带前缀的环境变量：

```text
NASPHOTOSYNC_EVENT
NASPHOTOSYNC_STATUS
NASPHOTOSYNC_EXIT_CODE
NASPHOTOSYNC_DRY_RUN        # true / false
NASPHOTOSYNC_BENIGN         # true / false
NASPHOTOSYNC_UPLOADED
NASPHOTOSYNC_FAILED
NASPHOTOSYNC_MOUNT_POINT    # 无挂载点时为空字符串
NASPHOTOSYNC_HOST_ID
NASPHOTOSYNC_VERSION
```

命令继承进程原有环境变量；布尔值为小写字符串，数值为十进制字符串。

---

## 5. 执行语义

- `sync` / `nasphotosync` 无子命令 / `sync --udev` 在得到 `SyncResult` 后触发
  一次事件；
- `watch` / `watch --loop` 的同步结果仍由 `runner.run()` 触发；控制流失败由
  watch 流程触发；
- `status`、`audit`、`reconcile`、`ledger`、`verify-card`、`preview` 等维护/诊断
  命令不触发；
- 命令使用 `subprocess.run` 同步执行，不经过 shell；
- 匹配事件的命令按配置顺序串行执行，执行期间仍持有同步操作锁；
- 每条命令独立超时，默认 10 秒；多条命令最坏延迟为超时之和；
- 超时、非零退出码、命令不存在、权限错误或意外异常只记录 WARNING，
  不影响同步结果、退出码或账本写入；
- stdout/stderr 始终被捕获，不继承主进程 stdout，保证 `sync --json`
  输出纯净；
- 日志只记录钩子序号、事件、退出码/超时/启动失败与截断的调试输出，
  不记录完整命令行参数和完整 JSON 载荷，避免 token / URL 泄露；
- 第一版使用 `subprocess.run(timeout=...)` 终止直接子进程，文档说明后代
  进程可能残留的风险。

---

## 6. 架构落点

```text
platforms/command.py       # 无 shell 子进程执行器、stdin 文本、环境变量、超时、捕获输出
        ↑
app/hooks.py               # 事件分类、载荷构造、HookDispatcher、配置构建
        ↑
app/runner.py              # 同步结果事件
app/watch.py               # watch 控制流事件与公共通知封装
app/watch_loop.py          # watch --loop 控制流事件
```

- `platforms/command.py` 只依赖标准库；
- `app/hooks.py` 负责事件与配置装配，不修改 `sync/` 内部流程；
- 桌面反馈 `platforms/feedback.py` 与外部命令钩子互相独立；
- `doctor` 检查钩子配置是否有效、命令是否可在 PATH 中找到，只告警不执行。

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

安全边界：

- 不把 token 放进命令行参数，使用包装脚本读取环境变量或权限受限的配置文件；
- 日志与 `--json` 不输出完整命令参数、完整载荷或外部命令 stdout；
- 不传逐文件路径、文件名、GPS；
- 通知内容由用户脚本自行裁剪，例如不需要时忽略 `mount_point`。

---

## 8. 用户接入示例（ntfy）

不内置 ntfy 适配器，推荐用一个包装脚本读取环境变量后调用 `curl`：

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

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
```

- 公共 `ntfy.sh` 的主题名应使用随机长字符串，视同凭据；
- 自建 ntfy 时把 URL 换成 NAS/局域网地址；`NTFY_TOPIC` 通过环境变量配置；
- 复杂脚本可读取 stdin JSON，但不需要解析本地化文案。

---

## 9. 测试

- `tests/platforms/test_command.py`：无 shell 执行、stdin/env 传递、非零退出、
  超时与 OSError；
- `tests/app/test_hooks.py`：事件分类、JSON/env 载荷、顺序执行、失败日志、
  watch 失败事件与构建器；
- `tests/app/test_hook_config.py`：配置默认值、非法条目禁用与 doctor 钩子检查；
- `tests/app/test_runner_hooks.py`：runner 钩子异常隔离；
- `tests/app/test_watch_hooks.py`：watch 控制流钩子触发与异常隔离。
