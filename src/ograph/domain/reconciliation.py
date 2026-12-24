"""Pure namespace reconciliation and card-listing rules.

Derives Live/Incomplete cards, dangling content PDFs, and staged-PDF entries
from storage key listings. Reuses the direct-child card filtering from
``domain.art`` so art references and card listings cannot drift. Never mutates
or automatically cleans legacy objects.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from ograph.domain.art import direct_child_card_slugs
from ograph.domain.cards import CardValidationError, validate_user

CardStatus = Literal["Live", "Incomplete"]
CollisionKind = Literal["card_exists", "dangling_pdf"]


@dataclass(frozen=True)
class CardEntry:
    """One direct-child card object and its PDF presence."""

    card_slug: str
    has_pdf: bool
    pdf_generation: int | None

    @property
    def status(self) -> CardStatus:
        """Return ``Live`` when a paired content PDF exists."""
        return "Live" if self.has_pdf else "Incomplete"


@dataclass(frozen=True)
class DanglingPdfEntry:
    """A content PDF without a matching card HTML object."""

    card_slug: str
    pdf_generation: int


@dataclass(frozen=True)
class StagedPdfEntry:
    """A staged PDF with optional collision against cards/content."""

    card_slug: str
    generation: int
    size_bytes: int
    collision: CollisionKind | None


@dataclass(frozen=True)
class NamespaceReconciliation:
    """Snapshot of cards, dangling PDFs, and staged PDFs for one namespace."""

    cards: tuple[CardEntry, ...]
    dangling_pdfs: tuple[DanglingPdfEntry, ...]
    incomplete_cards: tuple[str, ...]
    staged_pdfs: tuple[StagedPdfEntry, ...]


def _direct_child_stems(
    namespace_slug: str,
    keys: Iterable[str],
    *,
    folder: str,
    suffix: str,
) -> tuple[str, ...]:
    """Extract sorted direct-child stems under one namespace folder.

    Ignores ``/``-suffixed folder markers, nested subpaths, wrong folders, and
    keys without the required suffix. Legacy stems are preserved verbatim.

    Args:
        namespace_slug: Owned namespace slug.
        keys: Object keys from storage listing.
        folder: Folder segment under the namespace (e.g. ``content``).
        suffix: Required filename suffix (e.g. ``.pdf``).

    Returns:
        Sorted tuple of direct-child stems.
    """
    user = validate_user(namespace_slug)
    prefix = f"{user}/{folder}/"
    stems: set[str] = set()
    for key in keys:
        if not key.startswith(prefix) or key.endswith("/"):
            continue
        remainder = key[len(prefix) :]
        if "/" in remainder or not remainder.endswith(suffix):
            continue
        stem = remainder[: -len(suffix)]
        if stem:
            stems.add(stem)
    return tuple(sorted(stems))


def direct_child_content_slugs(namespace_slug: str, keys: Iterable[str]) -> tuple[str, ...]:
    """Return sorted direct-child content PDF stems.

    Args:
        namespace_slug: Owned namespace slug.
        keys: Object keys from storage listing.

    Returns:
        Sorted tuple of direct-child ``content/*.pdf`` stems.
    """
    return _direct_child_stems(namespace_slug, keys, folder="content", suffix=".pdf")


def direct_child_staging_slugs(namespace_slug: str, keys: Iterable[str]) -> tuple[str, ...]:
    """Return sorted direct-child staged PDF stems.

    Args:
        namespace_slug: Owned namespace slug.
        keys: Object keys from storage listing.

    Returns:
        Sorted tuple of direct-child ``_staging/*.pdf`` stems.
    """
    return _direct_child_stems(namespace_slug, keys, folder="_staging", suffix=".pdf")


def reconcile_namespace(
    namespace_slug: str,
    *,
    card_keys: Iterable[str],
    content_keys: Iterable[str],
    content_generations: Mapping[str, int],
    staged_keys: Iterable[str] = (),
    staged_metadata: Mapping[str, tuple[int, int]] | None = None,
) -> NamespaceReconciliation:
    """Build a pure namespace reconciliation from listed object keys.

    Generation/size maps are keyed by full object key and default to ``0`` when
    absent (callers normally populate them from storage metadata). Ignores
    ``/`` markers, nested subpaths, ``_namespace.json``, and other folders.

    Args:
        namespace_slug: Owned namespace slug.
        card_keys: All listed keys (filtered to direct ``cards/*.html``).
        content_keys: All listed keys (filtered to direct ``content/*.pdf``).
        content_generations: Map of content object key to generation.
        staged_keys: All listed keys (filtered to direct ``_staging/*.pdf``).
        staged_metadata: Optional map of staged object key to (generation, size).

    Returns:
        ``NamespaceReconciliation`` with sorted entries and collision flags.
    """
    user = validate_user(namespace_slug)
    cards_slugs = direct_child_card_slugs(user, card_keys)
    content_slugs = direct_child_content_slugs(user, content_keys)
    card_set = set(cards_slugs)
    content_set = set(content_slugs)

    cards: list[CardEntry] = []
    for slug in cards_slugs:
        key = f"{user}/content/{slug}.pdf"
        has_pdf = slug in content_set
        generation = content_generations.get(key, 0) if has_pdf else None
        cards.append(CardEntry(card_slug=slug, has_pdf=has_pdf, pdf_generation=generation))

    dangling = tuple(
        DanglingPdfEntry(
            card_slug=slug,
            pdf_generation=content_generations.get(f"{user}/content/{slug}.pdf", 0),
        )
        for slug in content_slugs
        if slug not in card_set
    )

    metadata = staged_metadata or {}
    staged: list[StagedPdfEntry] = []
    for slug in direct_child_staging_slugs(user, staged_keys):
        key = f"{user}/_staging/{slug}.pdf"
        generation, size_bytes = metadata.get(key, (0, 0))
        if slug in card_set:
            collision: CollisionKind | None = "card_exists"
        elif slug in content_set:
            collision = "dangling_pdf"
        else:
            collision = None
        staged.append(
            StagedPdfEntry(
                card_slug=slug,
                generation=generation,
                size_bytes=size_bytes,
                collision=collision,
            )
        )

    incomplete = tuple(entry.card_slug for entry in cards if not entry.has_pdf)
    return NamespaceReconciliation(
        cards=tuple(cards),
        dangling_pdfs=dangling,
        incomplete_cards=incomplete,
        staged_pdfs=tuple(staged),
    )


def listing_card_url(
    base_url: str,
    namespace_slug: str,
    card_slug: str,
    *,
    pdf: bool,
) -> str:
    """Build a public card/PDF URL safe for legacy non-strict listing stems.

    Uses percent-encoding so legacy stems with spaces or symbols never crash
    listings, while strict slugs produce unchanged URLs.

    Args:
        base_url: Public origin.
        namespace_slug: Owned namespace slug.
        card_slug: Direct-child card stem from a listing.
        pdf: Whether to target ``content/<slug>.pdf`` instead of card HTML.

    Returns:
        Percent-safe public URL.

    Raises:
        CardValidationError: If base URL/namespace is invalid or slug contains
            separators/traversal/NUL.
    """
    user = validate_user(namespace_slug)
    if not isinstance(base_url, str):
        raise CardValidationError("invalid_base_url", "base_url must be a string")
    normalized = base_url.rstrip("/")
    if not normalized.startswith(("http://", "https://")):
        raise CardValidationError(
            "invalid_base_url", "base_url must start with http:// or https://"
        )
    if (
        not isinstance(card_slug, str)
        or not card_slug
        or "/" in card_slug
        or "\\" in card_slug
        or ".." in card_slug
        or "\x00" in card_slug
        or "?" in card_slug
        or "#" in card_slug
    ):
        raise CardValidationError("invalid_slug", "invalid card stem in listing")
    encoded = quote(card_slug, safe="A-Za-z0-9._-")
    folder = "content" if pdf else "cards"
    suffix = ".pdf" if pdf else ".html"
    return f"{normalized}/{user}/{folder}/{encoded}{suffix}"


def sanitize_staging_slug_from_filename(filename: str) -> str:
    """Derive an editable initial card slug from a selected PDF basename.

    Strips directories and a trailing ``.pdf``, lowercases, replaces invalid
    characters with hyphens, collapses/strips hyphens, and limits length.

    Args:
        filename: Browser-selected filename.

    Returns:
        Sanitized slug suggestion (possibly empty).
    """
    if not filename:
        return ""
    base = filename.replace("\\", "/").split("/")[-1]
    lower = base.lower()
    if lower.endswith(".pdf"):
        lower = lower[:-4]
    chars = [
        char if (char.isascii() and (char.isalnum() or char == "-")) else "-" for char in lower
    ]
    slug = "".join(chars)
    while "--" in slug:
        slug = slug.replace("--", "-")
    slug = slug.strip("-")[:64].rstrip("-")
    return slug
