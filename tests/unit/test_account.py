"""Unit tests for pure account-deletion planning and URL classification."""

from __future__ import annotations

import pytest

from ograph.domain.account import AccountDeletionError, plan_account_deletion
from ograph.domain.cards import CardValidationError


def test_plan_orders_marker_last_covers_all_owned_keys_and_encodes_purge_urls() -> None:
    objects = {
        "alice/_namespace.json": 1,
        "alice/cards/": 2,
        "alice/cards/live.html": 3,
        "alice/content/live.pdf": 4,
        "alice/card_art/pic 1.png": 5,
        "alice/_staging/foo#bar.pdf": 6,
        "alice/cards/Legacy Card!.html": 7,
        "alice/content/Legacy Card!.pdf": 8,
        "alice/notes/readme.txt": 9,
        "alice/_staging/nested/x.pdf": 10,
    }
    plan = plan_account_deletion("alice", objects, "https://ograph.blog/")
    assert plan.user == "alice"
    assert plan.prefix == "alice/"
    assert plan.marker_key == "alice/_namespace.json"
    assert plan.marker_generation == 1
    assert plan.delete_steps == (
        ("alice/_staging/foo#bar.pdf", 6),
        ("alice/_staging/nested/x.pdf", 10),
        ("alice/card_art/pic 1.png", 5),
        ("alice/cards/", 2),
        ("alice/cards/Legacy Card!.html", 7),
        ("alice/cards/live.html", 3),
        ("alice/content/Legacy Card!.pdf", 8),
        ("alice/content/live.pdf", 4),
        ("alice/notes/readme.txt", 9),
    )
    assert plan.purge_urls == (
        "https://ograph.blog/alice/_staging/foo%23bar.pdf",
        "https://ograph.blog/alice/card_art/pic%201.png",
        "https://ograph.blog/alice/cards/Legacy%20Card%21.html",
        "https://ograph.blog/alice/cards/live.html",
        "https://ograph.blog/alice/content/Legacy%20Card%21.pdf",
        "https://ograph.blog/alice/content/live.pdf",
    )
    assert plan.object_count == len(objects)


def test_plan_handles_empty_or_markerless_namespace_and_iterable_pairs() -> None:
    empty = plan_account_deletion("alice", [], "https://ograph.blog")
    assert empty.marker_generation is None
    assert empty.delete_steps == ()
    assert empty.purge_urls == ()
    assert empty.object_count == 0

    plan = plan_account_deletion(
        "alice",
        iter([("alice/cards/a.html", 4), ("alice/card_art/x.png", 5)]),
        "https://ograph.blog",
    )
    assert plan.marker_generation is None
    assert plan.delete_steps == (
        ("alice/card_art/x.png", 5),
        ("alice/cards/a.html", 4),
    )
    assert plan.object_count == 2

    unsafe = plan_account_deletion(
        "alice",
        {"alice/cards/../evil.html": 1, "alice/content/ok.pdf": 2},
        "https://ograph.blog",
    )
    assert unsafe.purge_urls == ("https://ograph.blog/alice/content/ok.pdf",)


@pytest.mark.parametrize(
    "key",
    [
        "alice-2/_namespace.json",
        "alice-2/cards/a.html",
        "alice",
        "alice_other/cards/a.html",
        "alice/cards\\bad.html",
        "alice/cards/\x00bad.html",
    ],
)
def test_plan_rejects_keys_outside_trailing_slash_prefix_or_unsafe(key: str) -> None:
    with pytest.raises(AccountDeletionError):
        plan_account_deletion("alice", {"alice/cards/ok.html": 1, key: 2}, "https://ograph.blog")


def test_plan_rejects_invalid_namespace_and_base_url() -> None:
    with pytest.raises(CardValidationError):
        plan_account_deletion("Bad_User", {}, "https://ograph.blog")
    with pytest.raises(CardValidationError):
        plan_account_deletion("alice", {}, "ftp://ograph.blog")
