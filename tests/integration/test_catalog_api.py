"""Offline integration tests for the public previewer catalog route."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.gcs import InMemoryObjectStorage, StorageError
from ograph.adapters.gis import FakeGoogleTokenVerifier
from ograph.domain.cards import TARGET_CACHE_CONTROL
from ograph.domain.identity import parse_allowlist

SECRET = "test-session-secret-0123456789abcdef"


def _settings() -> ApiSettings:
    return ApiSettings(
        base_url="https://ograph.blog",
        app_origin="http://localhost:8000",
        google_client_id="test-google-client-id",
        allowlist=parse_allowlist(
            '[{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"}]'
        ),
        session_secret=SECRET,
        session_cookie_secure=False,
    )


def _app(storage: InMemoryObjectStorage):
    return create_app(
        settings=_settings(),
        storage=storage,
        verifier=FakeGoogleTokenVerifier(),
    )


def _seed(storage: InMemoryObjectStorage, key: str) -> None:
    storage.seed(
        key,
        b"x",
        content_type="application/octet-stream",
        cache_control=TARGET_CACHE_CONTROL,
    )


def test_public_catalog_is_unauthenticated_read_only_and_complete_only() -> None:
    storage = InMemoryObjectStorage()
    _seed(storage, "bob/cards/b-card.html")
    _seed(storage, "bob/content/b-card.pdf")
    _seed(storage, "alice/cards/live.html")
    _seed(storage, "alice/content/live.pdf")
    _seed(storage, "alice/cards/incomplete.html")
    _seed(storage, "alice/content/dangling.pdf")
    _seed(storage, "alice/cards/legacy-card.html")
    _seed(storage, "alice/content/legacy-card.pdf")
    _seed(storage, "alice/cards/")
    _seed(storage, "alice/_staging/next.pdf")
    _seed(storage, "alice/_namespace.json")
    _seed(storage, "bad_name/cards/bad.html")
    _seed(storage, "bad_name/content/bad.pdf")

    client = TestClient(_app(storage))
    response = client.get("/api/public/cards")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "namespaces": [
            {"namespace": "alice", "cards": ["legacy-card", "live"]},
            {"namespace": "bob", "cards": ["b-card"]},
        ]
    }


def test_public_catalog_storage_failure_returns_error_envelope() -> None:
    class FailingListStorage(InMemoryObjectStorage):
        def list(self, prefix: str):
            if prefix == "":
                raise StorageError("list denied")
            return super().list(prefix)

    client = TestClient(_app(FailingListStorage()))
    response = client.get("/api/public/cards")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "storage_failure"
