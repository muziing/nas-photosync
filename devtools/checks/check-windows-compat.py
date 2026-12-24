#!/usr/bin/env python3
"""
静态检查测试代码中的 Windows 不兼容模式

在 Linux 开发环境中无法直接执行 Windows CI，本脚本通过 AST 静态扫描
``tests/`` 中几类高频跨平台失败：

- 对非 UTF-8 字节调用 ``os.fsdecode`` / ``os.fsencode``：Windows 不会像
  POSIX 那样产生 surrogateescape 代理项，会在收集阶段直接抛
  ``UnicodeDecodeError``；
- 测试函数使用 ``Path.symlink_to``、``os.symlink``、``os.mkfifo`` 创建
  POSIX 符号链接/FIFO，却没有 ``posix_only``/``skipif`` 或运行时 Windows
  跳过保护；
- 在路径拼接中直接使用控制字符或 Windows 非法文件名字符
  （``< > : " | ? *`` 等），且该测试函数没有 POSIX/Windows 跳过保护；
- 把 ``/...`` 形式的 POSIX 根路径硬编码为本地绝对路径（传给本地路径校验
  函数，或用于 ``is_absolute()`` / ``os.path.isabs()``），却未使用
  ``tmp_path`` 或 POSIX/Windows 跳过保护：Windows 下 ``Path("/x")`` 不是
  绝对路径，行为与 Linux 不同；
- 测试直接对 ``powershell`` / ``pwsh`` / ``cmd`` 调用 ``subprocess``，或
  用 ``sys.executable`` 启动子进程却没有 ``-X utf8`` / 显式 UTF-8 环境；
- Windows 验收 PowerShell 脚本混用 ``Add-Content`` 与 ``Tee-Object`` 写日志；
- ``scripts/*.cmd`` 不能严格按 UTF-8 解码，或非 ASCII 输出前缺少
  ``chcp 65001``。

用法::

    python devtools/checks/check-windows-compat.py
    python devtools/checks/check-windows-compat.py --root tests

退出码：0 表示未发现问题，1 表示发现疑似不兼容写法，2 表示读取/语法错误。
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WIN_FORBIDDEN_PATH_CHARS = frozenset('<>:"|?*')
POSIX_ONLY_CALLS = frozenset({"symlink_to", "symlink", "mkfifo", "link"})
FS_MUTATION_METHODS = frozenset(
    {
        "write_text",
        "write_bytes",
        "mkdir",
        "touch",
        "open",
        "symlink_to",
        "unlink",
        "rename",
        "replace",
    }
)
FS_MUTATION_CALLS = frozenset({"open", "_write_exact"})
POSIX_ROOT_WRAPPERS = frozenset({"Path", "PurePath", "PosixPath", "str", "fspath"})
LOCAL_PATH_VALIDATOR_EXCLUDES = ("remote", "url", "ledger", "relative")
LOCAL_PATH_VALIDATOR_TOKENS = ("local", "directory", "dir", "path", "file", "key")
WINDOWS_SHELL_PROGRAMS = frozenset(
    {
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "cmd",
        "cmd.exe",
    }
)
SUBPROCESS_CALLS = frozenset({"run", "Popen"})


def _is_invalid_utf8_bytes(value: bytes) -> bool:
    """
    判断 bytes 是否包含无法按严格 UTF-8 解码的字节

    Args:
        value: 字节串常量

    Returns:
        严格 UTF-8 解码失败时返回 ``True``
    """
    try:
        value.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return True
    return False


def _constant_bytes(node: ast.AST) -> bytes | None:
    """
    提取 ``b"..."`` 常量或 ``bytes`` 字面量的值

    Args:
        node: 待检查的 AST 节点

    Returns:
        bytes 值；不是 bytes 常量时返回 ``None``
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, bytes):
        return node.value
    return None


def _call_name(node: ast.Call) -> str | None:
    """
    返回函数调用的简单名称或属性末尾名称

    Args:
        node: Call 节点

    Returns:
        名称字符串；无法识别时返回 ``None``
    """
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _is_os_fs_call(node: ast.Call) -> bool:
    """
    判断调用是否为 ``os.fsdecode`` 或 ``os.fsencode``

    Args:
        node: Call 节点

    Returns:
        属于目标调用时返回 ``True``
    """
    func = node.func
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr not in {"fsdecode", "fsencode"}:
        return False
    return isinstance(func.value, ast.Name) and func.value.id == "os"


def _node_source(text: str, node: ast.AST) -> str:
    """
    读取 AST 节点对应的源码片段

    Args:
        text: 完整文件文本
        node: AST 节点

    Returns:
        源码片段；无法定位时返回空字符串
    """
    return ast.get_source_segment(text, node) or ""


def _collect_decorator_text(text: str, node: ast.AST) -> str:
    """
    收集函数/类全部装饰器源码文本

    Args:
        text: 完整文件文本
        node: FunctionDef/ClassDef 节点

    Returns:
        装饰器源码拼接文本
    """
    return "\n".join(
        _node_source(text, decorator)
        for decorator in getattr(node, "decorator_list", [])
    )


def _module_has_windows_skip(tree: ast.Module, text: str) -> bool:
    """
    判断模块级是否通过 ``pytestmark`` 或常量对整个文件跳过 Windows

    Args:
        tree: 模块 AST
        text: 完整文件文本

    Returns:
        存在模块级跳过标记时返回 ``True``
    """
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name)
            and target.id in {"pytestmark", "posix_only", "POSIX_ONLY"}
            for target in node.targets
        ):
            continue
        value_text = _node_source(text, node.value)
        if any(token in value_text for token in ("win32", '"nt"', "'nt'", "posix")):
            return True
    return False


def _function_guarded(text: str, function: ast.AST, parent_guard: bool) -> bool:
    """
    判断测试函数是否已有 POSIX/Windows 平台保护

    Args:
        text: 完整文件文本
        function: 测试函数节点
        parent_guard: 所属类或模块是否已有跳过保护

    Returns:
        存在保护时返回 ``True``
    """
    if parent_guard:
        return True
    decorators = _collect_decorator_text(text, function)
    if any(
        token in decorators
        for token in ("posix_only", "POSIX_ONLY", "skipif", "skip", "win32", "nt")
    ):
        return True
    body = _node_source(text, function)
    return any(
        token in body
        for token in ("os.name", "sys.platform", "winerror", "pytest.skip")
    )


def _has_control_or_windows_forbidden(text: str) -> bool:
    """
    判断字符串是否含控制字符或 Windows 非法文件名字符

    代理项字符串仅在内存中构造、不落盘时仍可用于校验逻辑测试，因此这里
    不将其视为路径拼接违规；``os.fsdecode`` 非法字节由编码检查单独覆盖。

    Args:
        text: 字符串常量

    Returns:
        含控制字符或 Windows 非法文件名字符时返回 ``True``
    """
    for char in text:
        if ord(char) < 0x20 or char in WIN_FORBIDDEN_PATH_CHARS:
            return True
    return False


def _path_join_constant(node: ast.AST) -> str | None:
    """
    提取 ``Path / "组件"`` 右侧的常量文件名字符串

    Args:
        node: 待检查表达式

    Returns:
        右侧字符串常量；不匹配时返回 ``None``
    """
    if not isinstance(node, ast.BinOp):
        return None
    if not isinstance(node.op, ast.Div):
        return None
    right = node.right
    if isinstance(right, ast.Constant) and isinstance(right.value, str):
        return right.value
    return None


def _bad_path_variables(function: ast.AST) -> set[str]:
    """
    收集由危险路径拼接赋值得到的变量名

    Args:
        function: 测试函数节点

    Returns:
        变量名集合
    """
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            joined = _path_join_constant(node.value)
            if joined is not None and _has_control_or_windows_forbidden(joined):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            joined = _path_join_constant(node.value)
            if joined is not None and _has_control_or_windows_forbidden(joined):
                if isinstance(node.target, ast.Name):
                    names.add(node.target.id)
    return names


def _is_bad_path_expr(node: ast.AST, bad_vars: set[str]) -> bool:
    """
    判断表达式是否表示带非法文件名字符的路径

    Args:
        node: 路径表达式
        bad_vars: 已识别为危险路径的变量名集合

    Returns:
        是危险路径表达式时返回 ``True``
    """
    joined = _path_join_constant(node)
    if joined is not None and _has_control_or_windows_forbidden(joined):
        return True
    return isinstance(node, ast.Name) and node.id in bad_vars


def _is_posix_root_expr(node: ast.AST, posix_vars: set[str]) -> bool:
    """
    判断表达式是否表示硬编码的 POSIX 根路径

    识别 ``"/x"``、``Path("/x")``、``str(Path("/x"))`` 以及已绑定的变量；
    ``tmp_path / "x"`` 等跨平台构造不属于此列。

    Args:
        node: 待检查表达式
        posix_vars: 由 POSIX 根路径赋值得到的变量名集合

    Returns:
        是 POSIX 根路径表达式时返回 ``True``
    """
    if isinstance(node, ast.Name):
        return node.id in posix_vars
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.startswith("/")
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name in POSIX_ROOT_WRAPPERS and node.args:
            return _is_posix_root_expr(node.args[0], posix_vars)
    return False


def _posix_root_variables(function: ast.AST) -> set[str]:
    """
    收集由 POSIX 根路径赋值得到的变量名

    Args:
        function: 测试函数节点

    Returns:
        变量名集合
    """
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and _is_posix_root_expr(node.value, names):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name) and _is_posix_root_expr(
                node.value, names
            ):
                names.add(node.target.id)
    return names


def _is_local_path_validator_call(node: ast.Call) -> bool:
    """
    判断调用是否为本地路径校验函数

    ``validate_remote_path``、WebDAV URL 与账本相对路径等远端语义允许 POSIX
    根路径，不在此列。

    Args:
        node: Call 节点

    Returns:
        属于本地路径校验调用时返回 ``True``
    """
    name = _call_name(node)
    if not name:
        return False
    lower = name.lower()
    if not (lower.startswith("validate_") or lower.startswith("_validate_")):
        return False
    if any(token in lower for token in LOCAL_PATH_VALIDATOR_EXCLUDES):
        return False
    return any(token in lower for token in LOCAL_PATH_VALIDATOR_TOKENS)


def _check_posix_root_paths(
    path: Path,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    posix_vars: set[str],
) -> list[str]:
    """
    检查测试函数中误用 POSIX 根路径字面量作为本地绝对路径

    Args:
        path: 当前测试文件路径
        function: 测试函数节点
        posix_vars: 由 POSIX 根路径赋值得到的变量名集合

    Returns:
        问题描述列表
    """
    problems: list[str] = []
    for child in ast.walk(function):
        if not isinstance(child, ast.Call):
            continue
        name = _call_name(child)
        if (
            name == "is_absolute"
            and isinstance(child.func, ast.Attribute)
            and _is_posix_root_expr(child.func.value, posix_vars)
        ):
            problems.append(
                f"{path}:{child.lineno}: POSIX-root path literal is not an "
                "absolute path on Windows; build local paths with tmp_path or "
                "add a Windows/POSIX skip guard"
            )
        elif (
            name == "isabs"
            and child.args
            and _is_posix_root_expr(child.args[0], posix_vars)
        ):
            problems.append(
                f"{path}:{child.lineno}: POSIX-root path literal passed to "
                "isabs() is not an absolute path on Windows; build local "
                "paths with tmp_path or add a Windows/POSIX skip guard"
            )
        elif (
            _is_local_path_validator_call(child)
            and child.args
            and _is_posix_root_expr(child.args[0], posix_vars)
        ):
            problems.append(
                f"{path}:{child.lineno}: POSIX-root path literal passed to "
                "local path validator on Windows; build local paths with "
                "tmp_path or add a Windows/POSIX skip guard"
            )
    return problems


def _is_subprocess_call(node: ast.Call) -> bool:
    """
    判断调用是否为 ``subprocess.run`` 或 ``subprocess.Popen``

    Args:
        node: 待检查的调用节点

    Returns:
        属于目标子进程调用时返回 ``True``
    """
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr in SUBPROCESS_CALLS
        and isinstance(func.value, ast.Name)
        and func.value.id == "subprocess"
    )


def _command_elements(node: ast.AST) -> list[ast.expr] | None:
    """
    提取命令参数列表中的元素节点

    Args:
        node: ``subprocess`` 调用的第一个参数

    Returns:
        列表/元组元素节点；非列表形式时返回 ``None``
    """
    if isinstance(node, (ast.List, ast.Tuple)):
        return list(node.elts)
    return None


def _literal_program_name(elements: list[ast.expr]) -> str:
    """
    提取命令列表第一个元素的可执行程序名

    Args:
        elements: 命令参数元素列表

    Returns:
        小写程序名；不是字符串常量时返回空字符串
    """
    if not elements:
        return ""
    first = elements[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return ""


def _uses_sys_executable(elements: list[ast.expr]) -> bool:
    """
    判断命令列表是否由 ``sys.executable`` 启动 Python 子进程

    Args:
        elements: 命令参数元素列表

    Returns:
        包含 ``sys.executable`` 时返回 ``True``
    """
    return any(
        isinstance(element, ast.Attribute)
        and element.attr == "executable"
        and isinstance(element.value, ast.Name)
        and element.value.id == "sys"
        for element in elements
    )


def _forces_python_utf8(
    call: ast.Call,
    elements: list[ast.expr],
    text: str,
) -> bool:
    """
    判断 Python 子进程调用是否显式启用 UTF-8 输出

    Args:
        call: ``subprocess`` 调用节点
        elements: 命令参数元素列表
        text: 当前文件完整源码，用于检查环境变量源码

    Returns:
        命令包含 ``-X utf8`` 或环境显式设置 UTF-8 时返回 ``True``
    """
    if any(
        isinstance(element, ast.Constant) and element.value == "-Xutf8"
        for element in elements
    ):
        return True
    for left, right in zip(elements, elements[1:], strict=False):
        if (
            isinstance(left, ast.Constant)
            and left.value == "-X"
            and isinstance(right, ast.Constant)
            and right.value == "utf8"
        ):
            return True
    for keyword in call.keywords:
        if keyword.arg != "env":
            continue
        env_source = _node_source(text, keyword.value).upper()
        if "PYTHONUTF8" in env_source or "PYTHONIOENCODING" in env_source:
            return True
    return False


def _check_subprocess_encoding(
    path: Path,
    call: ast.Call,
    text: str,
) -> list[str]:
    """
    检查测试中的子进程调用编码约定

    Args:
        path: 当前测试文件路径
        call: ``subprocess.run/Popen`` 调用节点
        text: 当前文件完整源码

    Returns:
        问题描述列表
    """
    if not call.args:
        return []
    elements = _command_elements(call.args[0])
    if elements is None:
        return []
    problems: list[str] = []
    program = _literal_program_name(elements)
    if program in WINDOWS_SHELL_PROGRAMS:
        problems.append(
            f"{path}:{call.lineno}: direct subprocess call to Windows shell "
            f"'{program}'; use _run_powershell() with UTF-8 console wrapper "
            "or capture output explicitly as UTF-8"
        )
    if _uses_sys_executable(elements) and not _forces_python_utf8(call, elements, text):
        problems.append(
            f"{path}:{call.lineno}: subprocess using sys.executable must pass "
            "'-X', 'utf8' or an explicit UTF-8 environment so non-ASCII output "
            "is deterministic on Windows"
        )
    return problems


def _powershell_code_text(content: str) -> str:
    """
    移除 PowerShell 单行与块注释，返回代码文本

    Args:
        content: 完整脚本内容

    Returns:
        仅含代码的文本
    """
    lines: list[str] = []
    in_block = False
    for raw_line in content.splitlines():
        line = raw_line
        while True:
            if in_block:
                end = line.find("#>")
                if end == -1:
                    line = ""
                    break
                line = line[end + 2 :]
                in_block = False
            else:
                start = line.find("<#")
                if start == -1:
                    break
                end = line.find("#>", start + 2)
                if end == -1:
                    line = line[:start]
                    in_block = True
                    break
                line = line[:start] + line[end + 2 :]
        code = line.split("#", 1)[0]
        if code.strip():
            lines.append(code)
    return "\n".join(lines)


def _check_windows_assets() -> list[str]:
    """
    检查 Windows 验收脚本与用户 cmd 启动脚本的编码约定

    Returns:
        问题描述列表
    """
    problems: list[str] = []
    windows_dir = REPO_ROOT / "devtools" / "smoke" / "windows"
    if windows_dir.is_dir():
        for script in sorted(windows_dir.glob("*.ps1")):
            try:
                content = script.read_bytes().decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                problems.append(
                    f"{script}: PowerShell script is not valid UTF-8: {exc}"
                )
                continue
            code = _powershell_code_text(content)
            if "Add-Content" in code and "Tee-Object" in code:
                problems.append(
                    f"{script}: avoid mixing Add-Content and Tee-Object for "
                    "log output; use one UTF-8 log writer"
                )

    scripts_dir = REPO_ROOT / "scripts"
    if scripts_dir.is_dir():
        for cmd_script in sorted(scripts_dir.rglob("*.cmd")):
            try:
                content = cmd_script.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                problems.append(
                    f"{cmd_script}: .cmd script could not be strictly decoded "
                    f"as UTF-8 (use pure ASCII or explicit chcp handling): {exc}"
                )
                continue
            if "\x00" in content:
                problems.append(f"{cmd_script}: .cmd script contains NUL bytes")
                continue
            if content.isascii():
                continue
            non_comment = [
                line
                for line in content.splitlines()
                if not line.lstrip().lower().startswith("rem")
            ]
            chcp_index = next(
                (
                    index
                    for index, line in enumerate(non_comment)
                    if line.strip().lower().startswith("chcp 65001")
                ),
                None,
            )
            first_non_ascii = next(
                (index for index, line in enumerate(non_comment) if not line.isascii()),
                None,
            )
            if chcp_index is None or (
                first_non_ascii is not None and chcp_index > first_non_ascii
            ):
                problems.append(
                    f"{cmd_script}: non-ASCII .cmd output must be pure ASCII "
                    "or switch to chcp 65001 before the first non-ASCII line"
                )
    return problems


def _check_file(path: Path) -> list[str]:
    """
    检查单个测试文件

    Args:
        path: 测试源文件路径

    Returns:
        问题描述列表
    """
    try:
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return [f"{path}: cannot parse file: {exc}"]

    problems: list[str] = []
    module_guard = _module_has_windows_skip(tree, text)

    def walk(node: ast.AST, parent_guard: bool = module_guard) -> None:
        """递归遍历节点并维护所属函数/类的平台保护状态"""
        current_guard = parent_guard
        if isinstance(node, ast.ClassDef):
            class_decorators = _collect_decorator_text(text, node)
            current_guard = current_guard or any(
                token in class_decorators
                for token in ("posix_only", "POSIX_ONLY", "skipif", "skip")
            )

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            current_guard = _function_guarded(text, node, current_guard)
            bad_vars = _bad_path_variables(node)
            posix_vars = _posix_root_variables(node)
            if not current_guard:
                problems.extend(_check_posix_root_paths(path, node, posix_vars))
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                if _is_subprocess_call(child):
                    problems.extend(_check_subprocess_encoding(path, child, text))
                name = _call_name(child)
                if name in POSIX_ONLY_CALLS and not current_guard:
                    problems.append(
                        f"{path}:{child.lineno}: POSIX-only call "
                        f"'{name}' in a test without Windows/POSIX skip guard"
                    )
                if _is_os_fs_call(child) and child.args:
                    raw = _constant_bytes(child.args[0])
                    if raw is not None and _is_invalid_utf8_bytes(raw):
                        if not current_guard:
                            problems.append(
                                f"{path}:{child.lineno}: invalid UTF-8 bytes "
                                "passed to os.fsdecode/fsencode without POSIX "
                                "guard; use a direct surrogate string or skip "
                                "on Windows"
                            )
                if current_guard:
                    continue
                receiver = (
                    child.func.value if isinstance(child.func, ast.Attribute) else None
                )
                if (
                    isinstance(child.func, ast.Attribute)
                    and child.func.attr in FS_MUTATION_METHODS
                    and receiver is not None
                    and _is_bad_path_expr(receiver, bad_vars)
                ):
                    problems.append(
                        f"{path}:{child.lineno}: filesystem mutation "
                        f"'{child.func.attr}' uses a path with control/"
                        "Windows-forbidden characters without skip guard"
                    )
                if name in FS_MUTATION_CALLS and child.args:
                    if _is_bad_path_expr(child.args[0], bad_vars):
                        problems.append(
                            f"{path}:{child.lineno}: filesystem call '{name}' "
                            "uses a path with control/Windows-forbidden "
                            "characters without skip guard"
                        )
            return

        # 类体或模块级的参数化装饰器会在收集阶段求值，必须同样检查
        if isinstance(node, ast.Call) and _is_os_fs_call(node) and node.args:
            raw = _constant_bytes(node.args[0])
            if raw is not None and _is_invalid_utf8_bytes(raw):
                if not current_guard:
                    problems.append(
                        f"{path}:{node.lineno}: invalid UTF-8 bytes passed to "
                        "os.fsdecode/fsencode at collection time without POSIX "
                        "guard; use a direct surrogate string or skip on Windows"
                    )
        for child in ast.iter_child_nodes(node):
            walk(child, current_guard)

    walk(tree)
    return problems


def _iter_test_files(root: Path) -> list[Path]:
    """
    枚举测试目录下的 Python 文件

    Args:
        root: 测试根目录

    Returns:
        排序后的测试文件列表
    """
    if root.is_file():
        return [root]
    return sorted(
        path for path in root.rglob("*.py") if "__pycache__" not in path.parts
    )


def _configure_stdio() -> None:
    """在非 UTF-8 控制台或管道下避免中文输出触发 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    """
    执行跨平台测试静态检查

    Args:
        argv: 命令行参数；默认使用 ``sys.argv``

    Returns:
        0 表示通过，1 表示发现潜在问题，2 表示路径错误
    """
    _configure_stdio()
    parser = argparse.ArgumentParser(description="Check Windows test compatibility")
    parser.add_argument(
        "--root",
        default=str(REPO_ROOT / "tests"),
        help="Test root directory or file to scan",
    )
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.exists():
        print(f"错误: 路径不存在: {root}", file=sys.stderr)
        return 2

    problems: list[str] = []
    for path in _iter_test_files(root):
        problems.extend(_check_file(path))
    problems.extend(_check_windows_assets())

    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(
            f"Windows 兼容性静态检查失败：{len(problems)} 个疑似问题",
            file=sys.stderr,
        )
        return 1

    print("Windows 兼容性静态检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
