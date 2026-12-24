"""
包依赖与架构边界测试

用静态 AST 分析守住顶层包依赖矩阵、包级/模块级无环、跨包私有导入、具体
后端装配点和平台分支白名单，防止后续重构重新引入架构漂移。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "nas_photosync"
PACKAGE_NAME = "nas_photosync"

# 每个顶层包允许依赖的其他顶层包；根目录入口只允许 core 与 cli
ALLOWED_PACKAGE_EDGES: dict[str, set[str]] = {
    "<root>": {"core", "cli"},
    "core": set(),
    "platforms": {"core"},
    "storage": {"core"},
    "target": {"core"},
    "media": {"core"},
    "source": {"core", "media"},
    "ledger": {"core", "target", "storage"},
    "sync": {
        "core",
        "platforms",
        "media",
        "source",
        "storage",
        "target",
        "ledger",
    },
    "app": {
        "core",
        "platforms",
        "media",
        "source",
        "storage",
        "target",
        "ledger",
        "sync",
    },
    "cli": {"app", "core"},
}

# 具体目标后端类只允许在 target 包内部和 app/runtime.py 中导入与实例化
CONCRETE_BACKEND_CLASSES = frozenset({"LocalBackend", "SSHBackend", "WebDAVBackend"})

# app 包内允许直接引用 target 的模块（runtime 为唯一装配点，其余仅使用纯校验或探测辅助）
APP_TARGET_ALLOWED_MODULES = frozenset(
    {
        "app/runtime.py",
        "app/services.py",
        "app/config_validation.py",
        "app/doctor.py",
        "app/watch.py",
    }
)

# 允许出现平台分支判断的文件；platforms/ 整个包天然允许
PLATFORM_BRANCH_ALLOWED_FILES = frozenset(
    {
        "core/fsutil.py",
        "storage/sqlite.py",
        "source/mounts.py",
        "source/cardid.py",
        "source/detector.py",
        "target/local.py",
        "target/sftp.py",
        "target/webdav.py",
        "sync/fastskip_models.py",
        "app/config.py",
        "app/config_validation.py",
        "app/doctor.py",
        "app/i18n.py",
    }
)

# 平台专属标准库模块只允许在 platforms/ 中导入
PLATFORM_SPECIFIC_MODULES = frozenset({"fcntl", "msvcrt", "winreg"})


def _iter_source_files() -> list[Path]:
    """
    返回按路径排序的全部源码文件

    Returns:
        源码文件路径列表
    """
    return sorted(SRC_ROOT.rglob("*.py"))


def _package_for_path(path: Path) -> str:
    """
    计算源码文件所属顶层包

    Args:
        path: 源码文件路径

    Returns:
        顶层包名；直接位于包根目录的文件返回 ``<root>``
    """
    relative = path.relative_to(SRC_ROOT)
    return relative.parts[0] if len(relative.parts) > 1 else "<root>"


def _module_name(path: Path) -> str:
    """
    把源码路径转换为模块名

    Args:
        path: 源码文件路径

    Returns:
        形如 ``nas_photosync.app.config`` 的模块名；包 `__init__` 返回包名
    """
    relative = path.relative_to(SRC_ROOT)
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return PACKAGE_NAME
    return f"{PACKAGE_NAME}.{'.'.join(parts)}"


def _resolve_import_from_module(
    node: ast.ImportFrom,
    current_module: str,
    *,
    is_package_init: bool,
) -> str | None:
    """
    解析 ``ImportFrom`` 的绝对模块名

    Args:
        node: ``import ... from ...`` 语法树节点
        current_module: 当前文件模块名
        is_package_init: 当前文件是否为包 ``__init__.py``

    Returns:
        绝对模块名；相对导入越界时返回 ``None``
    """
    if node.level == 0:
        return node.module
    base_parts = (
        current_module.split(".") if is_package_init else current_module.split(".")[:-1]
    )
    if node.level > len(base_parts):
        return None
    base = base_parts[: len(base_parts) - node.level + 1]
    if node.module:
        base.extend(node.module.split("."))
    return ".".join(base)


def _iter_import_statements(
    path: Path,
) -> Iterator[tuple[str, list[str], bool]]:
    """
    遍历文件内的内部导入语句

    Args:
        path: 源码文件路径

    Yields:
        ``(导入模块名, 导入符号名列表, 是否相对导入)``
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    current_module = _module_name(path)
    is_package_init = path.name == "__init__.py"
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _resolve_import_from_module(
                node,
                current_module,
                is_package_init=is_package_init,
            )
            if not module:
                continue
            if module == PACKAGE_NAME:
                # ``from nas_photosync import cli`` 按具体别名解析为子模块
                for alias in node.names:
                    yield f"{PACKAGE_NAME}.{alias.name}", [alias.name], node.level > 0
                continue
            yield module, [alias.name for alias in node.names], node.level > 0
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, [], False


def _package_for_module(module: str) -> str:
    """
    把模块名映射为顶层包名

    Args:
        module: 绝对模块名

    Returns:
        顶层包名；包根模块返回 ``<root>``
    """
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else "<root>"


def _package_imports() -> dict[str, set[str]]:
    """
    统计每个顶层包对其他顶层包的导入

    Returns:
        包名到依赖包集合的映射
    """
    graph: dict[str, set[str]] = {}
    for path in _iter_source_files():
        package = _package_for_path(path)
        dependencies = graph.setdefault(package, set())
        for module, _names, _relative in _iter_import_statements(path):
            if not module.startswith(PACKAGE_NAME):
                continue
            target = _package_for_module(module)
            if target != package:
                dependencies.add(target)
    return graph


def _module_imports() -> dict[str, set[str]]:
    """
    统计模块级内部依赖图

    Returns:
        模块名到被导入内部模块集合的映射
    """
    module_names = {_module_name(path) for path in _iter_source_files()}
    graph: dict[str, set[str]] = {}
    for path in _iter_source_files():
        module = _module_name(path)
        dependencies: set[str] = set()
        for imported, _names, _relative in _iter_import_statements(path):
            if not imported.startswith(PACKAGE_NAME):
                continue
            if imported in module_names and imported != module:
                dependencies.add(imported)
        graph[module] = dependencies
    return graph


def _find_cycle(graph: dict[str, set[str]]) -> list[str]:
    """
    深度优先查找有向图中的环

    Args:
        graph: 邻接表

    Returns:
        发现环时返回环路径；否则返回空列表
    """
    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def visit(node: str) -> list[str]:
        """递归访问节点并返回发现的环路径"""
        if node in visiting:
            start = stack.index(node)
            return stack[start:] + [node]
        if node in visited:
            return []
        visiting.add(node)
        stack.append(node)
        for dependency in graph.get(node, set()):
            cycle = visit(dependency)
            if cycle:
                return cycle
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        return []

    for node in graph:
        cycle = visit(node)
        if cycle:
            return cycle
    return []


def test_package_imports_follow_allowed_matrix() -> None:
    """顶层包只能依赖文档允许矩阵中的包"""
    graph = _package_imports()
    assert set(graph) <= set(ALLOWED_PACKAGE_EDGES)
    for package, dependencies in graph.items():
        unexpected = dependencies - ALLOWED_PACKAGE_EDGES[package]
        assert unexpected == set(), f"{package} -> {sorted(unexpected)}"
    assert graph["core"] == set()


def test_package_dependencies_are_acyclic() -> None:
    """顶层包之间不应存在循环依赖"""
    assert _find_cycle(_package_imports()) == []


def test_module_dependencies_are_acyclic() -> None:
    """包内模块级依赖同样不应存在循环"""
    cycle = _find_cycle(_module_imports())
    assert cycle == [], f"module import cycle: {cycle}"


def test_no_cross_package_private_imports() -> None:
    """跨顶层包不得导入单下划线私有模块或符号"""
    violations: list[str] = []
    for path in _iter_source_files():
        source_package = _package_for_path(path)
        for module, names, _relative in _iter_import_statements(path):
            if not module.startswith(PACKAGE_NAME):
                continue
            target_package = _package_for_module(module)
            if target_package == source_package:
                continue
            private_segments = [
                part
                for part in module.split(".")[1:]
                if part.startswith("_") and not part.startswith("__")
            ]
            if private_segments:
                violations.append(
                    f"{path.relative_to(SRC_ROOT)}: import private module {module}"
                )
            for name in names:
                if name.startswith("_") and not name.startswith("__"):
                    violations.append(
                        f"{path.relative_to(SRC_ROOT)}: from {module} import {name}"
                    )
    assert violations == []


def test_concrete_backends_constructed_only_in_runtime() -> None:
    """具体目标后端类只能在 target 包与 app/runtime.py 中导入和构造"""
    violations: list[str] = []
    for path in _iter_source_files():
        relative = path.relative_to(SRC_ROOT).as_posix()
        if relative.startswith("target/") or relative == "app/runtime.py":
            continue
        for module, names, _relative in _iter_import_statements(path):
            if not module.startswith(f"{PACKAGE_NAME}.target"):
                continue
            for name in names:
                if name in CONCRETE_BACKEND_CLASSES:
                    violations.append(f"{relative}: from {module} import {name}")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            else:
                continue
            if name in CONCRETE_BACKEND_CLASSES:
                violations.append(f"{relative}:{node.lineno}: call {name}()")
    assert violations == []


def test_app_target_import_allowlist() -> None:
    """app 包内仅白名单模块允许引用 target 包"""
    violations: list[str] = []
    for path in _iter_source_files():
        relative = path.relative_to(SRC_ROOT).as_posix()
        if not relative.startswith("app/"):
            continue
        if relative in APP_TARGET_ALLOWED_MODULES:
            continue
        for module, _names, _relative in _iter_import_statements(path):
            if module == f"{PACKAGE_NAME}.target" or module.startswith(
                f"{PACKAGE_NAME}.target."
            ):
                violations.append(f"{relative}: import {module}")
    assert violations == []


def test_config_module_does_not_import_sync() -> None:
    """基础配置层不应反向依赖同步业务层"""
    config_module = f"{PACKAGE_NAME}.app.config"
    dependencies = _module_imports()[config_module]
    sync_dependencies = {
        module
        for module in dependencies
        if module == f"{PACKAGE_NAME}.sync"
        or module.startswith(f"{PACKAGE_NAME}.sync.")
    }
    assert sync_dependencies == set()


def test_platform_branching_limited_to_allowlist() -> None:
    """sys.platform / os.name / IS_WINDOWS 分支仅允许白名单与 platforms 包"""
    violations: list[str] = []
    for path in _iter_source_files():
        relative = path.relative_to(SRC_ROOT).as_posix()
        if (
            relative.startswith("platforms/")
            or relative in PLATFORM_BRANCH_ALLOWED_FILES
        ):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if (node.value.id == "sys" and node.attr == "platform") or (
                    node.value.id == "os" and node.attr == "name"
                ):
                    violations.append(f"{relative}:{node.lineno}: platform branch")
                    break
            if isinstance(node, ast.Name) and node.id == "IS_WINDOWS":
                violations.append(f"{relative}:{node.lineno}: IS_WINDOWS branch")
                break
    assert violations == []


def test_platform_specific_imports_limited_to_platforms() -> None:
    """fcntl / msvcrt / winreg 等平台专属模块只能在 platforms 包导入"""
    violations: list[str] = []
    for path in _iter_source_files():
        relative = path.relative_to(SRC_ROOT).as_posix()
        if relative.startswith("platforms/"):
            continue
        for module, _names, _relative in _iter_import_statements(path):
            root_module = module.split(".")[0]
            if root_module in PLATFORM_SPECIFIC_MODULES:
                violations.append(f"{relative}: import {module}")
    assert violations == []


# 上传协议不得泄漏的 SSH/SFTP 专属成员或状态
UPLOAD_PROTOCOL_FORBIDDEN_MEMBERS = frozenset(
    {
        "run_script",
        "run_sync",
        "file_exists",
        "remove_temp_chunk",
        "run_sftp_batch",
        "upload_one_sftp",
        "temp_dir",
        "remote_sync_available",
        "_ssh_base_cmd_override",
    }
)

# 非 SSH 后端不得保留的协议专属方法或兼容桩
NON_SSH_BACKEND_FORBIDDEN_METHODS = frozenset(
    {
        "run_script",
        "run_sync",
        "run_shell",
        "file_exists",
        "remove_temp_chunk",
        "run_sftp_batch",
        "upload_one_sftp",
    }
)

# 后端实例上不再保存的上传引擎状态
BACKEND_STATE_ATTRIBUTES = frozenset(
    {"temp_dir", "remote_sync_available", "_ssh_base_cmd_override"}
)


def _find_class(path: Path, class_name: str) -> ast.ClassDef:
    """
    在源码文件中查找指定类定义

    Args:
        path: 源码文件路径
        class_name: 类名

    Returns:
        匹配的类定义节点

    Raises:
        AssertionError: 未找到指定类
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return node
    raise AssertionError(f"class {class_name} not found in {path}")


def _self_assigned_attributes(class_node: ast.ClassDef) -> set[str]:
    """
    收集类方法中对 ``self.<attr>`` 的赋值目标

    Args:
        class_node: 类定义节点

    Returns:
        被赋值的实例属性名集合
    """
    attributes: set[str] = set()
    for node in ast.walk(class_node):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
            ):
                attributes.add(target.attr)
    return attributes


def test_upload_protocol_has_no_protocol_specific_members() -> None:
    """UploadBackend 不包含任何 SSH/SFTP 专属方法、状态或进程实现类型"""
    contracts_path = SRC_ROOT / "target" / "contracts.py"
    upload_backend = _find_class(contracts_path, "UploadBackend")
    members = {
        node.name
        for node in upload_backend.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    members.update(
        node.target.id
        for node in upload_backend.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    )
    assert members & UPLOAD_PROTOCOL_FORBIDDEN_MEMBERS == set()
    imported_roots = {
        module.split(".")[0]
        for module, _names, _relative in _iter_import_statements(contracts_path)
    }
    assert "subprocess" not in imported_roots


def test_upload_engine_depends_only_on_contracts_and_core() -> None:
    """上传引擎不导入具体后端、包入口或进程实现模块"""
    uploader_module = f"{PACKAGE_NAME}.target.uploader"
    dependencies = _module_imports()[uploader_module]
    forbidden = {
        module
        for module in dependencies
        if module == f"{PACKAGE_NAME}.target"
        or (
            module.startswith(f"{PACKAGE_NAME}.target.")
            and module != f"{PACKAGE_NAME}.target.contracts"
        )
    }
    assert forbidden == set()
    uploader_path = SRC_ROOT / "target" / "uploader.py"
    imported_roots = {
        module.split(".")[0]
        for module, _names, _relative in _iter_import_statements(uploader_path)
    }
    assert "subprocess" not in imported_roots
    tree = ast.parse(uploader_path.read_text(encoding="utf-8"))
    assert not any(
        isinstance(node, ast.ClassDef) and node.name == "NASUploader"
        for node in ast.walk(tree)
    )


def test_target_package_init_exports_contracts_only() -> None:
    """target 包入口只重导出契约，不导入任何具体后端"""
    init_path = SRC_ROOT / "target" / "__init__.py"
    internal_imports = {
        module
        for module, _names, _relative in _iter_import_statements(init_path)
        if module.startswith(PACKAGE_NAME)
    }
    assert internal_imports == {f"{PACKAGE_NAME}.target.contracts"}


def test_non_ssh_backends_do_not_expose_sftp_stubs() -> None:
    """本地与 WebDAV 后端不包含 SSH/SFTP 兼容方法或引擎状态"""
    for relative, class_name in (
        ("target/local.py", "LocalBackend"),
        ("target/webdav.py", "WebDAVBackend"),
    ):
        class_node = _find_class(SRC_ROOT / relative, class_name)
        methods = {
            node.name
            for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert methods & NON_SSH_BACKEND_FORBIDDEN_METHODS == set()
        assert _self_assigned_attributes(class_node) & BACKEND_STATE_ATTRIBUTES == set()


def test_legacy_nas_uploader_alias_removed() -> None:
    """runtime 不再保留 NASUploader 兼容别名"""
    runtime_path = SRC_ROOT / "app" / "runtime.py"
    tree = ast.parse(runtime_path.read_text(encoding="utf-8"))
    references = [
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == "NASUploader"
    ]
    assert references == []


def test_unit_test_files_mirror_source_modules_one_to_one() -> None:
    """每个包内非 __init__ 源码模块在镜像测试目录中恰有一个同名测试文件"""
    tests_root = Path(__file__).resolve().parents[1] / "tests"
    source_modules = [
        path.relative_to(SRC_ROOT)
        for path in SRC_ROOT.rglob("*.py")
        if path.name != "__init__.py" and len(path.relative_to(SRC_ROOT).parts) > 1
    ]
    expected = {
        relative.parent / f"test_{relative.stem}.py" for relative in source_modules
    }
    package_names = {relative.parts[0] for relative in source_modules}
    actual = {
        path.relative_to(tests_root)
        for package in package_names
        for path in (tests_root / package).rglob("test_*.py")
    }
    assert actual == expected
