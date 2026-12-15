# 相册应用集成策略

> 文档类型：集成设计
> 状态：当前（决策已确认；不实现上传适配；`hooks.commands` 外部钩子已实现）
> 最后更新：2026-12-15
> 读者：维护者、贡献者、希望把 NAS 照片接入 Immich/PhotoPrism 的用户
>
> 相关文档：
> [`project-positioning.md`](project-positioning.md)（定位与非目标）、
> [`platform-support.md`](platform-support.md)（部署）、
> [`../roadmap.md`](../roadmap.md)（可选 hook）

---

## 1. 决策

**本工具只把原始文件上传到 NAS 目录，不直接调用 Immich/PhotoPrism 的上传 API。**

相册应用通过以下方式发现文件：

- Immich：把 NAS 照片目录配置为 **External Library**；
- PhotoPrism：把 NAS 照片目录作为 originals/index，或使用 import folder + CLI；
- Synology Photos / fnOS 相册：指向同一个 NAS 目录，让它们自己扫描。

NAS 目录是唯一真相；相册应用是下游视图。

---

## 2. 为什么不做直接上传

| 问题 | 说明 |
|---|---|
| 存储重复 | 文件已经在 NAS 目录，直接上传又进入相册的托管库，变成两份（除非用 external library） |
| 删除语义冲突 | 账本规定「删了不重传」；如果用户在相册里删除资产，是否需要重传？要回答就得跟踪相册端删除状态 |
| API 耦合 | Immich/PhotoPrism 的 API 会变；维护适配层是长期成本 |
| 密钥/权限 | 多机部署要分发 API Key/App Password；安全面变大 |
| 产品边界 | 会开始和 `sd-card-to-immich`、piclift 等「直接进库」工具竞争，而不是做 NAS 账本 |

---

## 3. Immich

### 3.1 推荐方式：External Library

- 在 Immich 管理界面添加 external library，路径指向 NAS 照片目录；
- Immich 只读索引，不复制文件；
- 需要给容器挂载 NAS 目录，并确保权限可读；
- NAS 上的自动文件监听通常不可靠，使用定时扫描；
- Immich 的 external library **不做哈希去重**，但文件已经由本工具按 SHA-256 去重；
- 不要同时用 upload library 和 external library 指向同一批文件，否则可能出现重复。

### 3.2 替代方式：Import folder + CLI

- 把新文件放到 Immich 的 import/drop 目录；
- 用 `immich upload` / `immich-go` 导入；
- 这会复制到 Immich 托管库，需要额外存储；
- 适合想用 Immich 管理、但不介意两份存储的用户。

### 3.3 如果就是要「插卡直接进 Immich」

推荐使用专门工具，而不是扩展本项目：

- `sd-card-to-immich`（macOS，MIT）；
- piclift（Linux CLI，可路由到 Immich）；
- Immich 移动端/CLI + 自定义脚本。

---

## 4. PhotoPrism

### 4.1 推荐方式：originals/index

- 把 NAS 照片目录挂载为 PhotoPrism 的 originals；
- 运行 `photoprism index` 建立索引；
- 不复制文件，NAS 仍是真相；
- 需要确认 PhotoPrism 的目录权限与 sidecar 行为。

### 4.2 替代方式：import folder + CLI

- 把文件放进 import folder；
- 运行 `photoprism import`；
- 注意 import 可能移动/复制文件，取决于参数；
- PhotoPrism 的 REST API 是内部接口，没有稳定弃用策略，不建议直接依赖。

---

## 5. 可选外部命令钩子

如果用户希望同步后自动触发扫描/上传，可以使用通用 `hooks.commands`，
而不是内置相册适配：

```yaml
hooks:
  commands:
    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

约定（已实现，详见 [`command-hooks-design.md`](command-hooks-design.md)）：

- 只在订阅的事件（例如 `success` / `partial`）结束后执行；
- 通过 stdin JSON 和环境变量传递结构化结果；
- 默认不走 shell，推荐 argv 列表；
- 有超时；失败只记录日志，不改变同步结果和退出码；
- 不把 API Key 写进命令行或本工具配置；由用户脚本自己管理；
- 默认关闭，`hooks.commands: []`。

这比内置 Immich/PhotoPrism 适配更灵活，也不会把项目拖进 API 维护。

---

## 6. 用户文档需要写什么

- 如何在 Immich 中添加 external library，以及 NAS 路径/权限；
- Immich external library 只读、不做哈希去重、NAS 上自动监听不可靠，需要定时扫描；
- PhotoPrism originals/index 与 import folder 的区别；
- 如果用户需要直接上传，推荐哪些外部工具；
- 不要同时让 upload library 与 external library 管理同一批文件。

---

## 7. 非目标

- Immich/PhotoPrism 上传 API 适配；
- 相册创建、分享、标签、AI；
- 移动端备份；
- 云端相册同步；
- 服务端删除状态跟踪。

这些都不进入核心；需要时通过 external library、CLI 或用户自己的 hook 完成。
