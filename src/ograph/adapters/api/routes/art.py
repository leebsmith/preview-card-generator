"""Reusable card-art upload, list, and delete routes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import (
    SessionContext,
    namespace_write_lock,
    require_session,
)
from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import (
    ArtDeletedSummary,
    ArtDeleteRequest,
    ArtDeleteResponse,
    ArtItem,
    ArtListResponse,
    ArtUploadResponse,
)
from ograph.adapters.gcs import (
    NamespaceLockHandle,
    ObjectInfo,
    ObjectStorage,
    PurgeFn,
    StorageError,
    StoragePreconditionFailed,
)
from ograph.adapters.logging import get_logger
from ograph.domain.art import (
    art_public_url,
    build_art_references,
    direct_child_art_filenames,
    direct_child_card_slugs,
    ensure_art_deletable,
    validate_art_delete_filename,
    validate_art_upload,
)
from ograph.domain.cards import (
    MAX_RASTER_BYTES,
    TARGET_CACHE_CONTROL,
    CardValidationError,
    art_key,
    sniff_raster,
    validate_art_filename,
)

logger = get_logger(__name__)

router = APIRouter()

ART_HEADER_SNIFF_BYTES = 64 * 1024

DUPLICATE_ART_MESSAGE = (
    "An art file named {filename} already exists. Filenames are immutable; "
    "choose a different filename, or delete the existing file if it is unreferenced."
)


@dataclass(frozen=True)
class _ArtReferenceData:
    """Loaded reference map and card HTML for one owned namespace."""

    references: dict[str, tuple[str, ...]]


def _load_references(
    storage: ObjectStorage,
    namespace_slug: str,
    art_filenames: tuple[str, ...] | None = None,
) -> _ArtReferenceData:
    """Compute reference maps from all owned card HTML.

    Reads every direct-child card HTML object, decodes with replacement, and
    fails closed with a storage API error if listing or reading fails.

    Args:
        storage: Object storage implementation.
        namespace_slug: Owned namespace slug.
        art_filenames: Optional art filename snapshot; defaults to current list.

    Returns:
        Reference data for the namespace.

    Raises:
        ApiError: HTTP 500 when storage listing/reading fails.
    """
    try:
        if art_filenames is None:
            art_infos = storage.list(f"{namespace_slug}/card_art/")
            filenames = direct_child_art_filenames(namespace_slug, [info.key for info in art_infos])
        else:
            filenames = art_filenames
        card_infos = storage.list(f"{namespace_slug}/cards/")
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    card_slugs = direct_child_card_slugs(namespace_slug, [info.key for info in card_infos])
    card_html_by_slug: dict[str, bytes | str] = {}
    for card_slug in card_slugs:
        key = f"{namespace_slug}/cards/{card_slug}.html"
        try:
            data, _ = storage.read(key)
        except StorageError as exc:
            raise ApiError(500, "storage_failure", str(exc)) from exc
        card_html_by_slug[card_slug] = data
    return _ArtReferenceData(
        references=build_art_references(namespace_slug, filenames, card_html_by_slug)
    )


def _read_art_header(
    storage: ObjectStorage,
    key: str,
) -> tuple[bytes, ObjectInfo]:
    """Read enough art bytes for raster sniffing without full downloads.

    Uses a bounded prefix read first; only falls back to a full read when a
    larger object's raster header was not parseable within the prefix (for
    example a JPEG whose SOF segment follows extensive metadata).

    Args:
        storage: Object storage implementation.
        key: Art object key.

    Returns:
        Tuple of ``(data_for_sniffing, object_info)``.

    Raises:
        ApiError: HTTP 500 when storage reading fails.
    """
    try:
        prefix, info = storage.read_prefix(key, ART_HEADER_SNIFF_BYTES)
        if len(prefix) < ART_HEADER_SNIFF_BYTES or sniff_raster(prefix) is not None:
            return prefix, info
        raw, info = storage.read(key)
        return raw, info
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc


def _art_item(
    settings: ApiSettings,
    namespace_slug: str,
    filename: str,
    info: ObjectInfo,
    data: bytes,
    referenced_by: tuple[str, ...],
) -> ArtItem:
    """Build one API art item from stored bytes/metadata.

    Args:
        settings: Runtime settings for public URL construction.
        namespace_slug: Owned namespace slug.
        filename: Art filename.
        info: Object metadata.
        data: Object bytes used for legacy-compatible header sniffing.
        referenced_by: Referencing card slugs.

    Returns:
        Populated ``ArtItem`` response model.
    """
    raster = sniff_raster(data)
    return ArtItem(
        filename=filename,
        url=art_public_url(settings.base_url, namespace_slug, filename),
        size_bytes=info.size,
        format=raster.format if raster is not None else None,
        width=raster.width if raster is not None else None,
        height=raster.height if raster is not None else None,
        generation=info.generation,
        referenced_by=list(referenced_by),
        is_orphan=not referenced_by,
    )


@router.get("/api/art", response_model=ArtListResponse)
def list_art(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
) -> ArtListResponse:
    """List owned card art with reference/orphan flags.

    Sniffs legacy-compatible dimensions from a bounded header prefix, falling
    back to a full read only when a larger object's header is not parseable in
    that prefix.

    Args:
        request: Incoming HTTP request carrying app state.
        session: Validated authenticated session context.

    Returns:
        Owned art items in alphabetical filename order.
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    try:
        art_infos = storage.list(f"{user}/card_art/")
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    filenames = direct_child_art_filenames(user, [info.key for info in art_infos])
    data = _load_references(storage, user, filenames)
    items: list[ArtItem] = []
    for filename in filenames:
        key = f"{user}/card_art/{filename}"
        raw, info = _read_art_header(storage, key)
        referenced_by = data.references.get(filename, ())
        items.append(_art_item(settings, user, filename, info, raw, referenced_by))
    return ArtListResponse(art=items)


@router.post("/api/art", status_code=201, response_model=ArtUploadResponse)
async def upload_art(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> ArtUploadResponse:
    """Upload one immutable raster art file using multipart form data.

    Args:
        request: Incoming multipart HTTP request.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Created art item.

    Raises:
        ApiError: For malformed form, filename/content errors, collisions, or
            oversized uploads.
        CardValidationError: For domain validation failures (mapped to 400).
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    raw_length = request.headers.get("content-length")
    if raw_length:
        try:
            content_length = int(raw_length)
        except ValueError:
            content_length = 0
        overhead = 1024 * 1024
        if content_length > MAX_RASTER_BYTES + overhead:
            raise ApiError(
                413,
                "art_too_large",
                f"image exceeds the {MAX_RASTER_BYTES} byte upload limit",
            )
    try:
        form = await request.form(max_files=1, max_fields=2)
    except Exception as exc:
        raise ApiError(400, "invalid_request", "invalid multipart form") from exc
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise ApiError(400, "invalid_request", "file is required")
        try:
            raw_filename = upload.filename
            explicit = form.get("filename")
            explicit_name = explicit if isinstance(explicit, str) else ""
            if explicit_name.strip():
                target_filename = explicit_name
                if "/" in target_filename or "\\" in target_filename or ".." in target_filename:
                    raise CardValidationError(
                        "invalid_filename",
                        "art filename must not contain path separators or traversal",
                    )
            else:
                if raw_filename is None:
                    raise CardValidationError("invalid_filename", "art filename is required")
                target_filename = raw_filename.replace("\\", "/").split("/")[-1]
            target_filename = validate_art_filename(target_filename)
            object_key = art_key(user, target_filename)
            try:
                existing = await run_in_threadpool(storage.head, object_key)
            except StorageError as exc:
                raise ApiError(500, "storage_failure", str(exc)) from exc
            if existing is not None:
                raise ApiError(
                    409,
                    "art_exists",
                    DUPLICATE_ART_MESSAGE.format(filename=target_filename),
                )
            data = await upload.read(MAX_RASTER_BYTES + 1)
            if len(data) > MAX_RASTER_BYTES:
                raise ApiError(
                    413,
                    "art_too_large",
                    f"image exceeds the {MAX_RASTER_BYTES} byte upload limit",
                )
            try:
                raster = validate_art_upload(data, target_filename, upload.content_type)
            except CardValidationError as exc:
                if exc.code == "image_too_large":
                    raise ApiError(413, "art_too_large", exc.message) from exc
                raise
            try:
                info = await run_in_threadpool(
                    storage.write,
                    object_key,
                    data,
                    content_type=raster.content_type,
                    cache_control=TARGET_CACHE_CONTROL,
                    if_generation_match=0,
                )
            except StoragePreconditionFailed as exc:
                raise ApiError(
                    409,
                    "art_exists",
                    DUPLICATE_ART_MESSAGE.format(filename=target_filename),
                ) from exc
            except StorageError as exc:
                raise ApiError(500, "storage_failure", str(exc)) from exc
            item = _art_item(
                settings,
                user,
                target_filename,
                info,
                data,
                (),
            )
            return ArtUploadResponse(art=item)
        finally:
            await upload.close()
    finally:
        await form.close()


@router.post("/api/art/delete", response_model=ArtDeleteResponse)
def delete_art(
    request: Request,
    payload: ArtDeleteRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> ArtDeleteResponse:
    """Delete an unreferenced owned art file with generation guards.

    Args:
        request: Incoming HTTP request carrying app state.
        payload: Delete request filename and optional expected generation.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Deleted summary and non-fatal warnings.

    Raises:
        ApiError: For missing art, changed generation, or storage failures.
        ArtReferencedError: If any owned card references the art (handler 409).
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge
    filename = validate_art_delete_filename(user, payload.filename)
    object_key = f"{user}/card_art/{filename}"
    url = art_public_url(settings.base_url, user, filename)
    try:
        info = storage.head(object_key)
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    if info is None:
        raise ApiError(404, "missing_art", "Art file was not found.")
    if payload.expected_generation is not None and info.generation != payload.expected_generation:
        raise ApiError(409, "art_changed", "Art file changed; refresh and try again.")
    reference_data = _load_references(storage, user, (filename,))
    ensure_art_deletable(filename, reference_data.references)
    try:
        storage.delete(object_key, if_generation_match=info.generation)
    except StoragePreconditionFailed as exc:
        raise ApiError(409, "art_changed", "Art file changed; refresh and try again.") from exc
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    warnings: list[str] = []
    if purge is not None:
        try:
            purge((url,))
        except Exception:
            logger.warning("art delete cache purge failed")
            warnings.append("cache_purge_failed")
    return ArtDeleteResponse(
        deleted=ArtDeletedSummary(filename=filename, url=url),
        warnings=warnings,
    )
