"""FastAPI JSON API adapter for the Milestone 1 walking skeleton.

Exposes ``GET /health`` and ``POST /api/cards``. Authentication is an explicit
stub returning a configured namespace slug until sessions/allowlist arrive in a
later milestone. Validation, conflict, and storage failures are translated to
consistent JSON error envelopes.
"""

from __future__ import annotations

import os
from dataclasses import replace

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ograph.adapters.gcs import (
    InMemoryObjectStorage,
    ObjectStorage,
    PublishConflictError,
    PublishExecutionError,
    PurgeFn,
    StorageNotFound,
    StoragePreconditionFailed,
    execute_publish_plan,
)
from ograph.domain.cards import (
    CardDraft,
    CardValidationError,
    art_key,
    card_html_key,
    card_pdf_key,
    staging_pdf_key,
    validate_card_draft,
    validate_pdf,
    validate_raster,
)
from ograph.domain.publishing import (
    CardPublishConflict,
    CardPublishResourceMissing,
    PublishObservation,
    ensure_publish_preconditions,
    plan_publish,
)

DEFAULT_PUBLIC_BASE_URL = "https://ograph.blog"
DEFAULT_STUB_USER_SLUG = "maxutilitarian"


class CreateCardRequest(BaseModel):
    """JSON request body for creating a card from staged PDF and existing art.

    Attributes:
        slug: Card slug used as the paired HTML/PDF stem.
        title: Card title.
        description: Short description for Open Graph/Twitter metadata.
        image_alt: Alt text for the preview image.
        art: Existing owned filename under ``card_art/``.
    """

    model_config = ConfigDict(extra="forbid")

    slug: str
    title: str
    description: str
    image_alt: str
    art: str


class CardSummary(BaseModel):
    """Public identifiers returned after a successful card publish.

    Attributes:
        slug: Published card slug.
        card_url: Public card HTML URL.
        pdf_url: Public linked PDF URL.
        image_url: Public preview image URL.
    """

    slug: str
    card_url: str
    pdf_url: str
    image_url: str


class CreateCardResponse(BaseModel):
    """Successful response envelope for ``POST /api/cards``.

    Attributes:
        card: Published card identifiers.
        warnings: Non-fatal warnings such as cache purge or staged cleanup failure.
    """

    card: CardSummary
    warnings: list[str] = Field(default_factory=list)


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    """Build the standard JSON error envelope.

    Args:
        status_code: HTTP status code.
        code: Stable machine-readable error code.
        message: Human-readable error message.

    Returns:
        JSON response shaped as ``{"error": {"code": ..., "message": ...}}``.
    """
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def create_app(
    *,
    storage: ObjectStorage | None = None,
    purge: PurgeFn | None = None,
    base_url: str | None = None,
    stub_user_slug: str | None = None,
) -> FastAPI:
    """Create the configured FastAPI application.

    Args:
        storage: Object storage implementation; defaults to a fresh in-memory
            fake for local skeleton runs.
        purge: Optional cache-purge callback; ``None`` disables purging in M1.
        base_url: Public origin used for generated links; defaults to
            ``PUBLIC_BASE_URL`` or ``https://ograph.blog``.
        stub_user_slug: Namespace slug returned by the stub auth dependency;
            defaults to ``STUB_USER_SLUG`` or ``maxutilitarian``.

    Returns:
        Configured FastAPI application instance.
    """
    app = FastAPI(
        title="ograph.card-generator",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.storage = storage if storage is not None else InMemoryObjectStorage()
    app.state.purge = purge
    app.state.base_url = (
        base_url
        if base_url is not None
        else os.environ.get("PUBLIC_BASE_URL", DEFAULT_PUBLIC_BASE_URL)
    )
    app.state.stub_user_slug = (
        stub_user_slug
        if stub_user_slug is not None
        else os.environ.get("STUB_USER_SLUG", DEFAULT_STUB_USER_SLUG)
    )

    @app.exception_handler(RequestValidationError)
    def handle_request_validation(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        """Translate FastAPI payload validation errors into HTTP 400 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Pydantic/FastAPI request validation error.

        Returns:
            HTTP 400 JSON error envelope.
        """
        del request
        details = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", ()))
            details.append(f"{location}: {error.get('msg', 'invalid value')}")
        return _error_response(400, "invalid_request", "; ".join(details) or "invalid request")

    @app.exception_handler(CardValidationError)
    def handle_card_validation(
        request: Request,
        exc: CardValidationError,
    ) -> JSONResponse:
        """Translate domain validation errors into HTTP 400 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Domain validation error.

        Returns:
            HTTP 400 JSON error envelope.
        """
        del request
        return _error_response(400, exc.code, exc.message)

    @app.exception_handler(CardPublishConflict)
    def handle_publish_conflict(
        request: Request,
        exc: CardPublishConflict,
    ) -> JSONResponse:
        """Translate domain publish conflicts into HTTP 409 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Domain conflict error.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return _error_response(409, exc.code, exc.message)

    @app.exception_handler(CardPublishResourceMissing)
    def handle_missing_publish_resource(
        request: Request,
        exc: CardPublishResourceMissing,
    ) -> JSONResponse:
        """Translate missing staged PDF/art errors into HTTP 404 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Missing resource error.

        Returns:
            HTTP 404 JSON error envelope.
        """
        del request
        return _error_response(404, exc.code, exc.message)

    @app.exception_handler(PublishConflictError)
    def handle_executor_conflict(
        request: Request,
        exc: PublishConflictError,
    ) -> JSONResponse:
        """Translate execution-time storage races into HTTP 409 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Execution conflict error.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return _error_response(409, exc.code, exc.message)

    @app.exception_handler(PublishExecutionError)
    def handle_executor_error(
        request: Request,
        exc: PublishExecutionError,
    ) -> JSONResponse:
        """Translate fatal publish execution failures into HTTP 500 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Publish execution error.

        Returns:
            HTTP 500 JSON error envelope.
        """
        del request
        return _error_response(500, exc.code, exc.message)

    @app.exception_handler(StorageNotFound)
    def handle_storage_not_found(request: Request, exc: StorageNotFound) -> JSONResponse:
        """Translate raw storage-missing errors into HTTP 404 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Storage not-found error.

        Returns:
            HTTP 404 JSON error envelope.
        """
        del request
        return _error_response(404, "missing_resource", str(exc))

    @app.exception_handler(StoragePreconditionFailed)
    def handle_storage_precondition(
        request: Request,
        exc: StoragePreconditionFailed,
    ) -> JSONResponse:
        """Translate raw storage precondition races into HTTP 409 envelopes.

        Args:
            request: Incoming request (unused by the handler).
            exc: Storage precondition failure.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return _error_response(409, "conflict", str(exc))

    def get_stub_user() -> str:
        """Return the stub authenticated namespace slug for Milestone 1.

        Returns:
            Configured stub user namespace slug.

        Notes:
            Temporary placeholder for real Google identity sessions.
        """
        return str(app.state.stub_user_slug)

    @app.get("/health")
    def health() -> dict[str, str]:
        """Return a simple liveness response.

        Returns:
            JSON object ``{"status": "ok"}``.
        """
        return {"status": "ok"}

    @app.post("/api/cards", status_code=201, response_model=CreateCardResponse)
    def create_card(
        payload: CreateCardRequest,
        user: str = Depends(get_stub_user),
    ) -> CreateCardResponse:
        """Validate inputs, plan atomic publish, and execute storage effects.

        Args:
            payload: Validated JSON request fields.
            user: Namespace slug from the stub auth dependency.

        Returns:
            Created card URLs and any non-fatal warnings.

        Raises:
            CardValidationError: If metadata, slug, filename, raster, or PDF is invalid.
            CardPublishConflict: If the card exists or a dangling PDF blocks publish.
            CardPublishResourceMissing: If staged PDF or art is absent.
            PublishExecutionError: If storage execution fails fatally.
        """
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

        store: ObjectStorage = app.state.storage
        staged_info = store.head(staged_key)
        art_info = store.head(art_object_key)
        observation = PublishObservation(
            card_html_exists=store.head(html_key) is not None,
            content_pdf_exists=store.head(pdf_key) is not None,
            staged_pdf_generation=staged_info.generation if staged_info is not None else None,
            art_generation=art_info.generation if art_info is not None else None,
        )
        ensure_publish_preconditions(observation)

        pdf_bytes, staged_read_info = store.read(staged_key)
        art_bytes, art_read_info = store.read(art_object_key)
        validate_pdf(pdf_bytes)
        raster = validate_raster(art_bytes, draft.art_filename)
        observation = replace(
            observation,
            staged_pdf_generation=staged_read_info.generation,
            art_generation=art_read_info.generation,
        )
        plan = plan_publish(
            base_url=app.state.base_url,
            user=user,
            draft=draft,
            raster=raster,
            observation=observation,
        )
        outcome = execute_publish_plan(store, plan, purge=app.state.purge)
        return CreateCardResponse(
            card=CardSummary(
                slug=plan.slug,
                card_url=plan.card_url,
                pdf_url=plan.pdf_url,
                image_url=plan.image_url,
            ),
            warnings=list(outcome.warnings),
        )

    return app


app = create_app()
