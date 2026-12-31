"""Offline integration tests for GIS auth, sessions, CSRF, and onboarding."""

from __future__ import annotations

import re
import time
from dataclasses import replace
from typing import Annotated
from unittest.mock import patch

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import SessionContext, require_session
from ograph.adapters.gcs import (
    InMemoryObjectStorage,
    ObjectInfo,
    StorageError,
)
from ograph.adapters.gis import (
    FakeGoogleTokenVerifier,
    GisServiceUnavailable,
    GisTokenInvalid,
    VerifiedIdentity,
)
from ograph.domain.identity import parse_allowlist
from ograph.domain.namespace import namespace_marker_key

SECRET = "test-session-secret-0123456789abcdef"
ORIGIN = "http://localhost:8000"
BASE_URL = "https://ographs.test"
MARKER_BODY = b'{"schema": 1}'


def _settings(
    allowlist_json: str,
    *,
    secure: bool = False,
    ttl: int = 28800,
) -> ApiSettings:
    return ApiSettings(
        base_url=BASE_URL,
        app_origin=ORIGIN,
        google_client_id="test-google-client-id",
        allowlist=parse_allowlist(allowlist_json),
        session_secret=SECRET,
        session_ttl_seconds=ttl,
        session_cookie_secure=secure,
    )


def _allowlist_alice() -> str:
    return '[{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"}]'


def _alice_app(
    storage: InMemoryObjectStorage | None = None,
    *,
    allowlist_json: str = _allowlist_alice(),
):
    storage = storage if storage is not None else InMemoryObjectStorage()
    verifier = FakeGoogleTokenVerifier(
        {
            "alice-token": VerifiedIdentity("Alice@Example.com", True, "sub-alice"),
        }
    )
    app = create_app(
        settings=_settings(allowlist_json),
        storage=storage,
        verifier=verifier,
    )
    return app, storage, verifier


def _sign_in(client: TestClient, token: str = "alice-token", *, origin: str | None = ORIGIN):
    headers = {"Origin": origin} if origin is not None else {}
    return client.post("/api/auth/google", json={"credential": token}, headers=headers)


def test_config_returns_only_public_google_client_id() -> None:
    app, _, _ = _alice_app()
    response = TestClient(app).get("/api/config")
    assert response.status_code == 200
    assert response.json() == {"google_client_id": "test-google-client-id"}
    assert set(response.json()) == {"google_client_id"}


def test_sign_in_creates_marker_sets_cookie_and_session_roundtrip() -> None:
    app, storage, _ = _alice_app()
    client = TestClient(app)
    assert client.get("/api/session").json() == {"authenticated": False}

    response = _sign_in(client)
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["user"] == {
        "email": "alice@example.com",
        "namespace_slug": "alice",
        "namespace_url_prefix": f"{BASE_URL}/alice/",
        "allowlist_active": True,
    }
    assert body["csrf_token"]
    cookie_header = response.headers["set-cookie"]
    assert cookie_header.startswith("ograph_session=")
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header
    assert "Path=/" in cookie_header
    assert "Max-Age=28800" in cookie_header
    assert "Secure" not in cookie_header

    marker_key = namespace_marker_key("alice")
    marker_data, marker_info = storage.read(marker_key)
    assert marker_data == MARKER_BODY
    assert marker_info.content_type == "application/json"

    session = client.get("/api/session")
    assert session.status_code == 200
    assert session.json()["authenticated"] is True
    assert session.json()["user"]["email"] == "alice@example.com"
    assert session.json()["csrf_token"] == body["csrf_token"]


def test_secure_cookie_attribute_follows_settings() -> None:
    app = create_app(
        settings=_settings(_allowlist_alice(), secure=True),
        storage=InMemoryObjectStorage(),
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    client = TestClient(app, base_url="https://testserver")
    response = _sign_in(client)
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]


def test_allowlist_matching_requires_sub_email_and_verified_flag() -> None:
    allowlist = (
        "["
        '{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"},'
        '{"namespace_slug":"bob","email":"boB@example.com"},'
        '{"namespace_slug":"carol","sub":"sub-carol"}'
        "]"
    )

    # Entry with sub requires exact sub match; email-only fallback is rejected.
    verifier = FakeGoogleTokenVerifier(
        {
            "wrong-sub": VerifiedIdentity("alice@example.com", True, "sub-other"),
            "bob": VerifiedIdentity("BOB@example.com", True, "whatever"),
            "carol": VerifiedIdentity("someone@example.com", True, "sub-carol"),
            "unverified": VerifiedIdentity("alice@example.com", False, "sub-alice"),
            "str-verified": VerifiedIdentity("alice@example.com", "true", "sub-alice"),
        }
    )
    app = create_app(
        settings=_settings(allowlist),
        storage=InMemoryObjectStorage(),
        verifier=verifier,
    )
    client = TestClient(app)

    wrong_sub = _sign_in(client, "wrong-sub")
    assert wrong_sub.status_code == 403
    assert wrong_sub.json()["error"] == {
        "code": "not_authorized",
        "message": "This Google account is not authorized to access this app.",
    }
    assert "set-cookie" not in wrong_sub.headers

    assert _sign_in(client, "bob").status_code == 200
    carol_client = TestClient(app)
    assert _sign_in(carol_client, "carol").status_code == 200

    for token in ("unverified", "str-verified"):
        result = _sign_in(TestClient(app), token)
        assert result.status_code == 401
        assert result.json()["error"]["code"] == "google_token_invalid"


def test_sign_in_errors_map_tokens_and_service_failures() -> None:
    tokens = {
        "invalid": GisTokenInvalid("bad"),
        "service": GisServiceUnavailable("down"),
        "good": VerifiedIdentity("stranger@example.com", True, "sub-stranger"),
    }
    app = create_app(
        settings=_settings(_allowlist_alice()),
        storage=InMemoryObjectStorage(),
        verifier=FakeGoogleTokenVerifier(tokens),
    )
    client = TestClient(app)
    invalid = _sign_in(client, "invalid")
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "google_token_invalid"
    assert "could not be verified" in invalid.json()["error"]["message"]
    service = _sign_in(client, "service")
    assert service.status_code == 503
    assert service.json()["error"]["code"] == "google_service_unavailable"
    assert "temporarily unavailable" in service.json()["error"]["message"]
    denied = _sign_in(client, "good")
    assert denied.status_code == 403
    assert denied.json()["error"]["message"] == (
        "This Google account is not authorized to access this app."
    )


def test_sign_in_requires_json_content_type_and_matching_origin() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    wrong_type = client.post(
        "/api/auth/google",
        content='{"credential":"alice-token"}',
        headers={"Content-Type": "text/plain", "Origin": ORIGIN},
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["error"]["code"] == "invalid_request"
    wrong_origin = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
        headers={"Origin": "https://evil.example"},
    )
    assert wrong_origin.status_code == 403
    assert wrong_origin.json()["error"]["code"] == "forbidden_origin"
    no_origin = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
    )
    assert no_origin.status_code == 200


def test_onboarding_preserves_existing_namespace_and_marker() -> None:
    storage = InMemoryObjectStorage()
    marker_key = namespace_marker_key("alice")
    marker_info = storage.seed(
        marker_key,
        MARKER_BODY,
        content_type="application/json",
        cache_control="public, max-age=60",
    )
    legacy_key = "alice/cards/abstract-scene-2.html"
    folder_marker = "alice/cards/"
    storage.seed(
        legacy_key,
        b"<html>legacy</html>",
        content_type="text/html",
        cache_control="public, max-age=60",
    )
    storage.seed(
        folder_marker,
        b"",
        content_type="application/octet-stream",
        cache_control="no-cache",
    )
    app, _, _ = _alice_app(storage)
    response = _sign_in(TestClient(app))
    assert response.status_code == 200
    _, marker_after = storage.read(marker_key)
    assert marker_after.generation == marker_info.generation
    assert storage.read(legacy_key)[0] == b"<html>legacy</html>"
    assert storage.head(folder_marker) is not None


@pytest.mark.parametrize("marker_body", [b'{"schema": 2}', b"not-json", b'{"schema": 1, "x": 1}'])
def test_invalid_existing_marker_fails_closed_without_cookie(marker_body: bytes) -> None:
    storage = InMemoryObjectStorage()
    marker_key = namespace_marker_key("alice")
    storage.seed(
        marker_key,
        marker_body,
        content_type="application/json",
        cache_control="public, max-age=60",
    )
    app, _, _ = _alice_app(storage)
    client = TestClient(app)
    response = _sign_in(client)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "namespace_invalid"
    assert "set-cookie" not in response.headers
    assert storage.read(marker_key)[0] == marker_body


class _RaceStorage:
    """Storage wrapper simulating a concurrent marker writer."""

    def __init__(self, inner: InMemoryObjectStorage, marker_key: str, winner_body: bytes) -> None:
        self.inner = inner
        self.marker_key = marker_key
        self.winner_body = winner_body
        self.raced = False

    def head(self, key: str) -> ObjectInfo | None:
        if key == self.marker_key and not self.raced:
            return None
        return self.inner.head(key)

    def read(self, key: str) -> tuple[bytes, ObjectInfo]:
        return self.inner.read(key)

    def write(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
        if_generation_match: int | None = None,
    ) -> ObjectInfo:
        if key == self.marker_key and not self.raced:
            self.raced = True
            self.inner.seed(
                key,
                self.winner_body,
                content_type="application/json",
                cache_control="public, max-age=60",
            )
        return self.inner.write(
            key,
            data,
            content_type=content_type,
            cache_control=cache_control,
            if_generation_match=if_generation_match,
        )

    def copy(self, source_key: str, destination_key: str, **kwargs) -> ObjectInfo:
        return self.inner.copy(source_key, destination_key, **kwargs)

    def delete(self, key: str, *, if_generation_match: int | None = None) -> None:
        self.inner.delete(key, if_generation_match=if_generation_match)


@pytest.mark.parametrize(
    ("winner_body", "expected_status", "expected_code"),
    [
        (MARKER_BODY, 200, None),
        (b'{"schema": 9}', 500, "namespace_invalid"),
    ],
)
def test_onboarding_race_412_reads_and_validates_winning_marker(
    winner_body: bytes,
    expected_status: int,
    expected_code: str | None,
) -> None:
    inner = InMemoryObjectStorage()
    storage = _RaceStorage(inner, namespace_marker_key("alice"), winner_body)
    app = create_app(
        settings=_settings(_allowlist_alice()),
        storage=storage,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    response = _sign_in(TestClient(app))
    assert response.status_code == expected_status
    if expected_code is not None:
        assert response.json()["error"]["code"] == expected_code
        assert "set-cookie" not in response.headers
    else:
        assert inner.read(namespace_marker_key("alice"))[0] == winner_body


class _FailingHeadStorage(_RaceStorage):
    def head(self, key: str) -> ObjectInfo | None:
        if key == self.marker_key:
            raise StorageError("storage permission denied")
        return self.inner.head(key)


def test_onboarding_storage_error_returns_503_without_cookie() -> None:
    storage = _FailingHeadStorage(
        InMemoryObjectStorage(),
        namespace_marker_key("alice"),
        MARKER_BODY,
    )
    app = create_app(
        settings=_settings(_allowlist_alice()),
        storage=storage,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    response = _sign_in(TestClient(app))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "onboarding_failed"
    assert "set-cookie" not in response.headers


def test_strict_session_revalidation_rejects_removed_identity() -> None:
    app, storage, _ = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    assert sign_in.status_code == 200
    csrf = sign_in.json()["csrf_token"]
    token = client.cookies.get("ograph_session")
    assert token is not None

    app.state.settings = replace(
        app.state.settings,
        allowlist=parse_allowlist("[]"),
    )
    session = client.get("/api/session")
    assert session.status_code == 200
    assert session.json() == {"authenticated": False}
    assert "ograph_session=" in session.headers.get("set-cookie", "")
    assert storage.head(namespace_marker_key("alice2")) is None

    fresh_client = TestClient(app)
    fresh_client.cookies.set("ograph_session", token)
    protected = fresh_client.post(
        "/api/cards",
        json={},
        headers={"X-CSRF-Token": csrf, "Origin": ORIGIN},
    )
    assert protected.status_code == 401
    assert protected.json()["error"]["code"] == "unauthenticated"


def test_changing_legacy_allowlist_slug_does_not_rescope_session() -> None:
    app, storage, _ = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    assert sign_in.status_code == 200
    app.state.settings = replace(
        app.state.settings,
        allowlist=parse_allowlist(
            '[{"namespace_slug":"alice2","email":"alice@example.com","sub":"sub-alice"}]'
        ),
    )
    session = client.get("/api/session")
    assert session.status_code == 200
    assert session.json()["authenticated"] is True
    assert session.json()["user"]["namespace_slug"] == "alice"
    assert storage.head(namespace_marker_key("alice2")) is None


def test_csrf_required_for_cards_and_signout_and_signout_clears_cookie() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    csrf = sign_in.json()["csrf_token"]

    no_csrf = client.post("/api/cards", json={}, headers={"Origin": ORIGIN})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"
    assert client.get("/api/session").json()["authenticated"] is True

    wrong_csrf = client.post(
        "/api/cards",
        json={},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
    )
    assert wrong_csrf.status_code == 403

    with_csrf_invalid_payload = client.post(
        "/api/cards",
        json={},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert with_csrf_invalid_payload.status_code == 400
    assert with_csrf_invalid_payload.json()["error"]["code"] == "invalid_request"

    extra_user = client.post(
        "/api/cards",
        json={
            "slug": "smoke-test",
            "title": "t",
            "description": "d",
            "image_alt": "a",
            "art": "pic.png",
            "user": "bob",
        },
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert extra_user.status_code == 400

    signout_no_csrf = client.post("/api/auth/signout", headers={"Origin": ORIGIN})
    assert signout_no_csrf.status_code == 403
    assert client.get("/api/session").json()["authenticated"] is True

    signout = client.post(
        "/api/auth/signout",
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert signout.status_code == 204
    assert "ograph_session=" in signout.headers["set-cookie"]
    assert client.get("/api/session").json() == {"authenticated": False}
    unauth_signout = client.post("/api/auth/signout", headers={"Origin": ORIGIN})
    assert unauth_signout.status_code == 401


def _assert_session_cookie_cleared(response, *, secure: bool = False) -> None:
    header = response.headers.get("set-cookie", "")
    assert re.match(r'ograph_session=(""|);', header), header
    assert "Max-Age=0" in header
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Path=/" in header
    assert ("Secure" in header) is secure


def _post_route(client: TestClient, path: str, *, json_body: dict | None = None):
    headers = {"Origin": ORIGIN}
    if path == "/api/cards":
        return client.post(path, json=json_body or {}, headers=headers)
    return client.post(path, headers=headers)


def test_tampered_session_cookie_is_rejected() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    client.cookies.set("ograph_session", "tampered-token")
    assert client.get("/api/session").json() == {"authenticated": False}
    response = client.post("/api/cards", json={}, headers={"Origin": ORIGIN})
    assert response.status_code == 401


@pytest.mark.parametrize("path", ["/api/auth/signout", "/api/cards"])
@pytest.mark.parametrize("secure", [False, True])
def test_tampered_cookie_401_clears_cookie_on_unsafe_routes(path: str, secure: bool) -> None:
    app = create_app(
        settings=_settings(_allowlist_alice(), secure=secure),
        storage=InMemoryObjectStorage(),
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    base_url = "https://testserver" if secure else "http://testserver"
    client = TestClient(app, base_url=base_url)
    client.cookies.set("ograph_session", "tampered-token")
    response = _post_route(client, path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    _assert_session_cookie_cleared(response, secure=secure)


@pytest.mark.parametrize("path", ["/api/auth/signout", "/api/cards"])
def test_removed_session_cookie_401_clears_cookie(path: str) -> None:
    replacement_allowlist = "[]"
    app, storage, verifier = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    assert sign_in.status_code == 200
    token = client.cookies.get("ograph_session")
    assert token is not None
    updated_settings = replace(
        app.state.settings,
        allowlist=parse_allowlist(replacement_allowlist),
    )
    updated_app = create_app(
        settings=updated_settings,
        storage=storage,
        verifier=verifier,
    )
    fresh_client = TestClient(updated_app)
    fresh_client.cookies.set("ograph_session", token)
    response = _post_route(fresh_client, path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    _assert_session_cookie_cleared(response, secure=False)


def test_expired_cookie_401_clears_cookie() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    assert sign_in.status_code == 200
    token = client.cookies.get("ograph_session")
    assert token is not None
    fresh_client = TestClient(app)
    fresh_client.cookies.set("ograph_session", token)
    future = time.time() + 28800 + 100
    with patch("itsdangerous.timed.time.time", return_value=future):
        response = _post_route(fresh_client, "/api/auth/signout")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    _assert_session_cookie_cleared(response, secure=False)


def test_require_session_handler_emits_clear_cookie_for_safe_route() -> None:
    app, _, _ = _alice_app()

    @app.get("/api/test-protected")
    def protected(session: Annotated[SessionContext, Depends(require_session)]) -> dict[str, str]:
        return {"namespace_slug": session.namespace_slug}

    client = TestClient(app)
    client.cookies.set("ograph_session", "tampered-token")
    response = client.get("/api/test-protected")
    assert response.status_code == 401
    _assert_session_cookie_cleared(response, secure=False)


@pytest.mark.parametrize("path", ["/api/auth/signout", "/api/cards"])
def test_protected_route_without_cookie_401_has_no_set_cookie(path: str) -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    response = _post_route(client, path)
    assert response.status_code == 401
    assert "set-cookie" not in response.headers


def test_google_token_invalid_401_does_not_clear_cookie() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    response = _sign_in(client, "unknown-token")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "google_token_invalid"
    assert "set-cookie" not in response.headers


def test_csrf_failed_403_does_not_clear_session_cookie() -> None:
    app, _, _ = _alice_app()
    client = TestClient(app)
    sign_in = _sign_in(client)
    assert sign_in.status_code == 200
    response = client.post("/api/cards", json={}, headers={"Origin": ORIGIN})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert "set-cookie" not in response.headers
    assert client.get("/api/session").json()["authenticated"] is True


def test_default_app_factory_never_uses_fake_verifier(monkeypatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id")
    monkeypatch.setenv("APP_ORIGIN", ORIGIN)
    monkeypatch.setenv("ALLOWLIST_JSON", _allowlist_alice())
    app = create_app(storage=InMemoryObjectStorage())
    assert app.state.verifier.__class__.__name__ == "GoogleIdTokenVerifier"


@pytest.mark.parametrize(
    "env_overrides",
    [
        {"SESSION_SECRET": "too-short"},
        {"SESSION_SECRET": ""},
        {"ALLOWLIST_JSON": ""},
        {"ALLOWLIST_JSON": "{}"},
        {"GOOGLE_CLIENT_ID": ""},
    ],
)
def test_env_factory_fails_closed_on_missing_or_invalid_settings(
    monkeypatch, env_overrides
) -> None:
    from ograph.adapters.api.config import ApiSettings, ConfigError

    env = {
        "SESSION_SECRET": SECRET,
        "GOOGLE_CLIENT_ID": "test-google-client-id",
        "APP_ORIGIN": ORIGIN,
        "PUBLIC_BASE_URL": BASE_URL,
        "ALLOWLIST_JSON": _allowlist_alice(),
    }
    env.update(env_overrides)
    for key in env:
        monkeypatch.setenv(key, env[key])
    with pytest.raises(ConfigError):
        ApiSettings.from_env()


def test_admission_only_allowlist_requires_namespace_onboarding_before_session() -> None:
    allowlist = '[{"email":"new@example.com","sub":"sub-new"}]'
    verifier = FakeGoogleTokenVerifier(
        {"new-token": VerifiedIdentity("new@example.com", True, "sub-new")}
    )
    app = create_app(
        settings=_settings(allowlist),
        storage=InMemoryObjectStorage(),
        verifier=verifier,
    )
    client = TestClient(app)

    pending = _sign_in(client, "new-token")
    assert pending.status_code == 200
    assert pending.json() == {"authenticated": False, "onboarding_required": True}
    assert "set-cookie" not in pending.headers
    assert client.get("/api/session").json() == {"authenticated": False}
    assert app.state.namespace_directory.get_by_owner("sub-new") is None
    assert app.state.storage.head(namespace_marker_key("new")) is None

    completed = client.post(
        "/api/auth/google",
        json={"credential": "new-token", "namespace_slug": "new"},
        headers={"Origin": ORIGIN},
    )
    assert completed.status_code == 200
    assert completed.json()["authenticated"] is True
    assert completed.json()["user"]["namespace_slug"] == "new"
    assert app.state.namespace_directory.get_by_owner("sub-new").slug == "new"
    assert app.state.storage.read(namespace_marker_key("new"))[0] == MARKER_BODY
    token = client.cookies.get("ograph_session")
    assert token is not None
    from ograph.adapters.api.security import load_session_token

    loaded = load_session_token(SECRET, token, max_age=300)
    assert loaded is not None
    assert not hasattr(loaded, "namespace_slug")


def test_namespace_onboarding_rejects_invalid_taken_and_second_namespaces() -> None:
    allowlist = (
        '[{"email":"alice@example.com","sub":"sub-alice"},'
        '{"email":"bob@example.com","sub":"sub-bob"}]'
    )
    verifier = FakeGoogleTokenVerifier(
        {
            "alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice"),
            "bob-token": VerifiedIdentity("bob@example.com", True, "sub-bob"),
        }
    )
    app = create_app(
        settings=_settings(allowlist),
        storage=InMemoryObjectStorage(),
        verifier=verifier,
    )
    client = TestClient(app)
    assert _sign_in(client, "alice-token").json()["onboarding_required"] is True

    invalid = client.post(
        "/api/auth/google",
        json={"credential": "alice-token", "namespace_slug": "Bad Slug"},
        headers={"Origin": ORIGIN},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_namespace"

    created = client.post(
        "/api/auth/google",
        json={"credential": "alice-token", "namespace_slug": "alice"},
        headers={"Origin": ORIGIN},
    )
    assert created.status_code == 200

    second = TestClient(app).post(
        "/api/auth/google",
        json={"credential": "alice-token", "namespace_slug": "alice-2"},
        headers={"Origin": ORIGIN},
    )
    assert second.status_code == 400
    assert second.json()["error"]["code"] == "namespace_already_set"

    bob_client = TestClient(app)
    assert _sign_in(bob_client, "bob-token").json()["onboarding_required"] is True
    taken = bob_client.post(
        "/api/auth/google",
        json={"credential": "bob-token", "namespace_slug": "alice"},
        headers={"Origin": ORIGIN},
    )
    assert taken.status_code == 409
    assert taken.json()["error"]["code"] == "namespace_taken"
    assert app.state.namespace_directory.get_by_owner("sub-bob") is None


def test_legacy_allowlist_slug_claims_existing_namespace_without_picker() -> None:
    app, storage, _ = _alice_app()
    response = _sign_in(TestClient(app))
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert response.json()["user"]["namespace_slug"] == "alice"
    assert app.state.namespace_directory.get_by_owner("sub-alice").slug == "alice"
    assert storage.head(namespace_marker_key("alice")) is not None
