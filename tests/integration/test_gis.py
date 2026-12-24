"""Offline tests for the GIS adapter, verification wrapper, and fake verifier."""

from __future__ import annotations

import urllib.error

import pytest
from google.auth import exceptions as google_auth_exceptions

from ograph.adapters.gis import (
    CachingTransport,
    CaseInsensitiveHeaders,
    FakeGoogleTokenVerifier,
    GisServiceUnavailable,
    GisTokenInvalid,
    GoogleIdTokenVerifier,
    TransportResponse,
    UrllibTransport,
    VerifiedIdentity,
)


class _FakeUrlopenResponse:
    def __init__(self, status: int, headers: list[tuple[str, str]], data: bytes) -> None:
        self.status = status
        self.headers = headers
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def test_fake_verifier_returns_identity_and_typed_errors() -> None:
    identity = VerifiedIdentity("alice@example.com", True, "sub-alice")
    verifier = FakeGoogleTokenVerifier(
        {
            "good": identity,
            "invalid": GisTokenInvalid("bad token"),
            "service": GisServiceUnavailable("down"),
        }
    )
    assert verifier.verify("good") == identity
    with pytest.raises(GisTokenInvalid):
        verifier.verify("missing")
    with pytest.raises(GisTokenInvalid):
        verifier.verify("")
    with pytest.raises(GisTokenInvalid):
        verifier.verify("invalid")
    with pytest.raises(GisServiceUnavailable):
        verifier.verify("service")


@pytest.mark.parametrize("issuer", ["accounts.google.com", "https://accounts.google.com"])
def test_google_verifier_accepts_both_issuers_and_passes_audience(issuer: str) -> None:
    calls: list[dict[str, object]] = []

    def verify_function(token, transport, audience, clock_skew_in_seconds):
        calls.append(
            {
                "token": token,
                "transport": transport,
                "audience": audience,
                "skew": clock_skew_in_seconds,
            }
        )
        return {
            "iss": issuer,
            "email": " Alice@Example.COM ",
            "email_verified": True,
            "sub": "sub-alice",
        }

    verifier = GoogleIdTokenVerifier(
        "client-id",
        verify_function=verify_function,
        clock_skew_seconds=2,
    )
    identity = verifier.verify("token-value")
    assert identity == VerifiedIdentity("alice@example.com", True, "sub-alice")
    assert calls[0]["audience"] == "client-id"
    assert calls[0]["skew"] == 2
    assert isinstance(calls[0]["transport"], CachingTransport)


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "evil.example", "email": "a@example.com", "email_verified": True, "sub": "s"},
        {"iss": "accounts.google.com", "email": "", "email_verified": True, "sub": "s"},
        {
            "iss": "accounts.google.com",
            "email": "a@example.com",
            "email_verified": False,
            "sub": "s",
        },
        {
            "iss": "accounts.google.com",
            "email": "a@example.com",
            "email_verified": "true",
            "sub": "s",
        },
        {"iss": "accounts.google.com", "email": "a@example.com", "email_verified": True},
        {
            "iss": "accounts.google.com",
            "email": "a@example.com",
            "email_verified": True,
            "sub": " ",
        },
    ],
)
def test_google_verifier_rejects_invalid_claims(claims: dict[str, object]) -> None:
    verifier = GoogleIdTokenVerifier(
        "client-id",
        verify_function=lambda *args, **kwargs: claims,
    )
    with pytest.raises(GisTokenInvalid):
        verifier.verify("token")


def test_google_verifier_maps_errors_to_token_or_service_failures() -> None:
    def raising(exc):
        def inner(*args, **kwargs):
            raise exc

        return inner

    invalid_error = GoogleIdTokenVerifier(
        "client",
        verify_function=raising(ValueError("expired")),
    )
    with pytest.raises(GisTokenInvalid):
        invalid_error.verify("token")

    issuer_error = GoogleIdTokenVerifier(
        "client",
        verify_function=raising(google_auth_exceptions.GoogleAuthError("issuer")),
    )
    with pytest.raises(GisTokenInvalid):
        issuer_error.verify("token")

    transport_error = GoogleIdTokenVerifier(
        "client",
        verify_function=raising(google_auth_exceptions.TransportError("network")),
    )
    with pytest.raises(GisServiceUnavailable):
        transport_error.verify("token")

    unexpected_error = GoogleIdTokenVerifier(
        "client",
        verify_function=raising(RuntimeError("boom")),
    )
    with pytest.raises(GisServiceUnavailable):
        unexpected_error.verify("token")

    with pytest.raises(GisTokenInvalid):
        GoogleIdTokenVerifier("client", verify_function=lambda *a, **k: {}).verify("")


def test_transport_sets_timeout_and_case_insensitive_headers(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        seen["method"] = request.get_method()
        return _FakeUrlopenResponse(
            200,
            [("Cache-Control", "public, max-age=100")],
            b"{}",
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    transport = UrllibTransport(timeout=7.5)
    response = transport("https://accounts.google.com/certs", method="GET")
    assert seen == {
        "url": "https://accounts.google.com/certs",
        "timeout": 7.5,
        "method": "GET",
    }
    assert response.status == 200
    assert response.headers["cache-control"] == "public, max-age=100"
    assert response.headers.get("CACHE-CONTROL") == "public, max-age=100"
    assert "cache-control" in response.headers
    assert CaseInsensitiveHeaders([("X-Test", "value")]).items() == [("x-test", "value")]

    transport("https://accounts.google.com/certs", timeout=2.0)
    assert seen["timeout"] == 2.0


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("dns"),
        TimeoutError("slow"),
        urllib.error.HTTPError("https://example", 503, "down", {}, None),
    ],
)
def test_transport_maps_network_timeout_http_errors(monkeypatch, error) -> None:
    def fake_urlopen(request, timeout):
        raise error

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(GisServiceUnavailable):
        UrllibTransport()("https://accounts.google.com/certs")


def test_caching_transport_caches_success_respects_ttl_and_cache_control() -> None:
    now = [100.0]
    calls: list[str] = []

    def inner(url, **kwargs):
        del kwargs
        calls.append(url)
        return TransportResponse(
            status=200,
            headers=CaseInsensitiveHeaders([("Cache-Control", "public, max-age=1000")]),
            data=b"{}",
        )

    cache = CachingTransport(
        inner,
        default_ttl_seconds=60,
        max_ttl_seconds=120,
        clock=lambda: now[0],
    )
    cache("https://certs")
    cache("https://certs")
    assert calls == ["https://certs"]
    now[0] += 119
    cache("https://certs")
    assert calls == ["https://certs"]
    now[0] += 2
    cache("https://certs")
    assert calls == ["https://certs", "https://certs"]

    now = [200.0]
    calls.clear()

    def default_inner(url, **kwargs):
        del kwargs
        calls.append(url)
        return TransportResponse(
            status=200,
            headers=CaseInsensitiveHeaders([]),
            data=b"{}",
        )

    default_cache = CachingTransport(
        default_inner,
        default_ttl_seconds=60,
        max_ttl_seconds=120,
        clock=lambda: now[0],
    )
    default_cache("https://certs")
    now[0] += 59
    default_cache("https://certs")
    assert len(calls) == 1
    now[0] += 2
    default_cache("https://certs")
    assert len(calls) == 2

    def no_cache_inner(url, **kwargs):
        del kwargs
        calls.append(url)
        return TransportResponse(
            status=200,
            headers=CaseInsensitiveHeaders([("Cache-Control", "max-age=0")]),
            data=b"{}",
        )

    no_cache = CachingTransport(no_cache_inner, clock=lambda: now[0])
    calls.clear()
    no_cache("https://certs")
    no_cache("https://certs")
    assert len(calls) == 2


def test_caching_transport_does_not_cache_failures_or_non_get() -> None:
    attempts = [0]
    headers = CaseInsensitiveHeaders([])

    def flaky(url, **kwargs):
        del url, kwargs
        attempts[0] += 1
        if attempts[0] == 1:
            raise GisServiceUnavailable("down")
        return TransportResponse(status=200, headers=headers, data=b"{}")

    cache = CachingTransport(flaky)
    with pytest.raises(GisServiceUnavailable):
        cache("https://certs")
    response = cache("https://certs")
    assert response.status == 200
    assert attempts[0] == 2

    post_calls = [0]

    def post_inner(url, method="GET", **kwargs):
        del url, method, kwargs
        post_calls[0] += 1
        return TransportResponse(status=200, headers=headers, data=b"{}")

    post_cache = CachingTransport(post_inner)
    post_cache("https://certs", method="POST", body=b"x")
    post_cache("https://certs", method="POST", body=b"x")
    assert post_calls[0] == 2


def test_google_verifier_reuses_cached_certificates_across_verifications() -> None:
    cert_calls = [0]

    def cert_transport(url, **kwargs):
        del url, kwargs
        cert_calls[0] += 1
        return TransportResponse(
            status=200,
            headers=CaseInsensitiveHeaders([("Cache-Control", "max-age=3600")]),
            data=b"{}",
        )

    def verify_function(token, transport, audience, clock_skew_in_seconds):
        del token, audience, clock_skew_in_seconds
        response = transport("https://www.googleapis.com/oauth2/v1/certs")
        assert response.status == 200
        return {
            "iss": "accounts.google.com",
            "email": "alice@example.com",
            "email_verified": True,
            "sub": "sub-alice",
        }

    verifier = GoogleIdTokenVerifier(
        "client-id",
        transport=cert_transport,
        verify_function=verify_function,
    )
    verifier.verify("token-1")
    verifier.verify("token-2")
    assert cert_calls[0] == 1
