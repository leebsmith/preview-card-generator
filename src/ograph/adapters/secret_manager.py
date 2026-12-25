"""Secret Manager access adapter with lazy retrieval and offline fake."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from ograph.adapters.logging import get_logger

DEFAULT_SECRET_TIMEOUT_SECONDS = 5.0

logger = get_logger(__name__)


class SecretAccessError(RuntimeError):
    """Raised when a secret is unavailable, empty, or malformed."""


class SecretAccessor(Protocol):
    """Narrow protocol for lazy runtime secret retrieval."""

    def access_secret(self, secret_name: str, *, version: str | None = None) -> str:
        """Return the secret value stripped of trailing newlines.

        Args:
            secret_name: Secret Manager secret name (not the value).
            version: Optional version override such as ``latest``.

        Returns:
            Non-empty secret value.

        Raises:
            SecretAccessError: If retrieval fails or the value is empty.
        """
        ...


def normalize_secret_value(value: str, *, secret_name: str) -> str:
    """Normalize one secret string and fail closed on empty values.

    Args:
        value: Raw secret value.
        secret_name: Secret name used only in sanitized error messages.

    Returns:
        Value with trailing CR/LF removed.

    Raises:
        SecretAccessError: If the value is not a non-empty string.
    """
    if not isinstance(value, str):
        raise SecretAccessError(f"secret {secret_name} is malformed")
    normalized = value.rstrip("\r\n")
    if not normalized.strip():
        raise SecretAccessError(f"secret {secret_name} is empty")
    return normalized


class GoogleSecretManagerAccessor:
    """Secret Manager adapter using Application Default Credentials lazily."""

    def __init__(
        self,
        project_id: str,
        *,
        version: str = "latest",
        timeout_seconds: float = DEFAULT_SECRET_TIMEOUT_SECONDS,
        client: Any | None = None,
    ) -> None:
        """Initialize accessor without performing network I/O.

        Args:
            project_id: Google Cloud project ID owning the secret.
            version: Default secret version (for example ``latest``).
            timeout_seconds: Explicit per-request timeout.
            client: Optional injected Secret Manager client for offline tests.
        """
        self._project_id = project_id.strip()
        self._version = version.strip() or "latest"
        self._timeout = timeout_seconds
        self._client = client

    def _resolve_client(self) -> Any:
        """Create the official Secret Manager client on first use.

        Returns:
            Secret Manager client instance.
        """
        if self._client is None:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def access_secret(self, secret_name: str, *, version: str | None = None) -> str:
        """Fetch one secret version value lazily.

        Args:
            secret_name: Secret Manager secret name.
            version: Optional version override.

        Returns:
            Non-empty secret value with trailing newlines removed.

        Raises:
            SecretAccessError: On configuration, transport, or payload failure.
        """
        name = (secret_name or "").strip()
        if not name or "/" in name:
            raise SecretAccessError("secret name is invalid")
        if not self._project_id:
            raise SecretAccessError(f"project ID is required for secret {name}")
        resolved_version = (version or self._version).strip() or "latest"
        resource = f"projects/{self._project_id}/secrets/{name}/versions/{resolved_version}"
        try:
            response = self._resolve_client().access_secret_version(
                request={"name": resource},
                timeout=self._timeout,
            )
            payload = response.payload
            data = payload.data
        except Exception as exc:
            logger.warning("secret access failed for %s: %s", name, type(exc).__name__)
            raise SecretAccessError(f"unable to access secret {name}") from None
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise SecretAccessError(f"secret {name} is malformed")
        try:
            decoded = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            raise SecretAccessError(f"secret {name} is malformed") from None
        return normalize_secret_value(decoded, secret_name=name)


class FakeSecretAccessor:
    """Offline secret accessor recording calls with failure injection."""

    def __init__(
        self,
        secrets: Mapping[str, str] | None = None,
        *,
        version: str = "latest",
        failures_remaining: int = 0,
    ) -> None:
        """Initialize the fake accessor.

        Args:
            secrets: Mapping of secret name to raw value.
            version: Default version returned in call records.
            failures_remaining: Upcoming access calls that raise after recording.
        """
        self.secrets = dict(secrets or {})
        self.version = version
        self.failures_remaining = failures_remaining
        self.calls: list[tuple[str, str]] = []

    def access_secret(self, secret_name: str, *, version: str | None = None) -> str:
        """Record and return one configured secret value.

        Args:
            secret_name: Secret name to look up.
            version: Optional version override.

        Returns:
            Normalized non-empty secret value.

        Raises:
            SecretAccessError: If failures are scheduled or secret is missing/empty.
        """
        resolved_version = version or self.version
        self.calls.append((secret_name, resolved_version))
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            raise SecretAccessError(f"unable to access secret {secret_name}")
        if secret_name not in self.secrets:
            raise SecretAccessError(f"secret {secret_name} is unavailable")
        return normalize_secret_value(self.secrets[secret_name], secret_name=secret_name)
