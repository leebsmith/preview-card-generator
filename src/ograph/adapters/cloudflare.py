"""Cloudflare cache-purge protocol and offline fake for Milestone 5.

The real HTTP client and Secret Manager token retrieval are introduced in M6;
M5 ships only the purge callable contract and an offline fake recording URLs
and injected failures. No network calls, zone IDs, or secrets are used here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol


class CloudflarePurgeError(RuntimeError):
    """Raised by the offline fake when a scripted purge failure is active."""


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
