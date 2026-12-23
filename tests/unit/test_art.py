"""Unit tests for pure card-art validation, references, and orphan guards."""

from __future__ import annotations

import pytest

from ograph.domain.art import (
    ArtReferencedError,
    build_art_references,
    decode_card_html,
    direct_child_art_filenames,
    direct_child_card_slugs,
    ensure_art_deletable,
    extract_art_references,
    validate_art_delete_filename,
    validate_art_upload,
)
from ograph.domain.cards import CardValidationError, sniff_raster

GENERATED_CARD = """<!doctype html>
<html><head>
<meta property="og:image" content="https://ograph.blog/alice/card_art/pic.png" />
<meta name="twitter:image" content="https://ograph.blog/alice/card_art/twitter.webp" />
</head></html>"""

LEGACY_CARD = """<html><head>
<meta name="og:image" content="https://ograph.blog/alice/card_art/abstract-scene-2.jpg" />
</head><body>legacy</body></html>"""


def test_extract_art_references_handles_legacy_and_url_forms() -> None:
    html = """
    <html><head>
      <META PROPERTY="OG:IMAGE" CONTENT="https://OGRAPH.BLOG/alice/card_art/pic.png?x=1#frag" />
      <meta name="twitter:image" content="//ograph.blog/alice/card_art/alt.jpeg" />
      <meta property="twitter:image:src" content="/alice/card_art/rel.webp" />
      <meta property="og:image" content="https://evil.example/alice/card_art/other.png" />
      <meta property="og:image" content="http://ograph.blog/alice/card_art/http.png" />
      <meta property="og:image" content="https://ograph.blog/bob/card_art/bob.png" />
      <meta property="og:image" content="https://ograph.blog/alice/card_art/nested/pic.png" />
      <meta property="og:image" content="https://ograph.blog/alice/card_art/../evil.png" />
      <meta property="og:image" content="https://ograph.blog/alice/card_art/a%2Fb.png" />
      <meta property="og:image" content="https://ograph.blog/alice/card_art/back\\\\slash.png" />
      <meta property="og:image" content="https://ograph.blog/alice/card_art/pic.png" />
    </head></html>
    """
    assert extract_art_references(html, "alice") == (
        "alt.jpeg",
        "http.png",
        "pic.png",
        "rel.webp",
    )


def test_extract_art_references_accepts_minimal_legacy_metadata() -> None:
    assert extract_art_references(LEGACY_CARD, "alice") == ("abstract-scene-2.jpg",)
    assert extract_art_references(GENERATED_CARD, "alice") == ("pic.png", "twitter.webp")
    assert extract_art_references("<html><head></head></html>", "alice") == ()
    assert extract_art_references("<html><meta property='og:image'", "alice") == ()


def test_extract_art_references_decodes_legacy_percent_encoded_filenames() -> None:
    html = """
    <meta property="og:image"
      content="https://ograph.blog/alice/card_art/my%20photo.png?cache=1" />
    <meta property="og:image"
      content="http://ograph.blog/alice/card_art/legacy-http.png" />
    """
    assert extract_art_references(html, "alice") == (
        "legacy-http.png",
        "my photo.png",
    )
    references = build_art_references(
        "alice",
        ["my photo.png", "legacy-http.png", "orphan.png"],
        {"card-a": html},
    )
    assert references == {
        "legacy-http.png": ("card-a",),
        "my photo.png": ("card-a",),
        "orphan.png": (),
    }


def test_extract_art_references_rejects_post_decode_traversal_and_malformed_urls() -> None:
    html = """
    <meta property="og:image" content="https://ograph.blog/alice/card_art/%2e%2e" />
    <meta property="og:image" content="https://ograph.blog/alice/card_art/%2e%2e%20evil.png" />
    <meta property="og:image" content="https://ograph.blog/alice/card_art/%2e%2e%2fsecret.png" />
    <meta property="og:image" content="https://[broken" />
    <meta property="og:image" content="https://ograph.blog/alice/card_art/valid.png" />
    """
    assert extract_art_references(html, "alice") == ("valid.png",)
    assert (
        extract_art_references('<meta property="og:image" content="https://[broken" />', "alice")
        == ()
    )


def test_extract_art_references_rejects_invalid_namespace() -> None:
    with pytest.raises(CardValidationError):
        extract_art_references(GENERATED_CARD, "Bad/Namespace")


def test_build_art_references_maps_orphans_and_ignores_unknowns() -> None:
    cards = {
        "card-b": GENERATED_CARD.encode(),
        "card-a": LEGACY_CARD.encode(),
        "card-c": (
            b'<meta property="og:image" content="https://ograph.blog/alice/card_art/pic.png">'
        ),
        "legacy-incomplete": (
            b'<meta property="og:image" content="https://ograph.blog/alice/card_art/'
            b'abstract-scene-2.jpg">'
        ),
    }
    references = build_art_references(
        "alice",
        ["pic.png", "twitter.webp", "abstract-scene-2.jpg", "orphan.png"],
        cards,
    )
    assert references == {
        "abstract-scene-2.jpg": ("card-a", "legacy-incomplete"),
        "orphan.png": (),
        "pic.png": ("card-b", "card-c"),
        "twitter.webp": ("card-b",),
    }


def test_build_art_references_ignores_unknown_art_filenames() -> None:
    cards = {
        "card": b'<meta property="og:image" content="https://ograph.blog/alice/card_art/missing.png">'
    }
    assert build_art_references("alice", ["existing.png"], cards) == {"existing.png": ()}


def test_decode_card_html_replaces_invalid_utf8() -> None:
    assert decode_card_html(b"<p>ok \xff</p>") == "<p>ok \ufffd</p>"
    assert decode_card_html("already text") == "already text"


def test_ensure_art_deletable_rejects_referenced_and_allows_orphan() -> None:
    ensure_art_deletable("orphan.png", {"orphan.png": ()})
    with pytest.raises(ArtReferencedError) as excinfo:
        ensure_art_deletable(
            "pic.png",
            {"pic.png": ("b-card", "a-card", "a-card")},
        )
    assert excinfo.value.referenced_by == ("a-card", "b-card")
    assert "Delete those cards first." in str(excinfo.value)


def test_sniff_raster_accepts_legacy_dimensions_without_upload_policy(
    png_factory,
    webp_factory,
) -> None:
    huge_png = png_factory(100, 100, padding=6 * 1024 * 1024)
    info = sniff_raster(huge_png)
    assert info is not None
    assert (info.format, info.width, info.height) == ("PNG", 100, 100)
    info_webp = sniff_raster(webp_factory(1600, 900, kind="VP8L"))
    assert info_webp is not None and (info_webp.width, info_webp.height) == (1600, 900)
    assert sniff_raster(b"<svg></svg>") is None
    assert sniff_raster(b"not-an-image") is None


def test_validate_art_upload_mime_and_raster_policy(png_factory, jpeg_factory) -> None:
    png = png_factory()
    info = validate_art_upload(png, "pic.png", "image/png; charset=binary")
    assert info.format == "PNG"
    assert validate_art_upload(png, "pic.png", "").format == "PNG"
    assert validate_art_upload(png, "pic.png", "application/octet-stream").format == "PNG"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(png, "pic.png", "image/svg+xml")
    assert excinfo.value.code == "svg_not_supported"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(png, "pic.png", "text/plain")
    assert excinfo.value.code == "unsupported_mime"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(png, "pic.png", "image/jpeg")
    assert excinfo.value.code == "mime_mismatch"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(png, "pic.jpg", "image/jpeg")
    assert excinfo.value.code == "extension_mismatch"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(
            b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "pic.png", "image/png"
        )
    assert excinfo.value.code == "svg_not_supported"

    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(jpeg_factory(), "pic.jpg", "image/png")
    assert excinfo.value.code == "mime_mismatch"


def test_validate_art_upload_preserves_image_too_large_code(png_factory) -> None:
    with pytest.raises(CardValidationError) as excinfo:
        validate_art_upload(png_factory(padding=5 * 1024 * 1024), "big.png", "image/png")
    assert excinfo.value.code == "image_too_large"


def test_delete_filename_allows_legacy_names_but_rejects_unsafe() -> None:
    assert validate_art_delete_filename("alice", "legacy.svg") == "legacy.svg"
    assert validate_art_delete_filename("alice", "old file.png") == "old file.png"
    for bad in (
        ".",
        "",
        "../evil.png",
        "dir/pic.png",
        "dir\\pic.png",
        "pic?x.png",
        "pic#frag.png",
        "pic\x00.png",
        "_namespace.json",
    ):
        with pytest.raises(CardValidationError):
            validate_art_delete_filename("alice", bad)
    with pytest.raises(CardValidationError):
        validate_art_delete_filename("Bad/User", "pic.png")


def test_direct_child_key_filters_ignore_markers_nested_and_nonmatching_stems() -> None:
    card_keys = [
        "alice/cards/smoke-test.html",
        "alice/cards/Legacy Card!.html",
        "alice/cards/",
        "alice/cards/nested/card.html",
        "alice/cards/note.txt",
        "alice/cards/abstract-scene-2.html",
        "bob/cards/other.html",
    ]
    assert direct_child_card_slugs("alice", card_keys) == (
        "Legacy Card!",
        "abstract-scene-2",
        "smoke-test",
    )
    art_keys = [
        "alice/card_art/pic.png",
        "alice/card_art/legacy.svg",
        "alice/card_art/",
        "alice/card_art/nested/art.png",
        "alice/card_art/space name.png",
        "alice/_staging/smoke-test.pdf",
        "alice/_namespace.json",
    ]
    assert direct_child_art_filenames("alice", art_keys) == (
        "legacy.svg",
        "pic.png",
        "space name.png",
    )
