# 实机验收测试计划

> 文档类型：实机验收入口
> 状态：当前
> 最后更新：2026-12-23
> 读者：需要执行或复现实机验收的维护者

本目录是实机验收步骤与结果的唯一权威来源。设计文档只保留边界摘要并链接到这里；路线图只跟踪尚未完成的缺口。各计划记录可复现步骤、环境、隔离约束、当前结果摘要与未覆盖项，不记录具体单元测试数量或覆盖率数字。

| 计划 | 范围 | 状态 |
|---|---|---|
| [`windows-test-plan.md`](windows-test-plan.md) | Windows `watch` 回归：盘符识别、生命周期、账本、声音与通知 | 已执行（R-06 固定盘读卡器 BLOCKED） |
| [`nas-docker-test-plan.md`](nas-docker-test-plan.md) | NAS Docker 部署：镜像、权限、去重、常驻循环与热插拔 | 已执行（fnOS） |
| [`fnos-webdav-test-plan.md`](fnos-webdav-test-plan.md) | fnOS 原生 WebDAV：上传、校验、不覆盖、账本、审计与安全失败 | 已执行（少量条件性未覆盖项由 fake 自动化覆盖） |
| [`functional-smoke-test-plan.md`](functional-smoke-test-plan.md) | 跨平台功能冒烟脚本（Linux / Windows）：三后端同步/账本/去重/冲突与真实卡只读检查 | 当前（Linux 三后端自动化冒烟已执行） |

尚未完成的硬件/环境缺口与优先级见 [`../roadmap.md`](../roadmap.md) 第 4 节。新增或变更验收结果时写回对应计划，并更新 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) 状态表；其他文档只链接，不复制验收日志。
