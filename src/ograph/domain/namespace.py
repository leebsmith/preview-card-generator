"""Pure namespace scaffolding marker rules for non-destructive onboarding.

Namespace initialization writes only the reserved ``_namespace.json`` marker
with the unconditional schema body ``{"schema": 1}`` and never lists, deletes,
or rewrites other objects.
"""

from __future__ import annotations

import json

from ograph.domain.cards import validate_user

NAMESPACE_MARKER_FILENAME = "_namespace.json"
NAMESPACE_MARKER_SCHEMA = 1
NAMESPACE_MARKER_BODY = '{"schema": 1}'
NAMESPACE_MARKER_CONTENT_TYPE = "application/json"
NAMESPACE_MARKER_CACHE_CONTROL = "public, max-age=60"
NAMESPACE_LOCK_PREFIX = "_locks"


class NamespaceMarkerError(ValueError):
    """Raised when an existing namespace marker is malformed or unsupported."""


def namespace_marker_key(user: str) -> str:
    """Return the bucket key for a user namespace's onboarding marker.

    Args:
        user: Validated namespace slug.

    Returns:
        Bucket key ``<user>/_namespace.json``.
    """
    return f"{validate_user(user)}/{NAMESPACE_MARKER_FILENAME}"


def namespace_lock_key(user: str) -> str:
    """Return the bucket key for a namespace's mutation lock object.

    Args:
        user: Validated namespace slug.

    Returns:
        Reserved lock key ``_locks/<user>.lock``.
    """
    return f"{NAMESPACE_LOCK_PREFIX}/{validate_user(user)}.lock"


def namespace_marker_payload() -> bytes:
    """Return the exact marker body bytes written during onboarding.

    Returns:
        UTF-8 bytes for the unconditional JSON body ``{"schema": 1}``.
    """
    return NAMESPACE_MARKER_BODY.encode("utf-8")


def validate_namespace_marker(data: bytes) -> None:
    """Validate an existing namespace marker payload.

    Accepts only a JSON object containing exactly an integer ``schema`` value of
    ``1``; malformed JSON, extra keys, or unsupported schema versions fail
    closed.

    Args:
        data: Existing marker object bytes.

    Raises:
        NamespaceMarkerError: If the marker is malformed or unsupported.
    """
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NamespaceMarkerError("namespace marker is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict) or set(parsed) != {"schema"}:
        raise NamespaceMarkerError("namespace marker must contain only a schema field")
    schema = parsed["schema"]
    if isinstance(schema, bool) or not isinstance(schema, int) or schema != NAMESPACE_MARKER_SCHEMA:
        raise NamespaceMarkerError("namespace marker schema is unsupported")
