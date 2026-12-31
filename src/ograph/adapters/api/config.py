"""Application settings loaded from environment variables with fail-closed checks."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ograph.domain.identity import AllowlistConfigError, AllowlistEntry, parse_allowlist

DEFAULT_PUBLIC_BASE_URL = "https://ograph.blog"
DEFAULT_SESSION_TTL_SECONDS = 28800
MIN_SESSION_SECRET_LENGTH = 32


class ConfigError(ValueError):
    """Raised when required runtime configuration is missing or invalid."""


def default_static_dir() -> Path:
    """Return the repository ``static/`` directory for the source tree.

    Returns:
        Absolute path to the tracked static frontend directory.
    """
    return Path(__file__).resolve().parents[4] / "static"


def _validate_origin(value: str, *, name: str) -> str:
    """Validate and normalize an http(s) origin without path or query.

    Args:
        value: Candidate origin URL.
        name: Environment variable name used in errors.

    Returns:
        Normalized origin without trailing slash.

    Raises:
        ConfigError: If the value is not a plain http(s) origin.
    """
    normalized = value.strip().rstrip("/")
    parts = urlsplit(normalized)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.netloc
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ConfigError(f"{name} must be an http(s) origin without path or query")
    return f"{parts.scheme}://{parts.netloc}"


def _parse_bool(value: str, *, name: str) -> bool:
    """Parse a strict boolean environment value.

    Args:
        value: Raw environment string.
        name: Environment variable name used in errors.

    Returns:
        Parsed boolean.

    Raises:
        ConfigError: If the value is not a recognized boolean token.
    """
    lowered = value.strip().lower()
    if lowered in {"true", "1", "yes", "on"}:
        return True
    if lowered in {"false", "0", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false")


@dataclass(frozen=True)
class ApiSettings:
    """Validated runtime settings for the HTTP API and static shell.

    Attributes:
        base_url: Public origin used for generated links.
        app_origin: Allowed browser origin for Origin header checks.
        google_client_id: Public GIS OAuth Web Client ID (audience).
        allowlist: Parsed allowlisted identity entries.
        session_secret: Secret signing key for session cookies (>=32 chars).
        session_ttl_seconds: Fixed session lifetime in seconds.
        session_cookie_secure: Whether cookies require HTTPS.
        static_dir: Directory containing the static frontend files.
        storage_backend: Storage backend selector (``memory`` or ``gcs``).
        purge_backend: Cache-purge backend selector (``none`` or ``cloudflare``).
        gcp_project_id: Google Cloud project ID for real GCS/Secret Manager.
        gcs_bucket: Bucket name used when ``storage_backend == "gcs"``.
        namespace_directory_bucket: Private bucket storing namespace ownership
            records. Required for the real GCS backend and must differ from
            ``gcs_bucket``.
        cloudflare_zone_id: Cloudflare zone ID for real purge calls.
        cloudflare_purge_token_secret: Secret Manager secret name for purge token.
        cloudflare_purge_token_secret_version: Secret version selector.
    """

    base_url: str
    app_origin: str
    google_client_id: str
    allowlist: tuple[AllowlistEntry, ...]
    session_secret: str
    session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS
    session_cookie_secure: bool = True
    static_dir: Path = field(default_factory=default_static_dir)
    storage_backend: str = "memory"
    purge_backend: str = "none"
    gcp_project_id: str = ""
    gcs_bucket: str = ""
    namespace_directory_bucket: str = ""
    cloudflare_zone_id: str = ""
    cloudflare_purge_token_secret: str = ""
    cloudflare_purge_token_secret_version: str = "latest"

    def __post_init__(self) -> None:
        """Validate setting invariants at construction time.

        Raises:
            ConfigError: If required values are missing or out of range.
        """
        if not self.google_client_id or not self.google_client_id.strip():
            raise ConfigError("GOOGLE_CLIENT_ID is required")
        if len(self.session_secret) < MIN_SESSION_SECRET_LENGTH:
            raise ConfigError(
                f"SESSION_SECRET must be at least {MIN_SESSION_SECRET_LENGTH} characters"
            )
        if self.session_ttl_seconds <= 0:
            raise ConfigError("SESSION_TTL_SECONDS must be positive")
        if not self.base_url.startswith(("http://", "https://")):
            raise ConfigError("PUBLIC_BASE_URL must start with http:// or https://")
        if not self.app_origin.startswith(("http://", "https://")):
            raise ConfigError("APP_ORIGIN must start with http:// or https://")
        if self.storage_backend not in {"memory", "gcs"}:
            raise ConfigError("STORAGE_BACKEND must be memory or gcs")
        if self.purge_backend not in {"none", "cloudflare"}:
            raise ConfigError("PURGE_BACKEND must be none or cloudflare")
        if self.storage_backend == "gcs" or self.purge_backend == "cloudflare":
            if not self.gcp_project_id.strip():
                raise ConfigError("GCP_PROJECT_ID is required when a real backend is selected")
        if self.storage_backend == "gcs":
            if not self.gcs_bucket.strip():
                raise ConfigError("GCS_BUCKET is required when STORAGE_BACKEND=gcs")
            if not self.namespace_directory_bucket.strip():
                raise ConfigError("NAMESPACE_DIRECTORY_BUCKET is required when STORAGE_BACKEND=gcs")
            if self.namespace_directory_bucket.strip() == self.gcs_bucket.strip():
                raise ConfigError(
                    "NAMESPACE_DIRECTORY_BUCKET must be a private bucket distinct from GCS_BUCKET"
                )
        if self.purge_backend == "cloudflare":
            if not self.cloudflare_zone_id.strip():
                raise ConfigError("CLOUDFLARE_ZONE_ID is required when PURGE_BACKEND=cloudflare")
            if not self.cloudflare_purge_token_secret.strip():
                raise ConfigError(
                    "CLOUDFLARE_PURGE_TOKEN_SECRET is required when PURGE_BACKEND=cloudflare"
                )
            if not self.cloudflare_purge_token_secret_version.strip():
                raise ConfigError("CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION must not be empty")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ApiSettings:
        """Load and validate settings from environment variables.

        Args:
            env: Optional environment mapping; defaults to ``os.environ``.

        Returns:
            Validated ``ApiSettings`` instance.

        Raises:
            ConfigError: If any required setting is missing or invalid.
            AllowlistConfigError: If ``ALLOWLIST_JSON`` is invalid.
        """
        source = os.environ if env is None else env
        base_url = _validate_origin(
            source.get("PUBLIC_BASE_URL", DEFAULT_PUBLIC_BASE_URL),
            name="PUBLIC_BASE_URL",
        )
        app_origin = _validate_origin(
            source.get("APP_ORIGIN", "http://localhost:8000"),
            name="APP_ORIGIN",
        )
        google_client_id = source.get("GOOGLE_CLIENT_ID", "").strip()
        if not google_client_id:
            raise ConfigError("GOOGLE_CLIENT_ID is required")
        session_secret = source.get("SESSION_SECRET", "")
        if len(session_secret) < MIN_SESSION_SECRET_LENGTH:
            raise ConfigError(
                f"SESSION_SECRET must be at least {MIN_SESSION_SECRET_LENGTH} characters"
            )
        raw_ttl = source.get("SESSION_TTL_SECONDS", str(DEFAULT_SESSION_TTL_SECONDS))
        try:
            ttl = int(raw_ttl)
        except ValueError as exc:
            raise ConfigError("SESSION_TTL_SECONDS must be an integer") from exc
        secure = _parse_bool(
            source.get("SESSION_COOKIE_SECURE", "true"),
            name="SESSION_COOKIE_SECURE",
        )
        raw_allowlist = source.get("ALLOWLIST_JSON")
        if raw_allowlist is None:
            raise ConfigError("ALLOWLIST_JSON is required")
        try:
            allowlist = parse_allowlist(raw_allowlist)
        except AllowlistConfigError as exc:
            raise ConfigError(f"ALLOWLIST_JSON is invalid: {exc}") from exc
        storage_backend = source.get("STORAGE_BACKEND", "memory").strip().lower()
        purge_backend = source.get("PURGE_BACKEND", "none").strip().lower()
        allow_offline = _parse_bool(
            source.get("ALLOW_OFFLINE_BACKENDS", "false"),
            name="ALLOW_OFFLINE_BACKENDS",
        )
        if source.get("K_SERVICE", "").strip() and not allow_offline:
            if storage_backend != "gcs" or purge_backend != "cloudflare":
                raise ConfigError(
                    "Cloud Run requires STORAGE_BACKEND=gcs and PURGE_BACKEND=cloudflare "
                    "(set ALLOW_OFFLINE_BACKENDS=true only for explicit offline runs)"
                )
        return cls(
            base_url=base_url,
            app_origin=app_origin,
            google_client_id=google_client_id,
            allowlist=allowlist,
            session_secret=session_secret,
            session_ttl_seconds=ttl,
            session_cookie_secure=secure,
            storage_backend=storage_backend,
            purge_backend=purge_backend,
            gcp_project_id=source.get("GCP_PROJECT_ID", "").strip(),
            gcs_bucket=source.get("GCS_BUCKET", "").strip(),
            namespace_directory_bucket=source.get("NAMESPACE_DIRECTORY_BUCKET", "").strip(),
            cloudflare_zone_id=source.get("CLOUDFLARE_ZONE_ID", "").strip(),
            cloudflare_purge_token_secret=source.get("CLOUDFLARE_PURGE_TOKEN_SECRET", "").strip(),
            cloudflare_purge_token_secret_version=source.get(
                "CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION", "latest"
            ).strip(),
        )
