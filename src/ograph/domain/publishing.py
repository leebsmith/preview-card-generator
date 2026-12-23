"""Pure publish state transitions and failure compensation rules.

The publish protocol is modeled as an ordered tuple of effects built from an
observation snapshot and validated card inputs. Domain code never performs I/O:
the storage adapter executes the returned effects, records object generations,
and asks these pure helpers which rollback effects to apply when a step fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ograph.domain.cards import (
    HTML_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TARGET_CACHE_CONTROL,
    CardDraft,
    RasterInfo,
    art_key,
    art_url,
    card_html_key,
    card_html_url,
    card_pdf_key,
    card_pdf_url,
    render_card_html,
    staging_pdf_key,
    validate_card_draft,
    validate_slug,
    validate_user,
)


class CardPublishConflict(ValueError):
    """Raised when a publish request conflicts with existing namespace objects."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize the conflict error.

        Args:
            code: Stable machine-readable error code (``card_exists`` or
                ``dangling_pdf``).
            message: Human-readable conflict explanation.
        """
        super().__init__(message)
        self.code = code
        self.message = message


class CardPublishResourceMissing(LookupError):
    """Raised when a required staged PDF or referenced art object is absent."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize the missing-resource error.

        Args:
            code: Stable machine-readable error code (``missing_staged_pdf`` or
                ``missing_art``).
            message: Human-readable explanation.
        """
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PublishObservation:
    """Pre-publish namespace state observed by the storage adapter.

    Attributes:
        card_html_exists: Whether ``<user>/cards/<slug>.html`` already exists.
        content_pdf_exists: Whether ``<user>/content/<slug>.pdf`` already exists.
        staged_pdf_generation: Generation of the staged PDF, or ``None`` if absent.
        art_generation: Generation of the referenced art object, or ``None`` if absent.
    """

    card_html_exists: bool
    content_pdf_exists: bool
    staged_pdf_generation: int | None
    art_generation: int | None


@dataclass(frozen=True)
class CopyPdf:
    """Effect copying the staged PDF into ``content/`` as a create-only object.

    Attributes:
        source_key: Staged PDF object key.
        destination_key: Published PDF object key.
        if_source_generation_match: Required source generation for a consistent copy.
        if_generation_match: Destination precondition; ``0`` means create only.
        content_type: Content type for the published PDF object.
        cache_control: Cache-Control metadata for the published PDF object.
    """

    source_key: str
    destination_key: str
    if_source_generation_match: int
    if_generation_match: int = 0
    content_type: str = PDF_CONTENT_TYPE
    cache_control: str = TARGET_CACHE_CONTROL


@dataclass(frozen=True)
class VerifyArtGeneration:
    """Effect checking that referenced art still exists at its recorded generation.

    Attributes:
        key: Referenced art object key.
        expected_generation: Generation observed before publishing.
        phase: ``pre_commit`` before HTML write or ``post_commit`` race check.
    """

    key: str
    expected_generation: int
    phase: Literal["pre_commit", "post_commit"]


@dataclass(frozen=True)
class WriteCardHtml:
    """Effect writing the card HTML commit object as a create-only object.

    Attributes:
        key: Card HTML object key.
        body: Generated HTML document.
        content_type: Content type for the card HTML object.
        cache_control: Cache-Control metadata for the card HTML object.
        if_generation_match: Destination precondition; ``0`` means create only.
    """

    key: str
    body: str
    content_type: str = HTML_CONTENT_TYPE
    cache_control: str = TARGET_CACHE_CONTROL
    if_generation_match: int = 0


@dataclass(frozen=True)
class PurgeUrls:
    """Effect requesting cache invalidation for public card and PDF URLs.

    Attributes:
        urls: Public URLs to purge in order (card HTML, then PDF).
    """

    urls: tuple[str, ...]


@dataclass(frozen=True)
class DeleteObject:
    """Effect deleting one object with a generation precondition.

    Attributes:
        key: Object key to delete.
        if_generation_match: Generation that must still match before deletion.
    """

    key: str
    if_generation_match: int


Effect = CopyPdf | VerifyArtGeneration | WriteCardHtml | PurgeUrls | DeleteObject


@dataclass(frozen=True)
class PublishPlan:
    """Ordered publish effects and identifiers for one card creation attempt.

    Attributes:
        user: Validated user namespace slug.
        slug: Validated card slug.
        steps: Ordered effects to execute.
        commit_index: Index into ``steps`` of the ``WriteCardHtml`` commit effect.
        card_html_key: Bucket key of the card HTML.
        content_pdf_key: Bucket key of the published PDF.
        staged_pdf_key: Bucket key of the staged PDF.
        art_key: Bucket key of the referenced art.
        card_url: Public card HTML URL.
        pdf_url: Public PDF URL.
        image_url: Public art URL.
    """

    user: str
    slug: str
    steps: tuple[Effect, ...]
    commit_index: int
    card_html_key: str
    content_pdf_key: str
    staged_pdf_key: str
    art_key: str
    card_url: str
    pdf_url: str
    image_url: str


@dataclass(frozen=True)
class RunProgress:
    """Generations created by the current publish run.

    Attributes:
        content_pdf_generation: Generation of the PDF copy created by this run.
        card_html_generation: Generation of the card HTML created by this run.
    """

    content_pdf_generation: int | None = None
    card_html_generation: int | None = None


def ensure_publish_preconditions(observation: PublishObservation) -> None:
    """Validate publish preconditions from an observed namespace snapshot.

    Checks run in order: existing card HTML (conflict), dangling PDF with no
    card HTML (conflict), missing staged PDF, missing referenced art.

    Args:
        observation: Pre-publish storage state.

    Raises:
        CardPublishConflict: If card HTML exists or a dangling content PDF exists.
        CardPublishResourceMissing: If staged PDF or referenced art is missing.
    """
    if observation.card_html_exists:
        raise CardPublishConflict("card_exists", "a card with this slug already exists")
    if observation.content_pdf_exists:
        raise CardPublishConflict(
            "dangling_pdf",
            "a dangling content PDF exists for this slug and must be cleaned up first",
        )
    if observation.staged_pdf_generation is None:
        raise CardPublishResourceMissing(
            "missing_staged_pdf",
            "staged PDF was not found for this slug",
        )
    if observation.art_generation is None:
        raise CardPublishResourceMissing(
            "missing_art",
            "referenced card art was not found",
        )


def plan_publish(
    *,
    base_url: str,
    user: str,
    draft: CardDraft,
    raster: RasterInfo,
    observation: PublishObservation,
) -> PublishPlan:
    """Build the ordered publish effect plan for a validated card request.

    Effect order is: ``CopyPdf`` (source generation checked, destination
    create-only), pre-commit ``VerifyArtGeneration``, ``WriteCardHtml``
    (commit), post-commit ``VerifyArtGeneration`` race check, ``PurgeUrls`` for
    card HTML and PDF URLs, then staged PDF deletion.

    Args:
        base_url: Public origin used for generated links and purge URLs.
        user: Validated user namespace slug.
        draft: Card metadata and art filename.
        raster: Validated raster properties for the referenced art.
        observation: Pre-publish storage state.

    Returns:
        A ``PublishPlan`` containing the ordered effects and identifiers.

    Raises:
        CardPublishConflict: If card HTML or a dangling content PDF exists.
        CardPublishResourceMissing: If staged PDF or art is missing.
        CardValidationError: If user, slug, filename, or metadata is invalid.
    """
    validate_card_draft(draft)
    validated_user = validate_user(user)
    validated_slug = validate_slug(draft.slug)
    ensure_publish_preconditions(observation)

    html_key = card_html_key(validated_user, validated_slug)
    pdf_key = card_pdf_key(validated_user, validated_slug)
    staged_key = staging_pdf_key(validated_user, validated_slug)
    validated_art_key = art_key(validated_user, draft.art_filename)
    html_url = card_html_url(base_url, validated_user, validated_slug)
    pdf_url = card_pdf_url(base_url, validated_user, validated_slug)
    image_url = art_url(base_url, validated_user, draft.art_filename)

    staged_generation = observation.staged_pdf_generation
    art_generation = observation.art_generation
    if staged_generation is None or art_generation is None:
        # ensure_publish_preconditions already rejects these; this guard keeps
        # type narrowing explicit for readers and type checkers.
        raise CardPublishResourceMissing("missing_staged_pdf", "required publish input is missing")

    html_body = render_card_html(base_url, validated_user, draft, raster)
    steps: tuple[Effect, ...] = (
        CopyPdf(
            source_key=staged_key,
            destination_key=pdf_key,
            if_source_generation_match=staged_generation,
            if_generation_match=0,
        ),
        VerifyArtGeneration(
            key=validated_art_key,
            expected_generation=art_generation,
            phase="pre_commit",
        ),
        WriteCardHtml(key=html_key, body=html_body, if_generation_match=0),
        VerifyArtGeneration(
            key=validated_art_key,
            expected_generation=art_generation,
            phase="post_commit",
        ),
        PurgeUrls(urls=(html_url, pdf_url)),
        DeleteObject(key=staged_key, if_generation_match=staged_generation),
    )
    return PublishPlan(
        user=validated_user,
        slug=validated_slug,
        steps=steps,
        commit_index=2,
        card_html_key=html_key,
        content_pdf_key=pdf_key,
        staged_pdf_key=staged_key,
        art_key=validated_art_key,
        card_url=html_url,
        pdf_url=pdf_url,
        image_url=image_url,
    )


def failure_is_fatal(plan: PublishPlan, failed_step_index: int) -> bool:
    """Return whether a failure at a step aborts the publish attempt.

    Failures on ``PurgeUrls`` and the final staged PDF ``DeleteObject`` are
    non-fatal warnings after commit; all other failures are fatal.

    Args:
        plan: The active publish plan.
        failed_step_index: Zero-based index of the step that failed.

    Returns:
        True for fatal failures requiring rollback and an error response,
        False for post-commit non-fatal warnings.
    """
    step = plan.steps[failed_step_index]
    return isinstance(step, (CopyPdf, VerifyArtGeneration, WriteCardHtml))


def rollback_effects(
    plan: PublishPlan,
    progress: RunProgress,
    failed_step_index: int,
) -> tuple[Effect, ...]:
    """Compute generation-scoped rollback effects for a fatal failure.

    Pre-commit failures delete only the content PDF created by this run (if
    any), preserving the staged PDF. Post-commit failures delete the card HTML
    and content PDF created by this run, in that order, then purge both URLs.
    Objects not created by the current run are never deleted.

    Args:
        plan: The active publish plan.
        progress: Generations recorded by the current run so far.
        failed_step_index: Zero-based index of the fatal failed step.

    Returns:
        Ordered rollback effects (empty when nothing was created).

    Notes:
        If the failed write actually committed server-side before the adapter
        observed the error, the adapter records that generation in
        ``progress.card_html_generation`` first; the rollback then removes both
        objects and purges URLs even though the failed step index was the commit
        step itself.
    """
    effects: list[Effect] = []
    if progress.card_html_generation is not None:
        effects.append(DeleteObject(plan.card_html_key, progress.card_html_generation))
        if progress.content_pdf_generation is not None:
            effects.append(DeleteObject(plan.content_pdf_key, progress.content_pdf_generation))
        effects.append(PurgeUrls((plan.card_url, plan.pdf_url)))
        return tuple(effects)

    if progress.content_pdf_generation is None:
        return ()
    effects.append(DeleteObject(plan.content_pdf_key, progress.content_pdf_generation))
    if failed_step_index > plan.commit_index:
        effects.append(PurgeUrls((plan.pdf_url,)))
    return tuple(effects)
