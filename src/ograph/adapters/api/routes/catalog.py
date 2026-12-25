"""Public read-only card catalog route for the external previewer."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from fastapi import APIRouter, Request

from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import CatalogNamespaceItem, PublicCatalogResponse
from ograph.adapters.gcs import ObjectStorage, StorageError
from ograph.domain.catalog import build_public_catalog

router = APIRouter()

CATALOG_CACHE_TTL_SECONDS = 30.0


class CatalogCache:
    """Thread-safe short-TTL in-process cache for the public catalog.

    Args:
        ttl_seconds: Cache lifetime in seconds.
    """

    def __init__(self, ttl_seconds: float = CATALOG_CACHE_TTL_SECONDS) -> None:
        """Initialize an empty cache.

        Args:
            ttl_seconds: Cache lifetime in seconds.
        """
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._value: PublicCatalogResponse | None = None
        self._expires_at = 0.0

    def get_or_load(
        self,
        loader: Callable[[], PublicCatalogResponse],
    ) -> PublicCatalogResponse:
        """Return a cached catalog or load and cache a fresh response.

        Args:
            loader: Callable that builds a fresh catalog response.

        Returns:
            Cached or freshly loaded catalog response.

        Raises:
            Exception: Propagates loader failures without caching them.
        """
        with self._lock:
            now = time.monotonic()
            if self._value is not None and now < self._expires_at:
                return self._value
            value = loader()
            self._value = value
            self._expires_at = time.monotonic() + self._ttl
            return value


@router.get("/api/public/cards", response_model=PublicCatalogResponse)
def list_public_catalog(request: Request) -> PublicCatalogResponse:
    """List valid complete-bundle cards derived live from bucket metadata.

    Unauthenticated GET endpoint for the local read-only previewer. It performs
    no mutations and returns no emails, allowlist data, staging paths, markers,
    or incomplete/dangling cards.

    Args:
        request: Incoming HTTP request carrying the app storage backend.

    Returns:
        Sorted namespaces with their complete valid card slugs.

    Raises:
        ApiError: HTTP 500 when the storage listing fails.
    """
    storage: ObjectStorage = request.app.state.storage
    cache = getattr(request.app.state, "catalog_cache", None)
    if cache is None:
        cache = CatalogCache()
        request.app.state.catalog_cache = cache

    def load_catalog() -> PublicCatalogResponse:
        try:
            infos = storage.list("")
        except StorageError as exc:
            raise ApiError(500, "storage_failure", str(exc)) from exc
        catalog = build_public_catalog(info.key for info in infos)
        return PublicCatalogResponse(
            namespaces=[
                CatalogNamespaceItem(namespace=entry.namespace, cards=list(entry.cards))
                for entry in catalog
            ]
        )

    return cache.get_or_load(load_catalog)
