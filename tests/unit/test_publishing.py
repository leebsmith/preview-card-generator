"""Unit tests for pure publish planning, ordering, and rollback rules."""

from __future__ import annotations

import pytest

from ograph.domain.cards import (
    HTML_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TARGET_CACHE_CONTROL,
    CardDraft,
    RasterInfo,
)
from ograph.domain.publishing import (
    CardPublishConflict,
    CardPublishResourceMissing,
    CopyPdf,
    DeleteObject,
    PublishObservation,
    PurgeUrls,
    RunProgress,
    VerifyArtGeneration,
    WriteCardHtml,
    ensure_publish_preconditions,
    failure_is_fatal,
    plan_publish,
    rollback_effects,
)

BASE_URL = "https://ograph.blog"


def _raster() -> RasterInfo:
    return RasterInfo("PNG", 1200, 630, 1000)


def _observation(**overrides) -> PublishObservation:
    values = {
        "card_html_exists": False,
        "content_pdf_exists": False,
        "staged_pdf_generation": 7,
        "art_generation": 11,
    }
    values.update(overrides)
    return PublishObservation(**values)


def _plan(card_draft: CardDraft, observation: PublishObservation | None = None):
    return plan_publish(
        base_url=BASE_URL,
        user="alice",
        draft=card_draft,
        raster=_raster(),
        observation=observation or _observation(),
    )


def test_plan_publish_orders_effects_and_identifiers(card_draft: CardDraft) -> None:
    plan = _plan(card_draft)
    assert [type(step) for step in plan.steps] == [
        CopyPdf,
        VerifyArtGeneration,
        WriteCardHtml,
        VerifyArtGeneration,
        PurgeUrls,
        DeleteObject,
    ]
    copy_step, pre_verify, write_step, post_verify, purge_step, staged_delete = plan.steps
    assert copy_step == CopyPdf(
        source_key="alice/_staging/smoke-test.pdf",
        destination_key="alice/content/smoke-test.pdf",
        if_source_generation_match=7,
        if_generation_match=0,
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    assert pre_verify == VerifyArtGeneration(
        key="alice/card_art/smoke-test.png",
        expected_generation=11,
        phase="pre_commit",
    )
    assert write_step.key == "alice/cards/smoke-test.html"
    assert write_step.content_type == HTML_CONTENT_TYPE
    assert write_step.cache_control == TARGET_CACHE_CONTROL
    assert write_step.if_generation_match == 0
    assert post_verify.phase == "post_commit"
    assert post_verify.expected_generation == 11
    assert purge_step == PurgeUrls(
        urls=(
            "https://ograph.blog/alice/cards/smoke-test.html",
            "https://ograph.blog/alice/content/smoke-test.pdf",
        )
    )
    assert staged_delete == DeleteObject(
        key="alice/_staging/smoke-test.pdf",
        if_generation_match=7,
    )
    assert plan.commit_index == 2
    assert plan.card_html_key == "alice/cards/smoke-test.html"
    assert plan.content_pdf_key == "alice/content/smoke-test.pdf"
    assert plan.card_url == "https://ograph.blog/alice/cards/smoke-test.html"
    assert plan.pdf_url == "https://ograph.blog/alice/content/smoke-test.pdf"
    assert plan.image_url == "https://ograph.blog/alice/card_art/smoke-test.png"
    assert "Smoke Test Card" in write_step.body


def test_existing_card_is_a_conflict(card_draft: CardDraft) -> None:
    with pytest.raises(CardPublishConflict) as excinfo:
        _plan(card_draft, _observation(card_html_exists=True))
    assert excinfo.value.code == "card_exists"


def test_dangling_content_pdf_is_a_conflict(card_draft: CardDraft) -> None:
    with pytest.raises(CardPublishConflict) as excinfo:
        _plan(card_draft, _observation(content_pdf_exists=True))
    assert excinfo.value.code == "dangling_pdf"


def test_missing_inputs_are_reported(card_draft: CardDraft) -> None:
    with pytest.raises(CardPublishResourceMissing) as excinfo:
        _plan(card_draft, _observation(staged_pdf_generation=None))
    assert excinfo.value.code == "missing_staged_pdf"
    with pytest.raises(CardPublishResourceMissing) as excinfo:
        _plan(card_draft, _observation(art_generation=None))
    assert excinfo.value.code == "missing_art"


def test_preconditions_check_conflicts_before_missing_inputs() -> None:
    with pytest.raises(CardPublishConflict) as excinfo:
        ensure_publish_preconditions(
            _observation(
                card_html_exists=True,
                staged_pdf_generation=None,
                art_generation=None,
            )
        )
    assert excinfo.value.code == "card_exists"


def test_failure_classification_marks_purge_and_staged_delete_nonfatal(
    card_draft: CardDraft,
) -> None:
    plan = _plan(card_draft)
    assert failure_is_fatal(plan, 0) is True
    assert failure_is_fatal(plan, 1) is True
    assert failure_is_fatal(plan, 2) is True
    assert failure_is_fatal(plan, 3) is True
    assert failure_is_fatal(plan, 4) is False
    assert failure_is_fatal(plan, 5) is False


def test_rollback_after_copy_failure_deletes_nothing(card_draft: CardDraft) -> None:
    plan = _plan(card_draft)
    assert rollback_effects(plan, RunProgress(), 0) == ()


def test_rollback_pre_commit_deletes_only_copied_pdf(card_draft: CardDraft) -> None:
    plan = _plan(card_draft)
    progress = RunProgress(content_pdf_generation=21)
    expected = (DeleteObject(plan.content_pdf_key, 21),)
    assert rollback_effects(plan, progress, 1) == expected
    assert rollback_effects(plan, progress, 2) == expected


def test_rollback_write_after_commit_deletes_both_objects_and_purges(
    card_draft: CardDraft,
) -> None:
    plan = _plan(card_draft)
    progress = RunProgress(content_pdf_generation=21, card_html_generation=22)
    effects = rollback_effects(plan, progress, 2)
    assert effects == (
        DeleteObject(plan.card_html_key, 22),
        DeleteObject(plan.content_pdf_key, 21),
        PurgeUrls((plan.card_url, plan.pdf_url)),
    )


def test_rollback_post_commit_art_race_deletes_both_and_purges(
    card_draft: CardDraft,
) -> None:
    plan = _plan(card_draft)
    progress = RunProgress(content_pdf_generation=21, card_html_generation=22)
    effects = rollback_effects(plan, progress, 3)
    assert effects == (
        DeleteObject(plan.card_html_key, 22),
        DeleteObject(plan.content_pdf_key, 21),
        PurgeUrls((plan.card_url, plan.pdf_url)),
    )
    assert all(
        not (isinstance(effect, DeleteObject) and effect.key == plan.staged_pdf_key)
        for effect in effects
    )


def test_rollback_never_deletes_untracked_objects(card_draft: CardDraft) -> None:
    plan = _plan(card_draft)
    assert rollback_effects(plan, RunProgress(content_pdf_generation=None), 1) == ()
    assert rollback_effects(plan, RunProgress(), 3) == ()
