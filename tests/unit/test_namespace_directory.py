"""Unit tests for pure namespace directory and ownership rules."""

from __future__ import annotations

import json

import pytest

from ograph.domain.namespace_directory import (
    NamespaceConflictError,
    NamespaceDirectoryError,
    NamespaceRecord,
    NamespaceValidationError,
    decode_namespace_directory,
    encode_namespace_directory,
    find_namespace_by_owner,
    plan_namespace_creation,
    plan_namespace_deletion,
)


def test_directory_roundtrip_and_owner_lookup() -> None:
    records = plan_namespace_creation({}, slug="alice", owner_sub="sub-alice", created_at=10.0)
    encoded = encode_namespace_directory(records)
    decoded = decode_namespace_directory(encoded)
    assert decoded == {
        "alice": NamespaceRecord(slug="alice", owner_sub="sub-alice", created_at=10.0)
    }
    assert find_namespace_by_owner(decoded, "sub-alice") == decoded["alice"]
    assert find_namespace_by_owner(decoded, "sub-bob") is None
    assert decode_namespace_directory(None) == {}


def test_directory_enforces_unique_slug_and_single_namespace_per_owner() -> None:
    records = plan_namespace_creation({}, slug="alice", owner_sub="sub-alice", created_at=1.0)
    with pytest.raises(NamespaceConflictError) as slug_error:
        plan_namespace_creation(records, slug="alice", owner_sub="sub-bob", created_at=2.0)
    assert slug_error.value.code == "slug_taken"
    with pytest.raises(NamespaceConflictError) as owner_error:
        plan_namespace_creation(records, slug="alice-2", owner_sub="sub-alice", created_at=2.0)
    assert owner_error.value.code == "owner_taken"


def test_directory_deletion_is_idempotent() -> None:
    records = plan_namespace_creation({}, slug="alice", owner_sub="sub-alice", created_at=1.0)
    assert plan_namespace_deletion(records, "sub-alice") == {}
    assert plan_namespace_deletion({}, "sub-alice") == {}


@pytest.mark.parametrize("slug", ["", "Alice", "_bad", "two words", "slash/name"])
def test_directory_rejects_invalid_slugs(slug: str) -> None:
    with pytest.raises(NamespaceValidationError):
        plan_namespace_creation({}, slug=slug, owner_sub="sub-alice", created_at=1.0)


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b"[]",
        b'{"schema":2,"namespaces":{}}',
        b'{"schema":1,"namespaces":{"Alice":{}}}',
        b'{"schema":1,"namespaces":{"alice":{"owner_sub":"","created_at":1}}}',
        (
            b'{"schema":1,"namespaces":{"alice":{"owner_sub":"same","created_at":1},'
            b'"bob":{"owner_sub":"same","created_at":1}}}'
        ),
    ],
)
def test_directory_decode_fails_closed_on_malformed_payload(payload: bytes) -> None:
    with pytest.raises(NamespaceDirectoryError):
        decode_namespace_directory(payload)


def test_encoded_directory_shape() -> None:
    records = {"alice": NamespaceRecord("alice", "sub-alice", 1.5)}
    parsed = json.loads(encode_namespace_directory(records))
    assert parsed == {
        "schema": 1,
        "namespaces": {"alice": {"owner_sub": "sub-alice", "created_at": 1.5}},
    }
