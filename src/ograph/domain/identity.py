"""Pure identity allowlist parsing, resolution, and namespace ownership rules.

The allowlist is configured server-side as JSON and maps verified Google
identity attributes (email and/or canonical ``sub``) to one strict public
``namespace_slug``. Raw emails never become storage paths.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ograph.domain.cards import CardValidationError, validate_user

ALLOWED_ALLOWLIST_KEYS = frozenset({"namespace_slug", "email", "sub"})


class AllowlistConfigError(ValueError):
    """Raised when the allowlist configuration is malformed or conflicting."""


class NamespaceOwnershipError(PermissionError):
    """Raised when a request targets a namespace other than the session's."""


@dataclass(frozen=True)
class AllowlistEntry:
    """One allowlisted identity mapped to a public namespace slug.

    Attributes:
        namespace_slug: Validated public namespace prefix.
        email: Normalized lowercase verified email, or ``None`` if sub-only.
        sub: Optional canonical Google subject identifier.
    """

    namespace_slug: str
    email: str | None = None
    sub: str | None = None


def _normalize_email(value: object, *, context: str) -> str:
    """Normalize and minimally validate an email identifier.

    Args:
        value: Candidate email value.
        context: Description used in error messages.

    Returns:
        Stripped lowercase email string.

    Raises:
        AllowlistConfigError: If the value is not a plausible non-empty email.
    """
    if not isinstance(value, str) or not value.strip():
        raise AllowlistConfigError(f"{context}: email must be a non-empty string")
    normalized = value.strip().lower()
    if normalized.count("@") != 1:
        raise AllowlistConfigError(f"{context}: email must contain exactly one @")
    local, domain = normalized.split("@", 1)
    if not local or not domain or any(char.isspace() for char in normalized):
        raise AllowlistConfigError(f"{context}: email is invalid")
    return normalized


def _normalize_sub(value: object, *, context: str) -> str:
    """Validate a canonical Google subject identifier.

    Args:
        value: Candidate subject string.
        context: Description used in error messages.

    Returns:
        Stripped subject string.

    Raises:
        AllowlistConfigError: If the subject is not a non-empty string.
    """
    if not isinstance(value, str) or not value.strip():
        raise AllowlistConfigError(f"{context}: sub must be a non-empty string")
    return value.strip()


def parse_allowlist(raw_json: str) -> tuple[AllowlistEntry, ...]:
    """Parse and validate the allowlist JSON configuration.

    Rejects non-list roots, non-object entries, unknown keys, missing identity
    keys, invalid or reserved namespace slugs, and duplicate namespace slugs,
    case-insensitive emails, or sub identifiers. Fails closed on any error.

    Args:
        raw_json: JSON array string of allowlist entries.

    Returns:
        Immutable tuple of validated ``AllowlistEntry`` objects.

    Raises:
        AllowlistConfigError: If the JSON or any entry is invalid or duplicated.
    """
    if not isinstance(raw_json, str) or not raw_json.strip():
        raise AllowlistConfigError("allowlist configuration must be a JSON array")
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise AllowlistConfigError(f"allowlist is not valid JSON: {exc}") from exc
    if not isinstance(parsed, list):
        raise AllowlistConfigError("allowlist must be a JSON array")

    entries: list[AllowlistEntry] = []
    seen_slugs: set[str] = set()
    seen_emails: set[str] = set()
    seen_subs: set[str] = set()

    for index, item in enumerate(parsed):
        context = f"allowlist entry {index}"
        if not isinstance(item, dict):
            raise AllowlistConfigError(f"{context}: entry must be an object")
        unknown = set(item) - ALLOWED_ALLOWLIST_KEYS
        if unknown:
            raise AllowlistConfigError(f"{context}: unknown keys: {', '.join(sorted(unknown))}")
        if "namespace_slug" not in item:
            raise AllowlistConfigError(f"{context}: namespace_slug is required")
        raw_slug = item["namespace_slug"]
        if not isinstance(raw_slug, str):
            raise AllowlistConfigError(f"{context}: namespace_slug must be a string")
        try:
            namespace_slug = validate_user(raw_slug)
        except CardValidationError as exc:
            raise AllowlistConfigError(
                f"{context}: namespace_slug must match ^[a-z0-9-]+$"
            ) from exc
        if namespace_slug in seen_slugs:
            raise AllowlistConfigError(f"{context}: duplicate namespace_slug {namespace_slug!r}")

        email: str | None = None
        if "email" in item:
            email = _normalize_email(item["email"], context=context)
            if email in seen_emails:
                raise AllowlistConfigError(f"{context}: duplicate email")
        sub: str | None = None
        if "sub" in item:
            sub = _normalize_sub(item["sub"], context=context)
            if sub in seen_subs:
                raise AllowlistConfigError(f"{context}: duplicate sub")
        if email is None and sub is None:
            raise AllowlistConfigError(f"{context}: email or sub is required")

        seen_slugs.add(namespace_slug)
        if email is not None:
            seen_emails.add(email)
        if sub is not None:
            seen_subs.add(sub)
        entries.append(AllowlistEntry(namespace_slug=namespace_slug, email=email, sub=sub))

    return tuple(entries)


def resolve_namespace(
    entries: tuple[AllowlistEntry, ...],
    *,
    email: str,
    email_verified: bool,
    sub: str | None,
) -> AllowlistEntry | None:
    """Resolve a verified Google identity to one allowlist entry.

    Requires ``email_verified is True`` strictly. Email comparison is
    case-insensitive; when an entry specifies ``sub``, the token must carry the
    exact matching ``sub`` (email alone never bypasses a mismatched sub).
    Zero or multiple matching entries fail closed by returning ``None``.

    Args:
        entries: Parsed allowlist entries.
        email: Verified email claim from the ID token.
        email_verified: Whether the token asserts a verified email; must be True.
        sub: Canonical subject identifier from the token, if present.

    Returns:
        The uniquely matched ``AllowlistEntry``, or ``None`` if unresolved or
        conflicting.
    """
    if email_verified is not True:
        return None
    if not isinstance(email, str) or not email.strip():
        return None
    normalized_email = email.strip().lower()
    token_sub = sub.strip() if isinstance(sub, str) and sub.strip() else None

    matches: list[AllowlistEntry] = []
    for entry in entries:
        email_matches = entry.email is not None and entry.email == normalized_email
        sub_matches = entry.sub is not None and token_sub is not None and entry.sub == token_sub
        if entry.email is not None and entry.sub is not None:
            matched = email_matches and sub_matches
        elif entry.email is not None:
            matched = email_matches
        else:
            matched = sub_matches
        if matched:
            matches.append(entry)

    if len(matches) != 1:
        return None
    return matches[0]


def ensure_owned_namespace(session_namespace: str, target_namespace: str) -> None:
    """Ensure a target namespace matches the authenticated session namespace.

    Args:
        session_namespace: Namespace slug derived from the verified session.
        target_namespace: Namespace slug targeted by an operation.

    Raises:
        NamespaceOwnershipError: If the target is any other namespace.
    """
    if session_namespace != target_namespace:
        raise NamespaceOwnershipError("cross-namespace access is not allowed")
