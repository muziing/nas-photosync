"""冒烟命令执行器：日志、结果保存、JSON 解析与断言。"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

from .models import CommandResult, SmokeError
from .platform import ensure_private_dir, set_private_mode


def _write_text(path: Path, text: str) -> None:
    """以 UTF-8 和固定 LF 换行写入文本。"""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _run_process(
    command: list[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """执行外部命令并统一 UTF-8 解码，不自动抛出异常。"""
    return subprocess.run(
        command,
        cwd=str(Path(__file__).resolve().parents[2]),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


class Runner:
    """记录并执行冒烟步骤。"""

    def __init__(
        self,
        *,
        root: Path,
        cli_command: list[str],
        verbose: bool,
        command_timeout: float,
    ) -> None:
        """初始化日志、结果目录与命令环境。"""
        self.root = root
        self.cli_command = cli_command
        self.verbose = verbose
        self.command_timeout = command_timeout
        log_dir = root / "logs"
        ensure_private_dir(log_dir)
        self.log_path = log_dir / "smoke.log"
        self.results_dir = root / "results"
        ensure_private_dir(self.results_dir)
        self.env = os.environ.copy()
        self.env["PYTHONUTF8"] = "1"
        # 固定验证输出语言，避免调用者环境或 pytest 全局语言覆盖配置。
        self.env["NASPHOTOSYNC_LANG"] = "en"
        self.step_index = 0
        self.passed = 0
        self.failures: list[str] = []
        self.log_path.touch()
        set_private_mode(self.log_path, 0o600)

    def log(self, message: str) -> None:
        """同时输出到终端与冒烟日志文件。"""
        print(message, flush=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(message + "\n")

    def cli(self, config_path: Path, *args: str) -> list[str]:
        """构造带独立配置的命令行。"""
        return [*self.cli_command, "--config", str(config_path), *args]

    def run(
        self,
        name: str,
        command: list[str],
        *,
        expect: tuple[int, ...] = (0,),
        parse_json: bool = False,
    ) -> CommandResult:
        """执行一个命令步骤，校验退出码并可解析 JSON 输出。"""
        self.step_index += 1
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_")
        prefix = self.results_dir / f"{self.step_index:02d}-{safe_name}"
        self.log(f"==> {name}")
        if self.verbose:
            self.log("    $ " + shlex.join(command))
        started = time.monotonic()
        try:
            proc = _run_process(
                command,
                timeout=self.command_timeout,
                env=self.env,
            )
        except subprocess.TimeoutExpired as exc:
            self.failures.append(name)
            self.log(f"    FAIL: 超时（{self.command_timeout}s）: {exc}")
            raise SmokeError(f"{name} 执行超时") from exc
        elapsed = time.monotonic() - started
        _write_text(prefix.with_suffix(".out"), proc.stdout)
        _write_text(prefix.with_suffix(".err"), proc.stderr)
        self.log(f"    exit={proc.returncode} ({elapsed:.2f}s)")
        if self.verbose and proc.stdout.strip():
            for line in proc.stdout.rstrip().splitlines():
                self.log("    | " + line)
        if self.verbose and proc.stderr.strip():
            for line in proc.stderr.rstrip().splitlines():
                self.log("    ! " + line)
        if proc.returncode not in expect:
            self.failures.append(name)
            self.log(f"    FAIL: 期望退出码 {expect}，实际 {proc.returncode}")
            self._print_failure_output(proc.stdout, proc.stderr)
            raise SmokeError(f"{name} 退出码异常: {proc.returncode}")
        data = None
        if parse_json:
            try:
                data = json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                self.failures.append(name)
                self.log(f"    FAIL: stdout 不是合法 JSON: {exc}")
                self._print_failure_output(proc.stdout, proc.stderr)
                raise SmokeError(f"{name} 输出不是合法 JSON") from exc
        self.passed += 1
        self.log(f"    PASS: {name}")
        return CommandResult(
            name=name,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            data=data,
        )

    def run_cli(
        self,
        name: str,
        config_path: Path,
        *args: str,
        expect: tuple[int, ...] = (0,),
        parse_json: bool = False,
    ) -> CommandResult:
        """执行 nasphotosync 子命令步骤。"""
        return self.run(
            name,
            self.cli(config_path, *args),
            expect=expect,
            parse_json=parse_json,
        )

    def run_cli_with_signal(
        self,
        name: str,
        config_path: Path,
        *args: str,
        sig: int,
        expect: tuple[int, ...] = (0,),
        delay: float = 1.5,
        timeout: float = 15.0,
    ) -> CommandResult:
        """
        启动 CLI 子进程并在延迟后发送信号，验证退出码与日志。

        Args:
            name: 步骤名称
            config_path: 配置文件路径
            *args: 传给 nasphotosync 的参数
            sig: 要发送的信号编号
            expect: 允许的退出码
            delay: 启动后等待信号处理的秒数
            timeout: 等待子进程退出的秒数

        Returns:
            进程执行结果

        Raises:
            SmokeError: 进程提前退出、超时或退出码不符合预期
        """
        self.step_index += 1
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_")
        prefix = self.results_dir / f"{self.step_index:02d}-{safe_name}"
        command = self.cli(config_path, *args)
        self.log(f"==> {name}")
        if self.verbose:
            self.log("    $ " + shlex.join(command))
        started = time.monotonic()
        proc = subprocess.Popen(
            command,
            cwd=str(Path(__file__).resolve().parents[2]),
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            time.sleep(delay)
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                _write_text(prefix.with_suffix(".out"), stdout)
                _write_text(prefix.with_suffix(".err"), stderr)
                self.failures.append(name)
                self.log(f"    FAIL: 子进程在发送信号前已退出 ({proc.returncode})")
                self._print_failure_output(stdout, stderr)
                raise SmokeError(f"{name} 在发送信号前已退出")
            proc.send_signal(sig)
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                stdout, stderr = proc.communicate()
                _write_text(prefix.with_suffix(".out"), stdout)
                _write_text(prefix.with_suffix(".err"), stderr)
                self.failures.append(name)
                self.log(f"    FAIL: 收到信号后 {timeout:g}s 未退出")
                self._print_failure_output(stdout, stderr)
                raise SmokeError(f"{name} 收到信号后未退出") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        elapsed = time.monotonic() - started
        _write_text(prefix.with_suffix(".out"), stdout)
        _write_text(prefix.with_suffix(".err"), stderr)
        self.log(f"    exit={proc.returncode} ({elapsed:.2f}s)")
        if self.verbose and stdout.strip():
            for line in stdout.rstrip().splitlines():
                self.log("    | " + line)
        if self.verbose and stderr.strip():
            for line in stderr.rstrip().splitlines():
                self.log("    ! " + line)
        if proc.returncode not in expect:
            self.failures.append(name)
            self.log(f"    FAIL: 期望退出码 {expect}，实际 {proc.returncode}")
            self._print_failure_output(stdout, stderr)
            raise SmokeError(f"{name} 退出码异常: {proc.returncode}")
        self.passed += 1
        self.log(f"    PASS: {name}")
        return CommandResult(
            name=name,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            data=None,
        )

    def expect(self, condition: bool, message: str) -> None:
        """断言条件成立，否则记录失败并抛出 SmokeError。"""
        if not condition:
            self.failures.append(message)
            self.log(f"    FAIL: {message}")
            raise SmokeError(message)

    def assert_private_mode(
        self,
        path: Path,
        expected: int,
        label: str,
    ) -> None:
        """在 POSIX 上断言私有权限，Windows 跳过。"""
        from .platform import actual_mode

        actual = actual_mode(path)
        if actual is None:
            return
        self.expect(
            actual == expected,
            f"{label} 权限不是 {expected:04o}（实际 {actual:04o}）",
        )

    def _print_failure_output(self, stdout: str, stderr: str) -> None:
        """在失败时打印诊断输出尾部。"""
        for label, text in (("stdout", stdout), ("stderr", stderr)):
            stripped = text.strip()
            if not stripped:
                continue
            lines = stripped.splitlines()
            tail = lines[-30:]
            self.log(f"    --- {label} (last {len(tail)} lines) ---")
            for line in tail:
                self.log("    " + line)
