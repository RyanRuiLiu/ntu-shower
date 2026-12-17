"""事件循环零同步数据库访问的源码级守卫（ADR-0029 不变量 14）。

异步上下文不得持有同步 `Session` 参数、`Depends(get_db)` 依赖或直接调用 `session_scope`：
数据库工作一律经线程池（`run_with_session` / `run_in_threadpool`）执行。行为用例只走得到
既有路径，新加的异步路由要靠这道源码检查拦住。
"""

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent / "app"

#: 异步函数体内不得直接调用的同步数据库入口。
_FORBIDDEN_CALLS = {"session_scope", "get_db", "Session"}


def _direct_nodes(nodes: list[ast.stmt]) -> list[ast.AST]:
    """只遍历当前异步函数自己的语句，不进入嵌套的同步/异步函数体。"""
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        found.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return found


def _violations(path: Path, node: ast.AsyncFunctionDef) -> list[str]:
    problems: list[str] = []
    positional = [*node.args.posonlyargs, *node.args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(node.args.defaults)) + list(node.args.defaults)
    pairs = list(zip(positional, defaults, strict=True))
    pairs += list(zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True))
    for arg, default in pairs:
        annotation = ast.unparse(arg.annotation) if arg.annotation is not None else ""
        default_text = ast.unparse(default) if default is not None else ""
        if "Session" in annotation or "get_db" in default_text:
            problems.append(f"{path.name}:{node.lineno} {node.name} 参数 {arg.arg} 持有同步会话")
    for child in _direct_nodes(node.body):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name) and func.id in _FORBIDDEN_CALLS:
                problems.append(f"{path.name}:{getattr(child, 'lineno', node.lineno)} {node.name} 直接调用 {func.id}")
    return problems


def test_async_functions_never_hold_a_synchronous_db_session() -> None:
    violations: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                violations.extend(_violations(path, node))
    assert violations == []
