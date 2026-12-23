"""Unit tests for session signing, CSRF, and security header helpers."""

from __future__ import annotations

from fastapi import Response

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.security import (
    CONTENT_SECURITY_POLICY,
    SESSION_COOKIE_NAME,
    SessionPayload,
    cache_control_for_path,
    clear_session_cookie,
    create_session_token,
    csrf_token_matches,
    load_session_token,
    new_csrf_token,
    security_headers,
    set_session_cookie,
)
from ograph.domain.identity import parse_allowlist

SECRET = "test-session-secret-0123456789abcdef"


def _payload() -> SessionPayload:
    return SessionPayload(
        email="alice@example.com",
        sub="sub-alice",
        namespace_slug="alice",
        csrf_token="csrf-token",
    )


def test_session_token_roundtrip_and_rejection_paths() -> None:
    token = create_session_token(SECRET, _payload())
    loaded = load_session_token(SECRET, token, max_age=300)
    assert loaded == _payload()
    assert load_session_token("wrong-secret-0123456789abcdef00", token, max_age=300) is None
    assert load_session_token(SECRET, token + "x", max_age=300) is None
    assert load_session_token(SECRET, token, max_age=-1) is None
    assert load_session_token(SECRET, "", max_age=300) is None


def test_csrf_token_comparison_requires_exact_nonempty_match() -> None:
    token = new_csrf_token()
    assert len(token) >= 32
    assert csrf_token_matches(token, token)
    assert not csrf_token_matches(token, token + "x")
    assert not csrf_token_matches(token, None)
    assert not csrf_token_matches("", "")


def test_security_headers_keep_strict_csp_and_coop() -> None:
    headers = security_headers()
    csp = headers["Content-Security-Policy"]
    assert csp == CONTENT_SECURITY_POLICY
    assert headers["Cross-Origin-Opener-Policy"] == "same-origin-allow-popups"
    assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "'unsafe-eval'" not in csp
    assert "'unsafe-inline'" not in csp
    for directive in (
        "default-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "script-src 'self' https://accounts.google.com/gsi/client",
        "frame-src https://accounts.google.com/gsi/",
        "connect-src 'self' https://accounts.google.com/gsi/",
        "style-src 'self' https://accounts.google.com/gsi/style",
    ):
        assert directive in csp


def test_cache_control_policy_by_path() -> None:
    assert cache_control_for_path("/") == "no-store"
    assert cache_control_for_path("/api/session") == "no-store"
    assert cache_control_for_path("/static/js/app.js") == "no-cache"


def test_session_cookie_attributes_and_clearing() -> None:
    settings = ApiSettings(
        base_url="https://ograph.blog",
        app_origin="http://localhost:8000",
        google_client_id="client",
        allowlist=parse_allowlist('[{"namespace_slug":"alice","email":"a@example.com"}]'),
        session_secret=SECRET,
        session_ttl_seconds=28800,
        session_cookie_secure=True,
    )
    response = Response()
    set_session_cookie(response, "signed-token", settings)
    header = response.headers["set-cookie"]
    assert header.startswith(f"{SESSION_COOKIE_NAME}=signed-token;")
    assert "HttpOnly" in header
    assert "Max-Age=28800" in header
    assert "Path=/" in header
    assert "SameSite=lax" in header
    assert "Secure" in header

    insecure = ApiSettings(
        base_url="https://ograph.blog",
        app_origin="http://localhost:8000",
        google_client_id="client",
        allowlist=parse_allowlist('[{"namespace_slug":"alice","email":"a@example.com"}]'),
        session_secret=SECRET,
        session_cookie_secure=False,
    )
    response2 = Response()
    set_session_cookie(response2, "signed-token", insecure)
    assert "Secure" not in response2.headers["set-cookie"]

    clear = Response()
    clear_session_cookie(clear, settings)
    assert "Max-Age=0" in clear.headers["set-cookie"]
