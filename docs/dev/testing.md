# NAS PhotoSync 测试手册

> 文档类型：开发文档 / 测试手册
> 状态：当前
> 最后更新：2027-01-01
> 读者：编写自动化测试、执行回归或实机验收的维护者与贡献者
>
> 相关文档：
> [`development.md`](development.md)（开发环境、命令与质量门禁）、
> [`windows-compat.md`](windows-compat.md)（Windows 实现与测试兼容规则）、
> [`architecture.md`](architecture.md)（包结构与依赖方向）、
> [`test-plans/README.md`](test-plans/README.md)（实机验收入口与重跑判定）、
> [`security-hardening.md`](security-hardening.md)（安全门禁与可信边界）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（仓库文档总索引，GitHub 仓库文件）

---

## 1. 测试分层与目录

测试目录逐层镜像源码包：`tests/app/`、`tests/cli/`（含 `tests/cli/commands/`、`tests/cli/parsers/`）、`tests/core/`、`tests/integration/`、`tests/ledger/`、`tests/media/`、`tests/platforms/`、`tests/source/`、`tests/storage/`、`tests/sync/`、`tests/target/`，另有跨模块测试如 `test_architecture.py`、`test_docs_links.py`、`test_docs_site.py`、`test_entrypoint.py`、`test_i18n_catalog.py`、`test_log_language.py`、`test_packaging.py`、`test_supply_chain.py`。

| 层级 | 位置 | 重点 |
|---|---|---|
| 单元测试 | `tests/<package>/` | 纯函数、边界、异常分支、平台分支 |
| 集成测试 | `tests/integration/` | watch 流程、锁、退出码、模拟 NAS、本地后端、WebDAV、脚本 |
| 实机测试 | 手工 / 脚本 | udev、真实读卡器、真实 NAS、Windows、WebDAV、Docker；见 [`test-plans/`](test-plans/README.md) |

约定：

- 严格一模块一测试文件：每个非 `__init__.py` 源码模块在镜像目录下恰有一个 `test_<module>.py`，边界、安全与功能用例全部并入该文件，不再新增 `test_<module>_edge.py` 或其他拆分测试文件；跨模块集成测试放 `tests/integration/`，仓库级契约测试放 `tests/` 根目录；
- 测试文件命名 `test_*.py`，测试函数 `test_*`；类名对应被测类或函数组；
- 集成测试放 `tests/integration/`，覆盖 watch 流程、本地后端、只读卡、脚本、WebDAV 集成与打包契约；
- pytest 使用 `--import-mode=importlib` 与 `pythonpath = ["src"]`，不修改 `sys.path`；
- 修改同步流水线时，至少覆盖成功、失败、良性跳过、锁冲突等路径；
- 修改配置解析时，覆盖默认值、合法值、非法值回退和配置合并；
- 修改 CLI 时，覆盖参数解析、退出码和关键输出；
- 涉及真实硬件的测试放手工验收文档，不放进单元测试。

---

## 2. 依赖注入与替身

- `SyncPipeline` 通过 `SyncDeps` 注入 detector、scanner、uploader、feedback、renamer、resolver、backend、journal_dir 及存储/账本/清单工厂；测试不 patch 模块全局变量。
- `watch_once` / `watch_loop` 提供 `sync_func`、`notify_func` 注入点；时钟与休眠有薄封装便于替换。
- WebDAV 协议测试使用 `tests/target/webdav_fake.py` 的仅标准库内存 fake 服务端，不访问真实 NAS。
- 单元测试不访问真实 SD 卡、真实 NAS、真实桌面会话；平台分支用 monkeypatch/参数注入覆盖，必要时 `pytest.skip`。
- 修改模块位置时同步更新 `tests/` 镜像路径与 patch 目标；不要用无意义测试堆覆盖率。

---

## 3. 质量门禁

质量门禁的命令清单、测试分层命令、文档检查和构建命令统一维护在 [`development.md`](development.md) §2.3；该节是仓库命令的唯一权威。提交前运行完整 pre-commit（包含 pytest 与覆盖率门禁）。本节只记录测试相关规则：

- 行覆盖率与分支覆盖率均不得低于 99%，由 `devtools/checks/check-coverage.py` 与 pre-commit 检查；
- 覆盖率不足时优先补真实分支用例；未覆盖分支要么补用例，要么在设计中说明原因；
- 修改测试或平台相关代码后运行 `devtools/checks/check-windows-compat.py`，并遵守 [`windows-compat.md`](windows-compat.md) 的 Windows 实现与测试约定；
- 新增/修改 `devtools/` 脚本时同步更新 [`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md)（GitHub 仓库文件）并在 `tests/integration/test_scripts.py` 增加契约检查；
- CI 在 Ubuntu Python 3.14 上除 pytest 外还执行默认 `local` 后端的 `devtools/smoke/functional_smoke.py` 功能冒烟，三后端与真实卡检查仍按需手动执行。

---

## 4. 脚本与实机验收入口

面向用户的脚本在 `scripts/`，开发/CI/发布校验脚本在 `devtools/`；清单与分发约定见 [`scripts/README.md`](https://github.com/muziing/nas-photosync/blob/master/scripts/README.md) 与 [`devtools/README.md`](https://github.com/muziing/nas-photosync/blob/master/devtools/README.md)（均为 GitHub 仓库文件，不进入文档站点）。`devtools/` 不随 sdist 分发。

| 场景 | 入口 | 权威步骤与判定 |
|---|---|---|
| 跨平台功能冒烟（同步、去重、账本、钩子等） | `devtools/smoke/functional_smoke.py`、`devtools/smoke/linux_smoke.py`、`devtools/smoke/windows/run-win-functional-smoke.ps1` | [`test-plans/functional-smoke-test-plan.md`](test-plans/functional-smoke-test-plan.md) |
| Windows 实机回归 | `devtools/smoke/windows/setup-win-e2e.ps1`、`run-win-smoke.ps1`、`run-win-functional-smoke.ps1` | [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md) |
| fnOS 原生 WebDAV 验收与探测 | `devtools/probes/webdav_probe.py`、相关 pytest 定向用例 | [`test-plans/fnos-webdav-test-plan.md`](test-plans/fnos-webdav-test-plan.md) |
| NAS Docker 验收 | `scripts/export-image.sh`、`devtools/release/check-docker-image.py` | [`test-plans/nas-docker-test-plan.md`](test-plans/nas-docker-test-plan.md) |
| Linux udev / automount 手工诊断 | `scripts/install-udev.sh`、`scripts/diagnose-udev.sh` | [`design/card-detection-design.md`](design/card-detection-design.md) 与 [`test-plans/README.md`](test-plans/README.md) |
| 验收状态与缺口 | — | [`test-plans/README.md`](test-plans/README.md)、[`roadmap.md`](roadmap.md) 第 4 节 |

脚本与实机验收工具的具体命令、隔离约束和回归清单以对应测试计划为准；开发手册和设计文档只保留入口链接，不复制操作步骤或验收日志。`devtools/probes/webdav_probe.py` 的 pytest 用例需要 `openssl` 在 `PATH` 中，Windows 环境准备见 [`test-plans/windows-test-plan.md`](test-plans/windows-test-plan.md)。

---

## 5. 验收状态入口

验收结论统一记录在对应设计文档的边界说明和 `test-plans/`；尚未完成的实机验收与优先级见 [`roadmap.md`](roadmap.md) 第 4 节。新增或变更验收结果时写回权威测试计划/设计文档，并更新 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（GitHub 仓库文件）状态表；其他文档只链接，不复制验收日志。
