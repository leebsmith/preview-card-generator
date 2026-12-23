"""Pure reusable card-art rules: upload validation, references, and orphan guards.

This module owns MIME/magic-byte upload policy, legacy-compatible ``og:image``
reference extraction, orphan calculation, and delete-specific filename rules.
It performs no I/O and uses only the standard library and pure card rules.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit

from ograph.domain.cards import (
    RASTER_CONTENT_TYPES,
    CardValidationError,
    RasterInfo,
    validate_raster,
    validate_user,
)

ART_IMAGE_META_KEYS = frozenset({"og:image", "twitter:image", "twitter:image:src"})
ALLOWED_RASTER_MIMES = frozenset(RASTER_CONTENT_TYPES.values())
OCTET_STREAM_MIME = "application/octet-stream"


class ArtReferencedError(ValueError):
    """Raised when deleting art still referenced by one or more owned cards."""

    def __init__(self, filename: str, referenced_by: tuple[str, ...]) -> None:
        """Initialize the referenced-art error.

        Args:
            filename: Art filename that cannot be deleted.
            referenced_by: Sorted card slugs referencing the art.
        """
        self.filename = filename
        self.referenced_by = referenced_by
        joined = ", ".join(referenced_by)
        message = f"Art is referenced by card(s): {joined}. Delete those cards first."
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ArtReferenceSummary:
    """Reference and orphan state for one owned art object.

    Attributes:
        filename: Art filename within ``card_art/``.
        referenced_by: Sorted unique card slugs referencing the art.
    """

    filename: str
    referenced_by: tuple[str, ...]

    @property
    def is_orphan(self) -> bool:
        """Return whether no owned card references this art file."""
        return not self.referenced_by


class _MetaImageParser(HTMLParser):
    """Collect image meta tag content values case-insensitively."""

    def __init__(self) -> None:
        """Initialize an empty parser."""
        super().__init__(convert_charrefs=True)
        self.values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Capture meta tags with supported image property/name keys.

        Args:
            tag: Lowercased HTML tag name from ``HTMLParser``.
            attrs: Tag attribute pairs.
        """
        if tag != "meta":
            return
        values = {key.lower(): (value or "") for key, value in attrs}
        key = (values.get("property") or values.get("name") or "").strip().lower()
        if key in ART_IMAGE_META_KEYS:
            content = values.get("content", "").strip()
            if content:
                self.values.append(content)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle self-closing meta tags the same as start tags.

        Args:
            tag: Lowercased HTML tag name.
            attrs: Tag attribute pairs.
        """
        self.handle_starttag(tag, attrs)


def decode_card_html(data: bytes | str) -> str:
    """Decode legacy card HTML bytes safely with replacement characters.

    Args:
        data: Raw bytes or text from a card HTML object.

    Returns:
        Decoded HTML string (invalid bytes replaced, never raising).
    """
    if isinstance(data, str):
        return data
    return bytes(data).decode("utf-8", errors="replace")


def _extract_same_namespace_art_filename(raw_url: str, namespace_slug: str) -> str | None:
    """Extract a flat same-namespace card-art filename from one meta URL.

    Accepts absolute ``http(s)://ograph.blog/...`` URLs, protocol-relative
    ``//ograph.blog/...`` URLs, and root-relative
    ``/<namespace_slug>/card_art/<file>`` paths. Query and fragment are stripped
    via URL parsing. Rejects other/styled schemes, wrong hosts, backslashes,
    traversal segments, encoded slashes, nested subpaths, and case-mismatched
    namespace or directory segments. Percent-encoded legacy filenames are
    decoded after rejecting encoded separators and re-checked for traversal.

    Args:
        raw_url: Raw meta tag content value.
        namespace_slug: Validated owned namespace slug.

    Returns:
        Filename string when the URL targets flat owned card art, else ``None``.
    """
    candidate = raw_url.strip()
    if not candidate or "\\" in candidate:
        return None
    lowered = candidate.lower()
    if "%2f" in lowered or "%5c" in lowered:
        return None
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    if parts.scheme:
        if parts.scheme.lower() not in {"http", "https"}:
            return None
        if parts.netloc.lower() != "ograph.blog":
            return None
    elif parts.netloc:
        if parts.netloc.lower() != "ograph.blog":
            return None
    elif not parts.path.startswith("/"):
        return None
    path = parts.path
    if "\\" in path:
        return None
    segments = path.split("/")
    if len(segments) != 4 or segments[0] != "":
        return None
    if segments[1] != namespace_slug or segments[2] != "card_art":
        return None
    filename = unquote(segments[3])
    if (
        not filename
        or filename in {".", ".."}
        or ".." in filename
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
    ):
        return None
    return filename


def extract_art_references(html_text: str, namespace_slug: str) -> tuple[str, ...]:
    """Extract owned card-art filenames referenced by card HTML metadata.

    Scans ``og:image``, ``twitter:image``, and ``twitter:image:src`` meta tags
    case-insensitively (``property`` or ``name`` attributes), including legacy
    cards without custom metadata. Filenames are matched exactly
    case-sensitively and deduplicated.

    Args:
        html_text: Card HTML text.
        namespace_slug: Owned namespace slug.

    Returns:
        Sorted unique referenced filenames in the owned namespace's flat
        ``card_art/`` directory.

    Raises:
        CardValidationError: If the namespace slug is invalid.
    """
    user = validate_user(namespace_slug)
    parser = _MetaImageParser()
    parser.feed(html_text)
    parser.close()
    filenames: set[str] = set()
    for value in parser.values:
        filename = _extract_same_namespace_art_filename(value, user)
        if filename is not None:
            filenames.add(filename)
    return tuple(sorted(filenames))


def build_art_references(
    namespace_slug: str,
    art_filenames: Iterable[str],
    card_html_by_slug: Mapping[str, bytes | str],
) -> dict[str, tuple[str, ...]]:
    """Compute referencing card slugs for every owned art filename.

    Unknown art filenames referenced by cards are ignored. References from
    incomplete/legacy cards count normally; duplicate card slugs per art file
    are deduplicated.

    Args:
        namespace_slug: Owned namespace slug.
        art_filenames: Existing owned art filenames to include in the result.
        card_html_by_slug: Mapping of direct-child card slug to HTML text/bytes.

    Returns:
        Dictionary mapping each supplied art filename to its sorted referencing
        card slugs.
    """
    references: dict[str, set[str]] = {filename: set() for filename in art_filenames}
    for card_slug, html_data in card_html_by_slug.items():
        html_text = decode_card_html(html_data)
        for filename in extract_art_references(html_text, namespace_slug):
            if filename in references:
                references[filename].add(card_slug)
    return {
        filename: tuple(sorted(card_slugs)) for filename, card_slugs in sorted(references.items())
    }


def ensure_art_deletable(
    filename: str,
    references: Mapping[str, Sequence[str]],
) -> None:
    """Reject deletion when any owned card references the art file.

    Args:
        filename: Art filename to check.
        references: Reference map from ``build_art_references``.

    Raises:
        ArtReferencedError: If one or more card slugs reference ``filename``.
    """
    referencing = tuple(sorted(set(references.get(filename, ()))))
    if referencing:
        raise ArtReferencedError(filename, referencing)


def validate_art_upload(
    data: bytes,
    filename: str,
    declared_content_type: str | None,
) -> RasterInfo:
    """Validate an uploaded raster with declared MIME + magic/extension policy.

    Declared content type is lowercased and stripped of parameters. SVG and
    non-raster declared MIMEs are rejected; empty or ``application/octet-stream``
    is allowed when magic bytes, extension, dimensions, aspect, and size pass.
    A declared raster MIME must match the sniffed format's canonical MIME.

    Args:
        data: Uploaded file bytes.
        filename: Target art filename.
        declared_content_type: Declared multipart Content-Type value, if any.

    Returns:
        Validated ``RasterInfo`` from ``validate_raster``.

    Raises:
        CardValidationError: For invalid filename/MIME/raster/size rules.
    """
    normalized = (declared_content_type or "").split(";", 1)[0].strip().lower()
    if normalized == "image/svg+xml" or normalized.startswith("image/svg"):
        raise CardValidationError("svg_not_supported", "SVG preview images are not supported")
    if normalized and normalized not in ALLOWED_RASTER_MIMES and normalized != OCTET_STREAM_MIME:
        raise CardValidationError(
            "unsupported_mime",
            "declared content type must be image/png, image/jpeg, or image/webp",
        )
    info = validate_raster(data, filename)
    if normalized and normalized != OCTET_STREAM_MIME and normalized != info.content_type:
        raise CardValidationError(
            "mime_mismatch",
            f"declared content type {normalized} does not match sniffed {info.content_type}",
        )
    return info


def validate_art_delete_filename(namespace_slug: str, filename: str) -> str:
    """Validate a single-segment art filename for deletion.

    Allows legacy filenames that would not pass upload rules (for example
    legacy SVG or mislabeled files) while forbidding path separators,
    traversal, query/fragment markers, NUL, and the reserved namespace marker.
    Always stays strictly under ``<namespace_slug>/card_art/``.

    Args:
        namespace_slug: Validated owned namespace slug.
        filename: Candidate filename from a delete request.

    Returns:
        The validated filename unchanged.

    Raises:
        CardValidationError: If the namespace or filename is unsafe.
    """
    validate_user(namespace_slug)
    if not isinstance(filename, str) or not filename:
        raise CardValidationError("invalid_filename", "art filename is required")
    if (
        "/" in filename
        or "\\" in filename
        or ".." in filename
        or "\x00" in filename
        or "?" in filename
        or "#" in filename
    ):
        raise CardValidationError(
            "invalid_filename",
            "art filename must be a single segment without traversal or query characters",
        )
    if filename in {".", "_namespace.json"}:
        raise CardValidationError("invalid_filename", "art filename uses a reserved name")
    return filename


def art_public_url(base_url: str, namespace_slug: str, filename: str) -> str:
    """Build a public art URL for upload, legacy listing, and delete responses.

    Uses the delete-safe single-segment filename validator so legacy objects
    (for example legacy SVG filenames) remain addressable, and percent-encodes
    legacy non-URL-safe filename characters.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.
        namespace_slug: Owned namespace slug.
        filename: Flat art filename.

    Returns:
        Public art URL.

    Raises:
        CardValidationError: If the base URL, namespace, or filename is unsafe.
    """
    user = validate_user(namespace_slug)
    safe_filename = validate_art_delete_filename(user, filename)
    if not isinstance(base_url, str):
        raise CardValidationError("invalid_base_url", "base_url must be a string")
    normalized = base_url.rstrip("/")
    if not normalized.startswith(("http://", "https://")):
        raise CardValidationError(
            "invalid_base_url", "base_url must start with http:// or https://"
        )
    encoded = quote(safe_filename, safe="A-Za-z0-9._-")
    return f"{normalized}/{user}/card_art/{encoded}"


def direct_child_card_slugs(namespace_slug: str, keys: Iterable[str]) -> tuple[str, ...]:
    """Return direct-child card HTML stems from storage keys.

    Ignores ``/``-suffixed folder markers, nested subpaths, non-HTML keys, and
    keys outside ``<namespace_slug>/cards/``. Includes all direct-child HTML
    stems even when a legacy stem does not match strict new-card slug rules.

    Args:
        namespace_slug: Owned namespace slug.
        keys: Object keys returned by storage listing.

    Returns:
        Sorted tuple of card slugs (direct-child ``*.html`` stems).
    """
    user = validate_user(namespace_slug)
    prefix = f"{user}/cards/"
    slugs: set[str] = set()
    for key in keys:
        if not key.startswith(prefix) or key.endswith("/"):
            continue
        remainder = key[len(prefix) :]
        if "/" in remainder or not remainder.endswith(".html"):
            continue
        slug = remainder[: -len(".html")]
        if slug:
            slugs.add(slug)
    return tuple(sorted(slugs))


def direct_child_art_filenames(namespace_slug: str, keys: Iterable[str]) -> tuple[str, ...]:
    """Return direct-child art filenames from storage keys.

    Ignores ``/``-suffixed folder markers and nested subpaths. Keeps legacy
    filenames/extensions so existing objects remain listable.

    Args:
        namespace_slug: Owned namespace slug.
        keys: Object keys returned by storage listing.

    Returns:
        Sorted tuple of direct-child art filenames.
    """
    user = validate_user(namespace_slug)
    prefix = f"{user}/card_art/"
    filenames: set[str] = set()
    for key in keys:
        if not key.startswith(prefix) or key.endswith("/"):
            continue
        remainder = key[len(prefix) :]
        if "/" in remainder or not remainder:
            continue
        filenames.add(remainder)
    return tuple(sorted(filenames))
