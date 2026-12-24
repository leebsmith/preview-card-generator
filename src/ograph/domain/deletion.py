"""Pure atomic delete, dangling-PDF cleanup, and staged-PDF delete plans."""

from __future__ import annotations

from dataclasses import dataclass

from ograph.domain.cards import (
    CardValidationError,
    staging_pdf_key,
    staging_pdf_url,
    validate_slug,
    validate_user,
)
from ograph.domain.publishing import DeleteObject, Effect, PurgeUrls
from ograph.domain.reconciliation import listing_card_url


class CleanupConflict(ValueError):
    """Base conflict for delete/cleanup precondition failures."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize the cleanup conflict.

        Args:
            code: Stable API error code.
            message: Human-readable conflict message.
        """
        super().__init__(message)
        self.code = code
        self.message = message


class CardDeleteConflict(CleanupConflict):
    """Conflict while validating or executing a card delete."""


class DanglingCleanupConflict(CleanupConflict):
    """Conflict while cleaning up a dangling content PDF."""


class StagedPdfConflict(CleanupConflict):
    """Conflict while deleting a staged PDF."""


def validate_card_delete_slug(namespace_slug: str, card_slug: str) -> str:
    """Validate a single-segment card stem for delete/dangling cleanup.

    Allows legacy non-strict stems (matching listing URLs and art deletion
    rules) while rejecting path separators, traversal, query/fragment, NUL,
    empty, literal ``.``, and reserved namespace filenames.

    Args:
        namespace_slug: Owned namespace slug.
        card_slug: Candidate card stem.

    Returns:
        The validated card stem unchanged.

    Raises:
        CardValidationError: If namespace or stem is unsafe.
    """
    validate_user(namespace_slug)
    if not isinstance(card_slug, str) or not card_slug:
        raise CardValidationError("invalid_slug", "card slug is required")
    if (
        "/" in card_slug
        or "\\" in card_slug
        or ".." in card_slug
        or "\x00" in card_slug
        or "?" in card_slug
        or "#" in card_slug
    ):
        raise CardValidationError(
            "invalid_slug",
            "card slug must be a single segment without traversal or query characters",
        )
    if card_slug in {".", "_namespace.json", "_staging"}:
        raise CardValidationError("invalid_slug", "card slug uses a reserved name")
    return card_slug


@dataclass(frozen=True)
class VerifyContentPdfState:
    """Effect verifying the paired content PDF guard immediately before delete."""

    key: str
    expected_pdf_generation: int | None
    expected_pdf_absent: bool


@dataclass(frozen=True)
class VerifyObjectAbsence:
    """Effect verifying an object remains absent before cleanup proceeds."""

    key: str
    conflict_code: str
    message: str


@dataclass(frozen=True)
class VerifyObjectGeneration:
    """Effect verifying an object still exists at the expected generation."""

    key: str
    expected_generation: int
    conflict_code: str
    message: str


CleanupEffect = VerifyContentPdfState | VerifyObjectAbsence | VerifyObjectGeneration | Effect


@dataclass(frozen=True)
class CardDeleteObservation:
    """Observed card HTML and content PDF generations before delete."""

    card_html_generation: int | None
    content_pdf_generation: int | None


@dataclass(frozen=True)
class CardDeletePlan:
    """Ordered delete-by-slug effects and public URLs."""

    user: str
    card_slug: str
    card_html_key: str
    content_pdf_key: str
    card_url: str
    pdf_url: str
    steps: tuple[CleanupEffect, ...]
    had_html: bool
    had_pdf: bool


@dataclass(frozen=True)
class DanglingPdfObservation:
    """Observed HTML existence and content PDF generation."""

    card_html_exists: bool
    pdf_generation: int | None


@dataclass(frozen=True)
class DanglingPdfCleanupPlan:
    """Ordered dangling-PDF cleanup effects (PDF only + PDF purge)."""

    user: str
    card_slug: str
    content_pdf_key: str
    pdf_url: str
    steps: tuple[CleanupEffect, ...]


@dataclass(frozen=True)
class StagedPdfDeletePlan:
    """Ordered staged-PDF delete effects (staging object + staged URL purge)."""

    user: str
    card_slug: str
    staging_pdf_key: str
    staging_url: str
    steps: tuple[CleanupEffect, ...]


def plan_card_delete(
    *,
    base_url: str,
    user: str,
    card_slug: str,
    observation: CardDeleteObservation,
    expected_pdf_generation: int | None = None,
    expected_pdf_absent: bool = False,
) -> CardDeletePlan:
    """Build an idempotent card delete plan with PDF guards.

    Guard semantics: ``expected_pdf_absent`` conflicts ``pdf_appeared`` if a
    content PDF exists or appears before execution; ``expected_pdf_generation``
    conflicts ``pdf_changed`` if the PDF disappeared or changed. Only PDFs
    observed at planning time are included in delete steps; purge URLs are
    always emitted unconditionally. Card art is never referenced.

    Args:
        base_url: Public origin for purge URLs.
        user: Owned namespace slug.
        card_slug: Validated card slug.
        observation: Observed HTML/PDF generations.
        expected_pdf_generation: Optional expected PDF generation guard.
        expected_pdf_absent: Whether the caller observed an Incomplete card.

    Returns:
        Ordered ``CardDeletePlan``.

    Raises:
        CardDeleteConflict: If guard validation fails.
    """
    if expected_pdf_absent and expected_pdf_generation is not None:
        raise CardDeleteConflict(
            "invalid_request",
            "expected_pdf_absent cannot be combined with expected_pdf_generation",
        )
    validated_user = validate_user(user)
    slug = validate_card_delete_slug(validated_user, card_slug)
    if expected_pdf_absent and observation.content_pdf_generation is not None:
        raise CardDeleteConflict(
            "pdf_appeared",
            "A PDF appeared for this card; refresh and try again.",
        )
    if expected_pdf_generation is not None:
        if (
            observation.content_pdf_generation is None
            or observation.content_pdf_generation != expected_pdf_generation
        ):
            raise CardDeleteConflict(
                "pdf_changed",
                "The linked PDF changed or disappeared; refresh and try again.",
            )
    html_key = f"{validated_user}/cards/{slug}.html"
    pdf_key = f"{validated_user}/content/{slug}.pdf"
    html_url = listing_card_url(base_url, validated_user, slug, pdf=False)
    pdf_url = listing_card_url(base_url, validated_user, slug, pdf=True)
    steps: list[CleanupEffect] = []
    if expected_pdf_absent or expected_pdf_generation is not None:
        steps.append(
            VerifyContentPdfState(
                key=pdf_key,
                expected_pdf_generation=expected_pdf_generation,
                expected_pdf_absent=expected_pdf_absent,
            )
        )
    if observation.card_html_generation is not None:
        steps.append(DeleteObject(html_key, observation.card_html_generation))
    if observation.content_pdf_generation is not None:
        steps.append(DeleteObject(pdf_key, observation.content_pdf_generation))
    steps.append(PurgeUrls((html_url, pdf_url)))
    return CardDeletePlan(
        user=validated_user,
        card_slug=slug,
        card_html_key=html_key,
        content_pdf_key=pdf_key,
        card_url=html_url,
        pdf_url=pdf_url,
        steps=tuple(steps),
        had_html=observation.card_html_generation is not None,
        had_pdf=observation.content_pdf_generation is not None,
    )


def plan_dangling_pdf_cleanup(
    *,
    base_url: str,
    user: str,
    card_slug: str,
    observation: DanglingPdfObservation,
    expected_pdf_generation: int,
) -> DanglingPdfCleanupPlan:
    """Build a plan that deletes/purges only a dangling content PDF.

    Args:
        base_url: Public origin.
        user: Owned namespace slug.
        card_slug: Validated slug for the dangling PDF.
        observation: Observed HTML presence and PDF generation.
        expected_pdf_generation: Required generation from the listing.

    Returns:
        Cleanup plan that never deletes HTML or art.

    Raises:
        DanglingCleanupConflict: If HTML exists or PDF generation mismatches.
    """
    validated_user = validate_user(user)
    slug = validate_card_delete_slug(validated_user, card_slug)
    if observation.card_html_exists:
        raise DanglingCleanupConflict(
            "card_exists",
            "A card HTML now exists for this slug; refresh and try again.",
        )
    if observation.pdf_generation is None:
        raise DanglingCleanupConflict("missing_pdf", "Dangling PDF was not found.")
    if observation.pdf_generation != expected_pdf_generation:
        raise DanglingCleanupConflict(
            "pdf_changed",
            "The dangling PDF changed; refresh and try again.",
        )
    html_key = f"{validated_user}/cards/{slug}.html"
    pdf_key = f"{validated_user}/content/{slug}.pdf"
    pdf_url = listing_card_url(base_url, validated_user, slug, pdf=True)
    steps: tuple[CleanupEffect, ...] = (
        VerifyObjectAbsence(
            key=html_key,
            conflict_code="card_exists",
            message="A card HTML appeared for this slug; refresh and try again.",
        ),
        VerifyObjectGeneration(
            key=pdf_key,
            expected_generation=expected_pdf_generation,
            conflict_code="pdf_changed",
            message="The dangling PDF changed; refresh and try again.",
        ),
        DeleteObject(pdf_key, observation.pdf_generation),
        PurgeUrls((pdf_url,)),
    )
    return DanglingPdfCleanupPlan(
        user=validated_user,
        card_slug=slug,
        content_pdf_key=pdf_key,
        pdf_url=pdf_url,
        steps=steps,
    )


def plan_staged_pdf_delete(
    *,
    base_url: str,
    user: str,
    card_slug: str,
    observed_generation: int,
    expected_generation: int,
) -> StagedPdfDeletePlan:
    """Build a generation-guarded staged-PDF deletion plan.

    Args:
        base_url: Public origin.
        user: Owned namespace slug.
        card_slug: Validated staged card slug.
        observed_generation: Generation read from storage.
        expected_generation: Generation required by the client.

    Returns:
        Plan deleting only the staged object and purging its staged URL.

    Raises:
        StagedPdfConflict: If the generations do not match.
    """
    validated_user = validate_user(user)
    slug = validate_slug(card_slug)
    if observed_generation != expected_generation:
        raise StagedPdfConflict(
            "staged_pdf_changed",
            "Staged PDF changed; refresh and try again.",
        )
    staged_key = staging_pdf_key(validated_user, slug)
    staged_url = staging_pdf_url(base_url, validated_user, slug)
    steps: tuple[CleanupEffect, ...] = (
        VerifyObjectGeneration(
            key=staged_key,
            expected_generation=expected_generation,
            conflict_code="staged_pdf_changed",
            message="Staged PDF changed; refresh and try again.",
        ),
        DeleteObject(staged_key, observed_generation),
        PurgeUrls((staged_url,)),
    )
    return StagedPdfDeletePlan(
        user=validated_user,
        card_slug=slug,
        staging_pdf_key=staged_key,
        staging_url=staged_url,
        steps=steps,
    )
