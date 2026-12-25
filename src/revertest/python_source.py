"""What revertest can work out about Python files without running them."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache

from revertest.tangled import Names

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Function:
    name: str  # dotted, such as "Cart.total"
    first_line: int  # includes decorators
    last_line: int
    node: FunctionNode = field(repr=False, compare=False)


# The caches matter: a file with many hunks is looked at from several sides for each hunk.
@lru_cache(maxsize=16)
def parse(source: bytes) -> ast.Module | None:
    """The syntax tree. It is shared between callers, so nobody may change it."""
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def same_behaviour(before: bytes, after: bytes) -> bool:
    """True if two versions differ only in comments, layout, docstrings or type hints."""
    old, new = parse(before), parse(after)
    return old is not None and new is not None and _is_same(old, new)


def _is_same(a: object, b: object) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, ast.AST):
        return all(
            _is_same(getattr(a, name, None), getattr(b, name, None))
            for name in a._fields
            if not (name == "returns" or (name == "annotation" and isinstance(a, ast.arg)))
        )
    if isinstance(a, list):
        a, b = ([item for item in items if not _does_nothing(item)] for items in (a, b))
        return len(a) == len(b) and all(map(_is_same, a, b))
    return a == b


def _does_nothing(node: object) -> bool:
    """Docstrings, also those below attributes, other lone constants, and imports for types."""
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Constant)
    if isinstance(node, ast.If) and not node.orelse:
        test = node.test
        name = test.attr if isinstance(test, ast.Attribute) else getattr(test, "id", None)
        return name == "TYPE_CHECKING"
    return False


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


@lru_cache(maxsize=64)
def names(source: bytes) -> Names:
    tree = parse(source)
    if tree is None:
        return Names(frozenset(), {})
    bound: set[str] = set()
    used: dict[str, list[int]] = {}
    # Each node waits here with the outermost function and the classes that it is in.
    waiting: list[tuple[ast.AST, str, str]] = [(tree, "", "")]
    while waiting:
        parent, scope, owner = waiting.pop()
        prefix = f"{scope}:" if scope else ""
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    used.setdefault(prefix + node.id, []).append(node.lineno)
                elif isinstance(node.ctx, ast.Store):
                    bound.add(prefix + node.id)
                continue
            if isinstance(node, ast.Global):
                bound.update(node.names)
            elif name := _bound_name(node):
                bound.add(prefix + name)
            if not node._fields:  # operators and the like
                continue
            if scope or not isinstance(node, DEFINITIONS):
                waiting.append((node, scope, owner))
            elif isinstance(node, ast.ClassDef):
                waiting.append((node, "", f"{owner}{node.name}."))
            else:
                waiting.append((node, owner + node.name, owner))
    return Names(frozenset(bound), used)


def _bound_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.arg):
        return node.arg
    if isinstance(node, ast.alias):
        return (node.asname or node.name).split(".")[0]
    if isinstance(node, (*DEFINITIONS, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return node.name
    return None


def only_definitions(block: bytes, imports: bool = False) -> bool:
    """True if a block holds nothing but classes, functions, docstrings and maybe imports."""
    allowed = (*DEFINITIONS, ast.Import, ast.ImportFrom) if imports else DEFINITIONS
    tree = parse(block)
    return tree is not None and all(
        isinstance(node, allowed) or _is_docstring(node) for node in tree.body
    )


def only_leftovers(block: bytes, new: bytes) -> bool:
    """True if a removed block held only definitions, imports and variables `new` never reads.

    Values that call something are not counted, because the call itself may have mattered.
    """
    tree = parse(block)
    used = {name.rpartition(":")[2] for name in names(new).used}
    return tree is not None and all(
        isinstance(node, (*DEFINITIONS, ast.Import, ast.ImportFrom))
        or _is_docstring(node)
        or _is_unread_variable(node, used)
        for node in tree.body
    )


def _is_unread_variable(node: ast.stmt, used: set[str]) -> bool:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return False
    acts = (ast.Call, ast.Await, ast.Yield, ast.YieldFrom)
    return all(
        isinstance(target, ast.Name) and target.id not in used and not target.id.startswith("__")
        for target in targets
    ) and not any(isinstance(child, acts) for child in ast.walk(node))


def in_class_body(source: bytes, line: int) -> bool:
    """True if a line belongs to a class directly. What is set there can be read from anywhere."""
    tree = parse(source)
    around = [
        node
        for node in (ast.walk(tree) if tree else ())
        if isinstance(node, DEFINITIONS) and _first_line(node) <= line <= (node.end_lineno or 0)
    ]
    return bool(around) and isinstance(max(around, key=_first_line), ast.ClassDef)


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
