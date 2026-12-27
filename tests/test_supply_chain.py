"""
CI、发布与供应链固定契约测试

校验 SEC-04 的供应链加固要求：

- GitHub Actions 的 ``uses:`` 固定到完整 40 位 commit SHA 并保留版本注释；
- 发布/CI 使用锁定的 ``twine`` 与精确版本构建后端，不再使用 ``uvx``；
- 运行时依赖声明兼容上界，避免用户侧解析到不兼容大版本；
- release 工作流校验 tag 源自 ``master``、复核制品 SHA-256，并限制发布权限；
- pre-commit hook ``rev`` 固定 commit SHA，``additional_dependencies`` 使用精确版本；
- Dependabot 每周检查 Actions 与 uv 依赖更新。
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
WORKFLOWS = ("ci.yml", "docker.yml", "release.yml")
PRE_COMMIT = REPO_ROOT / ".pre-commit-config.yaml"
PYPROJECT = REPO_ROOT / "pyproject.toml"
UV_LOCK = REPO_ROOT / "uv.lock"
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
USES_RE = re.compile(r"^\s*uses:\s*(?P<action>\S+)(?:\s+#\s*(?P<comment>.+))?$")
REV_RE = re.compile(r"^\s*rev:\s*(?P<rev>\S+)(?:\s+#\s*(?P<comment>.+))?$")


def _pyproject() -> dict[str, Any]:
    """
    读取并解析 ``pyproject.toml``

    Returns:
        解析后的 TOML 字典
    """
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def _lock_packages() -> dict[str, str]:
    """
    读取 ``uv.lock`` 中包名到版本的映射

    Returns:
        包名到锁定版本的映射
    """
    lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
    return {
        str(package["name"]): str(package["version"])
        for package in lock.get("package", [])
    }


def _workflow_texts() -> dict[str, str]:
    """
    读取全部受管 workflow 文本

    Returns:
        文件名到文件内容的映射
    """
    return {
        name: (WORKFLOW_DIR / name).read_text(encoding="utf-8") for name in WORKFLOWS
    }


def _workflow_data(name: str) -> dict[str, Any]:
    """
    解析单个 workflow 结构

    Args:
        name: workflow 文件名

    Returns:
        解析后的 workflow 字典
    """
    data = yaml.safe_load((WORKFLOW_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflow_yaml_is_valid_and_actions_are_sha_pinned(name: str) -> None:
    """workflow YAML 有效，所有 uses 固定 40 位 SHA 并带版本注释"""
    text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
    assert isinstance(yaml.safe_load(text), dict)

    uses_lines = [line for line in text.splitlines() if "uses:" in line]
    assert uses_lines, name
    for line in uses_lines:
        match = USES_RE.match(line)
        assert match is not None, f"unexpected uses line in {name}: {line}"
        action = match.group("action")
        assert not action.startswith("./"), f"local action not pinned check: {action}"
        assert "@" in action, f"uses without ref in {name}: {action}"
        repo, ref = action.rsplit("@", 1)
        assert SHA_RE.match(ref), f"ref is not 40-char SHA in {name}: {action}"
        comment = match.group("comment")
        assert comment, f"missing version comment in {name}: {line}"
        assert comment.startswith(f"{repo} "), f"vague version comment: {line}"


def test_actions_use_single_sha_per_repository() -> None:
    """同一 Action 仓库在所有 workflow 中固定到同一个 commit SHA"""
    refs_by_repo: dict[str, set[str]] = {}
    for text in _workflow_texts().values():
        for line in text.splitlines():
            if "uses:" not in line:
                continue
            match = USES_RE.match(line)
            assert match is not None
            repo, ref = match.group("action").rsplit("@", 1)
            refs_by_repo.setdefault(repo, set()).add(ref)
    assert refs_by_repo
    inconsistent = {repo: refs for repo, refs in refs_by_repo.items() if len(refs) > 1}
    assert not inconsistent


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflows_do_not_use_uvx(name: str) -> None:
    """workflow 不再通过 uvx 临时解析发布工具"""
    text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
    assert "uvx " not in text
    assert "uvx\t" not in text


def test_ci_and_release_commands_use_locked_environment() -> None:
    """CI/发布中的 uv run 统一带 --locked，uv build 使用锁定的非隔离后端"""
    for name in ("ci.yml", "release.yml"):
        text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("run: uv run "):
                assert "--locked" in stripped, f"unlocked uv run in {name}: {line}"
            if stripped.startswith("run: uv build"):
                assert "--no-build-isolation" in stripped, (
                    f"unlocked build backend in {name}: {line}"
                )
        assert "uv run --locked twine check dist/*" in text
        assert "uv build --no-build-isolation" in text


def test_runtime_dependencies_have_upper_bounds() -> None:
    """运行时依赖（含可选 extra）必须声明兼容上界"""
    pyproject = _pyproject()
    project = pyproject["project"]
    dependencies = [str(dep) for dep in project["dependencies"]]
    for extra_dependencies in project.get("optional-dependencies", {}).values():
        dependencies.extend(str(dep) for dep in extra_dependencies)
    assert dependencies
    for dependency in dependencies:
        specifier = dependency.split(";", 1)[0]
        assert "<" in specifier or "==" in specifier, dependency


def test_setup_uv_version_is_pinned() -> None:
    """所有 setup-uv 步骤固定 uv 版本，避免工具链漂移"""
    for name, text in _workflow_texts().items():
        if "astral-sh/setup-uv@" not in text:
            continue
        data = yaml.safe_load(text)
        for job in data["jobs"].values():
            for step in job.get("steps", []):
                uses = str(step.get("uses", ""))
                if uses.startswith("astral-sh/setup-uv@"):
                    with_config = step.get("with", {})
                    assert str(with_config.get("version")) == "0.13.14", name


def test_build_backend_is_exact_and_locked() -> None:
    """[build-system] 精确固定 uv_build，并由 uv.lock 与 dev 组约束"""
    pyproject = _pyproject()
    requires = pyproject["build-system"]["requires"]
    assert len(requires) == 1
    requirement = str(requires[0])
    assert requirement.startswith("uv_build==")
    assert ">=" not in requirement and "<" not in requirement
    pinned_version = requirement.split("==", 1)[1]

    dev_dependencies = pyproject["dependency-groups"]["dev"]
    assert f"uv-build=={pinned_version}" in dev_dependencies
    assert any(str(dep).startswith("twine") for dep in dev_dependencies)

    packages = _lock_packages()
    assert packages["uv-build"] == pinned_version
    assert "twine" in packages

    # PEP 517 隔离构建不读 uv.lock；workflow 必须使用 --no-build-isolation，
    # 复用 uv sync --locked 按锁文件哈希安装的 dev 组 uv-build。
    for name in ("ci.yml", "release.yml"):
        text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
        assert "uv build --no-build-isolation" in text
        assert "run: uv build\n" not in text


def test_precommit_hooks_pin_sha_and_exact_dependencies() -> None:
    """pre-commit hook rev 固定 SHA，additional_dependencies 使用锁定的精确版本"""
    text = PRE_COMMIT.read_text(encoding="utf-8")
    rev_lines = [line for line in text.splitlines() if "rev:" in line]
    assert rev_lines
    for line in rev_lines:
        match = REV_RE.match(line)
        assert match is not None, f"unexpected rev line: {line}"
        assert SHA_RE.match(match.group("rev")), f"rev is not SHA: {line}"
        assert match.group("comment"), f"missing version comment: {line}"

    config = yaml.safe_load(text)
    packages = _lock_packages()
    repositories = config["repos"]
    non_local = [repo for repo in repositories if repo["repo"] != "local"]
    assert non_local
    for repo in repositories:
        if repo["repo"] == "local":
            continue
        assert SHA_RE.match(str(repo["rev"]))
        for hook in repo["hooks"]:
            for dependency in hook.get("additional_dependencies", []):
                spec = str(dependency)
                assert "==" in spec and not spec.startswith((">=", "<=")), spec
                name, version = spec.split("==", 1)
                normalized = name.replace("_", "-")
                assert packages.get(normalized) == version, spec


def test_precommit_local_hooks_are_cross_platform() -> None:
    """本地 pre-commit hook 通过 uv run 调用项目环境，不硬编码平台相关虚拟环境路径"""
    config = yaml.safe_load(PRE_COMMIT.read_text(encoding="utf-8"))
    local_hooks = [
        hook
        for repo in config["repos"]
        if repo["repo"] == "local"
        for hook in repo["hooks"]
    ]
    assert local_hooks
    for hook in local_hooks:
        entry = str(hook["entry"])
        assert entry.startswith("uv run --locked "), entry
        assert ".venv/" not in entry and ".venv\\" not in entry, entry


def test_ci_covers_windows_313_and_runs_functional_smoke() -> None:
    """Windows CI 覆盖全部受支持 Python 版本，并运行 Linux local 功能冒烟"""
    data = _workflow_data("ci.yml")
    jobs = data["jobs"]
    assert jobs["test-windows"]["strategy"]["matrix"]["python"] == [
        "3.12",
        "3.13",
        "3.14",
    ]
    smoke = jobs["functional-smoke"]
    assert "functional-smoke" in jobs["build"]["needs"]
    steps = smoke["steps"]
    run_steps = [str(step.get("run", "")) for step in steps]
    assert "uv run --locked python devtools/smoke/functional_smoke.py" in run_steps
    setup_uv_steps = [
        step
        for step in steps
        if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")
    ]
    assert len(setup_uv_steps) == 1
    assert str(setup_uv_steps[0]["with"]["version"]) == "0.13.14"


def test_windows_ci_runs_without_pythonutf8_and_ensures_openssl() -> None:
    """Windows 测试作业整体在 PYTHONUTF8=0 下运行，并确保 openssl 可用"""
    data = _workflow_data("ci.yml")
    job = data["jobs"]["test-windows"]
    assert str(job.get("env", {}).get("PYTHONUTF8")) == "0"
    steps = job["steps"]
    step_names = [str(step.get("name", "")) for step in steps]
    assert not any("encoding subset" in name.lower() for name in step_names)
    assert step_names.index("Ensure OpenSSL is available for TLS probe tests") < (
        step_names.index("Pytest without coverage")
    )
    openssl_step = steps[
        step_names.index("Ensure OpenSSL is available for TLS probe tests")
    ]
    openssl_script = str(openssl_step.get("run", ""))
    assert "openssl" in openssl_script.lower() and "GITHUB_PATH" in openssl_script
    pytest_step = steps[step_names.index("Pytest without coverage")]
    assert str(pytest_step.get("run", "")) == "uv run --locked pytest --no-cov"


def test_release_workflow_checks_tag_ancestry_and_checksums() -> None:
    """release 工作流校验 tag 祖先关系、生成并在发布前复核 SHA-256 校验和"""
    data = _workflow_data("release.yml")
    jobs = data["jobs"]

    build_steps = jobs["build"]["steps"]
    checkout = next(
        step
        for step in build_steps
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout["with"]["fetch-depth"] == 0
    build_text = yaml.safe_dump(build_steps, allow_unicode=True)
    assert "git merge-base --is-ancestor" in build_text
    assert "origin/master" in build_text
    assert "sha256sum dist/*.whl dist/*.tar.gz > SHA256SUMS" in build_text
    assert "Upload checksums" in build_text

    step_names = [str(step.get("name")) for step in build_steps]
    assert step_names.index("Verify tag commit is on master") < step_names.index(
        "Sync dependencies"
    )
    assert step_names.index("Generate SHA-256 checksums") > step_names.index(
        "Install wheel smoke test"
    )
    assert step_names.index("Upload distributions") > step_names.index(
        "Generate SHA-256 checksums"
    )

    testpypi_if = str(jobs["publish-testpypi"]["if"])
    assert "github.event_name == 'workflow_dispatch'" in testpypi_if
    assert "github.event.inputs.target == 'testpypi'" in testpypi_if
    pypi_if = str(jobs["publish-pypi"]["if"])
    assert "github.event_name == 'push'" in pypi_if
    assert "startsWith(github.ref, 'refs/tags/v')" in pypi_if

    for job_name in ("publish-testpypi", "publish-pypi"):
        job = jobs[job_name]
        assert job["permissions"] == {"id-token": "write"}
        assert job["environment"]["name"] in {"testpypi", "pypi"}
        job_text = yaml.safe_dump(job["steps"], allow_unicode=True)
        assert "name: checksums" in job_text
        assert "sha256sum -c SHA256SUMS" in job_text


def test_dependabot_config_covers_actions_and_uv() -> None:
    """Dependabot 每周检查 GitHub Actions 与 uv 依赖更新"""
    data = yaml.safe_load(DEPENDABOT.read_text(encoding="utf-8"))
    assert data["version"] == 2
    updates = data["updates"]
    ecosystems = {entry["package-ecosystem"] for entry in updates}
    assert {"github-actions", "uv"} <= ecosystems
    for entry in updates:
        assert entry["directory"] == "/"
        assert entry["schedule"]["interval"] == "weekly"
