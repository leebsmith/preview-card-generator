"""Cloudflare cache-purge protocol, offline fake, and M6 HTTP client."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from ograph.adapters.logging import get_logger
from ograph.adapters.secret_manager import SecretAccessor

DEFAULT_PURGE_BATCH_SIZE = 30
DEFAULT_CLOUDFLARE_TIMEOUT_SECONDS = 5.0

logger = get_logger(__name__)


class CloudflarePurgeError(RuntimeError):
    """Raised when a purge operation fails (fake or real HTTP adapter)."""


@dataclass(frozen=True)
class PurgeHttpResponse:
    """Minimal HTTP response returned by a purge transport.

    Attributes:
        status: HTTP status code.
        body: Raw response body bytes.
    """

    status: int
    body: bytes


class CloudflareHttpTransport(Protocol):
    """Transport seam for Cloudflare purge HTTP requests."""

    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
    ) -> PurgeHttpResponse:
        """Perform one HTTP POST request and return status/body.

        Args:
            url: Request URL.
            headers: Request headers including bearer auth.
            body: JSON request body bytes.
            timeout: Socket timeout in seconds.

        Returns:
            Response status and body bytes.
        """
        ...


class UrllibCloudflareTransport:
    """Standard-library urllib transport with explicit timeout and redaction."""

    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float,
    ) -> PurgeHttpResponse:
        """Post a purge request using urllib.

        Args:
            url: Request URL.
            headers: Request headers.
            body: Request body bytes.
            timeout: Socket timeout in seconds.

        Returns:
            HTTP status and response bytes.

        Raises:
            CloudflarePurgeError: On network or timeout failure with a redacted
                message (no URL, zone ID, or token).
        """
        request = urllib.request.Request(
            url,
            data=body,
            headers=dict(headers),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return PurgeHttpResponse(status=int(response.status), body=response.read())
        except urllib.error.HTTPError as exc:
            try:
                error_body = exc.read()
            except Exception:
                error_body = b""
            return PurgeHttpResponse(status=int(exc.code), body=error_body)
        except Exception as exc:
            logger.warning("cloudflare purge request failed: %s", type(exc).__name__)
            raise CloudflarePurgeError("Cloudflare purge request failed") from None


class CloudflareHttpPurger:
    """Best-effort Cloudflare v4 purge client with lazy token retrieval.

    Fetches the bearer token from Secret Manager on first use, caches it in
    memory, and allows one bounded refresh if Cloudflare rejects a cached token
    with HTTP 401/403. URLs are batched into requests of at most 30 files.
    All raised error messages are static/redacted: they never include tokens,
    zone IDs, or purge URLs.
    """

    def __init__(
        self,
        *,
        zone_id: str,
        token_accessor: SecretAccessor,
        secret_name: str,
        secret_version: str = "latest",
        batch_size: int = DEFAULT_PURGE_BATCH_SIZE,
        timeout_seconds: float = DEFAULT_CLOUDFLARE_TIMEOUT_SECONDS,
        transport: CloudflareHttpTransport | None = None,
    ) -> None:
        """Initialize the purger without fetching credentials.

        Args:
            zone_id: Cloudflare zone identifier (never logged/echoed).
            token_accessor: Secret accessor providing the purge bearer token.
            secret_name: Secret Manager secret name holding the token.
            secret_version: Secret version selector (default ``latest``).
            batch_size: Maximum URLs per purge request (1..30).
            timeout_seconds: Explicit request timeout.
            transport: Optional offline transport seam.

        Raises:
            ValueError: If required config or batching bounds are invalid.
        """
        if not zone_id or not zone_id.strip():
            raise ValueError("zone_id is required")
        if not secret_name or not secret_name.strip():
            raise ValueError("secret_name is required")
        if batch_size <= 0 or batch_size > DEFAULT_PURGE_BATCH_SIZE:
            raise ValueError("batch_size must be between 1 and 30")
        self._zone_id = zone_id.strip()
        self._token_accessor = token_accessor
        self._secret_name = secret_name.strip()
        self._secret_version = secret_version.strip() or "latest"
        self._batch_size = batch_size
        self._timeout = timeout_seconds
        self._transport: CloudflareHttpTransport = (
            transport if transport is not None else UrllibCloudflareTransport()
        )
        self._token: str | None = None

    def _fetch_token(self) -> str:
        """Retrieve and cache a fresh bearer token.

        Returns:
            Non-empty bearer token string.

        Raises:
            CloudflarePurgeError: If retrieval fails or returns empty/malformed.
        """
        try:
            token = self._token_accessor.access_secret(
                self._secret_name,
                version=self._secret_version,
            )
        except Exception as exc:
            logger.warning("cloudflare purge credential retrieval failed: %s", type(exc).__name__)
            raise CloudflarePurgeError("Cloudflare purge credentials are unavailable") from None
        if not isinstance(token, str) or not token.strip():
            raise CloudflarePurgeError("Cloudflare purge credentials are unavailable")
        self._token = token
        return token

    def _send_batch(
        self,
        token: str,
        batch: tuple[str, ...],
    ) -> tuple[int, bytes]:
        """Send one purge batch and return status/body.

        Args:
            token: Bearer token.
            batch: URL tuple for this request.

        Returns:
            HTTP status and raw body bytes.

        Raises:
            CloudflarePurgeError: On transport failure with redacted message.
        """
        url = f"https://api.cloudflare.com/client/v4/zones/{self._zone_id}/purge_cache"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body = json.dumps({"files": list(batch)}).encode("utf-8")
        try:
            response = self._transport(url, headers=headers, body=body, timeout=self._timeout)
        except Exception as exc:
            logger.warning("cloudflare purge request failed: %s", type(exc).__name__)
            raise CloudflarePurgeError("Cloudflare purge request failed") from None
        return int(response.status), bytes(response.body)

    @staticmethod
    def _response_success(status: int, body: bytes) -> bool:
        """Validate HTTP 2xx and JSON ``success: true`` response contract.

        Args:
            status: HTTP status code.
            body: Raw response body.

        Returns:
            True only for a valid success response.
        """
        if status < 200 or status >= 300:
            return False
        try:
            parsed = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        return isinstance(parsed, dict) and parsed.get("success") is True

    def __call__(self, urls: tuple[str, ...]) -> None:
        """Purge public URLs in ordered batches of at most 30.

        Args:
            urls: Ordered public URLs to invalidate.

        Raises:
            CloudflarePurgeError: On credential, transport, HTTP, or API failure.
        """
        items = tuple(urls)
        if not items:
            return
        token = self._token if self._token is not None else self._fetch_token()
        refreshed = False
        for start in range(0, len(items), self._batch_size):
            batch = items[start : start + self._batch_size]
            status, body = self._send_batch(token, batch)
            if status in (401, 403) and not refreshed:
                self._token = None
                token = self._fetch_token()
                refreshed = True
                status, body = self._send_batch(token, batch)
            if not self._response_success(status, body):
                if status in (401, 403):
                    self._token = None
                logger.warning("cloudflare purge rejected with HTTP %s", status)
                if 200 <= status < 300:
                    raise CloudflarePurgeError("Cloudflare purge API reported failure")
                raise CloudflarePurgeError(f"Cloudflare purge failed with HTTP {status}")


class CloudflarePurger(Protocol):
    """Structural callable protocol matching ``PurgeFn``."""

    def __call__(self, urls: tuple[str, ...]) -> None:
        """Purge the given public URLs in order.

        Args:
            urls: Ordered tuple of public URLs to invalidate.

        Raises:
            CloudflarePurgeError: If the purge operation fails.
        """
        ...


class FakeCloudflarePurger:
    """Offline purge fake recording every attempted URL tuple.

    Attributes:
        purged_urls: Ordered list of URL tuples passed to the purger, including
            attempts that raised injected failures.
    """

    def __init__(self, *, failures_remaining: int = 0) -> None:
        """Initialize the fake purger.

        Args:
            failures_remaining: Number of upcoming purge calls that should
                raise ``CloudflarePurgeError`` after recording the attempt.
        """
        self.purged_urls: list[tuple[str, ...]] = []
        self.failures_remaining = failures_remaining

    def __call__(self, urls: tuple[str, ...]) -> None:
        """Record and optionally fail one purge call.

        Args:
            urls: Ordered public URLs to purge.

        Raises:
            CloudflarePurgeError: If scripted failures remain.
        """
        recorded = tuple(urls)
        self.purged_urls.append(recorded)
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            raise CloudflarePurgeError("injected Cloudflare purge failure")

    def purge(self, urls: tuple[str, ...]) -> None:
        """Explicit method alias for callers that prefer a named method.

        Args:
            urls: Ordered public URLs to purge.
        """
        self(urls)

    def fail_next(self, count: int = 1) -> None:
        """Schedule scripted failures for upcoming purge calls.

        Args:
            count: Number of calls to fail.
        """
        self.failures_remaining = max(0, count)

    def urls(self) -> list[tuple[str, ...]]:
        """Return a copy of recorded purge URL tuples.

        Returns:
            List of recorded URL tuples.
        """
        return list(self.purged_urls)


# Structural compatibility with existing PurgeFn callables.
PurgeCallable = Callable[[tuple[str, ...]], None]
