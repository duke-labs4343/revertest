"""What revertest can work out about Python files without running them."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Function:
    name: str  # dotted, such as "Cart.total"
    first_line: int  # includes decorators
    last_line: int
    node: FunctionNode = field(repr=False, compare=False)


def parse(source: bytes) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def same_behaviour(before: bytes, after: bytes) -> bool:
    """True if two versions differ only in comments, layout, docstrings or type hints."""
    old = _behaviour(before)
    return old is not None and old == _behaviour(after)


# The caches matter: a file with many hunks is compared with itself once for each hunk.
@lru_cache(maxsize=4)
def _behaviour(source: bytes) -> str | None:
    tree = parse(source)
    return None if tree is None else ast.dump(_Normalise().visit(tree))


class _Normalise(ast.NodeTransformer):
    def visit_Expr(self, node):
        """Drop docstrings, also those below attributes, and other constants on their own."""
        return None if isinstance(node.value, ast.Constant) else self.generic_visit(node)

    def _function(self, node):
        node.returns = None
        return self.generic_visit(node)

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def visit_arg(self, node):
        node.annotation = None
        return node

    def visit_If(self, node):
        name = node.test.attr if isinstance(node.test, ast.Attribute) else None
        name = node.test.id if isinstance(node.test, ast.Name) else name
        if name == "TYPE_CHECKING" and not node.orelse:
            return None
        return self.generic_visit(node)


def _is_docstring(node: ast.stmt | None) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def functions(source: bytes) -> list[Function]:
    """Every function and method whose body does something. Nested functions are left out."""
    tree = parse(source)
    if tree is None:
        return []
    return [
        Function(name, _first_line(node), node.end_lineno or node.lineno, node)
        for name, node in _walk(tree.body, "")
        if not _is_trivial(node)
    ]


def hollow(source: bytes, function: Function) -> bytes | None:
    """The whole file with this function's body replaced by a bare `return`."""
    if not _is_utf8(source):  # ast counts columns in UTF-8 bytes
        return None
    result = _hollow(source, function.node)
    return None if parse(result) is None else result


def _is_utf8(source: bytes) -> bool:
    try:
        source.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def dangling_names(new: bytes, reverted: bytes) -> set[str]:
    """Names that `reverted` still uses, although it lost their only definition.

    Running it would end in a NameError, which says nothing about what the tests check.
    """
    lost = _names(new).bound - _names(reverted).bound
    return lost & _names(reverted).used.keys()


def lines_using(source: bytes, names: set[str]) -> set[int]:
    used = _names(source).used
    return {line for name in names for line in used.get(name, ())}


@dataclass(frozen=True)
class _Names:
    bound: set[str]
    used: dict[str, list[int]]  # name -> lines


@lru_cache(maxsize=4)
def _names(source: bytes) -> _Names:
    tree = parse(source)
    if tree is None:
        return _Names(set(), {})
    used: dict[str, list[int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used.setdefault(node.id, []).append(node.lineno)
    return _Names(_bound_names(tree), used)


def _bound_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, (*DEFINITIONS, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            names.add(node.name or "")
    return names


def only_definitions(block: bytes, imports: bool = False) -> bool:
    """True if a block holds nothing but classes, functions, docstrings and maybe imports."""
    allowed = (*DEFINITIONS, ast.Import, ast.ImportFrom) if imports else DEFINITIONS
    tree = parse(block)
    return tree is not None and all(
        isinstance(node, allowed) or _is_docstring(node) for node in tree.body
    )


def has_loose_code(block: bytes) -> bool:
    return parse(block) is not None and not only_definitions(block, imports=True)


def _walk(body: list[ast.stmt], prefix: str) -> Iterator[tuple[str, FunctionNode]]:
    for node in body:
        if isinstance(node, FunctionNode):
            yield prefix + node.name, node
        elif isinstance(node, ast.ClassDef):
            yield from _walk(node.body, f"{prefix}{node.name}.")
        elif isinstance(node, ast.If | ast.Try):
            yield from _walk(node.body, prefix)
            yield from _walk(node.orelse, prefix)


def _first_line(node: ast.stmt) -> int:
    decorators = getattr(node, "decorator_list", [])
    return min([node.lineno, *(d.lineno for d in decorators)])


def _real_body(node: FunctionNode) -> list[ast.stmt]:
    return node.body[1:] if _is_docstring(node.body[0]) else node.body


def _is_trivial(node: FunctionNode) -> bool:
    """`pass`, `...`, `return`, `return None`: hollowing these out changes nothing."""
    return all(
        isinstance(stmt, ast.Pass)
        or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
        or (isinstance(stmt, ast.Return) and _is_none(stmt.value))
        for stmt in _real_body(node)
    )


def _is_none(value: ast.expr | None) -> bool:
    return value is None or (isinstance(value, ast.Constant) and value.value is None)


def _hollow(source: bytes, node: FunctionNode) -> bytes:
    body = _real_body(node)
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    first, last = body[0], body[-1]
    start_line = _first_line(first)
    column = first.col_offset
    if start_line != first.lineno:  # a decorated nested function: start at the "@"
        text = lines[start_line - 1]
        column = len(text) - len(text.lstrip())
    start = offsets[start_line - 1] + column
    end = offsets[last.end_lineno - 1] + last.end_col_offset

    stub = b"return; yield" if _is_generator(node) else b"return"
    return source[:start] + stub + source[end:]


def _is_generator(node: FunctionNode) -> bool:
    stack: list[ast.AST] = list(node.body)
    while stack:
        current = stack.pop()
        if isinstance(current, ast.Yield | ast.YieldFrom):
            return True
        if not isinstance(current, FunctionNode | ast.Lambda | ast.ClassDef):
            stack.extend(ast.iter_child_nodes(current))
    return False
