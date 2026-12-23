"""Shared offline test fixtures and byte-level image builders."""

from __future__ import annotations

import os

import pytest

from ograph.domain.cards import CardDraft

os.environ.setdefault("SESSION_SECRET", "test-session-secret-0123456789abcdef")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-google-client-id")
os.environ.setdefault("APP_ORIGIN", "http://localhost:8000")
os.environ.setdefault(
    "ALLOWLIST_JSON",
    '[{"namespace_slug":"maxutilitarian","email":"tests@example.com"}]',
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def make_png(width: int = 1200, height: int = 630, *, padding: int = 0) -> bytes:
    """Build minimal PNG header bytes with the requested dimensions.

    Args:
        width: Pixel width encoded in IHDR.
        height: Pixel height encoded in IHDR.
        padding: Extra trailing bytes appended to the header.

    Returns:
        Recognizable PNG bytes whose header declares ``width`` and ``height``.
    """
    data = width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
    return (
        PNG_SIGNATURE + b"\x00\x00\x00\r" + b"IHDR" + data + b"\x00\x00\x00\x00" + b"\x00" * padding
    )


def make_jpeg(
    width: int = 1200,
    height: int = 630,
    *,
    sof_marker: int = 0xC0,
    include_app: bool = True,
) -> bytes:
    """Build minimal JPEG header bytes including optional APP/EXIF segments.

    Args:
        width: Pixel width encoded in the SOF segment.
        height: Pixel height encoded in the SOF segment.
        sof_marker: SOF marker byte (``0xC0`` baseline or ``0xC2`` progressive).
        include_app: Whether to prepend APP1/EXIF and APP0 segments.

    Returns:
        JPEG bytes beginning with SOI and carrying the requested SOF segment.
    """
    parts = [b"\xff\xd8"]
    if include_app:
        app1_payload = b"Exif\x00\x00" + b"\x00" * 6
        parts.append(b"\xff\xe1" + (len(app1_payload) + 2).to_bytes(2, "big") + app1_payload)
        app0_payload = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        parts.append(b"\xff\xe0" + (len(app0_payload) + 2).to_bytes(2, "big") + app0_payload)
    sof_payload = (
        b"\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    )
    parts.append(
        b"\xff" + bytes([sof_marker]) + (len(sof_payload) + 2).to_bytes(2, "big") + sof_payload
    )
    parts.append(b"\xff\xd9")
    return b"".join(parts)


def make_webp(width: int = 1200, height: int = 630, *, kind: str = "VP8X") -> bytes:
    """Build minimal WEBP header bytes for VP8, VP8L, or VP8X chunks.

    Args:
        width: Pixel width.
        height: Pixel height.
        kind: WEBP chunk kind (``VP8X``, ``VP8 `` or ``VP8L``).

    Returns:
        WEBP container bytes carrying the requested dimensions.
    """
    header = b"RIFF" + (0).to_bytes(4, "little") + b"WEBP"
    if kind == "VP8X":
        return (
            header
            + b"VP8X"
            + (10).to_bytes(4, "little")
            + b"\x00" * 4
            + (width - 1).to_bytes(3, "little")
            + (height - 1).to_bytes(3, "little")
        )
    if kind == "VP8 ":
        return (
            header
            + b"VP8 "
            + (10).to_bytes(4, "little")
            + b"\x00" * 3
            + b"\x9d\x01\x2a"
            + (width & 0x3FFF).to_bytes(2, "little")
            + (height & 0x3FFF).to_bytes(2, "little")
        )
    if kind == "VP8L":
        bits = (width - 1) | ((height - 1) << 14)
        return header + b"VP8L" + (5).to_bytes(4, "little") + b"\x2f" + bits.to_bytes(4, "little")
    raise ValueError(f"unsupported WEBP test kind: {kind}")


def make_pdf() -> bytes:
    """Return minimal valid PDF bytes carrying the required signature.

    Returns:
        Small PDF-like byte string beginning with ``%PDF-``.
    """
    return b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


@pytest.fixture
def png_factory():
    """Provide the PNG byte builder fixture.

    Returns:
        Callable building minimal PNG bytes.
    """
    return make_png


@pytest.fixture
def jpeg_factory():
    """Provide the JPEG byte builder fixture.

    Returns:
        Callable building minimal JPEG bytes.
    """
    return make_jpeg


@pytest.fixture
def webp_factory():
    """Provide the WEBP byte builder fixture.

    Returns:
        Callable building minimal WEBP bytes.
    """
    return make_webp


@pytest.fixture
def valid_png() -> bytes:
    """Return valid 1200x630 PNG bytes.

    Returns:
        Minimal PNG bytes.
    """
    return make_png()


@pytest.fixture
def valid_pdf() -> bytes:
    """Return minimal valid PDF bytes.

    Returns:
        PDF-like bytes.
    """
    return make_pdf()


@pytest.fixture
def card_draft() -> CardDraft:
    """Return a valid default card draft for tests.

    Returns:
        CardDraft using the standard smoke-test values.
    """
    return CardDraft(
        slug="smoke-test",
        title="Smoke Test Card",
        description="Short description for testing.",
        image_alt="Smoke test preview image",
        art_filename="smoke-test.png",
    )
