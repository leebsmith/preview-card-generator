"""Server-side Google Identity Services ID-token verification adapter.

Uses the official ``google-auth`` library to verify Google ID tokens against
Google's JWKS, checking the configured audience, accepted issuers, and strict
verified-email semantics. A standard-library HTTP transport is used to avoid a
``requests`` runtime dependency; tests use an offline fake verifier and never
contact Google.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from google.auth import exceptions as google_auth_exceptions
from google.oauth2 import id_token as google_id_token

from ograph.adapters.logging import get_logger

DEFAULT_GIS_TIMEOUT_SECONDS = 5.0

logger = get_logger(__name__)


class GisError(Exception):
    """Base class for Google Identity Services adapter errors."""


class GisTokenInvalid(GisError):
    """Raised when a GIS ID token is expired, malformed, or unverifiable."""


class GisServiceUnavailable(GisError):
    """Raised when Google certificate or verification services are unavailable."""


@dataclass(frozen=True)
class VerifiedIdentity:
    """Verified identity claims extracted from a Google ID token.

    Attributes:
        email: Verified email address from the token.
        email_verified: Strict boolean verified-email claim.
        sub: Canonical Google subject identifier.
    """

    email: str
    email_verified: bool
    sub: str


class GoogleTokenVerifier(Protocol):
    """Protocol for server-side GIS ID-token verifiers."""

    def verify(self, id_token: str) -> VerifiedIdentity:
        """Verify one Google ID token.

        Args:
            id_token: Encoded Google ID token credential from GIS.

        Returns:
            Verified identity claims.

        Raises:
            GisTokenInvalid: If the token is invalid, expired, or unverifiable.
            GisServiceUnavailable: If Google verification services fail.
        """
        ...


class CaseInsensitiveHeaders:
    """Small case-insensitive header mapping for transport responses."""

    def __init__(self, items: Mapping[str, str] | list[tuple[str, str]] | Any) -> None:
        """Store headers with lowercased keys.

        Args:
            items: Header mapping, iterable of key/value pairs, or object with
                an ``items()`` method such as ``email.message.Message``.
        """
        source = items.items() if hasattr(items, "items") else items
        self._headers: dict[str, str] = {str(key).lower(): str(value) for key, value in source}

    def get(self, key: str, default: str | None = None) -> str | None:
        """Return a header value case-insensitively.

        Args:
            key: Header name.
            default: Value returned when absent.

        Returns:
            Header value or ``default``.
        """
        return self._headers.get(key.lower(), default)

    def __getitem__(self, key: str) -> str:
        """Return a header value case-insensitively or raise ``KeyError``.

        Args:
            key: Header name.

        Returns:
            Header value.
        """
        return self._headers[key.lower()]

    def __contains__(self, key: object) -> bool:
        """Return whether a header name is present case-insensitively.

        Args:
            key: Header name object.

        Returns:
            True when the lowercased name is present.
        """
        return isinstance(key, str) and key.lower() in self._headers

    def items(self) -> list[tuple[str, str]]:
        """Return stored header pairs.

        Returns:
            List of ``(lowercase_name, value)`` pairs.
        """
        return list(self._headers.items())


@dataclass(frozen=True)
class TransportResponse:
    """Minimal HTTP response interface expected by ``google-auth``.

    Attributes:
        status: HTTP status code.
        headers: Case-insensitive response headers.
        data: Raw response body bytes.
    """

    status: int
    headers: CaseInsensitiveHeaders
    data: bytes


class UrllibTransport:
    """Standard-library HTTP transport wrapper with an explicit timeout."""

    def __init__(self, *, timeout: float = DEFAULT_GIS_TIMEOUT_SECONDS) -> None:
        """Initialize the transport with a default request timeout.

        Args:
            timeout: Socket timeout in seconds.
        """
        self._timeout = timeout

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> TransportResponse:
        """Perform one HTTP request for Google certificate JWKS retrieval.

        Args:
            url: Request URL.
            method: HTTP method.
            body: Optional request body bytes.
            headers: Optional request headers.
            timeout: Optional per-request timeout override.
            kwargs: Additional transport arguments ignored by urllib.

        Returns:
            Transport response with status, case-insensitive headers, and bytes.

        Raises:
            GisServiceUnavailable: On network, timeout, or HTTP status failure.
        """
        del kwargs
        request = urllib.request.Request(
            url,
            data=body,
            headers=dict(headers or {}),
            method=method,
        )
        effective_timeout = self._timeout if timeout is None else timeout
        try:
            with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                return TransportResponse(
                    status=int(response.status),
                    headers=CaseInsensitiveHeaders(response.headers),
                    data=response.read(),
                )
        except urllib.error.HTTPError as exc:
            raise GisServiceUnavailable(
                f"Google certificate endpoint returned HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GisServiceUnavailable("Google certificate endpoint is unreachable") from exc


class CachingTransport:
    """Thread-safe bounded cache wrapper for successful GET cert fetches.

    Honors ``Cache-Control: max-age`` when present (clamped to the maximum TTL)
    and falls back to the default TTL otherwise. Only HTTP 200 GET responses
    are cached; failures and non-200 responses are never cached.
    """

    def __init__(
        self,
        inner: Any,
        *,
        default_ttl_seconds: int = 3600,
        max_ttl_seconds: int = 3600,
        clock: Callable[[], float] | None = None,
        max_entries: int = 8,
    ) -> None:
        """Initialize the cache around an inner transport.

        Args:
            inner: Underlying transport callable.
            default_ttl_seconds: Fallback TTL when no max-age header is present.
            max_ttl_seconds: Hard upper bound for any cached response TTL.
            clock: Optional monotonic clock callable for tests.
            max_entries: Maximum number of cached URL entries.
        """
        self._inner = inner
        self._default_ttl = max(0, min(default_ttl_seconds, max_ttl_seconds))
        self._max_ttl = max(0, max_ttl_seconds)
        self._clock = clock if clock is not None else time.monotonic
        self._max_entries = max(1, max_entries)
        self._cache: dict[str, tuple[TransportResponse, float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _response_ttl(headers: Any, default_ttl: int, max_ttl: int) -> int:
        """Derive a bounded TTL from Cache-Control max-age when present.

        Args:
            headers: Response headers mapping/object.
            default_ttl: Fallback TTL in seconds.
            max_ttl: Maximum accepted TTL in seconds.

        Returns:
            Non-negative TTL in seconds.
        """
        cache_control = None
        if headers is not None and hasattr(headers, "get"):
            cache_control = headers.get("cache-control")
        if isinstance(cache_control, str):
            for directive in cache_control.split(","):
                name, separator, value = directive.strip().partition("=")
                if separator and name.strip().lower() == "max-age":
                    try:
                        parsed = int(value.strip())
                    except ValueError:
                        break
                    return max(0, min(parsed, max_ttl))
        return default_ttl

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> TransportResponse:
        """Fetch a GET response through the cache or delegate to inner transport.

        Args:
            url: Request URL.
            method: HTTP method; non-GET requests bypass the cache.
            body: Optional body; non-None body bypasses the cache.
            headers: Optional request headers.
            timeout: Optional timeout passed to the inner transport.
            kwargs: Additional inner transport arguments.

        Returns:
            Transport response.
        """
        cacheable = method.upper() == "GET" and body is None
        now = self._clock()
        if cacheable:
            with self._lock:
                entry = self._cache.get(url)
                if entry is not None and entry[1] > now:
                    return entry[0]
                if entry is not None:
                    self._cache.pop(url, None)
        response = self._inner(
            url,
            method=method,
            body=body,
            headers=headers,
            timeout=timeout,
            **kwargs,
        )
        if cacheable and getattr(response, "status", None) == 200:
            ttl = self._response_ttl(
                getattr(response, "headers", None),
                self._default_ttl,
                self._max_ttl,
            )
            if ttl > 0:
                stored_at = self._clock()
                with self._lock:
                    while len(self._cache) >= self._max_entries and url not in self._cache:
                        oldest = min(
                            self._cache,
                            key=lambda key: self._cache[key][1],
                        )
                        self._cache.pop(oldest, None)
                    self._cache[url] = (response, stored_at + ttl)
        return response


class GoogleIdTokenVerifier:
    """Verify Google ID tokens with ``google-auth`` and strict claim checks."""

    def __init__(
        self,
        client_id: str,
        *,
        transport: Any | None = None,
        clock_skew_seconds: int = 0,
        verify_function: Any | None = None,
        certificate_cache_ttl_seconds: int = 3600,
        certificate_cache_max_ttl_seconds: int = 3600,
        certificate_cache_clock: Callable[[], float] | None = None,
        certificate_cache_max_entries: int = 8,
    ) -> None:
        """Configure audience, transport, and certificate cache.

        Args:
            client_id: Expected Google OAuth Web Client ID audience.
            transport: Optional HTTP transport for JWKS retrieval.
            clock_skew_seconds: Allowed clock skew for token timestamps.
            verify_function: Optional verification callable for offline tests.
            certificate_cache_ttl_seconds: Default certificate cache TTL.
            certificate_cache_max_ttl_seconds: Upper bound for cached TTL.
            certificate_cache_clock: Optional clock callable for cache tests.
            certificate_cache_max_entries: Maximum cached certificate URLs.
        """
        self._client_id = client_id
        base_transport = transport if transport is not None else UrllibTransport()
        if isinstance(base_transport, CachingTransport):
            self._transport = base_transport
        else:
            self._transport = CachingTransport(
                base_transport,
                default_ttl_seconds=certificate_cache_ttl_seconds,
                max_ttl_seconds=certificate_cache_max_ttl_seconds,
                clock=certificate_cache_clock,
                max_entries=certificate_cache_max_entries,
            )
        self._clock_skew_seconds = clock_skew_seconds
        self._verify_function = (
            verify_function if verify_function is not None else google_id_token.verify_oauth2_token
        )

    def verify(self, id_token: str) -> VerifiedIdentity:
        """Verify a Google ID token and extract strict identity claims.

        Args:
            id_token: Encoded Google ID token credential.

        Returns:
            Verified identity with strict boolean ``email_verified=True``.

        Raises:
            GisTokenInvalid: If the token is missing, invalid, expired, or lacks
                strict verified-email/sub claims.
            GisServiceUnavailable: If certificate retrieval or Google
                verification is unavailable.
        """
        if not isinstance(id_token, str) or not id_token.strip():
            raise GisTokenInvalid("Google ID token is empty")
        try:
            info = self._verify_function(
                id_token,
                self._transport,
                audience=self._client_id,
                clock_skew_in_seconds=self._clock_skew_seconds,
            )
        except GisError:
            raise
        except google_auth_exceptions.TransportError as exc:
            logger.warning("google verification transport failed: %s", type(exc).__name__)
            raise GisServiceUnavailable("Google verification transport failed") from exc
        except google_auth_exceptions.GoogleAuthError as exc:
            raise GisTokenInvalid("Google ID token issuer or signature is invalid") from exc
        except ValueError as exc:
            raise GisTokenInvalid("Google ID token is invalid or expired") from exc
        except Exception as exc:
            logger.warning("google verification failed: %s", type(exc).__name__)
            raise GisServiceUnavailable("Google verification failed") from exc

        if not isinstance(info, Mapping):
            raise GisTokenInvalid("Google ID token payload is invalid")
        if info.get("iss") not in {"accounts.google.com", "https://accounts.google.com"}:
            raise GisTokenInvalid("Google ID token issuer is invalid")
        email = info.get("email")
        email_verified = info.get("email_verified")
        sub = info.get("sub")
        if not isinstance(email, str) or not email.strip():
            raise GisTokenInvalid("Google ID token is missing an email claim")
        if email_verified is not True:
            raise GisTokenInvalid("Google account email is not verified")
        if not isinstance(sub, str) or not sub.strip():
            raise GisTokenInvalid("Google ID token is missing a subject claim")
        return VerifiedIdentity(email=email.strip().lower(), email_verified=True, sub=sub)


class FakeGoogleTokenVerifier:
    """Offline fake verifier mapping token strings to identities or failures."""

    def __init__(
        self,
        tokens: Mapping[str, VerifiedIdentity | Exception] | None = None,
    ) -> None:
        """Initialize the fake with optional token mappings.

        Args:
            tokens: Mapping of token string to identity or exception to raise.
        """
        self._tokens: dict[str, VerifiedIdentity | Exception] = dict(tokens or {})

    def add_token(self, token: str, result: VerifiedIdentity | Exception) -> None:
        """Register a token result for offline tests.

        Args:
            token: Fake ID-token string.
            result: Identity to return or exception to raise.
        """
        self._tokens[token] = result

    def verify(self, id_token: str) -> VerifiedIdentity:
        """Return the configured fake identity or raise its configured error.

        Args:
            id_token: Fake ID-token string.

        Returns:
            Configured ``VerifiedIdentity``.

        Raises:
            Exception: The configured exception, or ``GisTokenInvalid`` for
                unknown/empty tokens.
        """
        if not isinstance(id_token, str) or not id_token:
            raise GisTokenInvalid("Google ID token is empty")
        result = self._tokens.get(id_token)
        if result is None:
            raise GisTokenInvalid("unknown fake token")
        if isinstance(result, Exception):
            raise result
        return result
