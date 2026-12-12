"""
脚本与部署单元检查

本文件覆盖 ``scripts/`` 下的部署脚本、systemd/udev 单元和 Windows 验收
工具，尽量把原先只能手工执行的基础检查纳入 pytest：

- shell 语法与 shellcheck；
- systemd 单元按当前环境渲染后的语法、ExecStart 路径和 timer 日历；
- udev 规则语法与触发属性；
- Windows 测试配置模板的占位符与 ``Config`` 解析；
- 安装/卸载脚本在 mount namespace 中的冒烟流程；
- PowerShell 语法（仅在安装了 pwsh 时执行）。

真实相机卡、真实 NAS 和 Windows 实机验收仍按
``docs/dev/test-plans/windows-test-plan.md`` 与
``docs/dev/development.md`` 手工执行。
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from nas_photosync.app.config import Config

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"

SHELL_SCRIPTS = sorted(SCRIPTS_DIR.glob("*.sh"))
PYTHON_SCRIPTS = sorted(SCRIPTS_DIR.glob("*.py"))
UNIT_FILES = sorted(SCRIPTS_DIR.glob("*.service")) + sorted(SCRIPTS_DIR.glob("*.timer"))

WINDOWS_TEMPLATE = SCRIPTS_DIR / "windows" / "config.win-e2e.example.yaml"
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


def _render_units(target_dir: Path) -> list[Path]:
    """把单元模板按当前项目路径和用户渲染到临时目录。"""
    user = getpass.getuser()
    home = str(Path.home())
    group = _current_group()
    rendered: list[Path] = []

    for unit in UNIT_FILES:
        text = unit.read_text(encoding="utf-8")
        text = text.replace("@PROJECT_DIR@", str(PROJECT_ROOT))
        text = re.sub(r"^User=@RUN_USER@$", f"User={user}", text, flags=re.MULTILINE)
        text = re.sub(
            r"^Group=@RUN_GROUP@$", f"Group={group}", text, flags=re.MULTILINE
        )
        text = text.replace("HOME=@RUN_HOME@", f"HOME={home}")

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


@pytest.mark.parametrize("script", PYTHON_SCRIPTS, ids=lambda path: path.name)
def test_python_script_compiles(script: Path) -> None:
    """scripts 下的 Python 文件必须能被 compile 解析。"""
    compile(script.read_text(encoding="utf-8"), str(script), "exec")


def test_check_docstrings_script(tmp_path: Path) -> None:
    """docstring 检查器必须通过当前源码，并能发现缺失 docstring。"""
    script = SCRIPTS_DIR / "check-docstrings.py"
    result = _run([sys.executable, str(script)], cwd=PROJECT_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr

    sample = tmp_path / "sample.py"
    sample.write_text("def missing_docstring():\n    pass\n", encoding="utf-8")
    result = _run(
        [sys.executable, str(script), str(tmp_path)],
        cwd=PROJECT_ROOT,
    )
    assert result.returncode == 1
    assert "missing_docstring" in result.stdout
    assert "<module>" in result.stdout


def test_systemd_units_verify(tmp_path: Path) -> None:
    """按当前环境渲染后的 unit 文件必须通过 systemd-analyze verify。"""
    if sys.platform != "linux":
        pytest.skip("systemd 检查仅适用于 Linux")

    systemd_analyze = shutil.which("systemd-analyze")
    if systemd_analyze is None:
        pytest.skip("未找到 systemd-analyze")
    if not (PROJECT_ROOT / ".venv" / "bin" / "python").exists():
        pytest.skip("未找到 .venv，跳过 ExecStart 可执行文件检查")

    units = _render_units(tmp_path)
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
    """渲染后的 ExecStart 第一个参数必须是真实存在的可执行文件。"""
    if sys.platform != "linux":
        pytest.skip("systemd 单元路径检查仅适用于 Linux")

    for unit in _render_units(tmp_path):
        for line in unit.read_text(encoding="utf-8").splitlines():
            if not line.startswith("ExecStart="):
                continue
            command = line.removeprefix("ExecStart=").split()[0]
            assert Path(command).exists(), f"{unit.name} 引用了不存在的 {command}"


def test_timer_calendar_expressions() -> None:
    """timer 的 OnCalendar 表达式必须能被 systemd-analyze calendar 解析。"""
    if sys.platform != "linux":
        pytest.skip("systemd 检查仅适用于 Linux")

    systemd_analyze = shutil.which("systemd-analyze")
    if systemd_analyze is None:
        pytest.skip("未找到 systemd-analyze")

    for timer in sorted(SCRIPTS_DIR.glob("*.timer")):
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

    result = _run([udevadm, "verify", str(SCRIPTS_DIR / "99-nas-photosync.rules")])
    assert result.returncode == 0, result.stdout + result.stderr


def test_udev_rules_trigger_service() -> None:
    """所有 udev 规则都应触发 nas-photosync-trigger@%k.service。"""
    text = (SCRIPTS_DIR / "99-nas-photosync.rules").read_text(encoding="utf-8")
    trigger = 'SYSTEMD_WANTS}="nas-photosync-trigger@%k.service"'
    assert text.count(trigger) == 5


def test_windows_config_template(tmp_path: Path) -> None:
    """Windows 测试配置模板的占位符和字段必须能被项目 Config 解析。"""
    text = WINDOWS_TEMPLATE.read_text(encoding="utf-8")
    assert set(re.findall(r"__[A-Z0-9_]+__", text)) == WINDOWS_TEMPLATE_PLACEHOLDERS

    data = yaml.safe_load(text)
    assert isinstance(data, dict)
    assert set(data) >= {
        "nas",
        "storage",
        "watch",
        "ledger",
        "database",
        "logging",
        "sound",
        "notifications",
        "performance",
    }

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


def test_windows_scripts_encoding() -> None:
    """Windows 脚本编码必须符合 PowerShell 5.1 和 cmd 的要求。"""
    cmd_script = (SCRIPTS_DIR / "nas-photosync-watch.cmd").read_bytes()
    assert cmd_script.startswith(b"@echo off")
    assert b"\r\n" in cmd_script

    for script in sorted((SCRIPTS_DIR / "windows").glob("*.ps1")):
        content = script.read_bytes()
        assert content.startswith(b"\xef\xbb\xbf"), (
            f"{script.name} 需要 UTF-8 BOM，否则 PowerShell 5.1 会把中文当作 ANSI"
        )


def test_install_common_render_unit(tmp_path: Path) -> None:
    """公共渲染函数应替换项目路径、用户、组和 HOME。"""
    if sys.platform == "win32":
        pytest.skip("部署 shell 脚本仅适用于 Linux")

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    destination = tmp_path / "nas-photosync-trigger@.service"
    fake_project = tmp_path / "another project" / "NAS PhotoSync"
    script = textwrap.dedent(
        """
        set -euo pipefail
        source "$PROJECT_DIR/scripts/_install-common.sh"
        RUN_USER="tester"
        RUN_HOME="/home/tester"
        RUN_GROUP="testers"
        nasphotosync_render_unit \
            "$PROJECT_DIR/scripts/nas-photosync-trigger@.service" \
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
    assert "@PROJECT_DIR@" not in text
    assert f"ExecStart={fake_project}/.venv/bin/python" in text
    assert f"WorkingDirectory={fake_project}" in text
    assert "User=tester" in text
    assert "Group=testers" in text
    assert "Environment=HOME=/home/tester" in text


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
    assert "usage: nasphotosync watch" in result.stdout.lower()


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

        export PATH="$TMP_DIR/bin:$PATH"

        "$PROJECT_DIR/scripts/install-udev.sh" >/dev/null
        "$PROJECT_DIR/scripts/install-timers.sh" >/dev/null

        test -f /etc/udev/rules.d/99-nas-photosync.rules
        test -f /etc/systemd/system/nas-photosync-trigger@.service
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


def test_powershell_syntax() -> None:
    """安装了 PowerShell 时，用 Parser 检查两个 ps1 文件。"""
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("未找到 pwsh/powershell")

    for script in sorted((SCRIPTS_DIR / "windows").glob("*.ps1")):
        command = (
            "$errors = $null; "
            "[void][System.Management.Automation.Language.Parser]::ParseFile("
            f"'{script}', [ref]$null, [ref]$errors); "
            "if ($errors) { $errors; exit 1 }"
        )
        result = _run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command]
        )
        assert result.returncode == 0, result.stdout + result.stderr
