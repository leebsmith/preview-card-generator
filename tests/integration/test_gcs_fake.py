"""Integration tests for the in-memory GCS fake's protocol semantics."""

from __future__ import annotations

import pytest

from ograph.adapters.gcs import (
    FailureRule,
    InjectedStorageFailure,
    InMemoryObjectStorage,
    RemoveObjectHook,
    StorageNotFound,
    StoragePreconditionFailed,
)


def test_create_only_write_and_read_roundtrip() -> None:
    storage = InMemoryObjectStorage()
    info = storage.write(
        "alice/card_art/pic.png",
        b"abc",
        content_type="image/png",
        cache_control="public, max-age=60",
        if_generation_match=0,
    )
    assert info.generation == 1
    assert info.size == 3
    assert storage.head("alice/card_art/pic.png") == info
    data, read_info = storage.read("alice/card_art/pic.png")
    assert data == b"abc"
    assert read_info == info
    with pytest.raises(StoragePreconditionFailed):
        storage.write(
            "alice/card_art/pic.png",
            b"overwrite",
            content_type="image/png",
            cache_control="public, max-age=60",
            if_generation_match=0,
        )


def test_missing_objects_raise_storage_not_found() -> None:
    storage = InMemoryObjectStorage()
    assert storage.head("missing") is None
    with pytest.raises(StorageNotFound):
        storage.read("missing")
    with pytest.raises(StorageNotFound):
        storage.copy(
            "missing",
            "dest",
            content_type="application/pdf",
            cache_control="public, max-age=60",
            if_generation_match=0,
        )
    with pytest.raises(StorageNotFound):
        storage.delete("missing")


def test_copy_checks_source_and_destination_generations() -> None:
    storage = InMemoryObjectStorage()
    source = storage.seed("src", b"data", content_type="application/pdf", cache_control="cc")
    copied = storage.copy(
        "src",
        "dst",
        content_type="application/pdf",
        cache_control="new-cc",
        if_source_generation_match=source.generation,
        if_generation_match=0,
    )
    assert copied.generation > source.generation
    assert storage.read("dst")[0] == b"data"
    assert copied.cache_control == "new-cc"
    with pytest.raises(StoragePreconditionFailed):
        storage.copy(
            "src",
            "dst-2",
            content_type="application/pdf",
            cache_control="cc",
            if_source_generation_match=source.generation + 1,
            if_generation_match=0,
        )
    with pytest.raises(StoragePreconditionFailed):
        storage.copy(
            "src",
            "dst",
            content_type="application/pdf",
            cache_control="cc",
            if_source_generation_match=source.generation,
            if_generation_match=0,
        )


def test_delete_requires_matching_generation() -> None:
    storage = InMemoryObjectStorage()
    info = storage.seed("key", b"data", content_type="text/plain", cache_control="cc")
    with pytest.raises(StoragePreconditionFailed):
        storage.delete("key", if_generation_match=info.generation + 1)
    assert storage.head("key") is not None
    storage.delete("key", if_generation_match=info.generation)
    assert storage.head("key") is None


def test_failure_rule_before_and_after_and_remaining_count() -> None:
    storage = InMemoryObjectStorage(
        failures=[
            FailureRule("write", "k", timing="before", remaining=1),
            FailureRule("write", "k", timing="after", remaining=1),
        ]
    )
    with pytest.raises(InjectedStorageFailure):
        storage.write("k", b"v", content_type="t", cache_control="c", if_generation_match=0)
    assert storage.head("k") is None
    with pytest.raises(InjectedStorageFailure):
        storage.write("k", b"v", content_type="t", cache_control="c", if_generation_match=0)
    assert storage.head("k") is not None
    current = storage.head("k")
    assert current is not None
    second = storage.write(
        "k",
        b"v2",
        content_type="t",
        cache_control="c",
        if_generation_match=current.generation,
    )
    assert second.size == 2


def test_list_returns_sorted_prefix_metadata_including_markers() -> None:
    storage = InMemoryObjectStorage()
    storage.seed("alice/card_art/b.png", b"b", content_type="image/png", cache_control="cc")
    storage.seed("alice/card_art/a.png", b"a", content_type="image/png", cache_control="cc")
    storage.seed(
        "alice/card_art/", b"", content_type="application/octet-stream", cache_control="cc"
    )
    storage.seed("alice/cards/a.html", b"h", content_type="text/html", cache_control="cc")
    storage.seed("alice/card_art_extra/x.png", b"x", content_type="image/png", cache_control="cc")
    listed = storage.list("alice/card_art/")
    assert [info.key for info in listed] == [
        "alice/card_art/",
        "alice/card_art/a.png",
        "alice/card_art/b.png",
    ]
    assert listed[1].size == 1
    assert listed[1].content_type == "image/png"
    assert storage.list("missing/prefix/") == []


def test_remove_object_hook_simulates_concurrent_delete() -> None:
    storage = InMemoryObjectStorage(
        hooks=[RemoveObjectHook("write", "card", "alice/card_art/pic.png")]
    )
    storage.seed(
        "alice/card_art/pic.png",
        b"art",
        content_type="image/png",
        cache_control="cc",
    )
    storage.write(
        "card",
        b"html",
        content_type="text/html",
        cache_control="cc",
        if_generation_match=0,
    )
    assert storage.head("alice/card_art/pic.png") is None
    with pytest.raises(StorageNotFound):
        storage.read("alice/card_art/pic.png")


def test_add_object_hook_simulates_concurrent_pdf_appearance() -> None:
    from ograph.adapters.gcs import AddObjectHook

    storage = InMemoryObjectStorage()
    storage.add_hook(
        AddObjectHook(
            operation="head",
            key="probe",
            target_key="alice/content/demo.pdf",
            data=b"%PDF-1.7\n%%EOF\n",
        )
    )
    storage.seed("probe", b"", content_type="text/plain", cache_control="cc")
    assert storage.head("alice/content/demo.pdf") is None
    storage.head("probe")
    assert storage.read("alice/content/demo.pdf")[0].startswith(b"%PDF-")


def test_execute_cleanup_plan_handles_missing_ids_purge_failures_and_conflicts() -> None:
    import pytest as _pytest

    from ograph.adapters.gcs import execute_cleanup_plan
    from ograph.domain.deletion import CardDeleteObservation, CleanupConflict, plan_card_delete

    storage = InMemoryObjectStorage()
    calls = []

    def failing_purge(urls):
        calls.append(urls)
        raise RuntimeError("purge down")

    plan = plan_card_delete(
        base_url="https://ograph.blog",
        user="alice",
        card_slug="gone",
        observation=CardDeleteObservation(None, None),
    )
    outcome = execute_cleanup_plan(storage, plan, purge=failing_purge)
    assert outcome.removed_keys == ()
    assert outcome.warnings == ("cache_purge_failed",)
    assert calls == [
        ("https://ograph.blog/alice/cards/gone.html", "https://ograph.blog/alice/content/gone.pdf")
    ]

    html = storage.seed(
        "alice/cards/demo.html",
        b"<html></html>",
        content_type="text/html",
        cache_control="cc",
    )
    observed = plan_card_delete(
        base_url="https://ograph.blog",
        user="alice",
        card_slug="demo",
        observation=CardDeleteObservation(html.generation, None),
        expected_pdf_absent=True,
    )
    storage.seed(
        "alice/content/demo.pdf",
        b"%PDF-1.7\n%%EOF\n",
        content_type="application/pdf",
        cache_control="cc",
    )
    with _pytest.raises(CleanupConflict) as excinfo:
        execute_cleanup_plan(storage, observed)
    assert excinfo.value.code == "pdf_appeared"
    assert storage.head("alice/cards/demo.html") is not None


def test_read_prefix_is_bounded_and_preserves_metadata_errors() -> None:
    storage = InMemoryObjectStorage()
    info = storage.seed(
        "alice/card_art/pic.png",
        b"abcdefghij",
        content_type="image/png",
        cache_control="cc",
    )
    assert storage.read_prefix("alice/card_art/pic.png", 4) == (b"abcd", info)
    assert storage.read_prefix("alice/card_art/pic.png", 100) == (b"abcdefghij", info)
    with pytest.raises(ValueError):
        storage.read_prefix("alice/card_art/pic.png", 0)
    with pytest.raises(StorageNotFound):
        storage.read_prefix("missing", 4)
    failing = InMemoryObjectStorage(
        failures=[FailureRule("read_prefix", "k", timing="before", remaining=1)]
    )
    failing.seed("k", b"data", content_type="text/plain", cache_control="cc")
    with pytest.raises(InjectedStorageFailure):
        failing.read_prefix("k", 2)
