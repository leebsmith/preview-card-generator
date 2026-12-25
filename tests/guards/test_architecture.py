"""Architecture guards enforcing pure-core imports and route method limits."""

from __future__ import annotations

import ast
from pathlib import Path

from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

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


def _flatten_routes(routes: list[object]) -> list[object]:
    """Expand FastAPI included router wrappers into concrete routes.

    Args:
        routes: Route objects from an application or router.

    Returns:
        Flattened list of concrete route objects.
    """
    flattened: list[object] = []
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            flattened.extend(_flatten_routes(list(original_router.routes)))
        else:
            flattened.append(route)
    return flattened


def test_api_routes_are_limited_to_get_and_post() -> None:
    """API routes are GET/POST only; /static Mount is handled separately."""
    app = create_app()
    api_routes: dict[str, set[str]] = {}
    other_routes: dict[str, set[str]] = {}
    static_mounts: list[str] = []
    for route in _flatten_routes(list(app.routes)):
        path = str(getattr(route, "path", ""))
        if isinstance(route, Mount):
            static_mounts.append(path)
            if path == "/static":
                assert isinstance(route.app, StaticFiles)
            continue
        methods = getattr(route, "methods", None)
        if methods is None:
            continue
        if path.startswith("/api/"):
            api_routes.setdefault(path, set()).update(methods)
        else:
            other_routes.setdefault(path, set()).update(methods)
    assert static_mounts == ["/static"]
    assert api_routes == {
        "/api/config": {"GET"},
        "/api/session": {"GET"},
        "/api/auth/google": {"POST"},
        "/api/auth/signout": {"POST"},
        "/api/public/cards": {"GET"},
        "/api/cards": {"GET", "POST"},
        "/api/cards/delete": {"POST"},
        "/api/cards/dangling-pdf/cleanup": {"POST"},
        "/api/staging": {"GET", "POST"},
        "/api/staging/delete": {"POST"},
        "/api/art": {"GET", "POST"},
        "/api/art/delete": {"POST"},
        "/api/account/delete": {"POST"},
    }
    assert other_routes == {"/health": {"GET"}, "/": {"GET"}}
    every_api_method = {method for methods in api_routes.values() for method in methods}
    assert every_api_method <= ALLOWED_ROUTE_METHODS
    every_method = {
        method
        for methods in list(api_routes.values()) + list(other_routes.values())
        for method in methods
    }
    assert not ({"PUT", "PATCH", "DELETE"} & every_method)


def test_no_in_place_card_art_edit_routes() -> None:
    """No PUT/PATCH/DELETE card-art routes exist; only list/upload/delete POST."""
    app = create_app()
    art_routes: dict[str, set[str]] = {}
    for route in _flatten_routes(list(app.routes)):
        path = str(getattr(route, "path", ""))
        methods = getattr(route, "methods", None)
        if methods is not None and path.startswith("/api/art"):
            art_routes.setdefault(path, set()).update(methods)
    assert art_routes == {
        "/api/art": {"GET", "POST"},
        "/api/art/delete": {"POST"},
    }
    for methods in art_routes.values():
        assert not ({"PUT", "PATCH", "DELETE"} & methods)


def test_no_in_place_card_staging_or_pdf_edit_routes() -> None:
    """No PUT/PATCH/DELETE routes exist for cards, staging, PDFs, or art."""
    app = create_app()
    protected_prefixes = ("/api/cards", "/api/staging", "/api/art")
    for route in _flatten_routes(list(app.routes)):
        path = str(getattr(route, "path", ""))
        methods = getattr(route, "methods", None)
        if methods is None or not path.startswith(protected_prefixes):
            continue
        assert methods <= {"GET", "POST"}, path
        assert not ({"PUT", "PATCH", "DELETE"} & methods), path
