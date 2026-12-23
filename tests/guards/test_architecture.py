"""Architecture guards enforcing pure-core imports and route method limits."""

from __future__ import annotations

import ast
from pathlib import Path

from ograph.adapters.api.app import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
PURE_LAYERS = ("domain", "helpers")
FORBIDDEN_PURE_MODULES = (
    "ograph.adapters",
    "fastapi",
    "starlette",
    "pydantic",
    "httpx",
    "requests",
    "google",
    "uvicorn",
    "cloudflare",
    "os",
    "pathlib",
    "socket",
    "subprocess",
    "http",
    "urllib.request",
    "shutil",
    "tempfile",
)
FORBIDDEN_PURE_CALLS = frozenset({"open", "exec", "eval", "compile"})
ALLOWED_ROUTE_METHODS = frozenset({"GET", "POST"})


def _pure_python_files() -> list[Path]:
    files: list[Path] = []
    for layer in PURE_LAYERS:
        root = REPO_ROOT / "src" / "ograph" / layer
        if root.exists():
            files.extend(sorted(root.rglob("*.py")))
    return files


def _imported_modules(tree: ast.AST) -> list[tuple[str, list[str]]]:
    modules: list[tuple[str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append((alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                modules.append((node.module or "", [alias.name for alias in node.names]))
            else:
                modules.append((node.module or "", [alias.name for alias in node.names]))
    return modules


def _is_forbidden_module(module: str, imported_names: list[str]) -> bool:
    candidates = [module]
    if module:
        candidates.extend(f"{module}.{name}" for name in imported_names)
    for candidate in candidates:
        for forbidden in FORBIDDEN_PURE_MODULES:
            if candidate == forbidden or candidate.startswith(f"{forbidden}."):
                return True
    return False


def test_pure_layers_exist() -> None:
    """Pure domain layer must exist in the approved source layout."""
    assert (REPO_ROOT / "src" / "ograph" / "domain").is_dir()


def test_pure_layers_do_not_import_adapters_or_io_modules() -> None:
    """Domain/helpers may import only pure stdlib and domain/helpers modules."""
    files = _pure_python_files()
    assert files, "expected at least one pure-layer Python file"
    violations: list[str] = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module, imported_names in _imported_modules(tree):
            if _is_forbidden_module(module, imported_names):
                violations.append(f"{path.relative_to(REPO_ROOT)} imports {module}")
    assert violations == []


def test_pure_layers_do_not_call_forbidden_builtins() -> None:
    """Pure layers must not call filesystem/process-capable builtins."""
    violations: list[str] = []
    for path in _pure_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in FORBIDDEN_PURE_CALLS:
                    violations.append(f"{path.relative_to(REPO_ROOT)} calls {node.func.id}()")
    assert violations == []


def test_api_routes_are_limited_to_get_and_post() -> None:
    """Only GET and POST routes exist; no PUT/PATCH/DELETE edit endpoints."""
    app = create_app()
    route_methods: dict[str, set[str]] = {}
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if methods is None:
            continue
        route_methods[str(route.path)] = set(methods)
    assert route_methods == {
        "/health": {"GET"},
        "/api/cards": {"POST"},
    }
    every_method = {method for methods in route_methods.values() for method in methods}
    assert every_method <= ALLOWED_ROUTE_METHODS
    assert not ({"PUT", "PATCH", "DELETE"} & every_method)
