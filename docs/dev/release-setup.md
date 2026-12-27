# 首次发布配置

> 文档类型：发布操作手册 / 一次性配置
> 状态：当前
> 适用平台：Linux / Windows（发布机与 GitHub 仓库设置）
> 最后更新：2026-12-27
> 读者：首次发布、迁移发布环境或重建发布配置的维护者
>
> 相关文档：
> [`release.md`](release.md)（日常发布流程、门禁、演练与回滚）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)（分发设计理由）、
> [`security-hardening.md`](security-hardening.md)（SEC-04/SEC-09/SEC-14 安全基线）

本文只用于首次发布、迁移发布环境或重建发布配置；每次发布的操作步骤、门禁与回滚见 [`release.md`](release.md)。

---

## 1. 账号与项目名

- PyPI 账号：在 <https://pypi.org/account/register/> 注册，或在 <https://pypi.org/account/login/> 登录；必须启用 2FA 并完成邮箱验证；
- TestPyPI 是独立账号：在 <https://test.pypi.org/account/register/> 注册；
- 发布使用 Trusted Publishing，**不需要在终端登录 PyPI**，也不需要保存 API token；
- 重建发布环境或更换项目名时，先确认名称未被占用（返回 `404` 表示名称可用）：

  ```bash
  curl -sS -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/nas-photosync/json
  ```

---

## 2. PyPI / TestPyPI Trusted Publisher

登录 PyPI 后打开 <https://pypi.org/manage/account/publishing/>，选择“Add a new pending publisher”（项目尚不存在时），填写：

| 字段 | 值 |
|---|---|
| PyPI Project Name | `nas-photosync` |
| Owner | `muziing` |
| Repository name | `nas-photosync` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

然后登录 <https://test.pypi.org/>，打开 <https://test.pypi.org/manage/account/publishing/>，用同样的项目名、Owner、Repository 和 Workflow，Environment 填 `testpypi`。

Workflow name 必须是 `.github/workflows/release.yml` 中的 `release.yml`，不能带路径；首次成功上传后，pending publisher 会自动变成项目的 Trusted Publisher，不需要再创建 token。

---

## 3. GitHub Environment、受保护分支与标签

在仓库 Settings → Environments 中创建两个 environment，并启用人工审批：

- `pypi`：在 “Deployment branches and tags” 中选择 “Selected branches and tags”，只添加 tag 规则 `v*`；在 “Required reviewers” 中添加至少一名维护者，避免任意 `v*` tag 未经人工确认自动发布；
- `testpypi`：允许 `master` 分支或手动触发，建议同样配置 required reviewers；
- environment 名称必须与 PyPI/TestPyPI 页面填写的完全一致（区分大小写）。

仓库保护（Settings → Branches / Rules / Tags）：

- `master` 启用分支保护/规则集：禁止 force push 与删除；要求 PR 与至少一名维护者审批；要求 CI 状态检查通过后才能合并；必需检查覆盖质量、各平台测试、构建产物、Linux 功能冒烟以及 `docker.yml` 的 `Smoke test image variants (no credentials)`；`docker.yml` 对所有 PR 触发并在无关变更时快速报告成功，确保必需检查始终有结果；
- 添加 tag 保护规则 `v*`（或 ruleset）：只有维护者可创建/更新/删除发布 tag，禁止移动或删除已发布 tag；发布 tag 与发布提交优先使用 GPG/SSH 签名（`git tag -s vX.Y.Z`），并在本地用 `git tag -v vX.Y.Z` 验证；
- 发布 workflow 会在 `build` job 中校验 tag 提交是 `origin/master` 的祖先，并校验 tag 与 `pyproject.toml` / `core/version.py` 版本一致；这不能替代仓库级分支保护与 tag 保护，必须把两者一起配置；
- GitHub Actions 与 uv 依赖由 Dependabot 每周检查，所有自动更新 PR 必须人工审核 diff 后再合并；pre-commit hook `rev` 与 `additional_dependencies` 不在 Dependabot 范围内，需人工定期检查。供应链基线见 [`security-hardening.md`](security-hardening.md) SEC-04。

---

## 4. 本地工具与供应链要点

```bash
uv --version                  # 推荐 0.13.14，与 CI/setup-uv 固定版本一致
uv run --locked twine --version
gh --version                  # 可选，用于查看 workflow 运行
```

发布操作必须遵守以下供应链要求（设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) §6 与 [`security-hardening.md`](security-hardening.md) SEC-04/SEC-09/SEC-14）：

- GitHub Actions 的 `uses:` 全部固定完整 40 位 commit SHA（注释保留版本号），不得出现浮动的 `@vN` / `@release/...` 引用；Dependabot 更新 PR 必须人工审核；
- `twine` 位于 `dev` 依赖组并由 `uv.lock` 锁定，使用 `uv run --locked twine check dist/*`，禁止 `uvx twine` 临时解析；
- `[build-system]` 精确固定 `uv_build==0.13.16`，dev 组同步固定并由 `uv.lock` 记录哈希：先 `uv sync --locked` 再 `uv build --no-build-isolation`（PEP 517 隔离构建不读取 `uv.lock`）；CI `setup-uv` 固定 `version: "0.13.14"`；
- 运行时依赖声明兼容上界并由 `uv.lock` 锁定已测试版本；pre-commit hook `rev` 固定 SHA，`additional_dependencies` 精确版本与 `uv.lock` 一致；
- release `build` job 生成 `SHA256SUMS` 制品，`publish-*` job 发布前用 `sha256sum -c` 复核；校验和不放入 `dist/`，避免被 PyPI 发布 action 误上传；
- Dockerfile 基础镜像固定 `tag@sha256:` digest（保留 tag 便于识别版本）；升级时先用 `docker buildx imagetools inspect <image:tag>` 核实上游 index digest，再同步更新 `Dockerfile` 与 `tests/integration/test_docker_assets.py`；镜像站覆盖 build-arg 时也必须保留 `@sha256:`；
- `docker.yml` 仅推送 `v*` tag 时发布镜像，push 前校验 tag 提交位于 `origin/master` 历史且版本一致；稳定版本更新 `:<version>`、`:<major>.<minor>`、`:latest`，预发布版本只发布明确的预发布 tag，不移动 `latest`；provenance（`mode=max`）与 SBOM attestation 参数不得移除。容器权限模型与镜像检查见 [`design/docker-deployment-design.md`](design/docker-deployment-design.md)。
