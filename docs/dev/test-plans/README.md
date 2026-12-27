# 实机验收测试计划

> 文档类型：实机验收入口
> 状态：当前
> 最后更新：2026-12-27
> 读者：需要执行或复现实机验收的维护者

本目录是实机验收步骤与结果的唯一权威来源。设计文档只保留边界摘要并链接到这里；路线图只跟踪尚未完成的缺口。各计划记录可复现步骤、环境、隔离约束、当前结果摘要与未覆盖项，不记录具体单元测试数量或覆盖率数字。测试分层、替身与自动化测试入口见 [`../testing.md`](../testing.md)。

| 计划 | 范围 | 状态 |
|---|---|---|
| [`windows-test-plan.md`](windows-test-plan.md) | Windows `watch` 回归：盘符识别、生命周期、账本、声音与通知 | 已执行（R-06 固定盘读卡器 BLOCKED） |
| [`nas-docker-test-plan.md`](nas-docker-test-plan.md) | NAS Docker 部署：镜像、权限、去重、常驻循环与热插拔 | 已执行（fnOS） |
| [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.md) | fnOS 原生 WebDAV：上传、校验、不覆盖、账本、审计与安全失败 | 已执行（少量条件性未覆盖项由 fake 自动化覆盖） |
| [`functional-smoke-test-plan.md`](functional-smoke-test-plan.md) | 跨平台功能冒烟脚本（Linux / Windows）：三后端同步/账本/审计负向/恢复/冲突、混合媒体、错误路径与平台专项 | 当前（CI 自动执行 Linux local 功能冒烟；三后端按需复跑） |

---

## 什么时候重跑哪个计划

| 改动或场景 | 需要重跑的计划 | 说明 |
|---|---|---|
| 同步流水线、快速跳过、账本、上传/校验、配置、CLI | [`functional-smoke-test-plan.md`](functional-smoke-test-plan.md) | 先跑默认离线 `local`；具备隔离 NAS 目录时跑 `local,sftp,webdav` 三后端 |
| Windows 平台分支、编码/标准流、通知、PowerShell 脚本、Windows 配置模板 | [`windows-test-plan.md`](windows-test-plan.md) | 先完成 Windows CI 与本地静态检查，再到实机执行相关 R 项与功能冒烟 |
| WebDAV 协议、认证/TLS、上传/不覆盖、客户端导入/采纳 | [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.md) | 无实机时由 `tests/target/webdav_fake.py` 自动化覆盖，不能冒充实机通过 |
| `Dockerfile`、Compose 示例、镜像挂载或权限模型 | [`nas-docker-test-plan.md`](nas-docker-test-plan.md) | 同时运行镜像内容检查、Compose 配置检查与相关资产测试 |
| Linux 卡片识别、udev、自动挂载/卸载、真实读卡器 | [`../design/card-detection-design.md`](../design/card-detection-design.md) 与 [`functional-smoke-test-plan.md`](functional-smoke-test-plan.md) | 需真实读卡器/无头环境；涉及 `sudo`、系统挂载或 udev 变更前先说明风险并取得授权 |
| 安全加固边界、权限或拒绝行为变化 | 对应 `design/*-design.md` 的验证要求与 [`../security-hardening.md`](../security-hardening.md) | 先确认适用 SEC 项的边界，再补自动化与必要的实机复验 |
| 发布前 | [`../release.md`](../release.md) §3 与上表相关计划 | 先跑完整自动化门禁；未覆盖的硬件/环境缺口记录在 [`../roadmap.md`](../roadmap.md) 第 4 节 |

尚未完成的硬件/环境缺口与优先级见 [`../roadmap.md`](../roadmap.md) 第 4 节。新增或变更验收结果时写回对应计划，并更新 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）状态表；其他文档只链接，不复制验收日志。
