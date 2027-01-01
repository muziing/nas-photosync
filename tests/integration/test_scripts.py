"""
脚本与部署单元检查

本文件覆盖 ``scripts/`` 下的用户部署脚本、systemd/udev 单元，以及
``devtools/`` 下的开发/验收工具，尽量把原先只能手工执行的基础检查纳入
pytest：

- shell 语法与 shellcheck；
- systemd 单元按当前环境渲染后的语法、ExecStart 路径和 timer 日历；
- udev 规则语法与触发属性；
- Windows 测试配置模板的占位符与 ``Config`` 解析；
- 安装/卸载脚本在 mount namespace 中的冒烟流程；
- PowerShell 语法（仅在安装了 pwsh 时执行）。

``devtools/`` 不随 sdist 分发；从 sdist 运行测试时相关用例自动跳过。
真实相机卡、真实 NAS 和 Windows 实机验收仍按
``docs/dev/test-plans/windows-test-plan.md`` 与
``docs/dev/development.md`` 手工执行。
"""

from __future__ import annotations

import getpass
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from nas_photosync.app import system as system_integration
from nas_photosync.app.config import Config

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
TEMPLATE_ROOT = PROJECT_ROOT / "src" / "nas_photosync"
SYSTEMD_TEMPLATE_DIR = TEMPLATE_ROOT / "systemd"
UDEV_RULE = TEMPLATE_ROOT / "udev" / "99-nas-photosync.rules"
AUTOMOUNT_TEMPLATE = (
    SYSTEMD_TEMPLATE_DIR / "nas-photosync-trigger@.service.d" / "50-automount.conf"
)
DEV_SCRIPTS_DIR = PROJECT_ROOT / "devtools"
WINDOWS_DEV_DIR = DEV_SCRIPTS_DIR / "smoke" / "windows"
DEV_SCRIPTS_AVAILABLE = DEV_SCRIPTS_DIR.is_dir()

SHELL_SCRIPTS = sorted(SCRIPTS_DIR.glob("*.sh")) + sorted(
    (SCRIPTS_DIR / "i18n").glob("*.sh")
)
PYTHON_SCRIPTS = sorted(
    path for path in DEV_SCRIPTS_DIR.rglob("*.py") if "__pycache__" not in path.parts
)
# 独立可执行入口位于各子目录，共享包模块没有 shebang。
STANDALONE_PYTHON_SCRIPTS = sorted(
    path
    for path in DEV_SCRIPTS_DIR.rglob("*.py")
    if "__pycache__" not in path.parts
    and path.read_text(encoding="utf-8").startswith("#!")
)
UNIT_FILES = sorted(SYSTEMD_TEMPLATE_DIR.glob("*.service")) + sorted(
    SYSTEMD_TEMPLATE_DIR.glob("*.timer")
)
ALL_TEMPLATE_FILES = [UDEV_RULE, *UNIT_FILES, AUTOMOUNT_TEMPLATE]
TEMPLATE_TOKEN_RE = re.compile(r"@[A-Z][A-Z0-9_]*@")
SUPPORTED_TEMPLATE_TOKENS = {
    "@CLI_COMMAND@",
    "@CLI_BIN_DIR@",
    "@RUN_USER@",
    "@RUN_GROUP@",
    "@RUN_HOME@",
    "@UDEV_HELPER@",
}

WINDOWS_TEMPLATE = WINDOWS_DEV_DIR / "config.win-e2e.example.yaml"
LINUX_SMOKE_SCRIPT = DEV_SCRIPTS_DIR / "smoke" / "linux_smoke.py"
FUNCTIONAL_SMOKE_SCRIPT = DEV_SCRIPTS_DIR / "smoke" / "functional_smoke.py"
WINDOWS_FUNCTIONAL_SMOKE_SCRIPT = WINDOWS_DEV_DIR / "run-win-functional-smoke.ps1"

# 开发脚本不进入 sdist；从 sdist 运行测试时跳过仅依赖这些脚本的用例
requires_dev_scripts = pytest.mark.skipif(
    not DEV_SCRIPTS_AVAILABLE,
    reason="开发脚本目录 devtools 不随 sdist 分发",
)
WINDOWS_TEMPLATE_PLACEHOLDERS = {
    "__KEY_PATH__",
    "__KNOWN_HOSTS__",
    "__NAS_HOST__",
    "__NAS_PORT__",
    "__NAS_USER__",
    "__REMOTE_ROOT__",
    "__TEST_ROOT__",
}


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """执行外部命令并返回文本结果，不自动抛异常。"""
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        timeout=timeout,
    )


def _current_group() -> str:
    """返回当前用户的主组名；Windows 上返回占位值。"""
    if sys.platform == "win32":
        return "users"
    import grp

    return grp.getgrgid(os.getgid()).gr_name


def _render_context() -> system_integration.SystemContext:
    """构造使用项目虚拟环境 Python 的 Python 渲染上下文。"""
    return system_integration.SystemContext(
        executable=PROJECT_ROOT / ".venv" / "bin" / "python",
        user=getpass.getuser(),
        group=_current_group(),
        home=Path.home(),
    )


def _render_automount_dropin(target_dir: Path) -> Path:
    """用包内渲染器把 automount drop-in 渲染到临时 systemd 目录。"""
    destination = target_dir / "nas-photosync-trigger@.service.d" / "50-automount.conf"
    destination.parent.mkdir(parents=True, exist_ok=True)
    rendered = system_integration.render_template(
        AUTOMOUNT_TEMPLATE.read_text(encoding="utf-8"),
        _render_context(),
    )
    destination.write_text(rendered, encoding="utf-8")
    return destination


def _render_units(target_dir: Path) -> list[Path]:
    """用包内渲染器把单元模板渲染到临时目录。"""
    context = _render_context()
    rendered: list[Path] = []

    for unit in UNIT_FILES:
        text = system_integration.render_template(
            unit.read_text(encoding="utf-8"),
            context,
        )
        destination = target_dir / unit.name
        destination.write_text(text, encoding="utf-8")
        rendered.append(destination)

    return rendered


@pytest.mark.parametrize("script", SHELL_SCRIPTS, ids=lambda path: path.name)
def test_shell_syntax(script: Path) -> None:
    """每个 shell 脚本都必须通过 bash -n 语法检查。"""
    if sys.platform == "win32":
        pytest.skip("部署 shell 脚本仅适用于 Linux")

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    result = _run([bash, "-n", str(script)])
    assert result.returncode == 0, result.stderr


def test_shellcheck() -> None:
    """shell 脚本不能有 warning 级别的 shellcheck 问题。"""
    if sys.platform == "win32":
        pytest.skip("部署 shell 脚本仅适用于 Linux")

    shellcheck = shutil.which("shellcheck")
    if shellcheck is None:
        pytest.skip("未找到 shellcheck")

    result = _run(
        [shellcheck, "-S", "warning", *[str(script) for script in SHELL_SCRIPTS]]
    )
    assert result.returncode == 0, result.stdout + result.stderr


@requires_dev_scripts
@pytest.mark.parametrize("script", PYTHON_SCRIPTS, ids=lambda path: path.name)
def test_python_script_compiles(script: Path) -> None:
    """devtools 下的 Python 文件必须能被 compile 解析。"""
    compile(script.read_text(encoding="utf-8"), str(script), "exec")


@requires_dev_scripts
@pytest.mark.parametrize(
    "script", STANDALONE_PYTHON_SCRIPTS, ids=lambda path: path.name
)
def test_python_script_protects_stdio(script: Path) -> None:
    """devtools 独立脚本必须通过直接或共享适配器保护标准流。"""
    text = script.read_text(encoding="utf-8")
    protected = (
        'reconfigure(errors="replace")' in text
        or "from smoke.platform import configure_stdio" in text
    )
    assert protected, (
        f"{script.name} 需要标准流 errors='replace' 保护以兼容非 UTF-8 控制台"
    )


@requires_dev_scripts
def test_precommit_pytest_runner_enables_xdist(monkeypatch) -> None:
    """pre-commit pytest 入口启用 xdist 多核并行并保留 UTF-8 环境"""
    path = DEV_SCRIPTS_DIR / "checks" / "run-precommit-pytest.py"
    spec = importlib.util.spec_from_file_location("run_precommit_pytest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    captured: dict[str, object] = {}

    def fake_run(command, *, env, check):
        captured["command"] = command
        captured["env"] = env
        captured["check"] = check
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.main([]) == 0
    command = captured["command"]
    assert isinstance(command, list)
    assert command[:4] == [sys.executable, "-m", "pytest", "tests/"]
    assert command[command.index("-n") + 1] == "auto"
    assert command[command.index("--dist") + 1] == "loadfile"
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["PYTHONUTF8"] == "1"
    assert captured["check"] is False


@requires_dev_scripts
def test_check_windows_compat_script(tmp_path: Path) -> None:
    """Windows 兼容性静态检查能通过当前测试并发现非法 UTF-8 收集阶段调用"""
    script = DEV_SCRIPTS_DIR / "checks" / "check-windows-compat.py"
    result = _run([sys.executable, "-X", "utf8", str(script)], cwd=PROJECT_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr

    bad = tmp_path / "test_bad.py"
    bad.write_text(
        "import os\nCASES = [os.fsdecode(b'bad\\xff.JPG')]\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(bad)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "fsdecode" in result.stderr

    clean = tmp_path / "test_clean.py"
    clean.write_text(
        "import pytest\n"
        "posix_only = pytest.mark.skipif(False, reason='demo')\n"
        "@posix_only\n"
        "def test_ok():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(clean)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    bad_posix = tmp_path / "test_bad_posix.py"
    bad_posix.write_text(
        "from pathlib import Path\n"
        "def test_validator():\n"
        "    validate_local_directory('/nonexistent/x', 'p')\n"
        "def test_absolute():\n"
        "    target = Path('/tmp/x')\n"
        "    assert target.is_absolute()\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(bad_posix)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert result.stderr.count("POSIX-root") == 2

    bad_powershell = tmp_path / "test_bad_powershell.py"
    bad_powershell.write_text(
        "import subprocess\n"
        "def test_ps():\n"
        "    subprocess.run(\n"
        "        ['powershell', '-Command', 'Write-Output x'],\n"
        "        capture_output=True,\n"
        "        text=True,\n"
        "        encoding='utf-8',\n"
        "    )\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(bad_powershell)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "powershell" in result.stderr.lower()

    bad_python = tmp_path / "test_bad_python_subprocess.py"
    bad_python.write_text(
        "import subprocess\n"
        "import sys\n"
        "def test_py():\n"
        "    subprocess.run(\n"
        "        [sys.executable, '-c', 'print(1)'],\n"
        "        capture_output=True,\n"
        "        text=True,\n"
        "        encoding='utf-8',\n"
        "    )\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(bad_python)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "-X" in result.stderr and "utf8" in result.stderr


@requires_dev_scripts
def test_check_docstrings_script(tmp_path: Path) -> None:
    """docstring 检查器必须通过当前源码，并能发现缺失 docstring。"""
    script = DEV_SCRIPTS_DIR / "checks" / "check-docstrings.py"
    result = _run([sys.executable, "-X", "utf8", str(script)], cwd=PROJECT_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr

    sample = tmp_path / "sample.py"
    sample.write_text("def missing_docstring():\n    pass\n", encoding="utf-8")
    result = _run(
        [sys.executable, "-X", "utf8", str(script), str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "missing_docstring" in result.stdout
    assert "<module>" in result.stdout


def _load_devtool_module(name: str, relative: str):
    """按路径加载 devtools 下的检查脚本模块"""
    path = DEV_SCRIPTS_DIR / relative
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@requires_dev_scripts
def test_check_version_script(tmp_path: Path, monkeypatch, capsys) -> None:
    """版本检查器覆盖一致、--expect、内容不一致与缺失文件分支"""
    module = _load_devtool_module("check_version", "checks/check-version.py")
    pyproject = tmp_path / "pyproject.toml"
    version_file = tmp_path / "version.py"
    pyproject.write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")
    version_file.write_text('__version__ = "1.2.3"\n', encoding="utf-8")
    monkeypatch.setattr(module, "PYPROJECT", pyproject)
    monkeypatch.setattr(module, "VERSION_FILE", version_file)

    assert module.read_pyproject_version() == "1.2.3"
    assert module.read_package_version() == "1.2.3"
    assert module.main([]) == 0
    assert "version OK: 1.2.3" in capsys.readouterr().out
    assert module.main(["--expect", "1.2.3"]) == 0
    capsys.readouterr()

    assert module.main(["--expect", "1.2.4"]) == 1
    assert "version mismatch" in capsys.readouterr().err

    version_file.write_text('__version__ = "1.2.4"\n', encoding="utf-8")
    assert module.main([]) == 1
    assert "version mismatch" in capsys.readouterr().err

    version_file.write_text('__version__ = "1.2.3"\n', encoding="utf-8")
    pyproject.unlink()
    assert module.main([]) == 1
    assert "cannot read version" in capsys.readouterr().err


@requires_dev_scripts
def test_check_coverage_script(tmp_path: Path, monkeypatch, capsys) -> None:
    """覆盖率门禁覆盖跳过、缺少数据、阈值失败与通过分支"""
    module = _load_devtool_module("check_coverage", "checks/check-coverage.py")
    monkeypatch.setattr(sys, "platform", "win32")
    assert module.main() == 0
    assert "跳过" in capsys.readouterr().out

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.chdir(tmp_path)
    assert module.main() == 2
    assert "未找到 .coverage" in capsys.readouterr().out

    data_file = tmp_path / ".coverage"
    data_file.write_bytes(b"placeholder")
    totals: dict[str, object] = {}

    class FakeCoverage:
        """只写出受控 JSON 覆盖率数据的替身"""

        def __init__(self, data_file: str) -> None:
            self.data_file = data_file

        def load(self) -> None:
            """替身无需真正加载覆盖率数据"""

        def json_report(self, outfile: str) -> None:
            """写出测试指定的 totals"""
            Path(outfile).write_text(json.dumps({"totals": totals}), encoding="utf-8")

    monkeypatch.setattr(module, "Coverage", FakeCoverage)
    assert module.main() == 2
    assert "覆盖率数据为空" in capsys.readouterr().out

    totals.update({"num_statements": 100, "covered_lines": 99})
    assert module.main() == 2
    assert "未包含分支数据" in capsys.readouterr().out

    totals.update({"num_branches": 100, "covered_branches": 98})
    assert module.main() == 1
    assert "分支覆盖率低于门禁" in capsys.readouterr().out

    totals.update({"covered_lines": 98})
    assert module.main() == 1
    assert "行覆盖率低于门禁" in capsys.readouterr().out

    totals.update({"covered_lines": 99, "covered_branches": 99})
    assert module.main() == 0
    assert "要求 >= 99.0%" in capsys.readouterr().out


@requires_dev_scripts
def test_run_shellcheck_script(monkeypatch, tmp_path: Path, capsys) -> None:
    """shellcheck 包装脚本覆盖平台跳过、工具缺失、空脚本与执行分支"""
    module = _load_devtool_module("run_shellcheck", "checks/run-shellcheck.py")
    monkeypatch.setattr(sys, "platform", "win32")
    assert module.main([]) == 0
    assert "跳过" in capsys.readouterr().err

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)
    assert module.main([]) == 0
    assert "未找到 shellcheck" in capsys.readouterr().err

    monkeypatch.setattr(module.shutil, "which", lambda _name: "/usr/bin/shellcheck")
    monkeypatch.setattr(module, "SCRIPTS_DIR", tmp_path / "empty")
    called: list[list[str]] = []
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda command, check: called.append(command) or SimpleNamespace(returncode=7),
    )
    assert module.main([]) == 0
    assert called == []

    script = tmp_path / "example.sh"
    assert module._target_scripts([str(script)]) == [script]
    assert module.main([str(script)]) == 7
    assert called == [
        [
            "/usr/bin/shellcheck",
            "-S",
            "warning",
            str(script),
        ]
    ]


@requires_dev_scripts
def test_check_docs_script(tmp_path: Path) -> None:
    """文档检查器必须通过当前文档，并能发现缺失元数据与失效仓库路径。"""
    script = DEV_SCRIPTS_DIR / "checks" / "check-docs.py"
    result = _run([sys.executable, "-X", "utf8", str(script)], cwd=PROJECT_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    bad_doc = docs_dir / "bad.md"
    bad_doc.write_text(
        "# 示例文档\n\n"
        "> 文档类型：示例\n"
        "> 状态：当前\n"
        "> 最后更新：2026-13-40\n\n"
        "引用 `src/nas_photosync/missing.py` 与 `tests/sync/`。\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "不是合法日期" in result.stdout
    assert "src/nas_photosync/missing.py" in result.stdout

    bad_doc.write_text(
        "# 示例文档\n\n"
        "> 文档类型：示例\n"
        "> 状态：当前\n"
        "> 最后更新：2026-12-23\n\n"
        "```text\nsrc/nas_photosync/missing.py\n```\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    # 中英文镜像代码块语言不一致必须被报告
    user_docs = docs_dir / "user"
    user_docs.mkdir()
    zh_doc = user_docs / "guide.md"
    en_doc = user_docs / "guide.en.md"
    zh_doc.write_text(
        "# 指南\n\n"
        "> 文档类型：示例\n"
        "> 状态：当前\n"
        "> 最后更新：2026-12-23\n\n"
        "```bash\nnasphotosync --help\n```\n",
        encoding="utf-8",
    )
    en_doc.write_text(
        "# Guide\n\n"
        "> Document type: example\n"
        "> Status: current\n"
        "> Last updated: 2026-12-23\n\n"
        "```yaml\nkey: value\n```\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "围栏代码块语言或数量不一致" in result.stdout

    en_doc.write_text(
        "# Guide\n\n"
        "> Document type: example\n"
        "> Status: current\n"
        "> Last updated: 2026-12-23\n\n"
        "```bash\nnasphotosync --help\n```\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    # 围栏代码块缺少语言标记必须被报告
    bad_doc.write_text(
        "# 示例文档\n\n"
        "> 文档类型：示例\n"
        "> 状态：当前\n"
        "> 最后更新：2026-12-23\n\n"
        "```\nnasphotosync --help\n```\n",
        encoding="utf-8",
    )
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--root", str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "缺少语言标记" in result.stdout


@requires_dev_scripts
def test_check_sdist_script_detects_forbidden_content(tmp_path: Path) -> None:
    """sdist 检查器必须拒绝个人笔记、过程文档和开发脚本。"""
    archive = tmp_path / "nas_photosync-0.0.0.tar.gz"
    files = {
        "nas_photosync-0.0.0/PKG-INFO": "Name: nas-photosync\n",
        "nas_photosync-0.0.0/docs/dev/archive/local-notes.md": "private\n",
        "nas_photosync-0.0.0/devtools/checks/check-version.py": "# dev tool\n",
    }
    with tarfile.open(archive, "w:gz") as handle:
        for name, content in files.items():
            path = tmp_path / "payload"
            path.write_text(content, encoding="utf-8")
            handle.add(path, arcname=name)
    script = DEV_SCRIPTS_DIR / "release" / "check-sdist.py"
    result = _run(
        [sys.executable, "-X", "utf8", str(script), str(archive)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "forbidden sdist content: docs/dev/archive/local-notes.md" in result.stderr
    assert "forbidden sdist content: devtools/checks/check-version.py" in result.stderr


def test_systemd_units_verify(tmp_path: Path) -> None:
    """按当前环境渲染后的 unit 与 automount drop-in 必须通过 verify。"""
    if sys.platform != "linux":
        pytest.skip("systemd 检查仅适用于 Linux")

    systemd_analyze = shutil.which("systemd-analyze")
    if systemd_analyze is None:
        pytest.skip("未找到 systemd-analyze")
    if not (PROJECT_ROOT / ".venv" / "bin" / "python").exists():
        pytest.skip("未找到 .venv，跳过 ExecStart 可执行文件检查")

    units = _render_units(tmp_path)
    _render_automount_dropin(tmp_path)
    result = _run(
        [
            systemd_analyze,
            "verify",
            "--man=no",
            "--generators=no",
            *[str(unit) for unit in units],
        ],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_unit_execstart_paths_exist(tmp_path: Path) -> None:
    """渲染后的 ExecStart/ExecStartPre/ExecStopPost 路径必须真实存在。"""
    if sys.platform != "linux":
        pytest.skip("systemd 路径检查仅适用于 Linux")

    units = [*_render_units(tmp_path), _render_automount_dropin(tmp_path)]
    prefixes = (
        "ExecStart=",
        "ExecStartPre=",
        "ExecStartPost=",
        "ExecStopPost=",
    )
    for unit in units:
        if not (PROJECT_ROOT / ".venv" / "bin" / "python").exists():
            pytest.skip("未找到 .venv，跳过 ExecStart 可执行文件检查")
        for line in unit.read_text(encoding="utf-8").splitlines():
            if not line.startswith(prefixes):
                continue
            value = line.split("=", 1)[1].strip()
            command = value.split()[0].lstrip("+-!:")
            assert Path(command).exists(), f"{unit.name} 引用了不存在的 {command}"


def test_timer_calendar_expressions() -> None:
    """timer 的 OnCalendar 表达式必须能被 systemd-analyze calendar 解析。"""
    if sys.platform != "linux":
        pytest.skip("systemd 检查仅适用于 Linux")

    systemd_analyze = shutil.which("systemd-analyze")
    if systemd_analyze is None:
        pytest.skip("未找到 systemd-analyze")

    for timer in sorted(SYSTEMD_TEMPLATE_DIR.glob("*.timer")):
        for line in timer.read_text(encoding="utf-8").splitlines():
            if not line.startswith("OnCalendar="):
                continue
            expression = line.removeprefix("OnCalendar=")
            result = _run([systemd_analyze, "calendar", expression])
            assert result.returncode == 0, (
                f"{timer.name} 的 OnCalendar={expression} 无法解析：{result.stderr}"
            )


def test_udev_rules_verify() -> None:
    """udev 规则文件必须通过 udevadm verify。"""
    if sys.platform != "linux":
        pytest.skip("udev 检查仅适用于 Linux")

    udevadm = shutil.which("udevadm")
    if udevadm is None:
        pytest.skip("未找到 udevadm")

    probe = _run([udevadm, "verify", "--help"])
    if probe.returncode != 0:
        pytest.skip("当前 udevadm 不支持 verify")

    result = _run([udevadm, "verify", str(UDEV_RULE)])
    assert result.returncode == 0, result.stdout + result.stderr


def test_udev_rules_trigger_service() -> None:
    """所有 udev 规则都应触发 nas-photosync-trigger@%k.service。"""
    text = UDEV_RULE.read_text(encoding="utf-8")
    trigger = 'SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"'
    assert text.count(trigger) == 5


def test_scripts_have_no_duplicate_templates() -> None:
    """系统集成模板只能存在于包内，scripts/ 不得保留副本。"""
    assert list(SCRIPTS_DIR.glob("*.service")) == []
    assert list(SCRIPTS_DIR.glob("*.timer")) == []
    assert list(SCRIPTS_DIR.glob("*.rules")) == []
    assert not (SCRIPTS_DIR / "nas-photosync-trigger@.service.d").exists()


def test_template_placeholder_contract() -> None:
    """所有模板只能使用 Python 与 Shell 共同支持的占位符。"""
    found: set[str] = set()
    for template in ALL_TEMPLATE_FILES:
        found.update(TEMPLATE_TOKEN_RE.findall(template.read_text(encoding="utf-8")))
    assert found <= SUPPORTED_TEMPLATE_TOKENS


def test_python_render_all_templates_without_leftover() -> None:
    """Python 渲染器能处理全部模板且不残留占位符。"""
    context = _render_context()
    for template in ALL_TEMPLATE_FILES:
        rendered = system_integration.render_template(
            template.read_text(encoding="utf-8"),
            context,
        )
        assert TEMPLATE_TOKEN_RE.search(rendered) is None, template.name


def test_automount_root_prefix_has_no_user_writable_paths() -> None:
    """root 前缀使用干净 PATH 与固定 root helper，不包含用户可写 CLI 路径。"""
    template_text = AUTOMOUNT_TEMPLATE.read_text(encoding="utf-8")
    assert "@CLI_COMMAND@" not in template_text
    assert "@CLI_BIN_DIR@" not in template_text

    context = _render_context()
    rendered = system_integration.render_template(template_text, context)
    root_lines = [
        line
        for line in rendered.splitlines()
        if line.startswith(("ExecStartPre=+", "ExecStopPost=+"))
    ]
    assert len(root_lines) == 2
    helper = str(context.udev_helper)
    for line in root_lines:
        assert line.startswith(
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
        ) or line.startswith(
            "ExecStopPost=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
        )
        assert helper in line
        assert str(context.executable) not in line
        assert str(context.executable_dir) not in line
        assert ".venv" not in line
        assert "@CLI_BIN_DIR@" not in line

    trigger = system_integration.render_template(
        (SYSTEMD_TEMPLATE_DIR / "nas-photosync-trigger@.service").read_text(
            encoding="utf-8"
        ),
        context,
    )
    assert "@CLI_BIN_DIR@" not in trigger
    assert "Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin" in trigger
    assert f"Environment=PATH={context.executable_dir}" not in trigger


@requires_dev_scripts
@pytest.mark.parametrize(
    "script", [LINUX_SMOKE_SCRIPT, FUNCTIONAL_SMOKE_SCRIPT], ids=lambda path: path.name
)
def test_functional_smoke_script_help(script: Path) -> None:
    """Linux 兼容入口与跨平台冒烟入口 --help 均可运行并展示关键参数"""
    result = _run(
        [sys.executable, "-X", "utf8", str(script), "--help"],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for option in (
        "--backends",
        "--real-card",
        "--sftp-remote-root",
        "--webdav-remote-root",
        "--keep",
    ):
        assert option in result.stdout


@requires_dev_scripts
def test_smoke_remote_root_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    """冒烟核心只接受包含 smoke 的隔离远程根路径"""
    monkeypatch.syspath_prepend(str(DEV_SCRIPTS_DIR))
    from smoke.models import SmokeError
    from smoke.remotes import validate_remote_root

    for unsafe in (
        "/",
        "/volume1/Photos/example",
        "relative/smoke",
        "/tmp/../smoke",
    ):
        with pytest.raises(SmokeError):
            validate_remote_root(unsafe, "root")

    assert (
        validate_remote_root("/volume1/.nas-photosync-smoke-20261223/", "root")
        == "/volume1/.nas-photosync-smoke-20261223"
    )


@requires_dev_scripts
def test_smoke_remotes_pure_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    """冒烟远程辅助的布尔解析与参数解析路径可独立测试"""
    monkeypatch.syspath_prepend(str(DEV_SCRIPTS_DIR))
    from smoke.models import SmokeError
    from smoke.remotes import _parse_bool, resolve_sftp_settings

    assert _parse_bool(True, False) is True
    assert _parse_bool(False, True) is False
    assert _parse_bool("true", False) is False
    assert _parse_bool(None, True) is True

    base = SimpleNamespace(
        backends=["local"],
        sftp_config=None,
        sftp_host=None,
        sftp_user=None,
        sftp_port=None,
        sftp_key=None,
        sftp_known_hosts=None,
        sftp_remote_root="/volume1/.nas-photosync-smoke-test",
    )
    assert resolve_sftp_settings(base) is None

    args = SimpleNamespace(**vars(base))
    args.backends = ["sftp"]
    with pytest.raises(SmokeError, match="SFTP 主机"):
        resolve_sftp_settings(args)


@requires_dev_scripts
def test_smoke_remote_settings_parse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """冒烟 SFTP/WebDAV 参数解析接受有效配置并拒绝明文 HTTP"""
    monkeypatch.syspath_prepend(str(DEV_SCRIPTS_DIR))
    from smoke.models import SftpSettings, SmokeError
    from smoke.remotes import resolve_sftp_settings, resolve_webdav_settings

    key = tmp_path / "id_ed25519"
    known_hosts = tmp_path / "known_hosts"
    key.write_text("key", encoding="utf-8")
    known_hosts.write_text("host", encoding="utf-8")
    sftp_args = SimpleNamespace(
        backends=["sftp"],
        sftp_config=None,
        sftp_host="nas.local",
        sftp_user="user",
        sftp_port=2222,
        sftp_key=str(key),
        sftp_known_hosts=str(known_hosts),
        sftp_remote_root="/volume1/.nas-photosync-smoke-test",
    )
    sftp = resolve_sftp_settings(sftp_args)
    assert isinstance(sftp, SftpSettings)
    assert sftp.host == "nas.local"
    assert sftp.port == 2222

    bad_port = SimpleNamespace(**vars(sftp_args))
    bad_port.sftp_port = 0
    with pytest.raises(SmokeError, match="1-65535"):
        resolve_sftp_settings(bad_port)

    no_root = SimpleNamespace(**vars(sftp_args))
    no_root.sftp_remote_root = ""
    with pytest.raises(SmokeError, match="sftp-remote-root"):
        resolve_sftp_settings(no_root)

    webdav_args = SimpleNamespace(
        backends=["webdav"],
        webdav_config=None,
        webdav_url="https://nas.example.test:5006/",
        webdav_user="user",
        webdav_password_file="/tmp/webdav.pass",
        webdav_ca_file="",
        webdav_server_name="",
        webdav_remote_root="/WebDAVTest/.nas-photosync-smoke-test",
    )
    webdav = resolve_webdav_settings(webdav_args)
    assert webdav is not None
    assert webdav.url == "https://nas.example.test:5006/"
    assert webdav.verify_tls is True

    plain_http = SimpleNamespace(**vars(webdav_args))
    plain_http.webdav_url = "http://nas.example.test:5006/"
    with pytest.raises(SmokeError, match="明文 HTTP"):
        resolve_webdav_settings(plain_http)

    webdav_args.backends = ["local"]
    assert resolve_webdav_settings(webdav_args) is None


@requires_dev_scripts
def test_windows_functional_smoke_wrapper() -> None:
    """Windows 功能冒烟包装只设置编码并完整转发共享入口参数"""
    assert WINDOWS_FUNCTIONAL_SMOKE_SCRIPT.is_file()
    data = WINDOWS_FUNCTIONAL_SMOKE_SCRIPT.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    assert "$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)" in text
    assert "[Console]::OutputEncoding = $Utf8NoBom" in text
    assert "[Console]::InputEncoding = $Utf8NoBom" in text
    assert "$OutputEncoding = $Utf8NoBom" in text
    assert "$env:PYTHONUTF8 = '1'" in text
    assert "devtools/smoke/functional_smoke.py" in text
    assert "ValueFromRemainingArguments" in text
    assert (
        "@('run', 'python', 'devtools/smoke/functional_smoke.py', "
        "'--backends', $Backends)"
    ) in text
    for parameter, flag in (
        ("TestRoot", "--test-root"),
        ("RealCard", "--real-card"),
        ("SftpConfig", "--sftp-config"),
        ("SftpRemoteRoot", "--sftp-remote-root"),
        ("WebdavConfig", "--webdav-config"),
        ("WebdavRemoteRoot", "--webdav-remote-root"),
        ("Keep", "--keep"),
        ("VerboseOutput", "--verbose"),
    ):
        assert f"${parameter}" in text
        assert flag in text
    assert "--command-timeout" in text and "$CommandTimeout" in text
    assert "$Arguments += $ExtraArgs" in text
    assert "if ($null -eq $Code)" in text
    assert "exit $Code" in text


@requires_dev_scripts
def test_smoke_cleanup_keep_and_marker_protection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """冒烟脚本失败时清理、--keep 保留与标记缺失拒绝删除均符合约定"""
    monkeypatch.syspath_prepend(str(DEV_SCRIPTS_DIR))
    from smoke import cli as smoke_cli
    from smoke.models import MARKER_NAME, SmokeError

    monkeypatch.setattr(
        smoke_cli,
        "detect_cli_command",
        lambda: [sys.executable, "-m", "nas_photosync"],
    )

    def fail_local(runner, _aux) -> None:
        """模拟本地检查失败。"""
        raise SmokeError("模拟失败")

    monkeypatch.setattr(smoke_cli, "run_local_checks", fail_local)

    failure_root = tmp_path / "failure-root"
    assert smoke_cli.main(["--test-root", str(failure_root)]) == 1
    assert not failure_root.exists()

    keep_root = tmp_path / "keep-root"
    assert smoke_cli.main(["--test-root", str(keep_root), "--keep"]) == 1
    assert (keep_root / MARKER_NAME).is_file()
    shutil.rmtree(keep_root)

    marker_root = tmp_path / "marker-root"

    def remove_marker_and_fail(runner, _aux) -> None:
        """移除标记文件后模拟失败，清理必须拒绝删除目录。"""
        (runner.root / MARKER_NAME).unlink()
        raise SmokeError("模拟标记缺失")

    monkeypatch.setattr(smoke_cli, "run_local_checks", remove_marker_and_fail)
    assert smoke_cli.main(["--test-root", str(marker_root)]) == 1
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert marker_root.exists()
    assert "拒绝删除" in output
    shutil.rmtree(marker_root)


@requires_dev_scripts
def test_smoke_cli_rejects_invalid_args_and_unsafe_test_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """冒烟入口对非法后端、非空测试根与危险远程根返回参数错误"""
    monkeypatch.syspath_prepend(str(DEV_SCRIPTS_DIR))
    from smoke import cli as smoke_cli
    from smoke.models import SmokeError
    from smoke.remotes import validate_remote_root

    assert smoke_cli.main(["--backends", "local,bogus"]) == 2
    assert smoke_cli.main(["--command-timeout", "0"]) == 2

    non_empty = tmp_path / "non-empty-root"
    non_empty.mkdir()
    (non_empty / "keep.txt").write_text("user file\n", encoding="utf-8")
    assert smoke_cli.main(["--test-root", str(non_empty)]) == 2
    assert (non_empty / "keep.txt").read_text(encoding="utf-8") == "user file\n"

    for unsafe in (
        "/",
        "relative/smoke",
        "/tmp/../smoke",
        "/volume1/Photos/example",
        "/tmp/smoke\x00bad",
    ):
        with pytest.raises(SmokeError):
            validate_remote_root(unsafe, "root")
    assert (
        validate_remote_root("/volume1/.Nas-PhotoSync-SMOKE-20261225/", "root")
        == "/volume1/.Nas-PhotoSync-SMOKE-20261225"
    )


@requires_dev_scripts
@pytest.mark.skipif(sys.platform != "linux", reason="Linux 功能冒烟仅适用于 Linux")
def test_linux_smoke_script_local_flow(tmp_path: Path) -> None:
    """Linux 冒烟脚本可在隔离目录完成 local 后端全流程并自动清理"""
    test_root = tmp_path / "linux-smoke-root"
    result = _run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(LINUX_SMOKE_SCRIPT),
            "--test-root",
            str(test_root),
        ],
        cwd=PROJECT_ROOT,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "全部步骤通过" in result.stdout
    assert not test_root.exists()


@requires_dev_scripts
def test_windows_config_template(tmp_path: Path) -> None:
    """Windows 测试配置模板的占位符和字段必须能被项目 Config 解析。"""
    text = WINDOWS_TEMPLATE.read_text(encoding="utf-8")
    assert set(re.findall(r"__[A-Z0-9_]+__", text)) == WINDOWS_TEMPLATE_PLACEHOLDERS

    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    assert set(data) >= {
        "config_version",
        "destination",
        "photos",
        "source",
        "ledger",
        "state",
        "logging",
        "feedback",
        "transfer",
        "cache",
        "fast_skip",
    }
    assert not {"nas", "storage", "watch", "database", "sound", "performance"} & set(
        data
    )

    replacements = {
        "__NAS_HOST__": "nas.example.test",
        "__NAS_PORT__": "22",
        "__NAS_USER__": "tester",
        "__KEY_PATH__": (tmp_path / "id_ed25519").as_posix(),
        "__KNOWN_HOSTS__": (tmp_path / "known_hosts").as_posix(),
        "__TEST_ROOT__": (tmp_path / "test-root").as_posix(),
        "__REMOTE_ROOT__": "/volume1/.nas-photosync/win-e2e",
    }
    for key, value in replacements.items():
        text = text.replace(key, value)

    config_path = tmp_path / "config.yaml"
    config_path.write_text(text, encoding="utf-8")
    config = Config(str(config_path))

    assert config.nas["host"] == "nas.example.test"
    assert config.nas["port"] == 22
    assert config.storage["eject_after_sync"] == "never"
    assert config.sound["mode"] == "auto"
    assert config.notifications["mode"] == "auto"
    assert config.performance["use_local_cache"] is True


@requires_dev_scripts
def test_windows_scripts_encoding() -> None:
    """Windows 脚本编码必须符合 PowerShell 5.1 和 cmd 的要求。"""
    cmd_script = (SCRIPTS_DIR / "nas-photosync-watch.cmd").read_bytes()
    assert cmd_script.startswith(b"@echo off")
    assert b"\r\n" in cmd_script
    cmd_text = cmd_script.decode("utf-8")
    assert "\x00" not in cmd_text
    if not cmd_text.isascii():
        non_comment_lines = [
            line
            for line in cmd_text.splitlines()
            if not line.lstrip().lower().startswith("rem")
        ]
        chcp_index = next(
            (
                index
                for index, line in enumerate(non_comment_lines)
                if line.strip().lower().startswith("chcp 65001")
            ),
            None,
        )
        first_non_ascii_index = next(
            (
                index
                for index, line in enumerate(non_comment_lines)
                if not line.isascii()
            ),
            None,
        )
        assert chcp_index is not None and first_non_ascii_index is not None
        assert chcp_index <= first_non_ascii_index, (
            "cmd 脚本的非 ASCII 输出必须位于 chcp 65001 之后"
        )

    for script in sorted(WINDOWS_DEV_DIR.glob("*.ps1")):
        content = script.read_bytes()
        assert content.startswith(b"\xef\xbb\xbf"), (
            f"{script.name} 需要 UTF-8 BOM，否则 PowerShell 5.1 会把中文当作 ANSI"
        )


@requires_dev_scripts
@pytest.mark.skipif(sys.platform != "win32", reason="仅适用于 Windows cmd")
def test_windows_watch_cmd_help_passes_through() -> None:
    """Windows 启动脚本应透传 --help 参数并以 0 退出"""
    cmd = os.environ.get("COMSPEC", "cmd.exe")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    result = _run(
        [
            cmd,
            "/d",
            "/c",
            str(Path("scripts") / "nas-photosync-watch.cmd"),
            "--help",
        ],
        cwd=PROJECT_ROOT,
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--timeout" in result.stdout


@requires_dev_scripts
def test_windows_dev_scripts_do_not_hardcode_local_test_root() -> None:
    """Windows 验收脚本默认测试目录使用系统临时目录，不写死开发机路径"""
    for script in sorted(WINDOWS_DEV_DIR.glob("*.ps1")):
        text = script.read_text(encoding="utf-8-sig")
        assert "D:\\NAS PhotoSync" not in text, script.name
    smoke = (WINDOWS_DEV_DIR / "run-win-smoke.ps1").read_text(encoding="utf-8-sig")
    setup = (WINDOWS_DEV_DIR / "setup-win-e2e.ps1").read_text(encoding="utf-8-sig")
    assert "GetTempPath()" in smoke
    assert "GetTempPath()" in setup


@requires_dev_scripts
def test_windows_smoke_script_uses_single_utf8_log_writer() -> None:
    """冒烟脚本日志必须单一 UTF-8 写入，且 pytest 不触发覆盖率门禁"""
    text = (WINDOWS_DEV_DIR / "run-win-smoke.ps1").read_text(encoding="utf-8-sig")
    code_lines = [
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    ]
    code_text = "\n".join(code_lines)
    assert "Tee-Object" not in code_text
    assert "Add-Content" not in code_text
    assert "AppendAllText" in code_text
    assert "UTF8Encoding($false)" in code_text
    assert "[Console]::OutputEncoding =" in code_text
    assert "$OutputEncoding =" in code_text
    assert "uv run pytest -q --no-cov" in code_text
    assert "KeepPythonEnv" in code_text
    assert "if (-not $KeepPythonEnv)" in code_text


def test_install_common_render_unit(tmp_path: Path) -> None:
    """公共渲染函数应替换项目路径、用户、组和 HOME。"""
    if sys.platform == "win32":
        pytest.skip("部署 shell 脚本仅适用于 Linux")

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "nas-photosync-trigger@.service"
    fake_project = tmp_path / "another project" / "NAS & PhotoSync"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$PROJECT_DIR/src/nas_photosync/systemd/nas-photosync-trigger@.service" \
            "$DESTINATION" \
            "$FAKE_PROJECT"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["DESTINATION"] = str(destination)
    environment["FAKE_PROJECT"] = str(fake_project)

    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 0, result.stdout + result.stderr

    text = destination.read_text(encoding="utf-8")
    assert TEMPLATE_TOKEN_RE.search(text) is None
    assert (
        f"ExecStart={fake_project}/.venv/bin/python -m nas_photosync sync --udev %i"
        in text
    )
    assert "Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin" in text
    assert f"Environment=PATH={fake_project}/.venv/bin" not in text
    assert "WorkingDirectory=/home/tester" in text
    assert "User=tester" in text
    assert "Group=testers" in text
    assert "Environment=HOME=/home/tester" in text
    assert "XDG_RUNTIME_DIR=" not in text
    assert "DBUS_SESSION_BUS_ADDRESS=" not in text


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
@pytest.mark.parametrize(
    "template",
    ALL_TEMPLATE_FILES,
    ids=lambda path: path.name,
)
def test_shell_render_all_templates_without_leftover(
    template: Path, tmp_path: Path
) -> None:
    """Shell 渲染器能处理全部包内模板且不残留占位符。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / template.name
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit "$TEMPLATE" "$DESTINATION" "$FAKE_PROJECT"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["TEMPLATE"] = str(template)
    environment["DESTINATION"] = str(destination)
    environment["FAKE_PROJECT"] = str(tmp_path / "project")
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 0, result.stdout + result.stderr
    text = destination.read_text(encoding="utf-8")
    assert TEMPLATE_TOKEN_RE.search(text) is None


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_rejects_unknown_token(tmp_path: Path) -> None:
    """Shell 渲染器遇到未知占位符时报错且不留下目标文件。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    template = tmp_path / "bad.service"
    template.write_text("ExecStart=@UNKNOWN@\n", encoding="utf-8")
    destination = tmp_path / "out.service"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit "$TEMPLATE" "$DESTINATION" "$PROJECT_DIR"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["TEMPLATE"] = str(template)
    environment["DESTINATION"] = str(destination)
    environment["NASPHOTOSYNC_LANG"] = "en"
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 1
    assert "unresolved template placeholder @UNKNOWN@" in result.stdout
    assert not destination.exists()
    assert list(tmp_path.glob("out.service.tmp.*")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_automount_uses_protected_helper(tmp_path: Path) -> None:
    """Shell 渲染的 automount drop-in 使用干净 PATH 与 root helper 路径。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "50-automount.conf"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$TEMPLATE" "$DESTINATION" "$FAKE_PROJECT"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["TEMPLATE"] = str(AUTOMOUNT_TEMPLATE)
    environment["DESTINATION"] = str(destination)
    environment["FAKE_PROJECT"] = str(tmp_path / "project")
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 0, result.stdout + result.stderr
    text = destination.read_text(encoding="utf-8")
    assert TEMPLATE_TOKEN_RE.search(text) is None
    helper = "/usr/libexec/nas-photosync/nas-photosync-udev-helper"
    prefix = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"
    assert (
        f"ExecStartPre=+/usr/bin/env -i {prefix} {helper} mount %i tester testers"
        in text
    )
    assert f"ExecStopPost=+/usr/bin/env -i {prefix} {helper} unmount %i" in text


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_escapes_percent(tmp_path: Path) -> None:
    """Shell 渲染器把取值中的 % 转义为 %%，保留模板自身的 %i。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "unit.service"
    fake_project = tmp_path / "50% project"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$PROJECT_DIR/src/nas_photosync/systemd/nas-photosync-trigger@.service" \
            "$DESTINATION" "$FAKE_PROJECT"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["DESTINATION"] = str(destination)
    environment["FAKE_PROJECT"] = str(fake_project)
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 0, result.stdout + result.stderr
    text = destination.read_text(encoding="utf-8")
    assert f"ExecStart={fake_project}".replace("%", "%%") in text
    assert "sync --udev %i" in text


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_rejects_control_characters(tmp_path: Path) -> None:
    """Shell 渲染器拒绝占位符取值中的换行/控制字符且不留下目标文件。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "out.service"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME=$'/home/tester\nExecStart=/bin/sh'
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$PROJECT_DIR/src/nas_photosync/systemd/nas-photosync-trigger@.service" \
            "$DESTINATION" "$PROJECT_DIR"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["DESTINATION"] = str(destination)
    environment["NASPHOTOSYNC_LANG"] = "en"
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 1
    assert "control characters" in result.stderr
    assert not destination.exists()
    assert list(tmp_path.glob("out.service.tmp.*")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_rejects_c1_control_characters(tmp_path: Path) -> None:
    """Shell 渲染器显式拒绝 UTF-8 C1 控制字符。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "out.service"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME=$'/home/tester\xc2\x85'
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$PROJECT_DIR/src/nas_photosync/systemd/nas-photosync-trigger@.service" \
            "$DESTINATION" "$PROJECT_DIR"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["DESTINATION"] = str(destination)
    environment["NASPHOTOSYNC_LANG"] = "en"
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 1
    assert "control characters" in result.stderr
    assert not destination.exists()
    assert list(tmp_path.glob("out.service.tmp.*")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_cleans_temp_on_sed_failure(tmp_path: Path) -> None:
    """sed 读取模板失败时通过 trap 清理临时文件。"""
    if os.geteuid() == 0:
        pytest.skip("root 用户仍可读取 000 权限文件")
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    template = tmp_path / "unreadable.service"
    template.write_text("ExecStart=@CLI_COMMAND@\n", encoding="utf-8")
    template.chmod(0o000)
    destination = tmp_path / "out.service"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit "$TEMPLATE" "$DESTINATION" "$PROJECT_DIR"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["TEMPLATE"] = str(template)
    environment["DESTINATION"] = str(destination)
    environment["NASPHOTOSYNC_LANG"] = "en"
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 1
    assert "failed to render template" in result.stderr
    assert not destination.exists()
    assert list(tmp_path.glob("out.service.tmp.*")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_trusted_ancestors_checks_parent_chain(tmp_path: Path) -> None:
    """父目录链校验拒绝位于世界可写 /tmp 下的脚本目录。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        nasphotosync_assert_trusted_ancestors "$TARGET_DIR"
        """
    )
    ok_env = os.environ.copy()
    ok_env["PROJECT_DIR"] = str(PROJECT_ROOT)
    ok_env["TARGET_DIR"] = str(SCRIPTS_DIR)
    ok_env["NASPHOTOSYNC_LANG"] = "en"
    assert _run([bash, "-c", script], env=ok_env).returncode == 0

    bad_env = ok_env.copy()
    bad_dir = tmp_path / "repo" / "scripts"
    bad_dir.mkdir(parents=True)
    bad_env["TARGET_DIR"] = str(bad_dir)
    result = _run([bash, "-c", script], env=bad_env)
    assert result.returncode == 1
    assert "untrusted path" in result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "ExecStartPre=+/home/alice/.venv/bin/python -m nas_photosync "
            "system udev-mount %i\n",
            "unsafe",
        ),
        ("ExecStartPre=+/opt/custom/helper mount %i\n", "safe"),
        ("ExecStart=/opt/custom/helper\nExecStartPre=+/bin/true\n", "safe"),
        ("ExecStartPre=+/tmp/user-helper mount %i\n", "unsafe"),
        (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            "/usr/libexec/nas-photosync/nas-photosync-udev-helper mount %i\n",
            "unsafe",
        ),
        (
            "ExecStartPre=+/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin "
            "/usr/libexec/nas-photosync/nas-photosync-udev-helper mount %i "
            "tester testers\n",
            "safe",
        ),
    ],
)
def test_shell_dropin_legacy_detection(
    tmp_path: Path, content: str, expected: str
) -> None:
    """Shell 检测旧版 system udev-mount 与用户可写 root 前缀。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    dropin = tmp_path / "50-automount.conf"
    dropin.write_text(content, encoding="utf-8")
    script = textwrap.dedent(
        """
        source "$PROJECT_DIR/scripts/_install-common.sh"
        if nasphotosync_dropin_is_unsafe "$DROPIN"; then
            echo unsafe
        else
            echo safe
        fi
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["DROPIN"] = str(dropin)
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_render_rejects_untrusted_template(tmp_path: Path) -> None:
    """组/其他用户可写的模板被拒绝渲染。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    template = tmp_path / "unit.service"
    template.write_text("ExecStart=@CLI_COMMAND@\n", encoding="utf-8")
    template.chmod(0o666)
    destination = tmp_path / "out.service"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit "$TEMPLATE" "$DESTINATION" "$PROJECT_DIR"
        """
    )
    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["TEMPLATE"] = str(template)
    environment["DESTINATION"] = str(destination)
    environment["NASPHOTOSYNC_LANG"] = "en"
    result = _run([bash, "-c", script], env=environment)
    assert result.returncode == 1
    assert "untrusted path" in result.stderr
    assert not destination.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_install_scripts_reject_world_writable_common(tmp_path: Path) -> None:
    """安装脚本在 source 公共文件前拒绝其他用户可写的文件。"""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    fake_project = tmp_path / "project"
    shutil.copytree(SCRIPTS_DIR, fake_project / "scripts")
    common = fake_project / "scripts" / "_install-common.sh"
    common.chmod(0o666)
    result = _run([bash, str(fake_project / "scripts" / "install-udev.sh"), "--help"])
    assert result.returncode == 1
    assert "untrusted path" in result.stderr
    assert "Usage:" not in result.stdout


def test_watch_launcher_help() -> None:
    """Linux watch 启动脚本应能透传 --help 并以 0 退出。"""
    if sys.platform != "linux":
        pytest.skip("仅检查 Linux 启动脚本")

    if shutil.which("uv") is None:
        pytest.skip("未找到 uv")

    environment = os.environ.copy()
    environment["UV_OFFLINE"] = "1"
    result = _run(
        [str(SCRIPTS_DIR / "nas-photosync-watch.sh"), "--help"],
        cwd=PROJECT_ROOT,
        env=environment,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "nasphotosync watch" in result.stdout
    assert "--timeout" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="mount namespace 仅适用于 Linux")
def test_install_uninstall_smoke() -> None:
    """在私有 mount namespace 中执行安装/卸载脚本，不触碰宿主 /etc。"""
    if os.geteuid() == 0:
        pytest.skip("以 root 运行时无法模拟普通用户安装")

    unshare = shutil.which("unshare")
    if unshare is None:
        pytest.skip("未找到 unshare")
    if not (PROJECT_ROOT / ".venv" / "bin" / "python").exists():
        pytest.skip("未找到 .venv")

    probe = _run([unshare, "-rm", "true"])
    if probe.returncode != 0:
        pytest.skip("当前环境不允许非特权 user namespace")

    smoke_script = textwrap.dedent(
        """
        set -euo pipefail

        if [ ! -d /etc/systemd/system ] || [ ! -d /etc/udev/rules.d ]; then
            exit 77
        fi
        if ! mount -t tmpfs none /etc/systemd/system; then
            exit 77
        fi
        if ! mount -t tmpfs none /etc/udev/rules.d; then
            exit 77
        fi
        if ! mount -t tmpfs none /usr/libexec; then
            exit 77
        fi

        export SUDO_USER="$SMOKE_USER"
        TMP_DIR="$(mktemp -d)"
        trap 'rm -rf "$TMP_DIR"' EXIT
        mkdir -p "$TMP_DIR/bin"
        export FAKE_LOG="$TMP_DIR/calls.log"
        : > "$FAKE_LOG"

        for command in systemctl udevadm journalctl; do
            printf '#!/bin/bash\\necho "%s $*" >> "$FAKE_LOG"\\nexit 0\\n' \
                "$command" > "$TMP_DIR/bin/$command"
            chmod +x "$TMP_DIR/bin/$command"
        done

        # 脚本用绝对路径调用特权命令；在私有 mount namespace 中把伪命令绑定到 /usr/bin
        mount --bind "$TMP_DIR/bin/systemctl" /usr/bin/systemctl || exit 77
        mount --bind "$TMP_DIR/bin/udevadm" /usr/bin/udevadm || exit 77

        export PATH="/usr/sbin:/usr/bin:/sbin:/bin"

        "$PROJECT_DIR/scripts/install-udev.sh" >/dev/null
        test ! -e /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
        test ! -e /usr/libexec/nas-photosync/nas-photosync-udev-helper

        # 模拟旧版不安全 drop-in；不带 --automount 重装也必须自动迁移
        DROPIN_DIR=/etc/systemd/system/nas-photosync-trigger@.service.d
        DROPIN_FILE="$DROPIN_DIR/50-automount.conf"
        mkdir -p "$DROPIN_DIR"
        LEGACY_CMD="$PROJECT_DIR/.venv/bin/python -m nas_photosync system udev-mount %i"
        printf '[Service]\nExecStartPre=+%s\n' "$LEGACY_CMD" > "$DROPIN_FILE"
        "$PROJECT_DIR/scripts/install-udev.sh" >/dev/null
        HELPER=/usr/libexec/nas-photosync/nas-photosync-udev-helper
        test -x "$HELPER"
        if grep -q 'system udev-mount' "$DROPIN_FILE"; then
            echo "legacy drop-in was not migrated"
            exit 1
        fi
        CLEAN_PREFIX="PATH=/usr/sbin:/usr/bin:/sbin:/bin"
        SMOKE_GROUP="$(id -gn "$SMOKE_USER")"
        EXPECTED_LEGACY_PRE="ExecStartPre=+/usr/bin/env -i $CLEAN_PREFIX"
        EXPECTED_LEGACY_PRE="$EXPECTED_LEGACY_PRE $HELPER mount %i"
        EXPECTED_LEGACY_PRE="$EXPECTED_LEGACY_PRE $SMOKE_USER $SMOKE_GROUP"
        grep -Fqx "$EXPECTED_LEGACY_PRE" "$DROPIN_FILE"
        BACKUP_COUNT=0
        for backup in "$DROPIN_FILE".bak.*; do
            if [ -f "$backup" ]; then
                BACKUP_COUNT=$((BACKUP_COUNT + 1))
                grep -q 'system udev-mount' "$backup"
            fi
        done
        test "$BACKUP_COUNT" -ge 1

        "$PROJECT_DIR/scripts/install-udev.sh" --automount >/dev/null
        "$PROJECT_DIR/scripts/install-timers.sh" >/dev/null

        test -f /etc/udev/rules.d/99-nas-photosync.rules
        test -f /etc/systemd/system/nas-photosync-trigger@.service
        test -f /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
        test "$(stat -c '%u' "$HELPER")" = 0
        test "$(stat -c '%a' "$HELPER")" = 755
        cmp -s "$PROJECT_DIR/src/nas_photosync/platforms/mounting.py" "$HELPER"
        test -f /etc/systemd/system/nas-photosync-reconcile.service
        test -f /etc/systemd/system/nas-photosync-reconcile.timer
        test -f /etc/systemd/system/nas-photosync-audit.service
        test -f /etc/systemd/system/nas-photosync-audit.timer

        RUN_HOME="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
        EXPECTED_EXEC="ExecStart=$PROJECT_DIR/.venv/bin/python"
        EXPECTED_EXEC="$EXPECTED_EXEC -m nas_photosync sync --udev %i"
        grep -Fqx "$EXPECTED_EXEC" \
            /etc/systemd/system/nas-photosync-trigger@.service
        grep -Fqx "User=$SUDO_USER" \
            /etc/systemd/system/nas-photosync-trigger@.service
        grep -Fqx "Environment=HOME=$RUN_HOME" \
            /etc/systemd/system/nas-photosync-trigger@.service
        grep -Fqx "WorkingDirectory=$RUN_HOME" \
            /etc/systemd/system/nas-photosync-trigger@.service
        grep -Fqx "WorkingDirectory=$RUN_HOME" \
            /etc/systemd/system/nas-photosync-reconcile.service
        grep -Fqx "WorkingDirectory=$RUN_HOME" \
            /etc/systemd/system/nas-photosync-audit.service
        EXPECTED_RECONCILE="ExecStart=$PROJECT_DIR/.venv/bin/python"
        EXPECTED_RECONCILE="$EXPECTED_RECONCILE -m nas_photosync reconcile"
        grep -Fqx "$EXPECTED_RECONCILE" \
            /etc/systemd/system/nas-photosync-reconcile.service
        EXPECTED_AUDIT="ExecStart=$PROJECT_DIR/.venv/bin/python"
        EXPECTED_AUDIT="$EXPECTED_AUDIT -m nas_photosync audit --hash"
        grep -Fqx "$EXPECTED_AUDIT" \
            /etc/systemd/system/nas-photosync-audit.service
        grep -Fqx "Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin" \
            /etc/systemd/system/nas-photosync-trigger@.service
        CLEAN_PREFIX="PATH=/usr/sbin:/usr/bin:/sbin:/bin"
        EXPECTED_PRE="ExecStartPre=+/usr/bin/env -i $CLEAN_PREFIX"
        EXPECTED_PRE="$EXPECTED_PRE $HELPER mount %i $SUDO_USER $SMOKE_GROUP"
        DROPIN=/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
        grep -Fqx "$EXPECTED_PRE" "$DROPIN"
        EXPECTED_STOP="ExecStopPost=+/usr/bin/env -i $CLEAN_PREFIX $HELPER unmount %i"
        grep -Fqx "$EXPECTED_STOP" "$DROPIN"
        for installed in \
            /etc/udev/rules.d/99-nas-photosync.rules \
            /etc/systemd/system/nas-photosync-trigger@.service \
            /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf \
            /etc/systemd/system/nas-photosync-reconcile.service \
            /etc/systemd/system/nas-photosync-reconcile.timer \
            /etc/systemd/system/nas-photosync-audit.service \
            /etc/systemd/system/nas-photosync-audit.timer; do
            if grep -qE '@[A-Z][A-Z0-9_]*@' "$installed"; then
                echo "unresolved placeholder in $installed"
                exit 1
            fi
        done

        if command -v systemd-analyze >/dev/null 2>&1; then
            systemd-analyze verify --man=no --generators=no \
                /etc/systemd/system/nas-photosync-trigger@.service \
                /etc/systemd/system/nas-photosync-reconcile.service \
                /etc/systemd/system/nas-photosync-reconcile.timer \
                /etc/systemd/system/nas-photosync-audit.service \
                /etc/systemd/system/nas-photosync-audit.timer
        fi

        "$PROJECT_DIR/scripts/uninstall-timers.sh" >/dev/null
        "$PROJECT_DIR/scripts/uninstall-udev.sh" >/dev/null

        test ! -e /etc/udev/rules.d/99-nas-photosync.rules
        test ! -e /etc/systemd/system/nas-photosync-trigger@.service
        test ! -e /etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf
        test ! -d /etc/systemd/system/nas-photosync-trigger@.service.d
        test ! -e /usr/libexec/nas-photosync/nas-photosync-udev-helper
        test ! -d /usr/libexec/nas-photosync
        test ! -e /etc/systemd/system/nas-photosync-reconcile.service
        test ! -e /etc/systemd/system/nas-photosync-reconcile.timer
        test ! -e /etc/systemd/system/nas-photosync-audit.service
        test ! -e /etc/systemd/system/nas-photosync-audit.timer

        echo "--- 伪命令调用记录 ---"
        cat "$FAKE_LOG"
        """
    )

    environment = os.environ.copy()
    environment["PROJECT_DIR"] = str(PROJECT_ROOT)
    environment["SMOKE_USER"] = getpass.getuser()
    result = _run(
        [unshare, "-rm", "bash", "-c", smoke_script],
        env=environment,
        timeout=180,
    )
    if result.returncode == 77:
        pytest.skip("mount namespace 或目标目录不可用")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "journalctl" not in result.stdout, (
        "卸载脚本不应清理系统 journal：\n" + result.stdout
    )


def test_install_udev_script_help_and_unknown_option() -> None:
    """源码安装脚本支持 --help 与未知参数退出码"""
    if sys.platform != "linux":
        pytest.skip("部署 shell 脚本仅适用于 Linux")

    help_result = _run([str(SCRIPTS_DIR / "install-udev.sh"), "--help"])
    assert help_result.returncode == 0, help_result.stderr
    assert "--automount" in help_result.stdout

    bad_result = _run([str(SCRIPTS_DIR / "install-udev.sh"), "--bogus"])
    assert bad_result.returncode == 2
    assert "bogus" in bad_result.stdout + bad_result.stderr


def _powershell_utf8_wrapper(command: str) -> str:
    """
    包装 PowerShell 命令，强制子进程控制台按 UTF-8 输出

    子进程 PowerShell 默认按系统控制台代码页（中文 Windows 为 CP936）
    写管道，而测试固定按 UTF-8 解码；只设置 ``PYTHONUTF8`` 不影响
    PowerShell 自身输出。这里在命令开头显式设置控制台编码与管道编码，
    使用 ``UTF8Encoding($false)`` 避免写入 BOM，并兼容 PowerShell 5.1。

    Args:
        command: 原始 PowerShell 命令文本

    Returns:
        带 UTF-8 编码前缀的完整命令文本
    """
    prefix = (
        "$__npsUtf8 = New-Object System.Text.UTF8Encoding($false); "
        "[Console]::OutputEncoding = $__npsUtf8; "
        "[Console]::InputEncoding = $__npsUtf8; "
        "$OutputEncoding = $__npsUtf8; "
    )
    return prefix + command


def _run_powershell(
    power_shell: str,
    command: str,
    *,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """
    在 UTF-8 管道编码下运行 PowerShell 命令

    Args:
        power_shell: ``powershell`` 或 ``pwsh`` 可执行文件路径
        command: 原始 PowerShell 命令文本
        timeout: 超时秒数；``None`` 表示不限制

    Returns:
        按 UTF-8 解码的命令结果
    """
    return _run(
        [
            power_shell,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _powershell_utf8_wrapper(command),
        ],
        timeout=timeout,
    )


def _available_powershells() -> list[str]:
    """返回当前环境可用的 PowerShell 可执行文件（powershell 5.1 与 pwsh 7）。"""
    found: list[str] = []
    for name in ("powershell", "pwsh"):
        path = shutil.which(name)
        if path is not None and path not in found:
            found.append(path)
    return found


@requires_dev_scripts
def test_powershell_syntax() -> None:
    """安装了 PowerShell 时，用 Parser 检查两个 ps1 文件。"""
    shells = _available_powershells()
    if not shells:
        pytest.skip("未找到 pwsh/powershell")

    for power_shell in shells:
        for script in sorted(WINDOWS_DEV_DIR.glob("*.ps1")):
            command = (
                "$errors = $null; "
                "[void][System.Management.Automation.Language.Parser]::ParseFile("
                f"'{script}', [ref]$null, [ref]$errors); "
                "if ($errors) { $errors; exit 1 }"
            )
            result = _run_powershell(power_shell, command)
            assert result.returncode == 0, result.stdout + result.stderr


@requires_dev_scripts
@pytest.mark.skipif(
    sys.platform != "win32", reason="仅验证 Windows PowerShell 控制台编码"
)
def test_powershell_utf8_output_survives_non_utf8_console() -> None:
    """宿主控制台非 UTF-8 时，包装后的 PowerShell 中文输出仍可精确解码"""
    shells = _available_powershells()
    if not shells:
        pytest.skip("未找到 pwsh/powershell")

    for power_shell in shells:
        result = _run_powershell(
            power_shell,
            "Write-Output '中文输出 ✓'",
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "中文输出 ✓" in result.stdout


def _clean_lang_env(**extra: str) -> dict[str, str]:
    """
    构造不携带语言变量的环境

    Args:
        **extra: 需要额外设置的变量

    Returns:
        清理后的环境变量副本
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"}
        and not key.startswith("LC_")
        and key != "NASPHOTOSYNC_LANG"
    }
    env.update(extra)
    return env


def _detect_language(env: dict[str, str]) -> str:
    """
    调用 _i18n.sh 的语言检测

    Args:
        env: 环境变量

    Returns:
        检测到的语言标签
    """
    script = f'source "{SCRIPTS_DIR}/_i18n.sh"; nasphotosync_detect_lang'
    result = _run(["bash", "-c", script], env=env)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_shell_message_catalogs_match() -> None:
    """中英文消息目录必须定义完全相同的键"""
    pattern = re.compile(r"^msg_([A-Za-z0-9_]+)\(\) \{", re.MULTILINE)
    catalogs = {}
    for path in sorted((SCRIPTS_DIR / "i18n").glob("*.sh")):
        catalogs[path.name] = set(pattern.findall(path.read_text(encoding="utf-8")))

    assert set(catalogs) == {"en.sh", "zh-Hans.sh"}
    assert catalogs["en.sh"] == catalogs["zh-Hans.sh"]


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"NASPHOTOSYNC_LANG": "zh-Hans", "LC_ALL": "C"}, "zh-Hans"),
        ({"LC_ALL": "C"}, "en"),
        ({"LANG": "zh_CN.UTF-8"}, "zh-Hans"),
        ({"LANG": "zh_TW.UTF-8"}, "zh-Hans"),
        ({"LANG": "en_US.UTF-8"}, "en"),
        ({"LANGUAGE": "ja_JP:zh_CN"}, "zh-Hans"),
    ],
)
def test_shell_language_detection(env: dict[str, str], expected: str) -> None:
    """Shell 语言检测遵循与 Python 一致的优先级与映射"""
    assert _detect_language(_clean_lang_env(**env)) == expected


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_shell_language_falls_back_to_sudo_config(tmp_path: Path) -> None:
    """环境变量缺失时读取 SUDO_USER 配置文件的 language"""
    home = tmp_path / "home"
    config_dir = home / ".config" / "nas-photosync"
    config_dir.mkdir(parents=True)
    (config_dir / "config.yaml").write_text("language: zh-Hans\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    getent = bin_dir / "getent"
    getent.write_text(
        '#!/bin/bash\necho "fakeuser:x:1000:1000::$FAKE_HOME:/bin/bash"\n',
        encoding="utf-8",
    )
    getent.chmod(0o755)

    env = _clean_lang_env(
        SUDO_USER="fakeuser",
        FAKE_HOME=str(home),
        PATH=f"{bin_dir}:{os.environ['PATH']}",
    )
    assert _detect_language(env) == "zh-Hans"


@pytest.mark.skipif(sys.platform == "win32", reason="仅适用于 bash")
def test_install_script_error_is_localized() -> None:
    """非 root 运行安装脚本时，错误提示随语言切换"""
    if os.geteuid() == 0:
        pytest.skip("以 root 运行时不会触发 root 检查")

    english = _run(
        [str(SCRIPTS_DIR / "install-udev.sh")],
        env=_clean_lang_env(NASPHOTOSYNC_LANG="en"),
    )
    assert english.returncode == 1
    assert "Error: this script must be run as root" in english.stdout

    chinese = _run(
        [str(SCRIPTS_DIR / "install-udev.sh")],
        env=_clean_lang_env(NASPHOTOSYNC_LANG="zh-Hans"),
    )
    assert chinese.returncode == 1
    assert "错误：此脚本需要 root 权限运行" in chinese.stdout


@requires_dev_scripts
def test_windows_setup_script_validates_and_escapes_parameters() -> None:
    """setup-win-e2e.ps1 必须拒绝控制字符并安全转义写入 YAML 的参数"""
    script = (WINDOWS_DEV_DIR / "setup-win-e2e.ps1").read_text(encoding="utf-8-sig")

    assert "function Assert-SafeParameterValue" in script
    assert "-lt 0x20" in script
    assert "-eq 0x7F" in script
    assert "function Convert-ToYamlString" in script
    assert ".Replace('\\', '\\\\')" in script
    assert ".Replace('\"', '\\\"')" in script
    for name in (
        "TestRoot",
        "ConfigPath",
        "NasHost",
        "NasUser",
        "KeyPath",
        "KnownHosts",
        "RemoteRoot",
    ):
        pattern = rf"Assert-SafeParameterValue -Name '{name}' -Value \${name}"
        assert re.search(pattern, script), f"missing validation for {name}"
    assert "1-65535" in script
    for placeholder, variable in (
        ("__NAS_HOST__", "NasHostYaml"),
        ("__NAS_USER__", "NasUserYaml"),
        ("__KEY_PATH__", "KeyPathYaml"),
        ("__KNOWN_HOSTS__", "KnownHostsYaml"),
        ("__TEST_ROOT__", "TestRootYaml"),
        ("__REMOTE_ROOT__", "RemoteRootYaml"),
    ):
        assert f"$Content.Replace('{placeholder}', ${variable})" in script
    assert "$Content.Replace('__NAS_HOST__', $NasHost)" not in script
    assert "$Content.Replace('__NAS_USER__', $NasUser)" not in script
    assert "$Content.Replace('__REMOTE_ROOT__', $RemoteRoot)" not in script


@requires_dev_scripts
def test_windows_setup_script_runtime_validation(tmp_path: Path) -> None:
    """有 PowerShell 时实际验证换行被拒绝、引号被安全转义"""
    shells = _available_powershells()
    if not shells:
        pytest.skip("未找到 pwsh/powershell")
    script = WINDOWS_DEV_DIR / "setup-win-e2e.ps1"

    for power_shell in shells:
        shell_name = Path(power_shell).stem
        rejected_root = tmp_path / f"rejected-{shell_name}"
        command = (
            f"& '{script}' -TestRoot '{rejected_root}' "
            "-NasHost ('nas' + [char]10 + 'host')"
        )
        result = _run_powershell(power_shell, command, timeout=60)
        output = result.stdout + result.stderr
        assert result.returncode != 0
        assert "U+000A" in output
        assert "NasHost" in output
        assert "控制字符" in output
        assert not rejected_root.exists()

        quoted_root = tmp_path / f"quoted root-{shell_name}"
        command = (
            f"& '{script}' -TestRoot '{quoted_root}' "
            "-NasHost 'na\"me' -NasUser 'us(er)' -Force"
        )
        result = _run_powershell(power_shell, command, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        data = yaml.safe_load((quoted_root / "config.yaml").read_text(encoding="utf-8"))
        assert data["destination"]["sftp"]["host"] == 'na"me'
        assert data["destination"]["sftp"]["username"] == "us(er)"

        chinese_root = tmp_path / f"中文卡目录-{shell_name}"
        command = (
            f"& '{script}' -TestRoot '{chinese_root}' "
            "-NasHost 'nas.中文测试' -NasUser '测试用户' -Force"
        )
        result = _run_powershell(power_shell, command, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        raw = (chinese_root / "config.yaml").read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        chinese_data = yaml.safe_load(raw.decode("utf-8"))
        assert chinese_data["destination"]["sftp"]["host"] == "nas.中文测试"
        assert chinese_data["destination"]["sftp"]["username"] == "测试用户"
