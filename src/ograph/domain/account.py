"""Pure account-deletion planning and key classification rules."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import quote

from ograph.domain.cards import CardValidationError, validate_user

NAMESPACE_MARKER_NAME = "_namespace.json"


class AccountDeletionError(ValueError):
    """Raised when account deletion planning or execution cannot complete safely."""

    def __init__(self, message: str, *, removed_count: int = 0) -> None:
        """Initialize the account deletion error.

        Args:
            message: Sanitized user-facing error message.
            removed_count: Number of objects deleted before failure.
        """
        super().__init__(message)
        self.code = "account_deletion_failed"
        self.message = message
        self.removed_count = removed_count


@dataclass(frozen=True)
class AccountDeletionPlan:
    """Ordered account teardown plan with marker-last and purge URLs.

    Attributes:
        user: Validated namespace slug.
        prefix: Trailing-slash owned prefix used for isolation/verification.
        marker_key: `<user>/_namespace.json` key reserved for last deletion.
        marker_generation: Generation of the marker, or None if absent.
        delete_steps: Ordered non-marker (key, generation) pairs.
        purge_urls: Sorted public asset URLs suitable for percent-safe purge.
        object_count: Number of objects covered by deletion (including marker).
    """

    user: str
    prefix: str
    marker_key: str
    marker_generation: int | None
    delete_steps: tuple[tuple[str, int], ...]
    purge_urls: tuple[str, ...]
    object_count: int


def _safe_public_url(base_url: str, user: str, relative: str) -> str | None:
    """Derive a public URL for one owned relative key without raising.

    Args:
        base_url: Normalized public origin.
        user: Validated namespace slug.
        relative: Key portion after `<user>/`.

    Returns:
        Percent-safe public URL, or ``None`` for folders/markers/unknown shapes.
    """
    if not relative or relative.endswith("/") or relative == NAMESPACE_MARKER_NAME:
        return None
    parts = relative.split("/")
    if len(parts) != 2:
        return None
    folder, filename = parts
    if not filename or ".." in filename or "\\" in filename or "\x00" in filename:
        return None
    if folder == "cards" and filename.endswith(".html"):
        pass
    elif folder in {"content", "_staging"} and filename.endswith(".pdf"):
        pass
    elif folder == "card_art":
        pass
    else:
        return None
    encoded = quote(filename, safe="A-Za-z0-9._-")
    return f"{base_url}/{user}/{folder}/{encoded}"


def plan_account_deletion(
    namespace_slug: str,
    objects: Mapping[str, int] | Iterable[tuple[str, int]],
    base_url: str,
) -> AccountDeletionPlan:
    """Build a marker-last teardown plan for exactly one namespace prefix.

    Enforces trailing-slash isolation (``alice/`` never matches ``alice-2/...``),
    deletes every owned object (including folder markers and legacy/nested
    keys), places `_namespace.json` last, and derives percent-safe purge URLs
    only for recognized public asset objects.

    Args:
        namespace_slug: Owned namespace slug.
        objects: Mapping or iterable of `(object_key, generation)` pairs.
        base_url: Public origin for purge URLs.

    Returns:
        ``AccountDeletionPlan``.

    Raises:
        AccountDeletionError: If any key escapes the owned prefix.
        CardValidationError: If namespace or base URL is invalid.
    """
    user = validate_user(namespace_slug)
    prefix = f"{user}/"
    if not isinstance(base_url, str):
        raise CardValidationError("invalid_base_url", "base_url must be a string")
    normalized_base = base_url.rstrip("/")
    if not normalized_base.startswith(("http://", "https://")):
        raise CardValidationError(
            "invalid_base_url", "base_url must start with http:// or https://"
        )

    items = list(objects.items()) if isinstance(objects, Mapping) else list(objects)
    for key, _ in items:
        if not isinstance(key, str) or not key.startswith(prefix):
            raise AccountDeletionError(
                "Account deletion aborted: owned object listing contained an unexpected key."
            )
        if "\\" in key or "\x00" in key:
            raise AccountDeletionError(
                "Account deletion aborted: unsafe owned object key encountered."
            )

    marker_key = f"{prefix}{NAMESPACE_MARKER_NAME}"
    marker_generation: int | None = None
    non_marker: list[tuple[str, int]] = []
    purge_urls: set[str] = set()
    for key, generation in sorted(items, key=lambda item: item[0]):
        if key == marker_key:
            marker_generation = int(generation)
            continue
        non_marker.append((key, int(generation)))
        relative = key[len(prefix) :]
        url = _safe_public_url(normalized_base, user, relative)
        if url is not None:
            purge_urls.add(url)

    return AccountDeletionPlan(
        user=user,
        prefix=prefix,
        marker_key=marker_key,
        marker_generation=marker_generation,
        delete_steps=tuple(non_marker),
        purge_urls=tuple(sorted(purge_urls)),
        object_count=len(non_marker) + (1 if marker_generation is not None else 0),
    )
