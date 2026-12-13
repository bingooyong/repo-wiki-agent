"""Static Flask route extraction shared by the snapshot and source inventory scanners."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"})


@dataclass(frozen=True)
class FlaskEndpoint:
    method: str
    path: str
    handler: str
    file_path: str
    lineno: int
    end_lineno: int


def _reference(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _reference(node.value)
        return f"{parent}.{node.attr}" if parent else ""
    return ""


def _module_name(path: str) -> str:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imports(path: str, tree: ast.Module) -> dict[str, str]:
    imports: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                package = list(PurePosixPath(path).parent.parts)
                package = package[: len(package) - node.level + 1]
                module = ".".join([*package, *([module] if module else [])])
            for alias in node.names:
                imports[alias.asname or alias.name] = ".".join(
                    part for part in (module, alias.name) if part
                )
    return imports


def _string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _methods(node: ast.AST | None, default: set[str]) -> set[str]:
    if node is None or (isinstance(node, ast.Constant) and node.value is None):
        return default
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return {value.upper() for item in node.elts if (value := _string(item))} & _HTTP_METHODS
    return set()


def extract_flask_endpoints(files: Sequence[tuple[str, str]]) -> list[FlaskEndpoint]:
    """Resolve repository-local Resource methods and literal registration URLs.

    Only positional URL arguments to ``add_resource`` are routes; keyword options,
    comments and example strings are never interpreted as registrations. Unknown
    Resource definitions retain a GET entry, matching the scanner's fallback contract.
    """
    trees: dict[str, ast.Module] = {}
    classes: dict[tuple[str, str], ast.ClassDef] = {}
    for path, text in files:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        trees[path] = tree
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes[(path, node.name)] = node
    imports = {path: _imports(path, tree) for path, tree in trees.items()}
    modules = {_module_name(path): path for path in trees}

    def resolve(path: str, ref: str, seen: set[tuple[str, str]]) -> tuple[str, str] | None:
        key = (path, ref)
        if not ref or key in seen:
            return None
        seen = seen | {key}
        if key in classes:
            return key
        head, _, tail = ref.partition(".")
        imported = imports.get(path, {}).get(head)
        if imported:
            qualified = ".".join(part for part in (imported, tail) if part)
            module, _, symbol = qualified.rpartition(".")
            candidates = [
                file_path
                for module_name, file_path in modules.items()
                if module_name == module or module_name.endswith(f".{module}")
            ]
            target = modules.get(module)
            if target is None and len(candidates) == 1:
                target = candidates[0]
            if target is not None:
                return resolve(target, symbol, seen)
        # Some projects re-export Resources from packages outside the scan limit.
        # A unique class name can still provide verbs, but ambiguous names cannot.
        name = ref.rsplit(".", 1)[-1]
        matches = [key for key in classes if key[1] == name]
        return matches[0] if len(matches) == 1 else None

    def resource_methods(path: str, ref: str, seen: set[tuple[str, str]]) -> set[str]:
        key = resolve(path, ref, set())
        if key is None or key in seen:
            return set()
        node = classes[key]
        verbs = {
            child.name.upper()
            for child in node.body
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            and child.name.upper() in _HTTP_METHODS
        }
        for base in node.bases:
            verbs.update(resource_methods(key[0], _reference(base), seen | {key}))
        return verbs

    endpoints: dict[tuple[str, str, str], FlaskEndpoint] = {}

    def add(path: str, call: ast.Call, handler: str, urls: list[ast.expr], verbs: set[str]) -> None:
        for url in urls:
            route = _string(url)
            if route is None or not route.startswith("/"):
                continue
            for method in sorted(verbs):
                endpoints[(method, route, path)] = FlaskEndpoint(
                    method, route, handler, path, call.lineno, call.end_lineno or call.lineno
                )

    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if not (
                        isinstance(decorator, ast.Call)
                        and isinstance(decorator.func, ast.Attribute)
                        and decorator.func.attr == "route"
                    ):
                        continue
                    keywords = {kw.arg: kw.value for kw in decorator.keywords}
                    url = decorator.args[0] if decorator.args else keywords.get("rule")
                    if url is not None:
                        add(
                            path,
                            decorator,
                            node.name,
                            [url],
                            _methods(keywords.get("methods"), {"GET"}),
                        )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_resource"
                and node.args
            ):
                handler = _reference(node.args[0])
                keywords = {kw.arg: kw.value for kw in node.keywords}
                verbs = resource_methods(path, handler, set()) or {"GET"}
                add(path, node, handler, node.args[1:], _methods(keywords.get("methods"), verbs))
    return list(endpoints.values())
