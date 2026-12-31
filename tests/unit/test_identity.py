"""Unit tests for pure admission allowlist and namespace ownership rules."""

from __future__ import annotations

import pytest

from ograph.domain.identity import (
    AllowlistConfigError,
    AllowlistEntry,
    NamespaceOwnershipError,
    ensure_owned_namespace,
    parse_allowlist,
    resolve_admission,
)


def test_parse_allowlist_accepts_admission_only_and_legacy_slug() -> None:
    entries = parse_allowlist(
        "["
        '{"email":" Alice@Example.COM ","sub":"sub-alice"},'
        '{"email":"bob@example.com"},'
        '{"sub":"sub-carol"},'
        '{"namespace_slug":"legacy","email":"legacy@example.com","sub":"sub-legacy"}'
        "]"
    )
    assert entries == (
        AllowlistEntry("alice@example.com", "sub-alice", None),
        AllowlistEntry("bob@example.com", None, None),
        AllowlistEntry(None, "sub-carol", None),
        AllowlistEntry("legacy@example.com", "sub-legacy", "legacy"),
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{}",
        "not json",
        '[{"namespace_slug":"Alice","email":"alice@example.com"}]',
        '[{"namespace_slug":"_bad","email":"alice@example.com"}]',
        '[{"email":"alice@example.com","extra":1}]',
        '[{"namespace_slug":"alice"}]',
        '[{"namespace_slug":"alice","email":"not-an-email"}]',
        '[{"email":"a@example.com"}, {"email":"A@EXAMPLE.COM"}]',
        '[{"email":"a@example.com","sub":"same"},{"email":"b@example.com","sub":"same"}]',
        '[{"namespace_slug":"alice","email":"a@example.com"},'
        ' {"namespace_slug":"alice","email":"b@example.com"}]',
    ],
)
def test_parse_allowlist_rejects_invalid_configuration(raw: str) -> None:
    with pytest.raises(AllowlistConfigError):
        parse_allowlist(raw)


def test_resolve_requires_strict_verified_email_and_exact_sub() -> None:
    entries = (
        AllowlistEntry("alice@example.com", "sub-alice"),
        AllowlistEntry("bob@example.com"),
        AllowlistEntry(None, "sub-carol"),
    )
    assert (
        resolve_admission(
            entries, email=" ALICE@example.com ", email_verified=True, sub="sub-alice"
        )
        == entries[0]
    )
    assert (
        resolve_admission(entries, email="alice@example.com", email_verified=True, sub="wrong-sub")
        is None
    )
    assert (
        resolve_admission(entries, email="alice@example.com", email_verified=False, sub="sub-alice")
        is None
    )
    assert (
        resolve_admission(
            entries, email="alice@example.com", email_verified="true", sub="sub-alice"
        )
        is None
    )
    assert (
        resolve_admission(entries, email="bob@example.com", email_verified=True, sub="anything")
        == entries[1]
    )
    assert (
        resolve_admission(entries, email="other@example.com", email_verified=True, sub="sub-carol")
        == entries[2]
    )


def test_resolve_fails_closed_on_conflicting_matches() -> None:
    entries = (
        AllowlistEntry("shared@example.com"),
        AllowlistEntry(None, "sub-shared"),
    )
    assert (
        resolve_admission(
            entries, email="shared@example.com", email_verified=True, sub="sub-shared"
        )
        is None
    )


def test_ensure_owned_namespace_rejects_other_namespaces() -> None:
    ensure_owned_namespace("alice", "alice")
    with pytest.raises(NamespaceOwnershipError):
        ensure_owned_namespace("alice", "bob")
