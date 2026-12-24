"""Unit tests for pure card paths, raster/PDF validation, and HTML rendering."""

from __future__ import annotations

import pytest

from ograph.domain.cards import (
    MAX_DESCRIPTION_CHARS,
    MAX_RASTER_BYTES,
    CardDraft,
    CardValidationError,
    RasterInfo,
    art_key,
    art_url,
    card_html_key,
    card_html_url,
    card_pdf_key,
    card_pdf_url,
    render_card_html,
    staging_pdf_key,
    validate_art_filename,
    validate_card_draft,
    validate_pdf,
    validate_raster,
    validate_slug,
    validate_user,
)


def test_paths_and_urls_use_paired_stems_and_validated_user() -> None:
    assert card_html_key("alice", "demo") == "alice/cards/demo.html"
    assert card_pdf_key("alice", "demo") == "alice/content/demo.pdf"
    assert staging_pdf_key("alice", "demo") == "alice/_staging/demo.pdf"
    assert art_key("alice", "pic.png") == "alice/card_art/pic.png"
    assert card_html_url("https://ograph.blog/", "alice", "demo") == (
        "https://ograph.blog/alice/cards/demo.html"
    )
    assert card_pdf_url("https://ograph.blog", "alice", "demo") == (
        "https://ograph.blog/alice/content/demo.pdf"
    )
    assert art_url("https://ograph.blog", "alice", "pic.png") == (
        "https://ograph.blog/alice/card_art/pic.png"
    )


@pytest.mark.parametrize(
    ("validator", "value"),
    [
        (validate_user, "Alice"),
        (validate_user, "alice@example.com"),
        (validate_user, ""),
        (validate_user, "a/b"),
        (validate_user, "_alice"),
        (validate_slug, "Demo"),
        (validate_slug, "bad_slug"),
    ],
)
def test_slug_and_user_validators_reject_unsafe_values(validator, value) -> None:
    with pytest.raises(CardValidationError):
        validator(value)


@pytest.mark.parametrize(
    "filename",
    [
        "../evil.png",
        "dir/pic.png",
        "dir\\pic.png",
        "pic.png?x=1",
        "pic.svg",
        "pic.gif",
        "_namespace.json",
        "_pic.png",
        "",
        "pic",
    ],
)
def test_art_filename_rejects_traversal_reserved_and_unsupported(filename: str) -> None:
    with pytest.raises(CardValidationError):
        validate_art_filename(filename)


@pytest.mark.parametrize("filename", ["a.png", "A-1.jpeg", "pic_2.webp", "x.jpg"])
def test_art_filename_accepts_safe_supported_names(filename: str) -> None:
    assert validate_art_filename(filename) == filename


@pytest.mark.parametrize(
    ("factory_name", "kind", "filename", "expected_format"),
    [
        ("png", None, "pic.png", "PNG"),
        ("jpeg", "SOF0", "pic.jpg", "JPEG"),
        ("jpeg", "SOF2", "pic.jpeg", "JPEG"),
        ("webp", "VP8X", "pic.webp", "WEBP"),
        ("webp", "VP8 ", "pic.webp", "WEBP"),
        ("webp", "VP8L", "pic.webp", "WEBP"),
    ],
)
def test_validate_raster_parses_formats_and_dimensions(
    png_factory,
    jpeg_factory,
    webp_factory,
    factory_name: str,
    kind: str | None,
    filename: str,
    expected_format: str,
) -> None:
    if factory_name == "png":
        data = png_factory(1200, 630)
    elif factory_name == "jpeg":
        data = jpeg_factory(1200, 630, sof_marker=0xC0 if kind == "SOF0" else 0xC2)
    else:
        data = webp_factory(1200, 630, kind=kind)
    info = validate_raster(data, filename)
    assert info.format == expected_format
    assert (info.width, info.height, info.size_bytes) == (1200, 630, len(data))
    assert info.aspect_ratio == pytest.approx(1200 / 630)
    assert info.content_type.startswith("image/")


def test_jpeg_with_app_exif_segments_is_parsed(jpeg_factory) -> None:
    data = jpeg_factory(1200, 630, sof_marker=0xC2, include_app=True)
    assert data[2:4] == b"\xff\xe1"
    info = validate_raster(data, "pic.jpg")
    assert (info.width, info.height) == (1200, 630)


@pytest.mark.parametrize(
    ("size", "filename"),
    [
        ((100, 100), "truncated.png"),
        ((100, 100), "truncated.jpg"),
        ((100, 100), "truncated.webp"),
    ],
)
def test_truncated_headers_are_rejected(size, filename, png_factory, jpeg_factory) -> None:
    del size
    if filename.endswith(".png"):
        data = png_factory()[:16]
    elif filename.endswith(".jpg"):
        data = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    else:
        data = b"RIFF\x00\x00\x00\x00WEBPVP8L\x00\x00"
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(data, filename)
    assert excinfo.value.code == "invalid_image"


@pytest.mark.parametrize(
    "data",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"<?xml version='1.0'?><svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"  <SVG></SVG>",
    ],
)
def test_disguised_svg_is_rejected(data: bytes) -> None:
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(data, "disguised.png")
    assert excinfo.value.code == "svg_not_supported"


def test_extension_mismatch_is_rejected(png_factory, jpeg_factory) -> None:
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(png_factory(), "wrong.jpg")
    assert excinfo.value.code == "extension_mismatch"
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(jpeg_factory(), "wrong.png")
    assert excinfo.value.code == "extension_mismatch"


def test_oversized_raster_is_rejected(png_factory) -> None:
    data = png_factory(padding=MAX_RASTER_BYTES)
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(data, "big.png")
    assert excinfo.value.code == "image_too_large"


def test_dimension_and_aspect_windows_are_enforced(png_factory) -> None:
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(png_factory(599, 315), "small.png")
    assert excinfo.value.code == "image_dimensions"
    with pytest.raises(CardValidationError) as excinfo:
        validate_raster(png_factory(1200, 500), "wide.png")
    assert excinfo.value.code == "image_aspect_ratio"
    assert validate_raster(png_factory(600, 315), "edge.png").width == 600


def test_pdf_validation_requires_signature(valid_pdf: bytes) -> None:
    info = validate_pdf(valid_pdf)
    assert info.size_bytes == len(valid_pdf)
    for bad in (b"", b"<html>not a pdf</html>", b"%PDX-1.7"):
        with pytest.raises(CardValidationError) as excinfo:
            validate_pdf(bad)
        assert excinfo.value.code == "invalid_pdf"


def test_card_draft_validation_rejects_blank_and_long_fields(card_draft: CardDraft) -> None:
    validate_card_draft(card_draft)
    with pytest.raises(CardValidationError):
        validate_card_draft(
            CardDraft(card_draft.slug, " ", card_draft.description, "alt", card_draft.art_filename)
        )
    with pytest.raises(CardValidationError):
        validate_card_draft(
            CardDraft(
                card_draft.slug,
                card_draft.title,
                "x" * (MAX_DESCRIPTION_CHARS + 1),
                "alt",
                card_draft.art_filename,
            )
        )
    with pytest.raises(CardValidationError):
        validate_card_draft(
            CardDraft(card_draft.slug, card_draft.title, card_draft.description, " ", "pic.png")
        )


def test_render_card_html_emits_zero_warn_metadata_and_uses_base_url(
    card_draft: CardDraft,
) -> None:
    raster = RasterInfo("PNG", 1200, 630, 100)
    rendered = render_card_html("https://example.test/", "alice", card_draft, raster)
    card_page = "https://example.test/alice/cards/smoke-test.html"
    image = "https://example.test/alice/card_art/smoke-test.png"
    assert "ograph.blog" not in rendered
    assert f'<link rel="canonical" href="{card_page}" />' in rendered
    assert f'<meta property="og:url" content="{card_page}" />' in rendered
    assert f'<meta property="og:image" content="{image}" />' in rendered
    assert '<meta property="og:image:width" content="1200" />' in rendered
    assert '<meta property="og:image:height" content="630" />' in rendered
    assert '<meta property="og:title" content="Smoke Test Card" />' in rendered
    assert '<meta property="og:type" content="article" />' in rendered
    assert '<meta property="og:description" content="Short description for testing." />' in rendered
    assert '<meta name="twitter:card" content="summary_large_image" />' in rendered
    assert '<meta name="twitter:title" content="Smoke Test Card" />' in rendered
    twitter_desc = '<meta name="twitter:description" content="Short description for testing." />'
    assert twitter_desc in rendered
    assert f'<meta name="twitter:image" content="{image}" />' in rendered
    assert '<meta name="twitter:image:alt" content="Smoke test preview image" />' in rendered
    assert 'href="https://example.test/alice/content/smoke-test.pdf"' in rendered


def test_render_card_html_escapes_metadata() -> None:
    draft = CardDraft(
        slug="safe",
        title='<script>alert("x")</script>',
        description="A & B < C",
        image_alt='"quoted"',
        art_filename="pic.png",
    )
    rendered = render_card_html(
        "https://ograph.blog",
        "alice",
        draft,
        RasterInfo("PNG", 1200, 630, 100),
    )
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "A &amp; B &lt; C" in rendered
    assert "&quot;quoted&quot;" in rendered


def test_invalid_base_url_is_rejected(card_draft: CardDraft) -> None:
    with pytest.raises(CardValidationError):
        card_html_url("ftp://ograph.blog", "alice", "demo")


def test_pdf_cap_boundary_and_too_large_error_code() -> None:
    from ograph.domain.cards import MAX_PDF_BYTES, PdfInfo, validate_pdf

    assert MAX_PDF_BYTES == 20 * 1024 * 1024
    prefix = b"%PDF-1.7\n"
    exact = prefix + b"x" * (MAX_PDF_BYTES - len(prefix))
    info = validate_pdf(exact)
    assert isinstance(info, PdfInfo)
    assert info.size_bytes == MAX_PDF_BYTES
    with pytest.raises(CardValidationError) as excinfo:
        validate_pdf(exact + b"y")
    assert excinfo.value.code == "pdf_too_large"
    with pytest.raises(CardValidationError) as excinfo:
        validate_pdf(b"<html>not a pdf</html>")
    assert excinfo.value.code == "invalid_pdf"
