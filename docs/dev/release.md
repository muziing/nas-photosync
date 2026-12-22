# 发布流程

> 文档类型：发布操作手册
> 状态：当前
> 适用平台：Linux / Windows（发布机）
> 最后更新：2026-12-22
> 读者：维护者、发布负责人
>
> 相关文档：
> [`security-hardening.md`](security-hardening.md)（安全加固基线与发布安全门禁）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)（分发设计理由）、
> [`development.md`](development.md)（开发环境与日常门禁）、
> [`../user/install-linux-desktop.md`](../user/install-linux-desktop.md)、[`../user/install-windows.md`](../user/install-windows.md)

本文只描述发布操作。包名、Python 下限、产物内容、trusted publishing 与供应链的设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) 与 [`security-hardening.md`](security-hardening.md)；开发环境初始化与日常门禁命令见 [`development.md`](development.md)。示例命令中的 `0.9.1` 是当前版本示例，实际执行时替换为本次发布版本。

> 当前状态：0.9.0 已于 2026-12-21 发布到 PyPI，TestPyPI 演练、SSH 签名 tag `v0.9.0`、GitHub Release 与 GHCR 镜像（`0.9.0` / `0.9` / `latest`）发布已完成，`uv tool` / `pipx` 正式 PyPI 安装与元数据核对通过；0.9.1 已完成版本号、CHANGELOG 与文档准备，待按本文执行发布流程。下面的首次发布配置步骤保留给后续维护者或重建发布环境时参考；实机验收缺口见 [`roadmap.md`](roadmap.md) 第 4 节。

---

## 1. 发布前一次性配置

### 1.1 账号与项目名

- PyPI 账号：在 <https://pypi.org/account/register/> 注册，或在 <https://pypi.org/account/login/> 登录；必须启用 2FA 并完成邮箱验证；
- TestPyPI 是独立账号：在 <https://test.pypi.org/account/register/> 注册；
- 发布使用 Trusted Publishing，**不需要在终端登录 PyPI**，也不需要保存 API token；
- 重建发布环境或更换项目名时，先确认名称未被占用（返回 `404` 表示名称可用）：

  ```bash
  curl -sS -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/nas-photosync/json
  ```

### 1.2 PyPI / TestPyPI Trusted Publisher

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

### 1.3 GitHub Environment、受保护分支与标签

在仓库 Settings → Environments 中创建两个 environment，并启用人工审批：

- `pypi`：在 “Deployment branches and tags” 中选择 “Selected branches and tags”，只添加 tag 规则 `v*`；在 “Required reviewers” 中添加至少一名维护者，避免任意 `v*` tag 未经人工确认自动发布；
- `testpypi`：允许 `master` 分支或手动触发，建议同样配置 required reviewers；
- environment 名称必须与 PyPI/TestPyPI 页面填写的完全一致（区分大小写）。

仓库保护（Settings → Branches / Rules / Tags）：

- `master` 启用分支保护/规则集：禁止 force push 与删除；要求 PR 与至少一名维护者审批；要求 CI 状态检查通过后才能合并；
- 添加 tag 保护规则 `v*`（或 ruleset）：只有维护者可创建/更新/删除发布 tag，禁止移动或删除已发布 tag；发布 tag 与发布提交优先使用 GPG/SSH 签名（`git tag -s vX.Y.Z`），并在本地用 `git tag -v vX.Y.Z` 验证；
- 发布 workflow 会在 `build` job 中校验 tag 提交是 `origin/master` 的祖先，并校验 tag 与 `pyproject.toml` / `core/version.py` 版本一致；这不能替代仓库级分支保护与 tag 保护，必须把两者一起配置；
- GitHub Actions 与 uv 依赖由 Dependabot 每周检查，所有自动更新 PR 必须人工审核 diff 后再合并；pre-commit hook `rev` 与 `additional_dependencies` 不在 Dependabot 范围内，需人工定期检查。供应链基线见 [`security-hardening.md`](security-hardening.md) SEC-04。

### 1.4 本地工具与供应链要点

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

---

## 2. 版本与变更准备

1. 整理 `CHANGELOG.md`：确认本次发布的版本小节已写清用户可见变化（尚未发布的变更可暂记在 `Unreleased`）；
2. 确认 `docs/user/` 中文文档与同目录 `.en.md` 英文镜像已同步；
3. 更新版本号：

   ```bash
   uv version --bump patch     # 例如 0.9.0 -> 0.9.1；按实际变更选择，自动更新 pyproject.toml 与 uv.lock
   $EDITOR src/nas_photosync/core/version.py   # 同步 __version__
   ```

   若手动修改 `pyproject.toml` 的 `version`，必须同时运行 `uv lock` 更新 `uv.lock` 中的项目版本，否则 `uv sync --locked` / `uv lock --check` 会失败。

4. 校验版本一致：

   ```bash
   uv run python devtools/check-version.py
   ```

5. 更新 README 中的版本徽章/状态行（如果写死了版本号）；
6. 确认没有浮动的 Action 引用或 `uvx` 发布工具调用（`tests/test_supply_chain.py` 与 CI 会检查）；
7. 如升级 Docker 基础镜像或 uv 镜像，按 §1.4 的 digest 流程同步更新 `Dockerfile`、测试与设计文档，重新构建两个镜像变体并运行 `devtools/check-docker-image.py`；确认 `docker.yml` 的发布标签规则与 provenance/SBOM 参数未被意外移除（`tests/integration/test_docker_assets.py` 覆盖）。

---

## 3. 发布前门禁

发布前先检查安全加固状态（安全门禁）：

- [ ] 对照 [`security-hardening.md`](security-hardening.md) 确认 S0 项全部已完成；
- [ ] 确认本次发布适用范围内的安全加固项（S1/S2 中与本次变更相关的项）已完成；
- [ ] 如确有原因暂缓，必须在发布记录中写明暂缓项、原因与风险，并同步更新 [`roadmap.md`](roadmap.md) 的安全加固状态和本文件 §7 发布记录。

不得在 S0 项或当前适用安全项未确认的情况下直接发布。

在干净工作区执行：

```bash
uv lock --check
uv sync --locked
uv sync --locked --group docs
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src
uv run --locked python devtools/check-docstrings.py
uv run --locked python devtools/check-version.py
uv run --locked pytest
uv run --locked python devtools/check-coverage.py
uv run --locked pytest tests/test_docs_links.py -q --no-cov
uv run --locked pytest tests/test_supply_chain.py -q --no-cov
uv run --locked mkdocs build --strict
uv run --locked pre-commit run --all-files
# 修改 Docker 相关文件时额外执行（需要本机 Docker daemon；tag 按本次版本替换）
uv run --locked pytest tests/integration/test_docker_assets.py -q --no-cov
docker build -t nas-photosync:<version>-local .
docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .
python3 devtools/check-docker-image.py --variant default nas-photosync:<version>-local
python3 devtools/check-docker-image.py --variant webdav nas-photosync:<version>-local-webdav
docker compose -f docker/compose.example.yaml config --quiet
uv build --no-build-isolation
uv run --locked python devtools/check-wheel.py dist/*.whl
uv run --locked python devtools/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
sha256sum dist/*.whl dist/*.tar.gz > SHA256SUMS
```

`devtools/check-wheel.py` 检查 wheel 的必需数据、禁止内容和 metadata（名称、Python 下限、版本，以及 `webdav` 可选依赖的 `Provides-Extra` / `Requires-Dist` 与基础依赖隔离）；`devtools/check-sdist.py` 检查 sdist 的必需用户脚本，并拒绝个人笔记、`docs/dev/archive/` 过程文档、`devtools/` 开发脚本、缓存、覆盖率与数据库文件。需要人工复核时：

```bash
unzip -l dist/nas_photosync-*.whl | grep -E 'locales/zh-Hans.json|py.typed|systemd/|udev/'
unzip -l dist/nas_photosync-*.whl | grep -E 'tests/|docs/|scripts/' && exit 1
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'scripts/install-udev.sh|docs/README.md|tests/conftest.py|docker/compose.example.yaml'
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'devtools/' && exit 1
```

干净安装冒烟：

```bash
TMP_HOME="$(mktemp -d)"
mkdir -p "$TMP_HOME/photos" "$TMP_HOME/ledger"
HOME="$TMP_HOME" uv tool install --force dist/nas_photosync-*.whl
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --lang zh-Hans --help
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-local
CONFIG="$TMP_HOME/.config/nas-photosync/config.yaml"
sed -i "s|^    photos_dir: ''\$|    photos_dir: '$TMP_HOME/photos'|" "$CONFIG"
sed -i "s|^    ledger_dir: ''\$|    ledger_dir: '$TMP_HOME/ledger'|" "$CONFIG"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" doctor --offline
```

基础安装冒烟应确认候选 wheel 正常运行，且对应工具环境没有安装 `httpx`。WebDAV 是可选 extra：发布时必须再在另一个干净环境从候选 `dist/` 中的 wheel 安装 `[webdav]` extra（不能只从已发布版本安装），确认 `httpx` 已安装且命令可正常执行：

```bash
WHEEL="$(ls dist/nas_photosync-*.whl)"
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force "$WHEEL"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"   # 基础安装缺少 httpx，导入应失败
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[webdav]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-webdav
```

基础安装的 `import httpx` 应失败（无 `httpx`），extra 安装后应成功。不得回退为从 PyPI 安装最新版本。

Windows 至少要验证：

```powershell
uv tool install nas-photosync
nasphotosync --version
nasphotosync --help
nasphotosync watch --timeout 1
```

> 真实 udev / 读卡器 / NAS 验收仍按 `test-plans/` 执行，不要在发布前临时修改系统挂载或运行破坏性命令。

---

## 4. TestPyPI 演练

1. 在 GitHub Actions 手动运行 `Release`，目标选择 `testpypi`；
2. workflow 会构建、校验并发布到 TestPyPI；
3. 在干净环境验证：

   ```bash
   uv tool install --default-index https://test.pypi.org/simple/ \
     --index https://pypi.org/simple/ --index-strategy unsafe-best-match \
     --force nas-photosync==0.9.1
   nasphotosync --version
   nasphotosync --help
   ```

4. 检查 TestPyPI 页面：README 链接、许可证、Python 版本、分类、文件列表；
5. 发现元数据问题先修代码，重新 bump 一个预发布版本（如 `0.9.1rc2`），不要覆盖已上传文件。

---

## 5. 正式发布

1. 确认 `master` 上所有 CI 通过，工作区干净；
2. 打 tag 并推送（需要当次明确授权）：

   ```bash
   git tag -s v0.9.1 -m "NAS PhotoSync 0.9.1"
   git tag -v v0.9.1   # 验证签名
   git push origin v0.9.1
   ```

   如本机未配置签名密钥，可临时使用 `git tag -a`，但应尽快补齐签名策略并在发布记录中注明；tag 保护规则与 environment 审批仍必须生效。

3. `release.yml` 仅在 `push` `v*` tag 事件触发正式 PyPI 发布，`workflow_dispatch`（`target=testpypi`）只用于演练；构建前校验 tag 提交位于 `master` 历史且与版本一致，构建 → `twine check` → 冒烟后生成 `SHA256SUMS`，经 `pypi` environment 人工审批、发布前 `sha256sum -c` 复核后发布 PyPI；
4. `docker.yml` 的 publish job 校验 tag 属于 `origin/master` 历史且版本一致后登录 GHCR 并构建默认镜像：稳定版本发布 `<version>`、`<major>.<minor>`、`:latest`，附带 provenance（`mode=max`）与 SBOM attestation；预发布版本（如 `v0.9.1rc1`）只发布明确的 `:<version>` 预发布 tag，不移动 `:latest`；不发布官方 `-webdav` tag，WebDAV extra 仅通过本地 `WITH_WEBDAV=1` 构建启用；
5. 在 GitHub Releases 中根据 `CHANGELOG.md` 写发布说明；确认发布前后的 `SHA256SUMS` 与 PyPI JSON API 中的 `digests.sha256` 一致；
6. 发布后验证：

   ```bash
   uv tool install --force nas-photosync==0.9.1
   pipx install --force nas-photosync==0.9.1
   nasphotosync --version
   ```

7. 在 Linux 桌面执行一次 `sudo "$(command -v nasphotosync)" system install-udev` + 插卡同步；在无头 Linux 上先用 `nasphotosync system install-udev --automount --dry-run` 预览，再以 root 安装并实机验证插卡自动只读挂载与自动卸载；在 Windows 执行一次 `watch`。

---

## 6. 发布失败与回滚

| 情况 | 处理 |
|---|---|
| 构建失败 | 修代码，删除本地 tag，重新打 tag；不要修改已发布版本 |
| 上传失败、产物未出现在 PyPI | 重新运行 workflow；若文件名已存在，PyPI 会拒绝，需要 bump 版本 |
| metadata/README 有误 | 修代码并发布 patch 版本；必要时在 PyPI yank 旧版本 |
| 安装后命令不可用 | 检查 `[project.scripts]`、wheel 内容和 PATH；发布 patch |
| 系统模板错误 | 修模板并补测试；已安装用户重新运行 `system install-*` |

PyPI 不允许覆盖已上传文件名。任何内容变化都必须使用新版本号。

---

## 7. 发布后维护

- 更新 README 的当前版本/状态说明、[`roadmap.md`](roadmap.md) 第 1 节和 PyPI 设计文档状态；
- 确认 `CHANGELOG.md` 已保留新版本小节并更新底部 compare 链接（如有 `Unreleased` 小节，清空或移除）；
- 关闭相关 issue / PR，删除已合并的本地分支；
- 记录发布结果：PyPI 版本、日期、TestPyPI 演练结果、实机验收范围。
