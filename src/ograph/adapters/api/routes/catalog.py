"""Public read-only card catalog route for the external previewer."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import CatalogNamespaceItem, PublicCatalogResponse
from ograph.adapters.gcs import ObjectStorage, StorageError
from ograph.domain.catalog import build_public_catalog

router = APIRouter()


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
