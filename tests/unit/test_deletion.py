"""Unit tests for pure delete/cleanup/staged delete plans."""

from __future__ import annotations

import pytest

from ograph.domain.deletion import (
    CardDeleteConflict,
    CardDeleteObservation,
    DanglingCleanupConflict,
    DanglingPdfObservation,
    StagedPdfConflict,
    VerifyContentPdfState,
    plan_card_delete,
    plan_dangling_pdf_cleanup,
    plan_staged_pdf_delete,
)
from ograph.domain.publishing import DeleteObject, PurgeUrls

BASE = "https://ographs.test"
USER = "alice"


def test_plan_card_delete_orders_html_pdf_and_purge_both() -> None:
    plan = plan_card_delete(
        base_url=BASE,
        user=USER,
        card_slug="demo",
        observation=CardDeleteObservation(card_html_generation=3, content_pdf_generation=4),
    )
    assert plan.steps == (
        DeleteObject("alice/cards/demo.html", 3),
        DeleteObject("alice/content/demo.pdf", 4),
        PurgeUrls(
            (
                "https://ographs.test/alice/cards/demo.html",
                "https://ographs.test/alice/content/demo.pdf",
            )
        ),
    )
    assert plan.card_url == "https://ographs.test/alice/cards/demo.html"
    assert plan.pdf_url == "https://ographs.test/alice/content/demo.pdf"


def test_plan_card_delete_is_idempotent_when_absent_and_purges_unconditionally() -> None:
    plan = plan_card_delete(
        base_url=BASE,
        user=USER,
        card_slug="gone",
        observation=CardDeleteObservation(None, None),
    )
    assert plan.steps == (
        PurgeUrls(
            (
                "https://ographs.test/alice/cards/gone.html",
                "https://ographs.test/alice/content/gone.pdf",
            )
        ),
    )
    assert plan.had_html is False
    assert plan.had_pdf is False


def test_plan_card_delete_guards_incomplete_and_live_pdfs() -> None:
    incomplete = plan_card_delete(
        base_url=BASE,
        user=USER,
        card_slug="legacy",
        observation=CardDeleteObservation(1, None),
        expected_pdf_absent=True,
    )
    assert incomplete.steps[0] == VerifyContentPdfState(
        key="alice/content/legacy.pdf",
        expected_pdf_generation=None,
        expected_pdf_absent=True,
    )
    assert incomplete.steps[1:] == (
        DeleteObject("alice/cards/legacy.html", 1),
        PurgeUrls(
            (
                "https://ographs.test/alice/cards/legacy.html",
                "https://ographs.test/alice/content/legacy.pdf",
            )
        ),
    )
    with pytest.raises(CardDeleteConflict) as excinfo:
        plan_card_delete(
            base_url=BASE,
            user=USER,
            card_slug="legacy",
            observation=CardDeleteObservation(1, 2),
            expected_pdf_absent=True,
        )
    assert excinfo.value.code == "pdf_appeared"
    with pytest.raises(CardDeleteConflict) as excinfo:
        plan_card_delete(
            base_url=BASE,
            user=USER,
            card_slug="demo",
            observation=CardDeleteObservation(1, 2),
            expected_pdf_generation=3,
        )
    assert excinfo.value.code == "pdf_changed"
    with pytest.raises(CardDeleteConflict) as excinfo:
        plan_card_delete(
            base_url=BASE,
            user=USER,
            card_slug="demo",
            observation=CardDeleteObservation(1, None),
            expected_pdf_generation=2,
        )
    assert excinfo.value.code == "pdf_changed"
    with pytest.raises(CardDeleteConflict) as excinfo:
        plan_card_delete(
            base_url=BASE,
            user=USER,
            card_slug="demo",
            observation=CardDeleteObservation(1, 2),
            expected_pdf_generation=2,
            expected_pdf_absent=True,
        )
    assert excinfo.value.code == "invalid_request"


def test_plan_dangling_cleanup_deletes_only_pdf_and_purges_pdf_only() -> None:
    plan = plan_dangling_pdf_cleanup(
        base_url=BASE,
        user=USER,
        card_slug="dangling",
        observation=DanglingPdfObservation(card_html_exists=False, pdf_generation=7),
        expected_pdf_generation=7,
    )
    assert plan.pdf_url == "https://ographs.test/alice/content/dangling.pdf"
    assert isinstance(plan.steps[-2], DeleteObject)
    assert plan.steps[-2] == DeleteObject("alice/content/dangling.pdf", 7)
    assert plan.steps[-1] == PurgeUrls(("https://ographs.test/alice/content/dangling.pdf",))
    assert all(not (isinstance(step, DeleteObject) and "cards/" in step.key) for step in plan.steps)

    with pytest.raises(DanglingCleanupConflict) as excinfo:
        plan_dangling_pdf_cleanup(
            base_url=BASE,
            user=USER,
            card_slug="dangling",
            observation=DanglingPdfObservation(card_html_exists=True, pdf_generation=7),
            expected_pdf_generation=7,
        )
    assert excinfo.value.code == "card_exists"
    with pytest.raises(DanglingCleanupConflict) as excinfo:
        plan_dangling_pdf_cleanup(
            base_url=BASE,
            user=USER,
            card_slug="dangling",
            observation=DanglingPdfObservation(False, None),
            expected_pdf_generation=7,
        )
    assert excinfo.value.code == "missing_pdf"
    with pytest.raises(DanglingCleanupConflict) as excinfo:
        plan_dangling_pdf_cleanup(
            base_url=BASE,
            user=USER,
            card_slug="dangling",
            observation=DanglingPdfObservation(False, 8),
            expected_pdf_generation=7,
        )
    assert excinfo.value.code == "pdf_changed"


def test_plan_staged_delete_requires_matching_generation() -> None:
    plan = plan_staged_pdf_delete(
        base_url=BASE,
        user=USER,
        card_slug="demo",
        observed_generation=5,
        expected_generation=5,
    )
    assert plan.staging_url == "https://ographs.test/alice/_staging/demo.pdf"
    assert plan.steps[-2] == DeleteObject("alice/_staging/demo.pdf", 5)
    assert plan.steps[-1] == PurgeUrls(("https://ographs.test/alice/_staging/demo.pdf",))
    with pytest.raises(StagedPdfConflict) as excinfo:
        plan_staged_pdf_delete(
            base_url=BASE,
            user=USER,
            card_slug="demo",
            observed_generation=6,
            expected_generation=5,
        )
    assert excinfo.value.code == "staged_pdf_changed"
