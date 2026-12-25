"""Offline tests for the per-namespace mutation lock and route serialization."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.gcs import (
    InMemoryObjectStorage,
    NamespaceLockBusyError,
    acquire_namespace_lock,
    release_namespace_lock,
)
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
from ograph.domain.identity import parse_allowlist
from ograph.domain.namespace import namespace_lock_key

SECRET = "test-session-secret-0123456789abcdef"
ORIGIN = "http://localhost:8000"


def _app(storage: InMemoryObjectStorage):
    return create_app(
        settings=ApiSettings(
            base_url="https://ograph.blog",
            app_origin=ORIGIN,
            google_client_id="test-google-client-id",
            allowlist=parse_allowlist(
                '[{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"}]'
            ),
            session_secret=SECRET,
            session_cookie_secure=False,
        ),
        storage=storage,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )


def _auth(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def test_acquire_release_busy_and_expired_takeover() -> None:
    storage = InMemoryObjectStorage()
    key = namespace_lock_key("alice")
    handle = acquire_namespace_lock(storage, "alice", owner="first", now=1000.0, ttl_seconds=10)
    assert storage.head(key) is not None
    with pytest.raises(NamespaceLockBusyError):
        acquire_namespace_lock(storage, "alice", owner="second", now=1005.0)
    release_namespace_lock(storage, handle)
    assert storage.head(key) is None

    storage.seed(
        key,
        json.dumps({"owner": "stale", "expires_at": 900.0}).encode("utf-8"),
        content_type="application/json",
        cache_control="no-store",
    )
    takeover = acquire_namespace_lock(
        storage, "alice", owner="fresh", now=time.time(), ttl_seconds=10
    )
    assert takeover.generation > 1
    release_namespace_lock(storage, takeover)
    assert storage.head(key) is None


def test_mutating_route_returns_409_when_namespace_lock_is_held() -> None:
    storage = InMemoryObjectStorage()
    app = _app(storage)
    client = TestClient(app)
    headers = _auth(client)
    held = acquire_namespace_lock(storage, "alice", owner="other-request")
    try:
        busy = client.post(
            "/api/cards/delete",
            json={"card_slug": "demo"},
            headers=headers,
        )
        assert busy.status_code == 409
        assert busy.json()["error"]["code"] == "namespace_busy"

        busy_upload = client.post(
            "/api/staging",
            files={"file": ("demo.pdf", b"%PDF-1.7\n%%EOF", "application/pdf")},
            data={"card_slug": "demo"},
            headers=headers,
        )
        assert busy_upload.status_code == 409
        assert busy_upload.json()["error"]["code"] == "namespace_busy"
    finally:
        release_namespace_lock(storage, held)

    ok = client.post(
        "/api/cards/delete",
        json={"card_slug": "demo"},
        headers=headers,
    )
    assert ok.status_code == 200
    assert storage.head(namespace_lock_key("alice")) is None


def test_lock_released_after_route_validation_failure() -> None:
    storage = InMemoryObjectStorage()
    client = TestClient(_app(storage))
    headers = _auth(client)
    bad = client.post(
        "/api/staging",
        files={"file": ("demo.pdf", b"not a pdf", "application/pdf")},
        data={"card_slug": "demo"},
        headers=headers,
    )
    assert bad.status_code == 400
    assert storage.head(namespace_lock_key("alice")) is None


def test_marker_is_checked_after_lock_acquisition_closing_stale_window() -> None:
    from ograph.domain.namespace import namespace_lock_key, namespace_marker_key

    class MarkerDisappearingOnLockStorage(InMemoryObjectStorage):
        def __init__(self) -> None:
            super().__init__()
            self.marker_key = namespace_marker_key("alice")
            self.lock_key = namespace_lock_key("alice")
            self.triggered = False

        def head(self, key: str):
            if key == self.lock_key and not self.triggered:
                self.triggered = True
                marker = super().head(self.marker_key)
                if marker is not None:
                    super().delete(self.marker_key, if_generation_match=marker.generation)
            return super().head(key)

    storage = MarkerDisappearingOnLockStorage()
    app = _app(storage)
    client = TestClient(app)
    headers = _auth(client)
    assert storage.head(namespace_marker_key("alice")) is not None
    response = client.post(
        "/api/staging",
        files={"file": ("demo.pdf", b"%PDF-1.7\n%%EOF", "application/pdf")},
        data={"card_slug": "demo"},
        headers=headers,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    assert "Max-Age=0" in response.headers.get("set-cookie", "")
    assert storage.head(namespace_marker_key("alice")) is None
    assert storage.list("alice/_staging/") == []
    assert storage.head(namespace_lock_key("alice")) is None
