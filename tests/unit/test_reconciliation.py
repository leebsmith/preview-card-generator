"""Unit tests for pure namespace reconciliation and staging helpers."""

from __future__ import annotations

from ograph.domain.reconciliation import (
    direct_child_content_slugs,
    direct_child_staging_slugs,
    listing_card_url,
    reconcile_namespace,
    sanitize_staging_slug_from_filename,
)


def test_direct_child_filters_ignore_markers_nested_and_preserve_legacy() -> None:
    content_keys = [
        "alice/content/a.pdf",
        "alice/content/Legacy File.pdf",
        "alice/content/",
        "alice/content/nested/b.pdf",
        "alice/content/note.txt",
        "bob/content/x.pdf",
    ]
    assert direct_child_content_slugs("alice", content_keys) == (
        "Legacy File",
        "a",
    )
    staging_keys = [
        "alice/_staging/a.pdf",
        "alice/_staging/",
        "alice/_staging/nested/b.pdf",
        "alice/_staging/note.txt",
        "alice/_namespace.json",
    ]
    assert direct_child_staging_slugs("alice", staging_keys) == ("a",)


def test_reconcile_namespace_states_notices_and_staged_collisions() -> None:
    result = reconcile_namespace(
        "alice",
        card_keys=[
            "alice/cards/live.html",
            "alice/cards/incomplete.html",
            "alice/cards/Legacy Card!.html",
            "alice/cards/",
            "alice/cards/nested/ignored.html",
            "alice/_namespace.json",
        ],
        content_keys=[
            "alice/content/live.pdf",
            "alice/content/dangling.pdf",
            "alice/content/",
            "alice/content/nested/nested.pdf",
        ],
        content_generations={
            "alice/content/live.pdf": 11,
            "alice/content/dangling.pdf": 12,
        },
        staged_keys=[
            "alice/_staging/live.pdf",
            "alice/_staging/dangling.pdf",
            "alice/_staging/fresh.pdf",
        ],
        staged_metadata={
            "alice/_staging/live.pdf": (21, 100),
            "alice/_staging/dangling.pdf": (22, 200),
            "alice/_staging/fresh.pdf": (23, 300),
        },
    )
    assert [(c.card_slug, c.status, c.pdf_generation) for c in result.cards] == [
        ("Legacy Card!", "Incomplete", None),
        ("incomplete", "Incomplete", None),
        ("live", "Live", 11),
    ]
    assert [(d.card_slug, d.pdf_generation) for d in result.dangling_pdfs] == [("dangling", 12)]
    assert result.incomplete_cards == ("Legacy Card!", "incomplete")
    assert [(s.card_slug, s.generation, s.size_bytes, s.collision) for s in result.staged_pdfs] == [
        ("dangling", 22, 200, "dangling_pdf"),
        ("fresh", 23, 300, None),
        ("live", 21, 100, "card_exists"),
    ]


def test_listing_card_url_percent_encodes_legacy_stems() -> None:
    assert listing_card_url("https://ograph.blog", "alice", "smoke-test", pdf=False) == (
        "https://ograph.blog/alice/cards/smoke-test.html"
    )
    assert listing_card_url("https://ograph.blog", "alice", "Legacy Card!", pdf=True) == (
        "https://ograph.blog/alice/content/Legacy%20Card%21.pdf"
    )


def test_sanitize_staging_slug_from_filename() -> None:
    assert sanitize_staging_slug_from_filename("C:\\Docs\\My Report.PDF") == "my-report"
    assert sanitize_staging_slug_from_filename("---.pdf") == ""
    assert sanitize_staging_slug_from_filename("already-slug.pdf") == "already-slug"
