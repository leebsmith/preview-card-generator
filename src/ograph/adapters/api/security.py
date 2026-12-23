"""Signed session cookies, CSRF tokens, and security/cache headers."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import Response
from itsdangerous import BadData, URLSafeTimedSerializer

from ograph.adapters.api.config import ApiSettings

SESSION_COOKIE_NAME = "ograph_session"
SESSION_SALT = "ograph-session-v1"
SESSION_VERSION = 1

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "script-src 'self' https://accounts.google.com/gsi/client",
        "frame-src https://accounts.google.com/gsi/",
        "connect-src 'self' https://accounts.google.com/gsi/",
        "style-src 'self' https://accounts.google.com/gsi/style",
        "img-src 'self' data: https://ograph.blog",
    ]
)


@dataclass(frozen=True)
class SessionPayload:
    """Decoded signed session payload.

    Attributes:
        email: Verified normalized email.
        sub: Google subject identifier.
        namespace_slug: Authorized public namespace prefix.
        csrf_token: Per-session CSRF token.
    """

    email: str
    sub: str
    namespace_slug: str
    csrf_token: str


def new_csrf_token() -> str:
    """Generate a cryptographically random URL-safe CSRF token.

    Returns:
        Random token string.
    """
    return secrets.token_urlsafe(32)


def create_session_token(secret: str, payload: SessionPayload) -> str:
    """Serialize and sign a session payload into a cookie value.

    Args:
        secret: Session signing secret.
        payload: Session payload to sign.

    Returns:
        Signed URL-safe session token string.
    """
    serializer = URLSafeTimedSerializer(secret, salt=SESSION_SALT)
    data: dict[str, Any] = {
        "v": SESSION_VERSION,
        "email": payload.email,
        "sub": payload.sub,
        "namespace_slug": payload.namespace_slug,
        "csrf": payload.csrf_token,
    }
    return str(serializer.dumps(data))


def load_session_token(secret: str, token: str, *, max_age: int) -> SessionPayload | None:
    """Verify and decode a signed session token.

    Args:
        secret: Session signing secret.
        token: Cookie token string.
        max_age: Maximum accepted age in seconds.

    Returns:
        Decoded ``SessionPayload``, or ``None`` when invalid/expired/malformed.
    """
    if not token:
        return None
    serializer = URLSafeTimedSerializer(secret, salt=SESSION_SALT)
    try:
        data: Any = serializer.loads(token, max_age=max_age)
    except (BadData, ValueError, TypeError):
        return None
    if not isinstance(data, Mapping) or data.get("v") != SESSION_VERSION:
        return None
    email = data.get("email")
    sub = data.get("sub")
    namespace_slug = data.get("namespace_slug")
    csrf = data.get("csrf")
    if not all(isinstance(value, str) and value for value in (email, sub, namespace_slug, csrf)):
        return None
    return SessionPayload(
        email=str(email),
        sub=str(sub),
        namespace_slug=str(namespace_slug),
        csrf_token=str(csrf),
    )


def csrf_token_matches(expected: str, provided: str | None) -> bool:
    """Compare the session CSRF token with the request header token.

    Args:
        expected: CSRF token stored in the signed session.
        provided: Incoming ``X-CSRF-Token`` header value, if any.

    Returns:
        True only when both non-empty tokens match in constant time.
    """
    if not isinstance(expected, str) or not expected:
        return False
    if not isinstance(provided, str) or not provided:
        return False
    return secrets.compare_digest(expected, provided)


def set_session_cookie(response: Response, token: str, settings: ApiSettings) -> None:
    """Attach the signed session cookie to a response.

    Args:
        response: Response object to modify.
        token: Signed session token.
        settings: Runtime settings controlling TTL and Secure attribute.
    """
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, settings: ApiSettings) -> None:
    """Delete the session cookie on a response using matching attributes.

    Args:
        response: Response object to modify.
        settings: Runtime settings controlling Secure attribute.
    """
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def security_headers() -> dict[str, str]:
    """Build baseline security headers for every response.

    Returns:
        Header mapping including COOP, CSP, nosniff, and referrer policy.
    """
    return {
        "Content-Security-Policy": CONTENT_SECURITY_POLICY,
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Content-Type-Options": "nosniff",
    }


def cache_control_for_path(path: str) -> str:
    """Return the Cache-Control policy for a request path.

    Args:
        path: URL path.

    Returns:
        ``no-store`` for API and HTML responses; ``no-cache`` for unversioned
        static assets; ``no-store`` otherwise.
    """
    if path.startswith("/static/"):
        return "no-cache"
    return "no-store"
