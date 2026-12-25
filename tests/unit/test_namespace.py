"""Unit tests for pure namespace marker rules."""

from __future__ import annotations

import pytest

from ograph.domain.namespace import (
    NAMESPACE_MARKER_BODY,
    NamespaceMarkerError,
    namespace_marker_key,
    namespace_marker_payload,
    validate_namespace_marker,
)


def test_marker_key_and_exact_payload() -> None:
    assert namespace_marker_key("alice") == "alice/_namespace.json"
    assert NAMESPACE_MARKER_BODY == '{"schema": 1}'
    assert namespace_marker_payload() == b'{"schema": 1}'
    validate_namespace_marker(namespace_marker_payload())


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"schema": true}',
        b'{"schema": "1"}',
        b'{"schema": 2}',
        b'{"schema": 1, "extra": 1}',
    ],
)
def test_invalid_or_unsupported_markers_are_rejected(data: bytes) -> None:
    with pytest.raises(NamespaceMarkerError):
        validate_namespace_marker(data)


def test_namespace_lock_key_uses_reserved_root_and_validates_user() -> None:
    from ograph.domain.cards import CardValidationError
    from ograph.domain.namespace import namespace_lock_key

    assert namespace_lock_key("alice") == "_locks/alice.lock"
    try:
        namespace_lock_key("Bad_User")
    except CardValidationError:
        pass
    else:
        raise AssertionError("invalid namespace accepted")
