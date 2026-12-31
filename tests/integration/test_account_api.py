"""Offline integration tests for destructive account deletion and teardown safety."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.cloudflare import FakeCloudflarePurger
from ograph.adapters.gcs import (
    AddObjectHook,
    FailureRule,
    InMemoryObjectStorage,
    StorageError,
)
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
from ograph.domain.cards import TARGET_CACHE_CONTROL
from ograph.domain.identity import parse_allowlist
from ograph.domain.namespace import namespace_marker_key

SECRET = "test-session-secret-0123456789abcdef"
ORIGIN = "http://localhost:8000"
BASE_URL = "https://ographs.test"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def _settings() -> ApiSettings:
    return ApiSettings(
        base_url=BASE_URL,
        app_origin=ORIGIN,
        google_client_id="test-google-client-id",
        allowlist=parse_allowlist(
            '[{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"}]'
        ),
        session_secret=SECRET,
        session_cookie_secure=False,
    )


def _app(storage=None, purge=None):
    storage = storage if storage is not None else InMemoryObjectStorage()
    app = create_app(
        settings=_settings(),
        storage=storage,
        purge=purge,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    return app, storage


def _auth(client: TestClient) -> str:
    response = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _headers(csrf: str) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def _assert_cookie_cleared(response) -> None:
    header = response.headers.get("set-cookie", "")
    assert re.match(r'ograph_session=(""|);', header), header
    assert "Max-Age=0" in header
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Path=/" in header


def _seed_owned_objects(storage: InMemoryObjectStorage) -> None:
    storage.seed(
        "alice/cards/live.html",
        b"<html></html>",
        content_type="text/html",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/content/live.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/card_art/pic.png",
        b"png",
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/_staging/next.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/cards/",
        b"",
        content_type="application/octet-stream",
        cache_control="no-cache",
    )
    storage.seed(
        "alice/cards/Legacy Card!.html",
        b"<html></html>",
        content_type="text/html",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/content/Legacy Card!.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/notes/unrecognized.txt",
        b"x",
        content_type="text/plain",
        cache_control="cc",
    )


def test_account_delete_full_teardown_purge_cookie_and_prefix_isolation() -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    _seed_owned_objects(storage)
    storage.seed(
        "alice-2/_namespace.json",
        b'{"schema": 1}',
        content_type="application/json",
        cache_control="cc",
    )
    storage.seed(
        "alice-2/cards/keep.html",
        b"<html>keep</html>",
        content_type="text/html",
        cache_control="cc",
    )
    expected_keys = [info.key for info in storage.list("alice/")]
    assert storage.head(namespace_marker_key("alice")) is not None

    response = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert response.status_code == 200
    assert response.json() == {
        "deleted": {"namespace_slug": "alice", "object_count": len(expected_keys)},
        "warnings": [],
    }
    _assert_cookie_cleared(response)
    assert app.state.namespace_directory.get_by_owner("sub-alice") is None
    assert storage.list("alice/") == []
    assert storage.list("alice-2/") != []
    assert storage.head("alice-2/_namespace.json") is not None
    assert storage.head("alice-2/cards/keep.html") is not None
    assert purger.purged_urls == [
        (
            f"{BASE_URL}/alice/_staging/next.pdf",
            f"{BASE_URL}/alice/card_art/pic.png",
            f"{BASE_URL}/alice/cards/Legacy%20Card%21.html",
            f"{BASE_URL}/alice/cards/live.html",
            f"{BASE_URL}/alice/content/Legacy%20Card%21.pdf",
            f"{BASE_URL}/alice/content/live.pdf",
        )
    ]
    assert client.get("/api/session").json() == {"authenticated": False}


def test_account_delete_requires_auth_csrf_origin_exact_confirmation_and_shape() -> None:
    app, storage = _app()
    anon = TestClient(app)
    assert anon.post("/api/account/delete", json={"namespace_slug": "alice"}).status_code == 401
    client = TestClient(app)
    csrf = _auth(client)
    _seed_owned_objects(storage)
    marker_before = storage.head(namespace_marker_key("alice"))

    no_csrf = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers={"Origin": ORIGIN},
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"
    bad_origin = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "forbidden_origin"
    extra = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice", "force": True},
        headers=_headers(csrf),
    )
    assert extra.status_code == 400
    assert extra.json()["error"]["code"] == "invalid_request"
    missing = client.post(
        "/api/account/delete",
        json={},
        headers=_headers(csrf),
    )
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "invalid_request"
    mismatch = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice-2"},
        headers=_headers(csrf),
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "confirmation_mismatch"
    assert storage.head(namespace_marker_key("alice")) == marker_before
    assert storage.head("alice/cards/live.html") is not None
    session = client.get("/api/session")
    assert session.status_code == 200
    assert session.json()["authenticated"] is True
    assert "set-cookie" not in mismatch.headers


def test_account_delete_concurrent_upload_aborts_keeps_marker_and_retry_succeeds() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    card_key = "alice/cards/a.html"
    storage.seed(card_key, b"<html></html>", content_type="text/html", cache_control="cc")
    race_key = "alice/_staging/race.pdf"
    storage.add_hook(
        AddObjectHook(
            operation="delete",
            key=card_key,
            target_key=race_key,
            data=PDF,
            content_type="application/pdf",
            cache_control=TARGET_CACHE_CONTROL,
        )
    )
    first = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert first.status_code == 500
    assert first.json()["error"]["code"] == "account_deletion_failed"
    assert "set-cookie" not in first.headers
    assert storage.head(card_key) is None
    assert storage.head(race_key) is not None
    assert storage.head(namespace_marker_key("alice")) is not None
    assert client.get("/api/session").json()["authenticated"] is True

    second = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert second.status_code == 200
    assert second.json()["deleted"] == {"namespace_slug": "alice", "object_count": 2}
    _assert_cookie_cleared(second)
    assert storage.list("alice/") == []


def test_account_delete_marker_failure_is_partial_then_retry_is_idempotent() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    _seed_owned_objects(storage)
    marker_key = namespace_marker_key("alice")
    storage.add_failure(FailureRule("delete", marker_key, timing="before", remaining=1))
    failed = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert failed.status_code == 500
    assert failed.json()["error"]["code"] == "account_deletion_failed"
    assert "set-cookie" not in failed.headers
    assert storage.head(marker_key) is not None
    assert storage.head("alice/cards/live.html") is None
    assert client.get("/api/session").json()["authenticated"] is True

    retried = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert retried.status_code == 200
    assert retried.json()["deleted"] == {"namespace_slug": "alice", "object_count": 1}
    _assert_cookie_cleared(retried)
    assert storage.list("alice/") == []


def test_account_delete_purge_failure_warns_and_stale_write_session_is_rejected() -> None:
    purger = FakeCloudflarePurger(failures_remaining=1)
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    storage.seed(
        "alice/cards/a.html", b"<html></html>", content_type="text/html", cache_control="cc"
    )
    token = client.cookies.get("ograph_session")
    assert token is not None
    stale = TestClient(app)
    stale.cookies.set("ograph_session", token)

    deleted = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert deleted.json()["warnings"] == ["cache_purge_failed"]
    _assert_cookie_cleared(deleted)
    assert storage.list("alice/") == []

    stale_write = stale.post(
        "/api/staging",
        files={"file": ("leak.pdf", PDF, "application/pdf")},
        data={"card_slug": "leak"},
        headers=_headers(csrf),
    )
    assert stale_write.status_code == 401
    assert stale_write.json()["error"]["code"] == "unauthenticated"
    _assert_cookie_cleared(stale_write)
    assert storage.list("alice/") == []
    assert storage.head(namespace_marker_key("alice")) is None


def test_account_delete_listing_failure_retains_session_and_marker() -> None:
    class FailingListStorage(InMemoryObjectStorage):
        def list(self, prefix: str):
            if prefix == "alice/":
                raise StorageError("list permission denied")
            return super().list(prefix)

    storage = FailingListStorage()
    app, _ = _app(storage)
    client = TestClient(app)
    csrf = _auth(client)
    response = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "account_deletion_failed"
    assert "set-cookie" not in response.headers
    assert storage.head(namespace_marker_key("alice")) is not None
    assert client.get("/api/session").json()["authenticated"] is True


def test_account_delete_is_idempotent_when_marker_already_absent() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    marker_key = namespace_marker_key("alice")
    marker = storage.head(marker_key)
    assert marker is not None
    storage.delete(marker_key, if_generation_match=marker.generation)
    storage.seed(
        "alice/cards/a.html", b"<html></html>", content_type="text/html", cache_control="cc"
    )
    response = client.post(
        "/api/account/delete",
        json={"namespace_slug": "alice"},
        headers=_headers(csrf),
    )
    assert response.status_code == 200
    assert response.json()["deleted"] == {"namespace_slug": "alice", "object_count": 1}
    _assert_cookie_cleared(response)
    assert storage.list("alice/") == []
