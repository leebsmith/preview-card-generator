"""Pure card domain rules: paths, validation, and HTML rendering.

This module owns the public URL and bucket-key layout for cards, the
previewer-compatible raster and PDF validation rules, and deterministic card
HTML generation. It performs no I/O and imports only the standard library.

Raster acceptance mirrors the external previewer's ``summary_large_image``
pass window copied from ``~/Development/preview-card-previewer/proxy/validator.py``:
PNG/JPEG/WEBP only (SVG rejected), dimensions at least 600x315, aspect ratio
between 1.80 and 2.05, and size at most 5 MiB. 1200x630 is the documented
target, not a hard requirement.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Literal

SLUG_PATTERN = re.compile(r"^[a-z0-9-]+$")
SAFE_FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

SUPPORTED_RASTER_EXTENSIONS: dict[str, str] = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
}
RASTER_CONTENT_TYPES: dict[str, str] = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}
# Verbatim previewer thresholds (proxy/validator.py and docs/image-requirements.md):
# summary_large_image fails below 300x157, warns below 600x315, and passes
# aspect ratios 1.80-2.05; images warn above 5 MiB and fail above 10 MiB.
PREVIEWER_FAIL_IMAGE_MIN_WIDTH = 300
PREVIEWER_FAIL_IMAGE_MIN_HEIGHT = 157
PREVIEWER_WARN_IMAGE_MIN_WIDTH = 600
PREVIEWER_WARN_IMAGE_MIN_HEIGHT = 315
PREVIEWER_SUMMARY_LARGE_RATIO_MIN = 1.80
PREVIEWER_SUMMARY_LARGE_RATIO_MAX = 2.05
PREVIEWER_WARN_IMAGE_BYTES = 5 * 1024 * 1024
PREVIEWER_FAIL_IMAGE_BYTES = 10 * 1024 * 1024
MAX_RASTER_BYTES = PREVIEWER_WARN_IMAGE_BYTES
MAX_PDF_BYTES = 20 * 1024 * 1024
SUMMARY_LARGE_IMAGE_MIN_WIDTH = PREVIEWER_WARN_IMAGE_MIN_WIDTH
SUMMARY_LARGE_IMAGE_MIN_HEIGHT = PREVIEWER_WARN_IMAGE_MIN_HEIGHT
SUMMARY_LARGE_IMAGE_RATIO_MIN = PREVIEWER_SUMMARY_LARGE_RATIO_MIN
SUMMARY_LARGE_IMAGE_RATIO_MAX = PREVIEWER_SUMMARY_LARGE_RATIO_MAX
TARGET_IMAGE_WIDTH = 1200
TARGET_IMAGE_HEIGHT = 630
MAX_DESCRIPTION_CHARS = 200
RESERVED_NAMES = frozenset({"_namespace.json"})

HTML_CONTENT_TYPE = "text/html; charset=utf-8"
PDF_CONTENT_TYPE = "application/pdf"
# Cloudflare Cache Rule owns the 1-day Edge TTL on published paths, so GCS
# objects use private, max-age=0 to prevent Google's shared cache from serving
# deleted objects; CloudflareHttpPurger remains the single purge authority.
TARGET_CACHE_CONTROL = "private, max-age=0"

ImageFormat = Literal["PNG", "JPEG", "WEBP"]
_JPEG_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


class CardValidationError(ValueError):
    """Raised when a card path, filename, metadata field, or payload is invalid."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize the validation error.

        Args:
            code: Stable machine-readable error code for the API envelope.
            message: Human-readable explanation of the validation failure.
        """
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RasterInfo:
    """Validated raster image properties used for card rendering.

    Attributes:
        format: Sniffed raster format (``PNG``, ``JPEG``, or ``WEBP``).
        width: Actual pixel width parsed from the image bytes.
        height: Actual pixel height parsed from the image bytes.
        size_bytes: Byte length of the uploaded image.
    """

    format: ImageFormat
    width: int
    height: int
    size_bytes: int

    @property
    def aspect_ratio(self) -> float:
        """Return the image width divided by its height."""
        return self.width / self.height

    @property
    def content_type(self) -> str:
        """Return the canonical MIME type for the sniffed format."""
        return RASTER_CONTENT_TYPES[self.format]


@dataclass(frozen=True)
class PdfInfo:
    """Validated PDF payload properties.

    Attributes:
        size_bytes: Byte length of the PDF payload.
    """

    size_bytes: int


@dataclass(frozen=True)
class CardDraft:
    """User-supplied metadata for a new card.

    Attributes:
        slug: Card slug, also the HTML/PDF stem under the user namespace.
        title: Card title used for ``<title>`` and ``og:title``.
        description: Short description (at most 200 characters).
        image_alt: Alt text for the preview image.
        art_filename: Filename of a pre-existing owned ``card_art`` object.
    """

    slug: str
    title: str
    description: str
    image_alt: str
    art_filename: str


def _validate_namespace_token(value: str, *, field: str) -> str:
    """Validate a user namespace slug or card slug.

    Args:
        value: Candidate slug string.
        field: Field name used in error messages.

    Returns:
        The validated slug unchanged.

    Raises:
        CardValidationError: If the value is not a non-empty ``[a-z0-9-]+`` string.
    """
    if not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value):
        raise CardValidationError(
            f"invalid_{field}",
            f"{field} must match ^[a-z0-9-]+$",
        )
    return value


def validate_user(user: str) -> str:
    """Validate a public user namespace slug.

    Args:
        user: User namespace slug.

    Returns:
        The validated namespace slug.

    Raises:
        CardValidationError: If the namespace does not match ``^[a-z0-9-]+$``.
    """
    return _validate_namespace_token(user, field="user")


def validate_slug(slug: str) -> str:
    """Validate a card slug.

    Args:
        slug: Card slug used as the paired HTML/PDF stem.

    Returns:
        The validated card slug.

    Raises:
        CardValidationError: If the slug does not match ``^[a-z0-9-]+$``.
    """
    return _validate_namespace_token(slug, field="slug")


def validate_art_filename(filename: str) -> str:
    """Validate a card-art filename and its supported extension.

    Rejects path separators, traversal segments, reserved names, and extensions
    outside ``.png``/``.jpg``/``.jpeg``/``.webp``.

    Args:
        filename: Flat filename within ``card_art/``.

    Returns:
        The validated filename unchanged.

    Raises:
        CardValidationError: If the filename is unsafe, reserved, or has an
            unsupported extension.
    """
    if not isinstance(filename, str) or not filename:
        raise CardValidationError("invalid_filename", "art filename is required")
    if (
        "/" in filename
        or "\\" in filename
        or ".." in filename
        or "?" in filename
        or "#" in filename
        or "\x00" in filename
    ):
        raise CardValidationError(
            "invalid_filename",
            "art filename must not contain path separators, traversal, or query characters",
        )
    if filename in RESERVED_NAMES or filename.startswith("_"):
        raise CardValidationError("invalid_filename", "art filename uses a reserved name")
    if not SAFE_FILENAME_PATTERN.fullmatch(filename):
        raise CardValidationError(
            "invalid_filename",
            "art filename must match ^[A-Za-z0-9][A-Za-z0-9._-]*$",
        )
    lower = filename.lower()
    if not any(lower.endswith(suffix) for suffix in SUPPORTED_RASTER_EXTENSIONS):
        raise CardValidationError(
            "unsupported_image_extension",
            "art filename must end with .png, .jpg, .jpeg, or .webp",
        )
    return filename


def card_html_key(user: str, slug: str) -> str:
    """Return the bucket key for a card's HTML object.

    Args:
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Bucket key ``<user>/cards/<slug>.html``.
    """
    return f"{validate_user(user)}/cards/{validate_slug(slug)}.html"


def card_pdf_key(user: str, slug: str) -> str:
    """Return the bucket key for a card's published PDF object.

    Args:
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Bucket key ``<user>/content/<slug>.pdf``.
    """
    return f"{validate_user(user)}/content/{validate_slug(slug)}.pdf"


def art_key(user: str, filename: str) -> str:
    """Return the bucket key for an owned card-art object.

    Args:
        user: Validated user namespace slug.
        filename: Validated flat art filename.

    Returns:
        Bucket key ``<user>/card_art/<filename>``.
    """
    return f"{validate_user(user)}/card_art/{validate_art_filename(filename)}"


def staging_pdf_key(user: str, slug: str) -> str:
    """Return the M1 staged-PDF bucket key derived from the card slug.

    Args:
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Bucket key ``<user>/_staging/<slug>.pdf``.
    """
    return f"{validate_user(user)}/_staging/{validate_slug(slug)}.pdf"


def staging_pdf_url(base_url: str, user: str, slug: str) -> str:
    """Build the public URL for a staged PDF object.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Public URL ``<base_url>/<user>/_staging/<slug>.pdf``.
    """
    return (
        f"{_normalize_base_url(base_url)}/{validate_user(user)}/_staging/{validate_slug(slug)}.pdf"
    )


def _normalize_base_url(base_url: str) -> str:
    """Normalize the public base URL used for generated links.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.

    Returns:
        The base URL without a trailing slash.

    Raises:
        CardValidationError: If the base URL is empty or not http(s).
    """
    if not isinstance(base_url, str):
        raise CardValidationError("invalid_base_url", "base_url must be a string")
    normalized = base_url.rstrip("/")
    if not normalized.startswith(("http://", "https://")):
        raise CardValidationError(
            "invalid_base_url", "base_url must start with http:// or https://"
        )
    return normalized


def card_html_url(base_url: str, user: str, slug: str) -> str:
    """Build the public card HTML URL.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Public URL ``<base_url>/<user>/cards/<slug>.html``.
    """
    return f"{_normalize_base_url(base_url)}/{validate_user(user)}/cards/{validate_slug(slug)}.html"


def card_pdf_url(base_url: str, user: str, slug: str) -> str:
    """Build the public card PDF URL.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.
        user: Validated user namespace slug.
        slug: Validated card slug.

    Returns:
        Public URL ``<base_url>/<user>/content/<slug>.pdf``.
    """
    return (
        f"{_normalize_base_url(base_url)}/{validate_user(user)}/content/{validate_slug(slug)}.pdf"
    )


def art_url(base_url: str, user: str, filename: str) -> str:
    """Build the public card-art URL.

    Args:
        base_url: Public origin such as ``https://ograph.blog``.
        user: Validated user namespace slug.
        filename: Validated flat art filename.

    Returns:
        Public URL ``<base_url>/<user>/card_art/<filename>``.
    """
    return (
        f"{_normalize_base_url(base_url)}/{validate_user(user)}/"
        f"card_art/{validate_art_filename(filename)}"
    )


def _jpeg_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """Parse JPEG width and height from SOF segments, skipping APP/EXIF blocks.

    Args:
        data: Candidate JPEG bytes beginning with the SOI marker.

    Returns:
        ``(width, height)`` if a start-of-frame segment was parsed, otherwise
        ``(None, None)`` for truncated or malformed headers.
    """
    index = 2
    length = len(data)
    while index < length:
        if data[index] != 0xFF:
            index += 1
            continue
        while index < length and data[index] == 0xFF:
            index += 1
        if index >= length:
            break
        marker = data[index]
        index += 1
        if marker == 0x01 or marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:
            break
        if index + 2 > length:
            break
        segment_length = int.from_bytes(data[index : index + 2], "big")
        if segment_length < 2:
            break
        if marker in _JPEG_SOF_MARKERS:
            if index + 7 > length:
                return None, None
            height = int.from_bytes(data[index + 3 : index + 5], "big")
            width = int.from_bytes(data[index + 5 : index + 7], "big")
            return width, height
        index += segment_length
    return None, None


def _webp_dimensions(data: bytes) -> tuple[int | None, int | None]:
    """Parse WEBP dimensions for VP8, VP8L, and VP8X chunks.

    Args:
        data: Candidate WEBP bytes with a verified RIFF/WEBP container header.

    Returns:
        ``(width, height)`` when the chunk header is complete and valid,
        otherwise ``(None, None)``.
    """
    if len(data) < 16:
        return None, None
    chunk = data[12:16]
    if chunk == b"VP8X":
        if len(data) < 30:
            return None, None
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if chunk == b"VP8 ":
        if len(data) < 30 or data[23:26] != b"\x9d\x01\x2a":
            return None, None
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return width, height
    if chunk == b"VP8L":
        if len(data) < 25 or data[20:21] != b"\x2f":
            return None, None
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    return None, None


def _looks_like_svg(data: bytes) -> bool:
    """Return whether image bytes carry an SVG signature.

    Args:
        data: Candidate image payload.

    Returns:
        True when the payload starts with an SVG root or an XML prolog
        containing an SVG element.
    """
    head = data[:1024].lstrip().lower()
    if head.startswith(b"<svg"):
        return True
    return head.startswith(b"<?xml") and b"<svg" in data[:2048].lower()


def _sniff_raster(data: bytes) -> tuple[ImageFormat, int | None, int | None] | None:
    """Identify raster format and dimensions from magic bytes and headers.

    Args:
        data: Candidate image payload.

    Returns:
        ``(format, width, height)`` for recognized PNG/JPEG/WEBP signatures;
        dimensions may be ``None`` for truncated headers. Returns ``None`` for
        unsupported formats.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(data) < 24:
            return "PNG", None, None
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return "PNG", width, height
    if data.startswith(b"\xff\xd8"):
        width, height = _jpeg_dimensions(data)
        return "JPEG", width, height
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width, height = _webp_dimensions(data)
        return "WEBP", width, height
    return None


def sniff_raster(data: bytes) -> RasterInfo | None:
    """Sniff raster format and dimensions without enforcing upload policy.

    Used for read-only listing of existing objects, including legacy images
    that may violate upload size, minimum-dimension, aspect-ratio, or filename
    rules. SVG and unsupported/truncated headers return ``None``.

    Args:
        data: Candidate image bytes.

    Returns:
        ``RasterInfo`` with sniffed format and dimensions, or ``None`` when the
        bytes are not a recognized PNG/JPEG/WEBP header with valid dimensions.
    """
    if not isinstance(data, (bytes, bytearray)):
        return None
    raw = bytes(data)
    if _looks_like_svg(raw):
        return None
    sniffed = _sniff_raster(raw)
    if sniffed is None:
        return None
    image_format, width, height = sniffed
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return RasterInfo(image_format, width, height, len(raw))


def validate_raster(data: bytes, filename: str) -> RasterInfo:
    """Validate raster art bytes against previewer-compatible card rules.

    Enforces extension-matches-format, the 5 MiB pass cap, PNG/JPEG/WEBP only
    (SVG rejected even when disguised), bounded dimensions, and the
    ``summary_large_image`` aspect-ratio pass window.

    Args:
        data: Raw image bytes.
        filename: Art filename whose extension must match the sniffed format.

    Returns:
        Parsed ``RasterInfo`` for a valid, previewer-passing image.

    Raises:
        CardValidationError: For unsafe filenames, SVG/unsupported/truncated
            images, extension mismatches, oversized files, or images outside
            the previewer pass window.
    """
    validated_name = validate_art_filename(filename)
    if not isinstance(data, (bytes, bytearray)):
        raise CardValidationError("invalid_image", "image payload must be bytes")
    raw = bytes(data)
    if _looks_like_svg(raw):
        raise CardValidationError("svg_not_supported", "SVG preview images are not supported")
    if len(raw) > MAX_RASTER_BYTES:
        raise CardValidationError(
            "image_too_large",
            f"image exceeds the {MAX_RASTER_BYTES} byte pass limit",
        )
    sniffed = _sniff_raster(raw)
    if sniffed is None:
        raise CardValidationError(
            "unsupported_image",
            "only PNG, JPEG, and WEBP raster images are supported",
        )
    image_format, width, height = sniffed
    if width is None or height is None or width <= 0 or height <= 0:
        raise CardValidationError(
            "invalid_image",
            "image header is truncated or missing valid dimensions",
        )
    extension = "." + validated_name.rsplit(".", 1)[-1].lower()
    expected_format = SUPPORTED_RASTER_EXTENSIONS[extension]
    if expected_format != image_format:
        raise CardValidationError(
            "extension_mismatch",
            f"extension {extension} does not match sniffed {image_format} bytes",
        )
    if width < SUMMARY_LARGE_IMAGE_MIN_WIDTH or height < SUMMARY_LARGE_IMAGE_MIN_HEIGHT:
        raise CardValidationError(
            "image_dimensions",
            "image must be at least "
            f"{SUMMARY_LARGE_IMAGE_MIN_WIDTH}x{SUMMARY_LARGE_IMAGE_MIN_HEIGHT} pixels",
        )
    ratio = width / height
    if ratio < SUMMARY_LARGE_IMAGE_RATIO_MIN or ratio > SUMMARY_LARGE_IMAGE_RATIO_MAX:
        raise CardValidationError(
            "image_aspect_ratio",
            f"image aspect ratio {ratio:.2f} must be between "
            f"{SUMMARY_LARGE_IMAGE_RATIO_MIN:.2f} and {SUMMARY_LARGE_IMAGE_RATIO_MAX:.2f}",
        )
    return RasterInfo(image_format, width, height, len(raw))


def validate_pdf(data: bytes, *, max_bytes: int = MAX_PDF_BYTES) -> PdfInfo:
    """Validate that linked content begins with a PDF signature and size cap.

    Args:
        data: Raw PDF payload bytes.
        max_bytes: Maximum accepted PDF byte length (default 20 MiB).

    Returns:
        ``PdfInfo`` describing the validated payload.

    Raises:
        CardValidationError: If the payload is not bytes, empty, lacks
            ``%PDF-`` at the start, or exceeds ``max_bytes``.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise CardValidationError("invalid_pdf", "PDF payload must be bytes")
    raw = bytes(data)
    if not raw.startswith(b"%PDF-"):
        raise CardValidationError("invalid_pdf", "linked content must be a PDF starting with %PDF-")
    if len(raw) > max_bytes:
        raise CardValidationError("pdf_too_large", f"PDF exceeds the {max_bytes} byte limit")
    return PdfInfo(len(raw))


def validate_card_draft(draft: CardDraft) -> None:
    """Validate user-supplied card metadata fields.

    Args:
        draft: Card metadata to validate.

    Raises:
        CardValidationError: If any field is missing, blank, or violates the
            slug/filename/description rules.
    """
    validate_slug(draft.slug)
    validate_art_filename(draft.art_filename)
    if not isinstance(draft.title, str) or not draft.title.strip():
        raise CardValidationError("invalid_title", "title is required")
    if not isinstance(draft.description, str) or not draft.description.strip():
        raise CardValidationError("invalid_description", "description is required")
    if len(draft.description) > MAX_DESCRIPTION_CHARS:
        raise CardValidationError(
            "invalid_description",
            f"description must be at most {MAX_DESCRIPTION_CHARS} characters",
        )
    if not isinstance(draft.image_alt, str) or not draft.image_alt.strip():
        raise CardValidationError("invalid_image_alt", "image_alt is required")


def render_card_html(
    base_url: str,
    user: str,
    draft: CardDraft,
    raster: RasterInfo,
) -> str:
    """Render deterministic OpenGraph/Twitter card HTML.

    Emits implied canonical links (``link rel="canonical"`` and ``og:url``),
    required Open Graph and Twitter metadata matching the external previewer's
    zero-``FAIL``/zero-``WARN`` rules, declared image dimensions from the
    sniffed raster, and a body anchor to the paired PDF URL.

    Args:
        base_url: Public origin used for all generated URLs.
        user: Validated user namespace slug.
        draft: Validated card metadata.
        raster: Validated raster image information for the referenced art.

    Returns:
        Complete HTML document as a string.

    Raises:
        CardValidationError: If the user, draft fields, or base URL are invalid.
    """
    validate_card_draft(draft)
    normalized_base = _normalize_base_url(base_url)
    card_url_value = card_html_url(normalized_base, user, draft.slug)
    pdf_url_value = card_pdf_url(normalized_base, user, draft.slug)
    image_url_value = art_url(normalized_base, user, draft.art_filename)

    title = html.escape(draft.title, quote=True)
    description = html.escape(draft.description, quote=True)
    image_alt = html.escape(draft.image_alt, quote=True)
    escaped_card_url = html.escape(card_url_value, quote=True)
    escaped_pdf_url = html.escape(pdf_url_value, quote=True)
    escaped_image_url = html.escape(image_url_value, quote=True)

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "  <head>\n"
        '    <meta charset="utf-8" />\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        f"    <title>{title}</title>\n"
        f'    <link rel="canonical" href="{escaped_card_url}" />\n'
        f'    <meta property="og:title" content="{title}" />\n'
        '    <meta property="og:type" content="article" />\n'
        f'    <meta property="og:url" content="{escaped_card_url}" />\n'
        f'    <meta property="og:image" content="{escaped_image_url}" />\n'
        f'    <meta property="og:image:width" content="{raster.width}" />\n'
        f'    <meta property="og:image:height" content="{raster.height}" />\n'
        f'    <meta property="og:description" content="{description}" />\n'
        '    <meta name="twitter:card" content="summary_large_image" />\n'
        f'    <meta name="twitter:title" content="{title}" />\n'
        f'    <meta name="twitter:description" content="{description}" />\n'
        f'    <meta name="twitter:image" content="{escaped_image_url}" />\n'
        f'    <meta name="twitter:image:alt" content="{image_alt}" />\n'
        "  </head>\n"
        "  <body>\n"
        "    <main>\n"
        f"      <h1>{title}</h1>\n"
        f"      <p>{description}</p>\n"
        f'      <p><a href="{escaped_pdf_url}">Open the linked PDF</a></p>\n'
        "    </main>\n"
        "  </body>\n"
        "</html>\n"
    )
