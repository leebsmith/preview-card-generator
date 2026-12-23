"""Unit tests for pure allowlist and namespace ownership rules."""

from __future__ import annotations

import pytest

from ograph.domain.identity import (
    AllowlistConfigError,
    AllowlistEntry,
    NamespaceOwnershipError,
    ensure_owned_namespace,
    parse_allowlist,
    resolve_namespace,
)


def test_parse_allowlist_normalizes_and_accepts_optional_sub() -> None:
    entries = parse_allowlist(
        "["
        '{"namespace_slug":"alice","email":" Alice@Example.COM ","sub":"sub-alice"},'
        '{"namespace_slug":"bob","email":"bob@example.com"},'
        '{"namespace_slug":"carol","sub":"sub-carol"}'
        "]"
    )
    assert entries == (
        AllowlistEntry("alice", "alice@example.com", "sub-alice"),
        AllowlistEntry("bob", "bob@example.com", None),
        AllowlistEntry("carol", None, "sub-carol"),
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{}",
        "not json",
        '[{"email":"alice@example.com"}]',
        '[{"namespace_slug":"Alice","email":"alice@example.com"}]',
        '[{"namespace_slug":"_bad","email":"alice@example.com"}]',
        '[{"namespace_slug":"alice","email":"alice@example.com","extra":1}]',
        '[{"namespace_slug":"alice"}]',
        '[{"namespace_slug":"alice","email":"not-an-email"}]',
        '[{"namespace_slug":"alice","email":"a@example.com"},'
        ' {"namespace_slug":"bob","email":"A@EXAMPLE.COM"}]',
        '[{"namespace_slug":"alice","email":"a@example.com"},'
        ' {"namespace_slug":"alice","email":"b@example.com"}]',
        '[{"namespace_slug":"alice","sub":"same"},{"namespace_slug":"bob","sub":"same"}]',
    ],
)
def test_parse_allowlist_rejects_invalid_configuration(raw: str) -> None:
    with pytest.raises(AllowlistConfigError):
        parse_allowlist(raw)


def test_resolve_requires_strict_verified_email_and_exact_sub() -> None:
    entries = (
        AllowlistEntry("alice", "alice@example.com", "sub-alice"),
        AllowlistEntry("bob", "bob@example.com", None),
        AllowlistEntry("carol", None, "sub-carol"),
    )
    assert (
        resolve_namespace(
            entries, email=" ALICE@example.com ", email_verified=True, sub="sub-alice"
        )
        == entries[0]
    )
    assert (
        resolve_namespace(entries, email="alice@example.com", email_verified=True, sub="wrong-sub")
        is None
    )
    assert (
        resolve_namespace(entries, email="alice@example.com", email_verified=False, sub="sub-alice")
        is None
    )
    assert (
        resolve_namespace(
            entries, email="alice@example.com", email_verified="true", sub="sub-alice"
        )
        is None
    )
    assert (
        resolve_namespace(entries, email="bob@example.com", email_verified=True, sub="anything")
        == entries[1]
    )
    assert (
        resolve_namespace(entries, email="other@example.com", email_verified=True, sub="sub-carol")
        == entries[2]
    )


def test_resolve_fails_closed_on_conflicting_matches() -> None:
    entries = (
        AllowlistEntry("alice", "shared@example.com", None),
        AllowlistEntry("bob", None, "sub-shared"),
    )
    assert (
        resolve_namespace(
            entries, email="shared@example.com", email_verified=True, sub="sub-shared"
        )
        is None
    )


def test_ensure_owned_namespace_rejects_other_namespaces() -> None:
    ensure_owned_namespace("alice", "alice")
    with pytest.raises(NamespaceOwnershipError):
        ensure_owned_namespace("alice", "bob")
