"""Offline tests for cleanup execution conflict mapping and account teardown edges."""

from __future__ import annotations

import pytest

from ograph.adapters.gcs import (
    InMemoryObjectStorage,
    StoragePreconditionFailed,
    execute_cleanup_plan,
)
from ograph.domain.account import plan_account_deletion
from ograph.domain.deletion import (
    CardDeleteObservation,
    CleanupConflict,
    DanglingPdfObservation,
    plan_card_delete,
    plan_dangling_pdf_cleanup,
    plan_staged_pdf_delete,
)


class _DeleteConflictStorage(InMemoryObjectStorage):
    def __init__(self, failing_key: str) -> None:
        super().__init__()
        self.failing_key = failing_key

    def delete(self, key: str, *, if_generation_match: int | None = None) -> None:
        if key == self.failing_key:
            raise StoragePreconditionFailed("generation changed")
        super().delete(key, if_generation_match=if_generation_match)


def test_cleanup_delete_precondition_maps_to_specific_conflict_codes() -> None:
    base = "https://ograph.blog"

    storage = _DeleteConflictStorage("alice/content/a.pdf")
    html = storage.seed("alice/cards/a.html", b"h", content_type="text/html", cache_control="c")
    pdf = storage.seed(
        "alice/content/a.pdf", b"p", content_type="application/pdf", cache_control="c"
    )
    card_plan = plan_card_delete(
        base_url=base,
        user="alice",
        card_slug="a",
        observation=CardDeleteObservation(html.generation, pdf.generation),
        expected_pdf_generation=pdf.generation,
    )
    with pytest.raises(CleanupConflict) as excinfo:
        execute_cleanup_plan(storage, card_plan)
    assert excinfo.value.code == "pdf_changed"

    storage2 = _DeleteConflictStorage("alice/cards/a.html")
    html2 = storage2.seed("alice/cards/a.html", b"h", content_type="text/html", cache_control="c")
    pdf2 = storage2.seed(
        "alice/content/a.pdf", b"p", content_type="application/pdf", cache_control="c"
    )
    card_plan2 = plan_card_delete(
        base_url=base,
        user="alice",
        card_slug="a",
        observation=CardDeleteObservation(html2.generation, pdf2.generation),
        expected_pdf_generation=pdf2.generation,
    )
    with pytest.raises(CleanupConflict) as excinfo2:
        execute_cleanup_plan(storage2, card_plan2)
    assert excinfo2.value.code == "card_changed"

    storage3 = _DeleteConflictStorage("alice/content/dangling.pdf")
    dangling = storage3.seed(
        "alice/content/dangling.pdf",
        b"p",
        content_type="application/pdf",
        cache_control="c",
    )
    dangling_plan = plan_dangling_pdf_cleanup(
        base_url=base,
        user="alice",
        card_slug="dangling",
        observation=DanglingPdfObservation(
            card_html_exists=False,
            pdf_generation=dangling.generation,
        ),
        expected_pdf_generation=dangling.generation,
    )
    with pytest.raises(CleanupConflict) as excinfo3:
        execute_cleanup_plan(storage3, dangling_plan)
    assert excinfo3.value.code == "pdf_changed"

    storage4 = _DeleteConflictStorage("alice/_staging/staged.pdf")
    staged = storage4.seed(
        "alice/_staging/staged.pdf",
        b"p",
        content_type="application/pdf",
        cache_control="c",
    )
    staged_plan = plan_staged_pdf_delete(
        base_url=base,
        user="alice",
        card_slug="staged",
        observed_generation=staged.generation,
        expected_generation=staged.generation,
    )
    with pytest.raises(CleanupConflict) as excinfo4:
        execute_cleanup_plan(storage4, staged_plan)
    assert excinfo4.value.code == "staged_pdf_changed"


def test_account_plan_urls_ignore_markers_and_keep_legacy_encoding() -> None:
    plan = plan_account_deletion(
        "alice",
        [
            ("alice/_namespace.json", 1),
            ("alice/cards/", 2),
            ("alice/content/a b!.pdf", 3),
        ],
        "https://ograph.blog",
    )
    assert plan.purge_urls == ("https://ograph.blog/alice/content/a%20b%21.pdf",)
