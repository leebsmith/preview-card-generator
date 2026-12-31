"""Pure namespace ownership directory rules.

The directory maps each admitted Google subject (``owner_sub``) to exactly one
namespace slug. It is stored separately from the public content bucket and is
the authorization source of truth for namespace membership.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from ograph.domain.cards import CardValidationError, validate_user

DIRECTORY_SCHEMA = 1


class NamespaceDirectoryError(ValueError):
    """Base error for malformed namespace directory state."""


class NamespaceValidationError(NamespaceDirectoryError):
    """Raised when a proposed namespace slug or owner is invalid."""


class NamespaceConflictError(NamespaceDirectoryError):
    """Raised when a namespace slug or owner is already registered."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize a conflict with a stable code.

        Args:
            code: Conflict identifier (``slug_taken`` or ``owner_taken``).
            message: Human-readable conflict description.
        """
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class NamespaceRecord:
    """One namespace ownership record.

    Attributes:
        slug: Validated public namespace slug.
        owner_sub: Verified Google subject that owns the namespace.
        created_at: Unix timestamp when the record was created.
    """

    slug: str
    owner_sub: str
    created_at: float


def validate_namespace_slug(slug: str) -> str:
    """Validate a proposed public namespace slug.

    Args:
        slug: Candidate namespace slug.

    Returns:
        Validated slug.

    Raises:
        NamespaceValidationError: If the slug is not a valid namespace token.
    """
    if not isinstance(slug, str) or not slug.strip():
        raise NamespaceValidationError("namespace slug is required")
    candidate = slug.strip()
    try:
        return validate_user(candidate)
    except CardValidationError as exc:
        raise NamespaceValidationError("namespace slug must match ^[a-z0-9-]+$") from exc


def decode_namespace_directory(data: bytes | None) -> dict[str, NamespaceRecord]:
    """Decode the persisted namespace directory JSON payload.

    An absent payload yields an empty directory. Malformed JSON, unsupported
    schema versions, invalid slugs, duplicate owners, or conflicting records
    fail closed.

    Args:
        data: Raw directory bytes, or ``None`` when no directory exists.

    Returns:
        Mapping of namespace slug to ``NamespaceRecord``.

    Raises:
        NamespaceDirectoryError: If the directory payload is malformed.
    """
    if data is None:
        return {}
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NamespaceDirectoryError("namespace directory is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict) or set(parsed) != {"schema", "namespaces"}:
        raise NamespaceDirectoryError("namespace directory must contain schema and namespaces")
    if isinstance(parsed["schema"], bool) or parsed["schema"] != DIRECTORY_SCHEMA:
        raise NamespaceDirectoryError("namespace directory schema is unsupported")
    raw_namespaces = parsed["namespaces"]
    if not isinstance(raw_namespaces, dict):
        raise NamespaceDirectoryError("namespace directory namespaces must be an object")
    records: dict[str, NamespaceRecord] = {}
    owners: set[str] = set()
    for slug, raw_record in raw_namespaces.items():
        validated_slug = validate_namespace_slug(slug)
        if not isinstance(raw_record, dict) or set(raw_record) != {"owner_sub", "created_at"}:
            raise NamespaceDirectoryError("namespace record has an invalid shape")
        owner_sub = raw_record["owner_sub"]
        created_at = raw_record["created_at"]
        if not isinstance(owner_sub, str) or not owner_sub.strip():
            raise NamespaceDirectoryError("namespace record owner_sub is invalid")
        if isinstance(created_at, bool) or not isinstance(created_at, (int, float)):
            raise NamespaceDirectoryError("namespace record created_at is invalid")
        if owner_sub in owners:
            raise NamespaceDirectoryError("namespace directory has duplicate owners")
        owners.add(owner_sub)
        records[validated_slug] = NamespaceRecord(
            slug=validated_slug,
            owner_sub=owner_sub.strip(),
            created_at=float(created_at),
        )
    return records


def encode_namespace_directory(records: Mapping[str, NamespaceRecord]) -> bytes:
    """Serialize namespace records into the persisted directory payload.

    Args:
        records: Mapping of namespace slug to ``NamespaceRecord``.

    Returns:
        UTF-8 JSON bytes with a stable key order.
    """
    payload = {
        "schema": DIRECTORY_SCHEMA,
        "namespaces": {
            slug: {"owner_sub": record.owner_sub, "created_at": record.created_at}
            for slug, record in sorted(records.items())
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def find_namespace_by_owner(
    records: Mapping[str, NamespaceRecord], owner_sub: str
) -> NamespaceRecord | None:
    """Return the unique namespace owned by ``owner_sub``.

    Args:
        records: Current namespace directory records.
        owner_sub: Verified Google subject identifier.

    Returns:
        Matching ``NamespaceRecord`` or ``None`` when the owner has none.
    """
    for record in records.values():
        if record.owner_sub == owner_sub:
            return record
    return None


def plan_namespace_creation(
    records: Mapping[str, NamespaceRecord],
    *,
    slug: str,
    owner_sub: str,
    created_at: float,
) -> dict[str, NamespaceRecord]:
    """Plan adding one namespace while enforcing both uniqueness invariants.

    Args:
        records: Current namespace directory records.
        slug: Proposed namespace slug.
        owner_sub: Verified Google subject that will own the namespace.
        created_at: Creation timestamp to persist.

    Returns:
        New directory mapping including the created record.

    Raises:
        NamespaceValidationError: If the slug or owner is invalid.
        NamespaceConflictError: If the slug or owner is already registered.
    """
    validated_slug = validate_namespace_slug(slug)
    if not isinstance(owner_sub, str) or not owner_sub.strip():
        raise NamespaceValidationError("namespace owner is required")
    owner = owner_sub.strip()
    if validated_slug in records:
        raise NamespaceConflictError("slug_taken", "namespace slug is already in use")
    if find_namespace_by_owner(records, owner) is not None:
        raise NamespaceConflictError("owner_taken", "principal already owns a namespace")
    updated = dict(records)
    updated[validated_slug] = NamespaceRecord(
        slug=validated_slug, owner_sub=owner, created_at=float(created_at)
    )
    return updated


def plan_namespace_deletion(
    records: Mapping[str, NamespaceRecord], owner_sub: str
) -> dict[str, NamespaceRecord]:
    """Plan removing the namespace owned by ``owner_sub`` if present.

    Args:
        records: Current namespace directory records.
        owner_sub: Verified Google subject identifier.

    Returns:
        New directory mapping without that owner's namespace.
    """
    updated = {slug: record for slug, record in records.items() if record.owner_sub != owner_sub}
    return updated
