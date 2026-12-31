"""Pydantic request/response schemas for the JSON API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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


class GoogleSignInRequest(BaseModel):
    """JSON request body carrying a GIS ID token credential.

    Attributes:
        credential: Encoded Google ID token credential from the GIS callback.
        namespace_slug: Optional namespace slug chosen during first-sign-in
            onboarding; ignored when the principal already owns a namespace.
    """

    model_config = ConfigDict(extra="forbid")

    credential: str
    namespace_slug: str | None = None


class SessionUser(BaseModel):
    """Authenticated user information exposed to the static frontend.

    Attributes:
        email: Verified email address.
        namespace_slug: Authorized public namespace prefix.
        namespace_url_prefix: Public namespace URL prefix ending with ``/``.
        allowlist_active: Whether the identity is currently allowlisted.
    """

    email: str
    namespace_slug: str
    namespace_url_prefix: str
    allowlist_active: bool


class SessionResponse(BaseModel):
    """Session bootstrap/sign-in response.

    Attributes:
        authenticated: Whether a valid signed session is active.
        user: Authenticated user details when active.
        csrf_token: Per-session CSRF token when active.
        onboarding_required: True when an admitted principal has no namespace
            and must choose a slug before a session is issued.
    """

    authenticated: bool
    user: SessionUser | None = None
    csrf_token: str | None = None
    onboarding_required: bool | None = None


class AuthConfigResponse(BaseModel):
    """Public GIS configuration response.

    Attributes:
        google_client_id: Public Google OAuth Web Client ID for GIS initialization.
    """

    google_client_id: str


class ArtItem(BaseModel):
    """Owned card-art item returned by list/upload endpoints.

    Attributes:
        filename: Flat filename under the owned ``card_art/`` prefix.
        url: Public art URL.
        size_bytes: Object byte size.
        format: Sniffed raster format, or ``None`` for legacy/unparseable objects.
        width: Sniffed pixel width, or ``None`` when unavailable.
        height: Sniffed pixel height, or ``None`` when unavailable.
        generation: Storage generation used for delete preconditions.
        referenced_by: Sorted card slugs that reference this art file.
        is_orphan: Whether no owned card references this art file.
    """

    filename: str
    url: str
    size_bytes: int
    format: str | None
    width: int | None
    height: int | None
    generation: int
    referenced_by: list[str]
    is_orphan: bool


class ArtListResponse(BaseModel):
    """Response envelope for listing owned card art.

    Attributes:
        art: Owned art items.
    """

    art: list[ArtItem]


class ArtUploadResponse(BaseModel):
    """Response envelope for a successful card-art upload.

    Attributes:
        art: Newly created art item.
    """

    art: ArtItem


class ArtDeleteRequest(BaseModel):
    """JSON request body for deleting an owned card-art object.

    Attributes:
        filename: Single-segment art filename to delete.
        expected_generation: Optional generation observed by the client.
    """

    model_config = ConfigDict(extra="forbid")

    filename: str
    expected_generation: int | None = None

    @field_validator("expected_generation", mode="before")
    @classmethod
    def reject_bool_generation(cls, value: object) -> object:
        """Reject booleans for ``expected_generation``.

        Args:
            value: Raw field value.

        Returns:
            Unchanged value when not a boolean.

        Raises:
            ValueError: If a boolean was supplied.
        """
        if isinstance(value, bool):
            raise ValueError("expected_generation must be an integer")
        return value


class ArtDeletedSummary(BaseModel):
    """Deleted card-art summary.

    Attributes:
        filename: Deleted art filename.
        url: Deleted art public URL.
    """

    filename: str
    url: str


class ArtDeleteResponse(BaseModel):
    """Response envelope for a successful card-art delete.

    Attributes:
        deleted: Deleted art summary.
        warnings: Non-fatal warnings (e.g. best-effort cache purge failure).
    """

    deleted: ArtDeletedSummary
    warnings: list[str] = Field(default_factory=list)


class StagedPdfItem(BaseModel):
    """One staged PDF object in the PDF Staging view.

    Attributes:
        card_slug: Staged card slug (stem).
        file_url: Public staged PDF URL.
        size_bytes: Object size.
        generation: Storage generation used for delete preconditions.
        collision: ``card_exists`` / ``dangling_pdf`` / ``None``.
    """

    card_slug: str
    file_url: str
    size_bytes: int
    generation: int
    collision: str | None = None


class StagingListResponse(BaseModel):
    """Response for ``GET /api/staging``.

    Attributes:
        staged_pdfs: Alphabetical staged PDF items.
    """

    staged_pdfs: list[StagedPdfItem]


class StagedPdfUploadResponse(BaseModel):
    """Response for ``POST /api/staging``.

    Attributes:
        staged_pdf: Newly staged PDF item.
    """

    staged_pdf: StagedPdfItem


class StagingDeleteRequest(BaseModel):
    """JSON request body for deleting a staged PDF.

    Attributes:
        card_slug: Staged card slug.
        expected_generation: Required generation observed by the client.
    """

    model_config = ConfigDict(extra="forbid")

    card_slug: str
    expected_generation: int

    @field_validator("expected_generation", mode="before")
    @classmethod
    def reject_bool_generation(cls, value: object) -> object:
        """Reject booleans for ``expected_generation``.

        Args:
            value: Raw field value.

        Returns:
            Unchanged value when not boolean.

        Raises:
            ValueError: If a boolean was supplied.
        """
        if isinstance(value, bool):
            raise ValueError("expected_generation must be an integer")
        return value


class StagedPdfDeletedSummary(BaseModel):
    """Deleted staged PDF summary.

    Attributes:
        card_slug: Deleted staged card slug.
        file_url: Deleted staged PDF URL.
    """

    card_slug: str
    file_url: str


class StagingDeleteResponse(BaseModel):
    """Response for ``POST /api/staging/delete``.

    Attributes:
        deleted: Deleted staged summary.
        warnings: Non-fatal warnings.
    """

    deleted: StagedPdfDeletedSummary
    warnings: list[str] = Field(default_factory=list)


class CardListItem(BaseModel):
    """One card row in ``GET /api/cards``.

    Attributes:
        card_slug: Card HTML stem.
        card_url: Public card HTML URL.
        pdf_url: Public PDF URL, or ``None`` when no PDF exists.
        has_pdf: Whether a paired content PDF exists.
        status: ``Live`` or ``Incomplete``.
        pdf_generation: Paired PDF generation, or ``None`` when incomplete.
    """

    card_slug: str
    card_url: str
    pdf_url: str | None
    has_pdf: bool
    status: str
    pdf_generation: int | None


class DanglingPdfItem(BaseModel):
    """One dangling content PDF in namespace notices.

    Attributes:
        card_slug: Content PDF stem.
        pdf_url: Public PDF URL.
        pdf_generation: Generation used for cleanup precondition.
    """

    card_slug: str
    pdf_url: str
    pdf_generation: int


class CardsListResponse(BaseModel):
    """Response for ``GET /api/cards``.

    Attributes:
        cards: Alphabetical card rows.
        dangling_pdfs: Content PDFs without matching card HTML.
        incomplete_cards: Card slugs lacking a content PDF.
    """

    cards: list[CardListItem]
    dangling_pdfs: list[DanglingPdfItem]
    incomplete_cards: list[str]


class DeleteCardRequest(BaseModel):
    """JSON request body for ``POST /api/cards/delete``.

    Attributes:
        card_slug: Card slug to delete.
        expected_pdf_generation: Expected paired PDF generation guard.
        expected_pdf_absent: Require paired PDF absence (Incomplete card guard).
    """

    model_config = ConfigDict(extra="forbid")

    card_slug: str
    expected_pdf_generation: int | None = None
    expected_pdf_absent: bool = False

    @field_validator("expected_pdf_generation", mode="before")
    @classmethod
    def reject_bool_generation(cls, value: object) -> object:
        """Reject booleans for ``expected_pdf_generation``.

        Args:
            value: Raw field value.

        Returns:
            Unchanged value when not boolean.

        Raises:
            ValueError: If a boolean was supplied.
        """
        if isinstance(value, bool):
            raise ValueError("expected_pdf_generation must be an integer")
        return value

    @model_validator(mode="after")
    def reject_conflicting_pdf_guards(self) -> DeleteCardRequest:
        """Reject combining ``expected_pdf_absent`` with a generation guard.

        Returns:
            The validated request.

        Raises:
            ValueError: If both guards are supplied.
        """
        if self.expected_pdf_absent and self.expected_pdf_generation is not None:
            raise ValueError("expected_pdf_absent cannot be combined with expected_pdf_generation")
        return self


class DeletedCardSummary(BaseModel):
    """Deleted card summary.

    Attributes:
        card_slug: Deleted card slug.
        card_url: Public card URL.
        pdf_url: Public paired PDF URL.
    """

    card_slug: str
    card_url: str
    pdf_url: str


class DeleteCardResponse(BaseModel):
    """Response for ``POST /api/cards/delete``.

    Attributes:
        deleted: Deleted card summary.
        warnings: Non-fatal warnings.
    """

    deleted: DeletedCardSummary
    warnings: list[str] = Field(default_factory=list)


class DanglingPdfCleanupRequest(BaseModel):
    """JSON request body for dangling-PDF cleanup.

    Attributes:
        card_slug: Dangling PDF stem.
        expected_pdf_generation: Required listed generation.
    """

    model_config = ConfigDict(extra="forbid")

    card_slug: str
    expected_pdf_generation: int

    @field_validator("expected_pdf_generation", mode="before")
    @classmethod
    def reject_bool_generation(cls, value: object) -> object:
        """Reject booleans for ``expected_pdf_generation``.

        Args:
            value: Raw field value.

        Returns:
            Unchanged value when not boolean.

        Raises:
            ValueError: If a boolean was supplied.
        """
        if isinstance(value, bool):
            raise ValueError("expected_pdf_generation must be an integer")
        return value


class DanglingPdfDeletedSummary(BaseModel):
    """Deleted dangling PDF summary.

    Attributes:
        card_slug: Deleted stem.
        pdf_url: Deleted public PDF URL.
    """

    card_slug: str
    pdf_url: str


class DanglingPdfCleanupResponse(BaseModel):
    """Response for dangling-PDF cleanup.

    Attributes:
        deleted: Deleted dangling PDF summary.
        warnings: Non-fatal warnings.
    """

    deleted: DanglingPdfDeletedSummary
    warnings: list[str] = Field(default_factory=list)


class AccountDeleteRequest(BaseModel):
    """JSON request body confirming destructive account deletion.

    Attributes:
        namespace_slug: Typed namespace slug that must exactly match the
            authenticated session namespace.
    """

    model_config = ConfigDict(extra="forbid")

    namespace_slug: str


class DeletedAccountSummary(BaseModel):
    """Summary of a completed account deletion.

    Attributes:
        namespace_slug: Deleted namespace slug.
        object_count: Number of owned objects removed in this run.
    """

    namespace_slug: str
    object_count: int


class AccountDeleteResponse(BaseModel):
    """Response envelope for ``POST /api/account/delete``.

    Attributes:
        deleted: Deleted namespace summary.
        warnings: Non-fatal warnings such as best-effort cache purge failure.
    """

    deleted: DeletedAccountSummary
    warnings: list[str] = Field(default_factory=list)


class CatalogNamespaceItem(BaseModel):
    """One discoverable namespace in the public card catalog.

    Attributes:
        namespace: Public namespace slug.
        cards: Sorted complete-bundle card slugs under the namespace.
    """

    namespace: str
    cards: list[str]


class PublicCatalogResponse(BaseModel):
    """Response for the unauthenticated public card catalog.

    Attributes:
        namespaces: Sorted namespaces that have at least one complete card.
    """

    namespaces: list[CatalogNamespaceItem]
