"""Unit tests for pure public card-catalog filtering."""

from __future__ import annotations

from ograph.domain.catalog import build_public_catalog


def test_catalog_includes_only_valid_complete_bundles_sorted() -> None:
    keys = [
        "alice/cards/live.html",
        "alice/content/live.pdf",
        "alice/cards/another.html",
        "alice/content/another.pdf",
        "alice/cards/incomplete.html",
        "alice/content/dangling.pdf",
        "alice/cards/Legacy Card!.html",
        "alice/content/Legacy Card!.pdf",
        "alice/cards/",
        "alice/cards/nested/ignored.html",
        "alice/_staging/live.pdf",
        "alice/_namespace.json",
        "alice/card_art/pic.png",
        "bob/cards/b-card.html",
        "bob/content/b-card.pdf",
        "bob/cards/nope.html",
        "bad_name/cards/bad.html",
        "bad_name/content/bad.pdf",
        "lonely/_namespace.json",
        "root-file.txt",
    ]
    catalog = build_public_catalog(keys)
    assert [(entry.namespace, entry.cards) for entry in catalog] == [
        ("alice", ("another", "live")),
        ("bob", ("b-card",)),
    ]


def test_catalog_empty_or_legacy_only_returns_empty() -> None:
    assert build_public_catalog([]) == ()
    assert build_public_catalog(["alice/cards/legacy!.html", "alice/content/legacy!.pdf"]) == ()
    assert build_public_catalog(["alice/content/orphan.pdf", "alice/_staging/next.pdf"]) == ()
