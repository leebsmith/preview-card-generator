"""FastAPI application wiring for the ograph API and static shell."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse

from ograph.adapters.api.config import ApiSettings, ConfigError
from ograph.adapters.api.deps import SESSION_EXPIRED_MESSAGE, resolve_session
from ograph.adapters.api.errors import error_response, register_exception_handlers
from ograph.adapters.api.routes import account, art, auth, cards, catalog, health, staging
from ograph.adapters.api.security import (
    cache_control_for_path,
    clear_session_cookie,
    csrf_token_matches,
    security_headers,
)
from ograph.adapters.cloudflare import CloudflareHttpPurger
from ograph.adapters.gcs import (
    GoogleCloudStorage,
    InMemoryObjectStorage,
    ObjectStorage,
    PurgeFn,
)
from ograph.adapters.gis import GoogleIdTokenVerifier, GoogleTokenVerifier
from ograph.adapters.namespace_directory import ObjectStorageNamespaceDirectory
from ograph.adapters.secret_manager import GoogleSecretManagerAccessor

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SIGN_IN_PATH = "/api/auth/google"
CSRF_FAILED_MESSAGE = (
    "Your session could not be verified for this action. Please reload and try again."
)
ORIGIN_REJECTED_MESSAGE = "Request origin is not allowed."


def _apply_headers(path: str, response: Response) -> Response:
    """Attach security and cache headers to a response.

    Args:
        path: Request URL path used for cache policy.
        response: Response to modify.

    Returns:
        The modified response.
    """
    for name, value in security_headers().items():
        response.headers[name] = value
    response.headers["Cache-Control"] = cache_control_for_path(path)
    return response


class RequestGuardMiddleware(BaseHTTPMiddleware):
    """Guard unsafe requests and apply security/cache headers."""

    def __init__(self, app: Callable[..., Awaitable[None]], settings: ApiSettings) -> None:
        """Initialize middleware with runtime settings.

        Args:
            app: Downstream ASGI application.
            settings: Runtime settings.
        """
        super().__init__(app)
        self._settings = settings

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Enforce origin, JSON sign-in, session, CSRF, and response headers.

        Args:
            request: Incoming HTTP request.
            call_next: Downstream request handler.

        Returns:
            Response with guard results and security headers.
        """
        path = request.url.path
        if request.method in UNSAFE_METHODS:
            origin = request.headers.get("origin")
            if origin is not None and origin.rstrip("/") != self._settings.app_origin:
                response = error_response(403, "forbidden_origin", ORIGIN_REJECTED_MESSAGE)
                return _apply_headers(path, response)
            if path == SIGN_IN_PATH:
                media_type = (
                    request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                )
                if media_type != "application/json":
                    response = error_response(
                        400,
                        "invalid_request",
                        "Content-Type must be application/json.",
                    )
                    return _apply_headers(path, response)
            else:
                resolution = resolve_session(request, self._settings)
                if resolution.identity is None:
                    response: JSONResponse = error_response(
                        401,
                        "unauthenticated",
                        SESSION_EXPIRED_MESSAGE,
                    )
                    if resolution.clear_cookie:
                        clear_session_cookie(response, self._settings)
                    return _apply_headers(path, response)
                provided = request.headers.get("x-csrf-token")
                if not csrf_token_matches(resolution.identity.csrf_token, provided):
                    response = error_response(403, "csrf_failed", CSRF_FAILED_MESSAGE)
                    return _apply_headers(path, response)
        response = await call_next(request)
        return _apply_headers(path, response)


def create_app(
    *,
    settings: ApiSettings | None = None,
    storage: ObjectStorage | None = None,
    directory_storage: ObjectStorage | None = None,
    purge: PurgeFn | None = None,
    verifier: GoogleTokenVerifier | None = None,
) -> FastAPI:
    """Create the configured FastAPI application.

    Args:
        settings: Runtime settings; defaults to environment-loaded settings.
        storage: Object storage implementation; defaults to the configured
            backend (in-memory fake unless ``STORAGE_BACKEND=gcs``).
        directory_storage: Private object storage for the namespace ownership
            directory; defaults to the configured private bucket in GCS mode or
            a separate in-memory store.
        purge: Optional cache-purge callback; defaults to the configured
            backend (none unless ``PURGE_BACKEND=cloudflare``).
        verifier: Google ID-token verifier; defaults to the real Google
            verifier (never a fake).

    Returns:
        Configured FastAPI application instance.

    Raises:
        ConfigError: If settings or static assets are missing/invalid.
    """
    resolved_settings = settings if settings is not None else ApiSettings.from_env()
    static_dir = resolved_settings.static_dir
    if not (static_dir / "index.html").is_file():
        raise ConfigError(f"static index.html not found under {static_dir}")

    app = FastAPI(
        title="ograph.card-generator",
        version="0.2.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    if storage is not None:
        resolved_storage: ObjectStorage = storage
    elif resolved_settings.storage_backend == "gcs":
        resolved_storage = GoogleCloudStorage.from_settings(
            resolved_settings.gcp_project_id,
            resolved_settings.gcs_bucket,
        )
    else:
        resolved_storage = InMemoryObjectStorage()

    if directory_storage is not None:
        resolved_directory_storage = directory_storage
    elif resolved_settings.storage_backend == "gcs":
        resolved_directory_storage = GoogleCloudStorage.from_settings(
            resolved_settings.gcp_project_id,
            resolved_settings.namespace_directory_bucket,
        )
    else:
        resolved_directory_storage = InMemoryObjectStorage()

    resolved_purge: PurgeFn | None = purge
    if resolved_purge is None and resolved_settings.purge_backend == "cloudflare":
        secret_accessor = GoogleSecretManagerAccessor(
            resolved_settings.gcp_project_id,
            version=resolved_settings.cloudflare_purge_token_secret_version,
        )
        resolved_purge = CloudflareHttpPurger(
            zone_id=resolved_settings.cloudflare_zone_id,
            token_accessor=secret_accessor,
            secret_name=resolved_settings.cloudflare_purge_token_secret,
            secret_version=resolved_settings.cloudflare_purge_token_secret_version,
        )

    app.state.settings = resolved_settings
    app.state.storage = resolved_storage
    app.state.namespace_directory = ObjectStorageNamespaceDirectory(resolved_directory_storage)
    app.state.catalog_cache = catalog.CatalogCache()
    app.state.purge = resolved_purge
    app.state.verifier = (
        verifier
        if verifier is not None
        else GoogleIdTokenVerifier(resolved_settings.google_client_id)
    )
    app.add_middleware(RequestGuardMiddleware, settings=resolved_settings)
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(catalog.router)
    app.include_router(auth.router)
    app.include_router(cards.router)
    app.include_router(staging.router)
    app.include_router(art.router)
    app.include_router(account.router)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """Serve the static single-page application shell.

        Returns:
            HTML index file response.
        """
        return FileResponse(static_dir / "index.html", media_type="text/html")

    return app


app = create_app()
