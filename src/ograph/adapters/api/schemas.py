"""Pydantic request/response schemas for the JSON API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    """

    model_config = ConfigDict(extra="forbid")

    credential: str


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
    """

    authenticated: bool
    user: SessionUser | None = None
    csrf_token: str | None = None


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
