"""Card creation route (Milestone 1 walking skeleton carried forward)."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import SessionContext, require_session
from ograph.adapters.api.schemas import CardSummary, CreateCardRequest, CreateCardResponse
from ograph.adapters.gcs import ObjectStorage, PurgeFn, execute_publish_plan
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
from ograph.domain.publishing import (
    PublishObservation,
    ensure_publish_preconditions,
    plan_publish,
)

router = APIRouter()


@router.post("/api/cards", status_code=201, response_model=CreateCardResponse)
def create_card(
    request: Request,
    payload: CreateCardRequest,
    session: Annotated[SessionContext, Depends(require_session)],
) -> CreateCardResponse:
    """Validate inputs, plan atomic publish, and execute storage effects.

    The namespace always comes from the authenticated session; request payloads
    cannot select another user's namespace.

    Args:
        request: Incoming HTTP request carrying app state.
        payload: Validated JSON request fields.
        session: Validated authenticated session context.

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
