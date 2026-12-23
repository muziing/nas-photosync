# NAS PhotoSync 开发文档

> 文档类型：开发文档入口
> 状态：当前
> 最后更新：2026-12-23
> 读者：维护者、贡献者、需要修改或调试 NAS PhotoSync 的开发者

> **读者提示**：本目录面向需要研究内部原理、修改代码或参与维护的开发者。只想安装和使用 NAS PhotoSync，请先阅读 [`../user/README.md`](../user/README.md)。

---

## 1. 推荐阅读顺序

```text
项目根 README.md            知道工具做什么
  → development.md          能跑起来、找到代码、完成常用检查
  → architecture.md         理解分层、依赖方向和运行时装配
  → roadmap.md              知道当前优先级、计划和暂缓项
  → security-hardening.md   了解已完成安全基线与安全边界
  → design/*.md             按任务阅读对应设计
  → test-plans/*.md         需要实机验收时阅读对应计划与结果
```

---

## 2. 文档范围与入口

在线文档站点为 <https://nas-photosync.muzing.top/>（中文根路径，英文 `/en/`），由 `mkdocs.yml` 构建部署；完整的全仓库文档地图与单一事实来源表统一维护在 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)，本页不复制。开发文档中：

- [`development.md`](development.md)：开发环境、常用命令、配置/CLI 扩展步骤、测试与构建约定；
- [`architecture.md`](architecture.md)：包结构、依赖方向、运行时装配与架构约束；
- [`roadmap.md`](roadmap.md)：当前状态、待完成、候选/待评估与暂缓；
- [`security-hardening.md`](security-hardening.md)：SEC-01～SEC-14 安全加固完成基线与当前安全边界；
- [`release.md`](release.md)：发布前门禁、版本 bump、TestPyPI/PyPI 操作与回滚；
- `design/`：各功能的设计决策、数据格式、权衡与边界；
- `test-plans/`：跨平台功能冒烟、Windows、NAS Docker 与 fnOS WebDAV 实机验收计划及结果。

---

## 3. 修改代码时的文档同步

按改动类型同步文档的固定动作见 [`AGENTS.md`](https://github.com/muziing/nas-photosync/blob/master/AGENTS.md) 第 7 节；文档维护与单一事实来源规则见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) 第 5、8 节。核心原则：

- 用户可见行为写 `docs/user/`（中文事实来源 + 同目录 `.en.md` 英文镜像）；
- 开发流程与质量门禁写 `development.md`；包结构与依赖写 `architecture.md`；
- 设计思想、数据格式、不变量和边界写对应 `design/*-design.md`；
- 实机验收步骤与结果写 `test-plans/`；当前缺口与优先级写 `roadmap.md`；
- 安全边界写 `security-hardening.md`；发布操作写 `release.md`；
- 其他文档只链接权威来源，不复制完整配置表、命令表、测试清单或验收日志。

---

## 4. 文档维护约定

- `docs/` 下中文文档在标题下保留元数据：文档类型、状态、最后更新；根门面文件与本地归档例外见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)。
- 用户文档不解释内部算法、数据模型和系统调用；开发文档不复制完整用户配置表和命令清单；设计文档着重设计思想与权衡，不罗列过多代码实现。
- 历史迁移、实施记录和评审结论不作为当前实现依据；需要保留时明确标注历史或移到本地 `docs/dev/archive/`（已被 `.gitignore` 与 sdist 排除，不提交跟踪）。
- 站点内互相链接使用相对链接；引用不进入文档站点的仓库文件（如 `docs/README.md`、`AGENTS.md`、`scripts/README.md`、`.github/workflows/*`）时使用 GitHub 仓库绝对 URL。
- 修改文档后运行：

  ```bash
  uv run pytest tests/test_docs_links.py -q --no-cov
  uv run mkdocs build --strict
  ```

- 模块/类/函数 docstring 由 `devtools/check-docstrings.py` 检查，pre-commit 自动执行；也可手动运行 `uv run python devtools/check-docstrings.py`。

---

## 5. 文档状态约定

状态类别统一见 [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md) 第 7 节：**当前**、**当前（含历史记录）**、**已实现/已完成/已发布**、**已执行/已验收**、**草案**、**参考快照**、**已归档/历史**。路线图中的“待完成/候选/暂缓”状态以 [`roadmap.md`](roadmap.md) 为准；实施跟踪、会话日志和临时进度快照不纳入仓库。
