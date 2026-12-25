"""Dedicated PDF staging routes (list, create-only upload, delete)."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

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
    StagedPdfDeletedSummary,
    StagedPdfItem,
    StagedPdfUploadResponse,
    StagingDeleteRequest,
    StagingDeleteResponse,
    StagingListResponse,
)
from ograph.adapters.gcs import (
    NamespaceLockHandle,
    ObjectStorage,
    PurgeFn,
    StorageError,
    StoragePreconditionFailed,
    execute_cleanup_plan,
)
from ograph.domain.cards import (
    MAX_PDF_BYTES,
    TARGET_CACHE_CONTROL,
    CardValidationError,
    staging_pdf_key,
    staging_pdf_url,
    validate_pdf,
    validate_slug,
)
from ograph.domain.deletion import plan_staged_pdf_delete
from ograph.domain.reconciliation import reconcile_namespace

router = APIRouter()

ALLOWED_PDF_MIMES = frozenset({"", "application/pdf", "application/octet-stream"})
STAGED_PDF_EXISTS_MESSAGE = (
    "Staged PDF for card_slug {card_slug} already exists. Delete the staged PDF to replace it."
)


def _listing_staging_url(base_url: str, user: str, slug: str) -> str:
    """Build a percent-safe staged PDF URL for list/delete responses.

    Args:
        base_url: Public origin.
        user: Owned namespace slug.
        slug: Staged card slug.

    Returns:
        Public staged URL.
    """
    encoded = quote(slug, safe="A-Za-z0-9._-")
    return f"{base_url.rstrip('/')}/{user}/_staging/{encoded}.pdf"


def _staged_items(storage: ObjectStorage, settings: ApiSettings, user: str) -> list[StagedPdfItem]:
    """Load staged PDFs and collision flags from storage listings.

    Args:
        storage: Storage implementation.
        settings: Runtime settings.
        user: Owned namespace slug.

    Returns:
        Sorted staged PDF items.

    Raises:
        ApiError: HTTP 500 on storage list failure.
    """
    try:
        card_infos = storage.list(f"{user}/cards/")
        content_infos = storage.list(f"{user}/content/")
        staged_infos = storage.list(f"{user}/_staging/")
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    reconciliation = reconcile_namespace(
        user,
        card_keys=[info.key for info in card_infos],
        content_keys=[info.key for info in content_infos],
        content_generations={info.key: info.generation for info in content_infos},
        staged_keys=[info.key for info in staged_infos],
        staged_metadata={info.key: (info.generation, info.size) for info in staged_infos},
    )
    return [
        StagedPdfItem(
            card_slug=entry.card_slug,
            file_url=_listing_staging_url(settings.base_url, user, entry.card_slug),
            size_bytes=entry.size_bytes,
            generation=entry.generation,
            collision=entry.collision,
        )
        for entry in reconciliation.staged_pdfs
    ]


@router.get("/api/staging", response_model=StagingListResponse)
def list_staging(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
) -> StagingListResponse:
    """List staged PDFs alphabetically with cards/content collision flags.

    Args:
        request: Incoming HTTP request.
        session: Validated authenticated session context.

    Returns:
        Staged PDF list.
    """
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    return StagingListResponse(staged_pdfs=_staged_items(storage, settings, session.namespace_slug))


def _read_bounded_pdf(upload: UploadFile) -> bytes:
    """Read an UploadFile once with a hard bound to cap peak buffering.

    Runs in a worker thread via ``run_in_threadpool`` so synchronous spooled
    file I/O does not block the event loop alongside real GCS latency. Starlette
    parses multipart file parts into a SpooledTemporaryFile (1 MiB memory
    threshold, then disk); M7 Cloud Run sizing is 1 GiB RAM, concurrency 4, and
    one uvicorn worker for 20 MiB uploads.

    Args:
        upload: Multipart uploaded file.

    Returns:
        Complete PDF bytes within ``MAX_PDF_BYTES``.

    Raises:
        ApiError: HTTP 413 when the file exceeds 20 MiB.
    """
    raw = upload.file.read(MAX_PDF_BYTES + 1)
    data = bytes(raw) if isinstance(raw, (bytes, bytearray, memoryview)) else b""
    if len(data) > MAX_PDF_BYTES:
        raise ApiError(
            413,
            "pdf_too_large",
            f"PDF exceeds the {MAX_PDF_BYTES} byte upload limit",
        )
    return data


@router.post("/api/staging", status_code=201, response_model=StagedPdfUploadResponse)
async def upload_staging(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> StagedPdfUploadResponse:
    """Upload one immutable staged PDF keyed by strict ``card_slug``.

    Args:
        request: Incoming multipart request.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Newly staged PDF item.

    Raises:
        ApiError: For malformed form, invalid MIME/name, duplicate, or oversize.
        CardValidationError: For invalid PDF/slug validation failures.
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
        if content_length > MAX_PDF_BYTES + overhead:
            raise ApiError(
                413,
                "pdf_too_large",
                f"PDF exceeds the {MAX_PDF_BYTES} byte upload limit",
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
            raw_slug = form.get("card_slug")
            if not isinstance(raw_slug, str) or not raw_slug:
                raise CardValidationError("invalid_slug", "card_slug is required")
            card_slug = validate_slug(raw_slug)
            declared = (upload.content_type or "").split(";", 1)[0].strip().lower()
            if declared not in ALLOWED_PDF_MIMES:
                raise CardValidationError(
                    "unsupported_mime",
                    "declared content type must be application/pdf",
                )
            staging_key = staging_pdf_key(user, card_slug)
            try:
                existing = await run_in_threadpool(storage.head, staging_key)
            except StorageError as exc:
                raise ApiError(500, "storage_failure", str(exc)) from exc
            if existing is not None:
                raise ApiError(
                    409,
                    "staged_pdf_exists",
                    STAGED_PDF_EXISTS_MESSAGE.format(card_slug=card_slug),
                )
            data = await run_in_threadpool(_read_bounded_pdf, upload)
            try:
                validate_pdf(data)
            except CardValidationError as exc:
                if exc.code == "pdf_too_large":
                    raise ApiError(413, "pdf_too_large", exc.message) from exc
                raise
            try:
                info = await run_in_threadpool(
                    storage.write,
                    staging_key,
                    data,
                    content_type="application/pdf",
                    cache_control=TARGET_CACHE_CONTROL,
                    if_generation_match=0,
                )
            except StoragePreconditionFailed as exc:
                raise ApiError(
                    409,
                    "staged_pdf_exists",
                    STAGED_PDF_EXISTS_MESSAGE.format(card_slug=card_slug),
                ) from exc
            except StorageError as exc:
                raise ApiError(500, "storage_failure", str(exc)) from exc
            try:
                items = await run_in_threadpool(_staged_items, storage, settings, user)
            except (ApiError, StorageError):
                items = []
            item = next(
                (entry for entry in items if entry.card_slug == card_slug),
                StagedPdfItem(
                    card_slug=card_slug,
                    file_url=staging_pdf_url(settings.base_url, user, card_slug),
                    size_bytes=info.size,
                    generation=info.generation,
                    collision=None,
                ),
            )
            return StagedPdfUploadResponse(staged_pdf=item)
        finally:
            await upload.close()
    finally:
        await form.close()


@router.post("/api/staging/delete", response_model=StagingDeleteResponse)
def delete_staging(
    request: Request,
    payload: StagingDeleteRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> StagingDeleteResponse:
    """Delete a staged PDF with a required expected-generation precondition.

    Args:
        request: Incoming HTTP request carrying purge callback.
        payload: Staged card slug and expected generation.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Deleted staged summary and non-fatal warnings.

    Raises:
        ApiError: For missing staged PDF or storage failures.
        StagedPdfConflict: If the generation changed (handler 409).
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge
    card_slug = validate_slug(payload.card_slug)
    staging_key = staging_pdf_key(user, card_slug)
    staging_url = staging_pdf_url(settings.base_url, user, card_slug)
    try:
        info = storage.head(staging_key)
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    if info is None:
        raise ApiError(404, "missing_staged_pdf", "Staged PDF was not found.")
    plan = plan_staged_pdf_delete(
        base_url=settings.base_url,
        user=user,
        card_slug=card_slug,
        observed_generation=info.generation,
        expected_generation=payload.expected_generation,
    )
    outcome = execute_cleanup_plan(storage, plan, purge=purge)
    return StagingDeleteResponse(
        deleted=StagedPdfDeletedSummary(card_slug=card_slug, file_url=staging_url),
        warnings=list(outcome.warnings),
    )
