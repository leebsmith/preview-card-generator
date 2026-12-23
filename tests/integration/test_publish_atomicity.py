"""Integration tests proving offline atomic publish and failure compensation."""

from __future__ import annotations

import pytest

from ograph.adapters.gcs import (
    FailureRule,
    InMemoryObjectStorage,
    PublishConflictError,
    PublishExecutionError,
    RemoveObjectHook,
    execute_publish_plan,
)
from ograph.domain.cards import (
    HTML_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TARGET_CACHE_CONTROL,
    CardDraft,
    art_key,
    card_html_key,
    card_pdf_key,
    staging_pdf_key,
    validate_raster,
)
from ograph.domain.publishing import PublishObservation, plan_publish

BASE_URL = "https://ograph.blog"
USER = "alice"


def _seed_and_plan(
    storage: InMemoryObjectStorage,
    draft: CardDraft,
    png_bytes: bytes,
    pdf_bytes: bytes,
):
    """Seed staged PDF/art and build a publish plan from observed state.

    Args:
        storage: In-memory storage to seed.
        draft: Card metadata.
        png_bytes: Valid raster bytes for the referenced art.
        pdf_bytes: Valid PDF bytes for the staged PDF.

    Returns:
        Tuple of plan and key dictionary.
    """
    html_key = card_html_key(USER, draft.slug)
    pdf_key = card_pdf_key(USER, draft.slug)
    staged_key = staging_pdf_key(USER, draft.slug)
    art_object_key = art_key(USER, draft.art_filename)
    storage.seed(
        staged_key,
        pdf_bytes,
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        art_object_key,
        png_bytes,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    staged_info = storage.head(staged_key)
    art_info = storage.head(art_object_key)
    assert staged_info is not None and art_info is not None
    observation = PublishObservation(
        card_html_exists=storage.head(html_key) is not None,
        content_pdf_exists=storage.head(pdf_key) is not None,
        staged_pdf_generation=staged_info.generation,
        art_generation=art_info.generation,
    )
    raster = validate_raster(png_bytes, draft.art_filename)
    plan = plan_publish(
        base_url=BASE_URL,
        user=USER,
        draft=draft,
        raster=raster,
        observation=observation,
    )
    return plan, {
        "html": html_key,
        "pdf": pdf_key,
        "staged": staged_key,
        "art": art_object_key,
    }


def _reader_invariant_holds(storage: InMemoryObjectStorage, keys: dict[str, str]) -> None:
    """Assert readers never see card HTML without its PDF and referenced art.

    Args:
        storage: Storage state to inspect.
        keys: Object keys for the card bundle.
    """
    html_present = storage.head(keys["html"]) is not None
    if html_present:
        assert storage.head(keys["pdf"]) is not None
        assert storage.head(keys["art"]) is not None


def test_successful_publish_writes_bundle_purges_and_removes_staged(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    purged: list[tuple[str, ...]] = []
    outcome = execute_publish_plan(storage, plan, purge=purged.append)

    assert outcome.warnings == ()
    assert purged == [(plan.card_url, plan.pdf_url)]
    html_bytes, html_info = storage.read(keys["html"])
    pdf_bytes, pdf_info = storage.read(keys["pdf"])
    assert b"Smoke Test Card" in html_bytes
    assert f'href="{plan.pdf_url}"'.encode() in html_bytes
    assert html_info.content_type == HTML_CONTENT_TYPE
    assert html_info.cache_control == TARGET_CACHE_CONTROL
    assert pdf_bytes == valid_pdf
    assert pdf_info.content_type == PDF_CONTENT_TYPE
    assert pdf_info.cache_control == TARGET_CACHE_CONTROL
    assert storage.head(keys["staged"]) is None
    assert storage.head(keys["art"]) is not None
    assert outcome.card_html.generation == html_info.generation
    assert outcome.content_pdf.generation == pdf_info.generation
    _reader_invariant_holds(storage, keys)


def test_failure_before_copy_leaves_absence_and_preserves_staged(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_failure(FailureRule("copy", keys["pdf"], timing="before"))
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishExecutionError):
        execute_publish_plan(storage, plan, purge=purged.append)

    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None
    assert purged == []
    _reader_invariant_holds(storage, keys)


def test_failure_after_copy_rolls_back_generation_created_by_run(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_failure(FailureRule("copy", keys["pdf"], timing="after"))
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishExecutionError):
        execute_publish_plan(storage, plan, purge=purged.append)

    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None
    assert purged == []
    _reader_invariant_holds(storage, keys)


def test_art_removed_before_commit_rolls_back_pdf_only(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_hook(RemoveObjectHook("copy", keys["pdf"], keys["art"]))
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishExecutionError) as excinfo:
        execute_publish_plan(storage, plan, purge=purged.append)

    assert excinfo.value.code == "art_missing"
    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None
    assert purged == []
    _reader_invariant_holds(storage, keys)


def test_failure_after_write_html_removes_both_objects_and_purges(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_failure(FailureRule("write", keys["html"], timing="after"))
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishExecutionError):
        execute_publish_plan(storage, plan, purge=purged.append)

    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["art"]) is not None
    assert storage.head(keys["staged"]) is not None
    assert purged == [(plan.card_url, plan.pdf_url)]
    _reader_invariant_holds(storage, keys)


def test_art_removed_after_commit_compensates_both_objects(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_hook(RemoveObjectHook("write", keys["html"], keys["art"]))
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishExecutionError) as excinfo:
        execute_publish_plan(storage, plan, purge=purged.append)

    assert excinfo.value.code == "art_missing"
    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None
    assert purged == [(plan.card_url, plan.pdf_url)]
    _reader_invariant_holds(storage, keys)


def test_purge_failure_is_nonfatal_warning_with_live_card(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)

    def failing_purge(urls: tuple[str, ...]) -> None:
        del urls
        raise RuntimeError("purge unavailable")

    outcome = execute_publish_plan(storage, plan, purge=failing_purge)
    assert outcome.warnings == ("cache_purge_failed",)
    assert storage.head(keys["html"]) is not None
    assert storage.head(keys["pdf"]) is not None
    assert storage.head(keys["staged"]) is None
    _reader_invariant_holds(storage, keys)


def test_staged_delete_failure_is_nonfatal_warning_with_live_card(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.add_failure(FailureRule("delete", keys["staged"], timing="before"))

    outcome = execute_publish_plan(storage, plan)
    assert outcome.warnings == ("staged_pdf_cleanup_failed",)
    assert storage.head(keys["html"]) is not None
    assert storage.head(keys["pdf"]) is not None
    assert storage.head(keys["staged"]) is not None
    _reader_invariant_holds(storage, keys)


def test_copy_precondition_race_preserves_preexisting_dangling_pdf(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.seed(
        keys["pdf"],
        b"%PDF-existing",
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    purged: list[tuple[str, ...]] = []

    with pytest.raises(PublishConflictError) as excinfo:
        execute_publish_plan(storage, plan, purge=purged.append)

    assert excinfo.value.code == "conflict"
    assert storage.head(keys["html"]) is None
    assert storage.read(keys["pdf"])[0] == b"%PDF-existing"
    assert storage.head(keys["staged"]) is not None
    assert purged == []


def test_write_precondition_race_preserves_existing_html_and_rolls_back_pdf(
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    storage.seed(
        keys["html"],
        b"<html>pre-existing</html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )

    with pytest.raises(PublishConflictError) as excinfo:
        execute_publish_plan(storage, plan)

    assert excinfo.value.code == "conflict"
    assert storage.read(keys["html"])[0] == b"<html>pre-existing</html>"
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None


@pytest.mark.parametrize(
    "failure_mode",
    [
        "copy_before",
        "copy_after",
        "pre_verify_head",
        "write_before",
        "write_after",
        "post_verify_art_removed",
        "purge_raises",
        "staged_delete_before",
    ],
)
def test_reader_invariant_under_failure_at_every_step(
    failure_mode: str,
    card_draft: CardDraft,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    plan, keys = _seed_and_plan(storage, card_draft, valid_png, valid_pdf)
    purge_calls: list[tuple[str, ...]] = []
    purge = purge_calls.append

    if failure_mode == "copy_before":
        storage.add_failure(FailureRule("copy", keys["pdf"], timing="before"))
    elif failure_mode == "copy_after":
        storage.add_failure(FailureRule("copy", keys["pdf"], timing="after"))
    elif failure_mode == "pre_verify_head":
        storage.add_failure(FailureRule("head", keys["art"], timing="before"))
    elif failure_mode == "write_before":
        storage.add_failure(FailureRule("write", keys["html"], timing="before"))
    elif failure_mode == "write_after":
        storage.add_failure(FailureRule("write", keys["html"], timing="after"))
    elif failure_mode == "post_verify_art_removed":
        storage.add_hook(RemoveObjectHook("write", keys["html"], keys["art"]))
    elif failure_mode == "purge_raises":

        def purge(_urls: tuple[str, ...]) -> None:
            raise RuntimeError("purge failed")
    elif failure_mode == "staged_delete_before":
        storage.add_failure(FailureRule("delete", keys["staged"], timing="before"))

    try:
        outcome = execute_publish_plan(storage, plan, purge=purge)
        assert failure_mode in {"purge_raises", "staged_delete_before"}
        assert outcome.warnings
    except (PublishExecutionError, PublishConflictError):
        assert failure_mode not in {"purge_raises", "staged_delete_before"}
        assert storage.head(keys["staged"]) is not None

    _reader_invariant_holds(storage, keys)
    html_present = storage.head(keys["html"]) is not None
    if html_present:
        assert storage.head(keys["pdf"]) is not None
        assert storage.head(keys["art"]) is not None
