"""FastAPI dependencies for session validation and namespace ownership."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.security import SESSION_COOKIE_NAME, load_session_token
from ograph.adapters.gcs import (
    NamespaceLockHandle,
    StorageError,
    acquire_namespace_lock,
    release_namespace_lock,
)
from ograph.adapters.namespace_directory import NamespaceDirectoryStorageError
from ograph.domain.identity import resolve_admission
from ograph.domain.namespace import namespace_marker_key

SESSION_EXPIRED_MESSAGE = (
    "Your session expired — sign in again to continue. Unsaved form entries were not kept."
)


@dataclass(frozen=True)
class SessionContext:
    """Validated authenticated session context derived from the signed cookie.

    Attributes:
        email: Verified normalized email.
        sub: Google subject identifier.
        namespace_slug: Revalidated public namespace prefix.
        csrf_token: Per-session CSRF token.
    """

    email: str
    sub: str
    namespace_slug: str
    csrf_token: str


@dataclass(frozen=True)
class SessionIdentity:
    """Verified principal identity decoded from a signed session cookie.

    Attributes:
        email: Verified normalized email.
        sub: Google subject identifier.
        csrf_token: Per-session CSRF token.
    """

    email: str
    sub: str
    csrf_token: str


@dataclass(frozen=True)
class SessionResolution:
    """Result of resolving a request's session cookie.

    Attributes:
        identity: Validated principal identity, or ``None``.
        clear_cookie: Whether the response should clear the cookie.
    """

    identity: SessionIdentity | None
    clear_cookie: bool


def resolve_session(request: Request, settings: ApiSettings) -> SessionResolution:
    """Resolve and strictly revalidate the signed session cookie.

    Invalid or expired tokens and principals no longer admitted by the
    allowlist are rejected. Namespace ownership is resolved separately from the
    private namespace directory; the cookie never stores a namespace slug.

    Args:
        request: Incoming HTTP request.
        settings: Runtime settings including allowlist and signing secret.

    Returns:
        Resolution with verified principal identity or rejection/clear-cookie flag.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return SessionResolution(None, False)
    payload = load_session_token(
        settings.session_secret,
        token,
        max_age=settings.session_ttl_seconds,
    )
    if payload is None:
        return SessionResolution(None, True)
    entry = resolve_admission(
        settings.allowlist,
        email=payload.email,
        email_verified=True,
        sub=payload.sub,
    )
    if entry is None:
        return SessionResolution(None, True)
    return SessionResolution(
        SessionIdentity(
            email=payload.email,
            sub=payload.sub,
            csrf_token=payload.csrf_token,
        ),
        False,
    )


def session_context_for(request: Request, identity: SessionIdentity) -> SessionContext | None:
    """Resolve the principal's owned namespace into a session context.

    Args:
        request: Incoming HTTP request carrying the private namespace directory.
        identity: Verified principal identity from the signed cookie.

    Returns:
        Session context including the owned namespace slug, or ``None`` when the
        principal has no namespace directory record.

    Raises:
        ApiError: HTTP 503 when the namespace directory is unavailable.
    """
    directory = request.app.state.namespace_directory
    try:
        record = directory.get_by_owner(identity.sub)
    except NamespaceDirectoryStorageError as exc:
        raise ApiError(503, "directory_unavailable", "Namespace lookup is unavailable.") from exc
    if record is None:
        return None
    return SessionContext(
        email=identity.email,
        sub=identity.sub,
        namespace_slug=record.slug,
        csrf_token=identity.csrf_token,
    )


def require_session(request: Request) -> SessionContext:
    """Dependency requiring a valid authenticated session.

    Args:
        request: Incoming HTTP request.

    Returns:
        Validated session context.

    Raises:
        ApiError: HTTP 401 when no valid session is available; carries
            ``clear_session_cookie`` so the exception handler clears rejected
            session cookies on the emitted response.
    """
    settings: ApiSettings = request.app.state.settings
    resolution = resolve_session(request, settings)
    if resolution.identity is None:
        raise ApiError(
            401,
            "unauthenticated",
            SESSION_EXPIRED_MESSAGE,
            clear_session_cookie=resolution.clear_cookie,
        )
    context = session_context_for(request, resolution.identity)
    if context is None:
        raise ApiError(
            401,
            "unauthenticated",
            SESSION_EXPIRED_MESSAGE,
            clear_session_cookie=True,
        )
    return context


def namespace_write_lock(
    request: Request,
    session: Annotated[SessionContext, Depends(require_session)],
) -> Iterator[NamespaceLockHandle]:
    """FastAPI dependency acquiring the per-namespace mutation lock.

    Args:
        request: Incoming HTTP request carrying app storage state.
        session: Validated authenticated session context.

    Yields:
        Acquired namespace lock handle.

    Raises:
        NamespaceLockBusyError: If another mutation currently holds the lock.
        ApiError: HTTP 401 when a protected mutation's namespace marker is
            absent after the lock is acquired (stale post-deletion session).
    """
    storage = request.app.state.storage
    handle = acquire_namespace_lock(storage, session.namespace_slug)
    try:
        if request.url.path != "/api/account/delete":
            try:
                marker = storage.head(namespace_marker_key(session.namespace_slug))
            except StorageError as exc:
                raise ApiError(500, "storage_failure", str(exc)) from exc
            if marker is None:
                raise ApiError(
                    401,
                    "unauthenticated",
                    SESSION_EXPIRED_MESSAGE,
                    clear_session_cookie=True,
                )
        yield handle
    finally:
        release_namespace_lock(storage, handle)
