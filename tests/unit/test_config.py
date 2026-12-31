"""Unit tests for backend configuration flags and fail-closed requirements."""

from __future__ import annotations

import pytest

from ograph.adapters.api.config import ApiSettings, ConfigError

BASE_ENV = {
    "SESSION_SECRET": "test-session-secret-0123456789abcdef",
    "GOOGLE_CLIENT_ID": "test-google-client-id",
    "APP_ORIGIN": "http://localhost:8000",
    "PUBLIC_BASE_URL": "https://ograph.blog",
    "ALLOWLIST_JSON": '[{"namespace_slug":"alice","email":"alice@example.com"}]',
}


def test_settings_default_to_strictly_offline_backends() -> None:
    settings = ApiSettings.from_env(BASE_ENV)
    assert settings.storage_backend == "memory"
    assert settings.purge_backend == "none"
    assert settings.cloudflare_purge_token_secret_version == "latest"
    assert settings.gcp_project_id == ""
    assert settings.gcs_bucket == ""


def test_settings_accept_valid_real_backend_configuration() -> None:
    env = dict(BASE_ENV)
    env.update(
        {
            "STORAGE_BACKEND": "GCS",
            "PURGE_BACKEND": "Cloudflare",
            "GCP_PROJECT_ID": "proj",
            "GCS_BUCKET": "ograph.blog",
            "NAMESPACE_DIRECTORY_BUCKET": "ograph-namespace-directory",
            "CLOUDFLARE_ZONE_ID": "zone",
            "CLOUDFLARE_PURGE_TOKEN_SECRET": "cf-token",
            "CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION": "3",
        }
    )
    settings = ApiSettings.from_env(env)
    assert settings.storage_backend == "gcs"
    assert settings.purge_backend == "cloudflare"
    assert settings.gcp_project_id == "proj"
    assert settings.gcs_bucket == "ograph.blog"
    assert settings.namespace_directory_bucket == "ograph-namespace-directory"
    assert settings.cloudflare_zone_id == "zone"
    assert settings.cloudflare_purge_token_secret == "cf-token"
    assert settings.cloudflare_purge_token_secret_version == "3"


@pytest.mark.parametrize(
    "overrides",
    [
        {"STORAGE_BACKEND": "bogus"},
        {"PURGE_BACKEND": "bogus"},
        {"STORAGE_BACKEND": "gcs"},
        {"STORAGE_BACKEND": "gcs", "GCP_PROJECT_ID": "proj"},
        {"STORAGE_BACKEND": "gcs", "GCS_BUCKET": "ograph.blog"},
        {
            "STORAGE_BACKEND": "gcs",
            "GCP_PROJECT_ID": "proj",
            "GCS_BUCKET": "ograph.blog",
        },
        {
            "STORAGE_BACKEND": "gcs",
            "GCP_PROJECT_ID": "proj",
            "GCS_BUCKET": "ograph.blog",
            "NAMESPACE_DIRECTORY_BUCKET": "ograph.blog",
        },
        {"PURGE_BACKEND": "cloudflare"},
        {
            "PURGE_BACKEND": "cloudflare",
            "GCP_PROJECT_ID": "proj",
            "CLOUDFLARE_ZONE_ID": "zone",
        },
        {
            "PURGE_BACKEND": "cloudflare",
            "GCP_PROJECT_ID": "proj",
            "CLOUDFLARE_PURGE_TOKEN_SECRET": "cf-token",
        },
        {
            "PURGE_BACKEND": "cloudflare",
            "GCP_PROJECT_ID": "proj",
            "CLOUDFLARE_ZONE_ID": "zone",
            "CLOUDFLARE_PURGE_TOKEN_SECRET": "cf-token",
            "CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION": "",
        },
    ],
)
def test_real_backend_config_fails_closed_when_required_values_missing(
    overrides: dict[str, str],
) -> None:
    env = dict(BASE_ENV)
    env.update(overrides)
    with pytest.raises(ConfigError):
        ApiSettings.from_env(env)


def test_cloud_run_fails_closed_without_real_backends() -> None:
    env = dict(BASE_ENV)
    env["K_SERVICE"] = "ograph-card-generator"
    with pytest.raises(ConfigError):
        ApiSettings.from_env(env)

    env.update({"STORAGE_BACKEND": "memory", "PURGE_BACKEND": "cloudflare"})
    with pytest.raises(ConfigError):
        ApiSettings.from_env(env)

    env.update(
        {
            "STORAGE_BACKEND": "gcs",
            "PURGE_BACKEND": "cloudflare",
            "GCP_PROJECT_ID": "proj",
            "GCS_BUCKET": "ograph.blog",
            "NAMESPACE_DIRECTORY_BUCKET": "ograph-namespace-directory",
            "CLOUDFLARE_ZONE_ID": "zone",
            "CLOUDFLARE_PURGE_TOKEN_SECRET": "cf-token",
        }
    )
    settings = ApiSettings.from_env(env)
    assert settings.storage_backend == "gcs"
    assert settings.purge_backend == "cloudflare"

    override = dict(BASE_ENV)
    override.update({"K_SERVICE": "ograph-card-generator", "ALLOW_OFFLINE_BACKENDS": "true"})
    offline = ApiSettings.from_env(override)
    assert offline.storage_backend == "memory"
    assert offline.purge_backend == "none"
