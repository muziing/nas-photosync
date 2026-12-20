# 发布流程

> 文档类型：发布操作手册
> 状态：当前
> 适用平台：Linux / Windows（发布机）
> 最后更新：2026-12-20
> 读者：维护者、发布负责人
>
> 相关文档：
> [`security-hardening.md`](security-hardening.md)（安全加固完成基线与发布安全门禁）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)、
> [`development.md`](development.md)、
> [`../user/install-linux-desktop.md`](../user/install-linux-desktop.md)、
> [`../user/install-windows.md`](../user/install-windows.md)

本文只描述发布操作。包名、Python 下限、产物内容和 trusted publishing 的
设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)。
示例命令中的 `0.8.0` 是当前版本示例，实际执行时替换为本次发布版本。

> 当前状态：0.5.1 已于 2026-12-15、0.5.2 已于 2026-12-16、0.6.0 与 0.7.0 已于
> 2026-12-18、0.8.0 已于 2026-12-20 发布到 PyPI（0.8.0 已完成 TestPyPI 演练、
> SSH 签名 tag `v0.8.0`、GitHub Release 与 GHCR 镜像发布）。下面的首次发布
> 配置步骤保留给后续维护者或重建发布环境时参考；后续实机验收缺口见
> [`roadmap.md`](roadmap.md) 第 4 节。

---

## 1. 发布前一次性配置

### 1.1 账号与项目名

- PyPI 账号：在 <https://pypi.org/account/register/> 注册，或在
  <https://pypi.org/account/login/> 登录；必须启用 2FA 并完成邮箱验证；
- TestPyPI 是独立账号：在 <https://test.pypi.org/account/register/> 注册；
- 发布使用 Trusted Publishing，**不需要在终端登录 PyPI**，也不需要保存
  API token；
- 首次发布前确认 `nas-photosync` 仍未被占用：

  ```bash
  curl -sS -o /dev/null -w '%{http_code}\n' \
    https://pypi.org/pypi/nas-photosync/json
  ```

  返回 `404` 表示名称可用。

### 1.2 PyPI / TestPyPI Trusted Publisher

登录 PyPI 后打开 <https://pypi.org/manage/account/publishing/>，选择
“Add a new pending publisher”（项目尚不存在时），填写：

| 字段 | 值 |
|---|---|
| PyPI Project Name | `nas-photosync` |
| Owner | `muziing` |
| Repository name | `nas-photosync` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

然后登录 <https://test.pypi.org/>，打开
<https://test.pypi.org/manage/account/publishing/>，用同样的项目名、Owner、
Repository 和 Workflow，Environment 填 `testpypi`。

说明：

- Workflow name 必须是 `.github/workflows/release.yml` 中的 `release.yml`，
  不能带路径；
- 首次成功上传后，pending publisher 会自动变成项目的 Trusted Publisher，
  不需要再创建 token；
- 如果改用 API token 手工上传，登录方式是在 `twine upload` 提示用户名时输入
  `__token__`，密码输入 PyPI token；这不是本项目的默认流程。

### 1.3 GitHub Environment、受保护分支与标签

在仓库 Settings → Environments 中创建两个 environment，并启用人工审批：

- `pypi`：在 “Deployment branches and tags” 中选择
  “Selected branches and tags”，只添加 tag 规则 `v*`；在
  “Required reviewers” 中添加至少一名维护者，避免任意 `v*` tag 未经人工确认
  自动发布；
- `testpypi`：允许 `master` 分支或手动触发，建议同样配置 required reviewers；
- environment 名称必须与 PyPI/TestPyPI 页面填写的完全一致（区分大小写）。

不需要在 GitHub 保存 PyPI API token；workflow 使用 OIDC 临时凭据。

仓库保护（Settings → Branches / Rules / Tags）：

- `master` 启用分支保护/规则集：禁止 force push 与删除；要求 PR 与至少一名
  维护者审批；要求 CI 状态检查通过后才能合并；
- 添加 tag 保护规则 `v*`（或 ruleset）：只有维护者可创建/更新/删除发布 tag，
  禁止普通协作者移动或删除已发布 tag；
- 发布 tag 与发布提交优先使用 GPG/SSH 签名（`git tag -s vX.Y.Z`、签名提交），
  并在本地用 `git tag -v vX.Y.Z` 验证；合并 PR 使用已签名提交或维护者签名 tag；
- 发布 workflow 会在 `build` job 中校验 tag 提交是 `origin/master` 的祖先，
  并校验 tag 与 `pyproject.toml`/`core/version.py` 版本一致；这不能替代
  仓库级分支保护与 tag 保护，必须把两者一起配置；
- GitHub Actions 与 uv 依赖由 Dependabot 每周检查（`.github/dependabot.yml`），
  所有自动更新 PR 必须人工审核 diff 后再合并；pre-commit hook `rev` 与
  `additional_dependencies` 不在 Dependabot 范围内，需人工定期检查并审核。

### 1.4 本地工具

```bash
uv --version                  # 推荐 0.13.14，与 CI/setup-uv 固定版本一致
uv run --locked twine --version
gh --version                  # 可选，用于查看 workflow 运行
```

发布工具链策略（SEC-04）：

- GitHub Actions 的 `uses:` 全部固定完整 40 位 commit SHA（注释保留版本号），
  Dependabot 每周更新并人工审核；
- `twine` 位于 `dev` 依赖组并由 `uv.lock` 锁定，CI/发布使用
  `uv run --locked twine check dist/*`，禁止 `uvx twine` 临时解析；
- 运行时依赖声明兼容上界（如 `exifread>=3.5.1,<4`、`pyyaml>=6.0,<7`、
  `timezonefinder>=9.0.0,<10`、`watchdog>=3.0.0,<8`、`tzdata<2027`，
  WebDAV extra `httpx>=0.29,<1`），避免用户侧解析到未验证的大版本；
- `[build-system]` 精确固定 `uv_build==0.13.16`，dev 组同步固定
  `uv-build==0.13.16` 并由 `uv.lock` 记录哈希；PEP 517 隔离构建不会读取
  `uv.lock`，因此 CI/发布先 `uv sync --locked` 再用
  `uv build --no-build-isolation`，实际使用锁文件哈希安装的 dev 组后端；
  CI 通过 `setup-uv` 固定 `version: "0.13.14"`；
- Python 测试矩阵覆盖 3.12/3.13/3.14，正式构建使用 3.14；CI 由 uv 安装
  托管 Python（uv 按内置清单校验下载哈希），补丁版本允许随安全更新浮动；
- pre-commit hook `rev` 固定 40 位 commit SHA，mypy hook 的
  `additional_dependencies` 精确版本与 `uv.lock` 保持一致；
- release `build` job 生成 `SHA256SUMS` 制品，`publish-*` job 在发布前用
  `sha256sum -c` 复核，校验和不放入 `dist/`，避免被 PyPI 发布 action 误上传；
- Dockerfile 默认基础镜像固定 `tag@sha256:` digest（同时保留 tag 便于识别版本）；
  升级基础镜像时先用 `docker buildx imagetools inspect <image:tag>` 核实上游
  index digest，再同时更新 `Dockerfile` 与 `tests/integration/test_docker_assets.py`，
  镜像站覆盖 build-arg 时也必须保留 `@sha256:`。`docker.yml` 顶层权限仅
  `contents: read`，`packages: write` 只授予 `publish` job；仅推送 `v*` tag
  时发布镜像（`workflow_dispatch`/PR 只运行无凭据最小权限 smoke）；
  `metadata-action` 使用 `type=pep440` 与 `flavor: latest=auto`，稳定版本
  更新 `:<version>`、`:<major>.<minor>`、`:latest`，预发布版本（如
  `v0.8.0rc1`）只发布明确的 `:<version>` 预发布 tag，不移动 `latest`；
  `publish` 在登录 GHCR/推送前校验 tag 提交位于 `origin/master` 历史且
  tag 与 `pyproject.toml`/`core/version.py` 版本一致（与 `release.yml`
  等效），附带 BuildKit provenance（`mode=max`）与 SBOM attestation；
  `devtools/check-docker-image.py` 在禁用网络、丢弃全部 capability、只读根
  文件系统和 `no-new-privileges` 的隔离容器中检查镜像内容。

---

## 2. 版本与变更准备

1. 整理 `CHANGELOG.md`：确认本次发布的版本小节已写清用户可见变化（尚未发布的变更可暂记在 `Unreleased`）；
2. 确认 `docs/user/` 中文文档与同目录 `.en.md` 英文镜像已同步；
3. 更新版本号：

   ```bash
   uv version --bump minor     # 例如 0.8.0 -> 0.9.0；按实际变更选择，自动更新 pyproject.toml 与 uv.lock
   $EDITOR src/nas_photosync/core/version.py   # 同步 __version__
   ```

   若手动修改 `pyproject.toml` 的 `version`，必须同时运行 `uv lock` 更新
   `uv.lock` 中的项目版本，否则 `uv sync --locked` / `uv lock --check` 会失败。

4. 校验版本一致：

   ```bash
   uv run python devtools/check-version.py
   ```

5. 更新 README 中的版本徽章/状态行（如果写死了版本号）；
6. 确认没有浮动的 `@vN`/`@release/...` Action 引用或 `uvx` 发布工具调用
   （`tests/test_supply_chain.py` 与 CI 会检查）；
7. 如升级 Docker 基础镜像或 `uv` 镜像，按 §1.4 的 digest 流程同步更新
   `Dockerfile`、测试与设计文档，并重新运行两个镜像变体的构建与
   `devtools/check-docker-image.py`；确认 `docker.yml` 发布标签规则
   （`type=pep440`、`latest=auto`、仅稳定版本移动 `latest`、预发布只用明确
   预发布 tag）、仅 `v*` tag 发布、push 前校验 tag 属于 `origin/master`
   历史且版本一致，以及 provenance/SBOM attestation 参数未被意外移除
   （`tests/integration/test_docker_assets.py` 覆盖）。

---

## 3. 发布前门禁

发布前先检查安全加固状态（安全门禁）：

- [ ] 对照 [`security-hardening.md`](security-hardening.md) 确认 S0 项全部已完成；
- [ ] 确认本次发布适用范围内的安全加固项（S1/S2 中与本次变更相关的项）已完成；
- [ ] 如确有原因暂缓，必须在发布记录中写明暂缓项、原因与风险，并同步更新
      [`roadmap.md`](roadmap.md) §4.4 和本文件 §7 发布记录。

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

`devtools/check-wheel.py` 会检查 wheel 的必需数据、禁止内容和 metadata
（名称、Python 下限、版本，以及 `webdav` 可选依赖的 `Provides-Extra` /
`Requires-Dist` 与基础依赖隔离）；`devtools/check-sdist.py` 会检查 sdist 的必需用户
脚本，并拒绝个人笔记、`docs/dev/archive/` 过程文档、`devtools/` 开发脚本、
缓存、覆盖率与数据库文件。
需要人工复核时：

```bash
# wheel 必须包含的数据
unzip -l dist/nas_photosync-*.whl | grep -E 'locales/zh-Hans.json|py.typed|systemd/|udev/'

# wheel 不得包含仓库内容
unzip -l dist/nas_photosync-*.whl | grep -E 'tests/|docs/|scripts/' && exit 1

# sdist 必须包含用户脚本、文档、测试和 Docker 示例
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'scripts/install-udev.sh|docs/README.md|tests/conftest.py|docker/compose.example.yaml'

# sdist 不得包含开发/验证脚本
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'devtools/' && exit 1
```

干净安装冒烟：

```bash
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force dist/nas_photosync-*.whl
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --lang zh-Hans --help
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" doctor --offline
```

基础安装冒烟应确认候选 wheel 正常运行，且对应工具环境没有安装 `httpx`。
WebDAV 后端已作为可选 extra 实现；发布时必须再在另一个干净环境从候选
`dist/` 中的 wheel 安装 `[webdav]` extra（不能只从已发布版本安装），确认
`httpx` 已安装且命令可正常执行：

```bash
WHEEL="$(ls dist/nas_photosync-*.whl)"
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force "$WHEEL"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
# 基础安装的虚拟环境中缺少 httpx 时应导入失败
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[webdav]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-webdav
```

基础安装的 `import httpx` 应失败（无 `httpx`），extra 安装后应成功。不得
回退为从 PyPI 安装最新版本。

Windows 至少要验证：

```powershell
uv tool install nas-photosync
nasphotosync --version
nasphotosync --help
nasphotosync watch --timeout 1
```

> 真实 udev / 读卡器 / NAS 验收仍按 `test-plans/` 执行，不要在发布前临时
> 修改系统挂载或运行破坏性命令。

---

## 4. TestPyPI 演练

1. 在 GitHub Actions 手动运行 `Release`，目标选择 `testpypi`；
2. workflow 会构建、校验并发布到 TestPyPI；
3. 在干净环境验证：

   ```bash
   uv tool install --default-index https://test.pypi.org/simple/ \
     --index https://pypi.org/simple/ --index-strategy unsafe-best-match \
     --force nas-photosync==0.8.0
   nasphotosync --version
   nasphotosync --help
   ```

4. 检查 TestPyPI 页面：README 链接、许可证、Python 版本、分类、文件列表；
5. 发现元数据问题先修代码，重新 bump 一个预发布版本（如 `0.8.0rc2`），
   不要覆盖已上传文件。

---

## 5. 正式发布

1. 确认 `master` 上所有 CI 通过，工作区干净；
2. 打 tag 并推送（需要当次明确授权）：

   ```bash
   git tag -s v0.8.0 -m "NAS PhotoSync 0.8.0"
   git tag -v v0.8.0   # 验证签名
   git push origin v0.8.0
   ```

   如本机未配置签名密钥，可临时使用 `git tag -a`，但应尽快补齐签名策略并在
   发布记录中注明；tag 保护规则与 environment 审批仍必须生效。

3. `release.yml` 仅在 `push` `v*` tag 事件触发正式 PyPI 发布；
   `workflow_dispatch`（`target=testpypi`）只用于 TestPyPI 演练，不会同时
   触发正式发布。构建前先校验 tag 提交位于 `master` 历史，再校验 tag 与版本
   一致，然后构建 → `twine check`（锁定依赖与后端）→ 冒烟后在最后一步生成
   `SHA256SUMS` → 经 `pypi` environment 人工审批、发布前 `sha256sum -c`
   复核后发布 PyPI；`docker.yml` 的 publish job 用完整历史校验 tag 提交位于
   `origin/master` 历史且与版本一致后才登录 GHCR 并构建默认镜像（发布
   `<version>`、`<major>.<minor>`、`:latest`，并附带 provenance `mode=max`
   与 SBOM attestation）；预发布版本（如 `v0.8.0rc1`）只发布明确的
   `:<version>` 预发布 tag，不移动 `:latest` 或 `:<major>.<minor>`；
   不发布官方 `-webdav` tag，WebDAV extra 仅通过本地 `WITH_WEBDAV=1` 构建启用；
4. 在 GitHub Releases 中根据 `CHANGELOG.md` 写发布说明；确认发布前后的
   `SHA256SUMS` 与 PyPI JSON API 中的 `digests.sha256` 一致；
5. 发布后验证：

   ```bash
   uv tool install --force nas-photosync==0.8.0
   pipx install --force nas-photosync==0.8.0
   nasphotosync --version
   ```

6. 在 Linux 桌面执行一次
   `sudo "$(command -v nasphotosync)" system install-udev` + 插卡同步；在无头
   Linux 上先用 `nasphotosync system install-udev --automount --dry-run`
   预览，再以 root 安装并实机验证插卡自动只读挂载与自动卸载；在 Windows
   执行一次 `watch`。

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

- 更新 README 的当前版本/状态说明、`docs/dev/roadmap.md` 第 1 节和 PyPI
  设计文档状态；
- 确认 `CHANGELOG.md` 已保留新版本小节并更新底部 compare 链接（如有 `Unreleased` 小节，清空或移除）；
- 关闭相关 issue / PR，删除已合并的本地分支；
- 记录发布结果：PyPI 版本、日期、TestPyPI 演练结果、实机验收范围。
