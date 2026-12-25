"""Card creation route (Milestone 1 walking skeleton carried forward)."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import (
    SessionContext,
    namespace_write_lock,
    require_session,
)
from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import (
    CardListItem,
    CardsListResponse,
    CardSummary,
    CreateCardRequest,
    CreateCardResponse,
    DanglingPdfCleanupRequest,
    DanglingPdfCleanupResponse,
    DanglingPdfDeletedSummary,
    DanglingPdfItem,
    DeleteCardRequest,
    DeleteCardResponse,
    DeletedCardSummary,
)
from ograph.adapters.gcs import (
    NamespaceLockHandle,
    ObjectStorage,
    PurgeFn,
    StorageError,
    execute_cleanup_plan,
    execute_publish_plan,
)
from ograph.domain.cards import (
    CardDraft,
    art_key,
    card_html_key,
    card_pdf_key,
    staging_pdf_key,
    validate_card_draft,
    validate_pdf,
    validate_raster,
)
from ograph.domain.deletion import (
    CardDeleteObservation,
    DanglingCleanupConflict,
    DanglingPdfObservation,
    plan_card_delete,
    plan_dangling_pdf_cleanup,
    validate_card_delete_slug,
)
from ograph.domain.publishing import (
    PublishObservation,
    ensure_publish_preconditions,
    plan_publish,
)
from ograph.domain.reconciliation import listing_card_url, reconcile_namespace

router = APIRouter()


@router.get("/api/cards", response_model=CardsListResponse)
def list_cards(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
) -> CardsListResponse:
    """List cards with Live/Incomplete status and namespace notices.

    Reads only storage key listings/metadata; never parses HTML titles or
    descriptions and never auto-modifies legacy objects.

    Args:
        request: Incoming HTTP request.
        session: Validated authenticated session context.

    Returns:
        Card rows, dangling PDFs, and incomplete card slugs.

    Raises:
        ApiError: HTTP 500 on storage list failure.
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    try:
        card_infos = storage.list(f"{user}/cards/")
        content_infos = storage.list(f"{user}/content/")
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    reconciliation = reconcile_namespace(
        user,
        card_keys=[info.key for info in card_infos],
        content_keys=[info.key for info in content_infos],
        content_generations={info.key: info.generation for info in content_infos},
    )
    cards: list[CardListItem] = []
    for entry in reconciliation.cards:
        card_url = listing_card_url(settings.base_url, user, entry.card_slug, pdf=False)
        pdf_url_value = (
            listing_card_url(settings.base_url, user, entry.card_slug, pdf=True)
            if entry.has_pdf
            else None
        )
        cards.append(
            CardListItem(
                card_slug=entry.card_slug,
                card_url=card_url,
                pdf_url=pdf_url_value,
                has_pdf=entry.has_pdf,
                status=entry.status,
                pdf_generation=entry.pdf_generation,
            )
        )
    dangling = [
        DanglingPdfItem(
            card_slug=entry.card_slug,
            pdf_url=listing_card_url(settings.base_url, user, entry.card_slug, pdf=True),
            pdf_generation=entry.pdf_generation,
        )
        for entry in reconciliation.dangling_pdfs
    ]
    return CardsListResponse(
        cards=cards,
        dangling_pdfs=dangling,
        incomplete_cards=list(reconciliation.incomplete_cards),
    )


@router.post("/api/cards/delete", response_model=DeleteCardResponse)
def delete_card(
    request: Request,
    payload: DeleteCardRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> DeleteCardResponse:
    """Delete a card and paired PDF atomically with optional PDF guards.

    Args:
        request: Incoming HTTP request.
        payload: Card slug and PDF absence/generation guard.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Deleted card summary and non-fatal warnings.

    Raises:
        ApiError: HTTP 500 on storage failure.
        CleanupConflict: For guard conflicts mapped to 409 codes.
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge
    slug = validate_card_delete_slug(user, payload.card_slug)
    html_key = f"{user}/cards/{slug}.html"
    pdf_key = f"{user}/content/{slug}.pdf"
    html_url = listing_card_url(settings.base_url, user, slug, pdf=False)
    pdf_url = listing_card_url(settings.base_url, user, slug, pdf=True)
    try:
        html_info = storage.head(html_key)
        pdf_info = storage.head(pdf_key)
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    observation = CardDeleteObservation(
        card_html_generation=html_info.generation if html_info is not None else None,
        content_pdf_generation=pdf_info.generation if pdf_info is not None else None,
    )
    plan = plan_card_delete(
        base_url=settings.base_url,
        user=user,
        card_slug=slug,
        observation=observation,
        expected_pdf_generation=payload.expected_pdf_generation,
        expected_pdf_absent=payload.expected_pdf_absent,
    )
    outcome = execute_cleanup_plan(storage, plan, purge=purge)
    return DeleteCardResponse(
        deleted=DeletedCardSummary(
            card_slug=slug,
            card_url=html_url,
            pdf_url=pdf_url,
        ),
        warnings=list(outcome.warnings),
    )


@router.post("/api/cards/dangling-pdf/cleanup", response_model=DanglingPdfCleanupResponse)
def cleanup_dangling_pdf(
    request: Request,
    payload: DanglingPdfCleanupRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> DanglingPdfCleanupResponse:
    """Clean up one dangling content PDF without touching HTML or art.

    Args:
        request: Incoming HTTP request.
        payload: Dangling slug and required generation.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Deleted dangling summary and non-fatal warnings.

    Raises:
        ApiError: HTTP 404 when PDF is absent, 500 on storage failure.
        DanglingCleanupConflict: HTTP 409 when HTML exists/changed.
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge
    slug = validate_card_delete_slug(user, payload.card_slug)
    html_key = f"{user}/cards/{slug}.html"
    pdf_key = f"{user}/content/{slug}.pdf"
    pdf_url = listing_card_url(settings.base_url, user, slug, pdf=True)
    try:
        html_info = storage.head(html_key)
        pdf_info = storage.head(pdf_key)
    except StorageError as exc:
        raise ApiError(500, "storage_failure", str(exc)) from exc
    if html_info is not None:
        raise DanglingCleanupConflict(
            "card_exists",
            "A card HTML now exists for this slug; refresh and try again.",
        )
    if pdf_info is None:
        raise ApiError(404, "missing_pdf", "Dangling PDF was not found.")
    plan = plan_dangling_pdf_cleanup(
        base_url=settings.base_url,
        user=user,
        card_slug=slug,
        observation=DanglingPdfObservation(
            card_html_exists=html_info is not None,
            pdf_generation=pdf_info.generation,
        ),
        expected_pdf_generation=payload.expected_pdf_generation,
    )
    outcome = execute_cleanup_plan(storage, plan, purge=purge)
    return DanglingPdfCleanupResponse(
        deleted=DanglingPdfDeletedSummary(card_slug=slug, pdf_url=pdf_url),
        warnings=list(outcome.warnings),
    )


@router.post("/api/cards", status_code=201, response_model=CreateCardResponse)
def create_card(
    request: Request,
    payload: CreateCardRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> CreateCardResponse:
    """Validate inputs, plan atomic publish, and execute storage effects.

    The namespace always comes from the authenticated session; request payloads
    cannot select another user's namespace.

    Args:
        request: Incoming HTTP request carrying app state.
        payload: Validated JSON request fields.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Created card URLs and any non-fatal warnings.

    Raises:
        CardValidationError: If metadata, slug, filename, raster, or PDF is invalid.
        CardPublishConflict: If the card exists or a dangling PDF blocks publish.
        CardPublishResourceMissing: If staged PDF or art is absent.
        PublishExecutionError: If storage execution fails fatally.
    """
    user = session.namespace_slug
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge

    draft = CardDraft(
        slug=payload.slug,
        title=payload.title,
        description=payload.description,
        image_alt=payload.image_alt,
        art_filename=payload.art,
    )
    validate_card_draft(draft)
    html_key = card_html_key(user, draft.slug)
    pdf_key = card_pdf_key(user, draft.slug)
    staged_key = staging_pdf_key(user, draft.slug)
    art_object_key = art_key(user, draft.art_filename)

    staged_info = storage.head(staged_key)
    art_info = storage.head(art_object_key)
    observation = PublishObservation(
        card_html_exists=storage.head(html_key) is not None,
        content_pdf_exists=storage.head(pdf_key) is not None,
        staged_pdf_generation=staged_info.generation if staged_info is not None else None,
        art_generation=art_info.generation if art_info is not None else None,
    )
    ensure_publish_preconditions(observation)

    pdf_bytes, staged_read_info = storage.read(staged_key)
    art_bytes, art_read_info = storage.read(art_object_key)
    validate_pdf(pdf_bytes)
    raster = validate_raster(art_bytes, draft.art_filename)
    observation = replace(
        observation,
        staged_pdf_generation=staged_read_info.generation,
        art_generation=art_read_info.generation,
    )
    plan = plan_publish(
        base_url=settings.base_url,
        user=user,
        draft=draft,
        raster=raster,
        observation=observation,
    )
    outcome = execute_publish_plan(storage, plan, purge=purge)
    return CreateCardResponse(
        card=CardSummary(
            slug=plan.slug,
            card_url=plan.card_url,
            pdf_url=plan.pdf_url,
            image_url=plan.image_url,
        ),
        warnings=list(outcome.warnings),
    )
