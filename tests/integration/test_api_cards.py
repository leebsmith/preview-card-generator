"""Integration tests for the Milestone 1 JSON API over in-memory storage."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.gcs import FailureRule, InMemoryObjectStorage
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
from ograph.domain.cards import (
    HTML_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    TARGET_CACHE_CONTROL,
    art_key,
    card_html_key,
    card_pdf_key,
    staging_pdf_key,
)
from ograph.domain.identity import parse_allowlist

BASE_URL = "https://ographs.test"
USER = "alice"
EMAIL = "alice@example.com"
TEST_SECRET = "test-session-secret-0123456789abcdef"
LOGIN_ORIGIN = "http://localhost:8000"


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "slug": "smoke-test",
        "title": "Smoke Test Card",
        "description": "Short description for testing.",
        "image_alt": "Smoke test preview image",
        "art": "smoke-test.png",
    }
    payload.update(overrides)
    return payload


def _seed_inputs(
    storage: InMemoryObjectStorage,
    png_bytes: bytes,
    pdf_bytes: bytes,
    *,
    art: str = "smoke-test.png",
    artifact_bytes: bytes | None = None,
) -> dict[str, str]:
    staged_key = staging_pdf_key(USER, "smoke-test")
    art_object_key = (
        art_key(USER, art)
        if art.endswith((".png", ".jpg", ".jpeg", ".webp"))
        else (f"{USER}/card_art/{art}")
    )
    storage.seed(
        staged_key,
        pdf_bytes,
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        art_object_key,
        artifact_bytes if artifact_bytes is not None else png_bytes,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    return {
        "staged": staged_key,
        "art": art_object_key,
        "html": card_html_key(USER, "smoke-test"),
        "pdf": card_pdf_key(USER, "smoke-test"),
    }


def _settings(base_url: str = BASE_URL) -> ApiSettings:
    allowlist = parse_allowlist('[{"namespace_slug":"alice","email":"alice@example.com"}]')
    return ApiSettings(
        base_url=base_url,
        app_origin=LOGIN_ORIGIN,
        google_client_id="test-google-client-id",
        allowlist=allowlist,
        session_secret=TEST_SECRET,
        session_cookie_secure=False,
    )


def _client(
    storage: InMemoryObjectStorage,
    purge=None,
    base_url: str = BASE_URL,
) -> TestClient:
    verifier = FakeGoogleTokenVerifier({"alice-token": VerifiedIdentity(EMAIL, True, "sub-alice")})
    app = create_app(
        settings=_settings(base_url),
        storage=storage,
        purge=purge,
        verifier=verifier,
    )
    client = TestClient(app)
    response = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
        headers={"Origin": LOGIN_ORIGIN},
    )
    assert response.status_code == 200
    client.headers.update({"X-CSRF-Token": response.json()["csrf_token"]})
    return client


def test_health_returns_ok() -> None:
    client = _client(InMemoryObjectStorage())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_card_success_returns_urls_and_writes_bundle(
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    keys = _seed_inputs(storage, valid_png, valid_pdf)
    purged: list[tuple[str, ...]] = []
    client = _client(storage, purge=purged.append)

    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 201
    body = response.json()
    assert body == {
        "card": {
            "slug": "smoke-test",
            "card_url": f"{BASE_URL}/{USER}/cards/smoke-test.html",
            "pdf_url": f"{BASE_URL}/{USER}/content/smoke-test.pdf",
            "image_url": f"{BASE_URL}/{USER}/card_art/smoke-test.png",
        },
        "warnings": [],
    }
    assert purged == [
        (
            f"{BASE_URL}/{USER}/cards/smoke-test.html",
            f"{BASE_URL}/{USER}/content/smoke-test.pdf",
        )
    ]
    html_bytes, html_info = storage.read(keys["html"])
    assert f"{BASE_URL}/{USER}/cards/smoke-test.html".encode() in html_bytes
    assert f"{BASE_URL}/{USER}/content/smoke-test.pdf".encode() in html_bytes
    assert html_info.content_type == HTML_CONTENT_TYPE
    assert html_info.cache_control == TARGET_CACHE_CONTROL
    assert storage.read(keys["pdf"])[0] == valid_pdf
    assert storage.head(keys["staged"]) is None


@pytest.mark.parametrize(
    "payload",
    [
        {"slug": "smoke-test"},
        _payload(extra_field="nope"),
        _payload(user="mallory"),
        _payload(title=123),
    ],
)
def test_invalid_request_payload_returns_400_envelope(
    payload: dict[str, Any],
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    _seed_inputs(storage, valid_png, valid_pdf)
    client = _client(storage)
    response = client.post("/api/cards", json=payload)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["message"]


@pytest.mark.parametrize(
    ("overrides", "art_name", "art_bytes_kind", "expected_code"),
    [
        ({"slug": "Bad_Slug"}, "smoke-test.png", "png", "invalid_slug"),
        ({"description": "x" * 201}, "smoke-test.png", "png", "invalid_description"),
        ({"art": "../evil.png"}, "smoke-test.png", "png", "invalid_filename"),
        ({"art": "pic.svg"}, "pic.svg", "png", "unsupported_image_extension"),
        ({"art": "pic.jpg"}, "pic.jpg", "png", "extension_mismatch"),
        ({"art": "evil.png"}, "evil.png", "svg", "svg_not_supported"),
    ],
)
def test_domain_validation_errors_return_400(
    overrides: dict[str, Any],
    art_name: str,
    art_bytes_kind: str,
    expected_code: str,
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    artifact = valid_png
    if art_bytes_kind == "svg":
        artifact = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
    _seed_inputs(
        storage,
        valid_png,
        valid_pdf,
        art=art_name,
        artifact_bytes=artifact,
    )
    client = _client(storage)
    payload = _payload(**overrides)
    if "art" not in overrides:
        payload["art"] = art_name
    response = client.post("/api/cards", json=payload)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == expected_code


def test_invalid_pdf_returns_400_code(valid_png: bytes) -> None:
    storage = InMemoryObjectStorage()
    _seed_inputs(storage, valid_png, b"<html>not a pdf</html>")
    client = _client(storage)
    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_pdf"


def test_existing_card_and_dangling_pdf_conflicts_return_409(
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    keys = _seed_inputs(storage, valid_png, valid_pdf)
    storage.seed(
        keys["html"],
        b"<html>exists</html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    client = _client(storage)
    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "card_exists"

    storage2 = InMemoryObjectStorage()
    keys2 = _seed_inputs(storage2, valid_png, valid_pdf)
    storage2.seed(
        keys2["pdf"],
        valid_pdf,
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    client2 = _client(storage2)
    response2 = client2.post("/api/cards", json=_payload())
    assert response2.status_code == 409
    assert response2.json()["error"]["code"] == "dangling_pdf"


def test_missing_staged_pdf_or_art_returns_404(
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    storage.seed(
        art_key(USER, "smoke-test.png"),
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    client = _client(storage)
    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "missing_staged_pdf"

    storage2 = InMemoryObjectStorage()
    storage2.seed(
        staging_pdf_key(USER, "smoke-test"),
        valid_pdf,
        content_type=PDF_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    client2 = _client(storage2)
    response2 = client2.post("/api/cards", json=_payload())
    assert response2.status_code == 404
    assert response2.json()["error"]["code"] == "missing_art"


def test_storage_failure_returns_500_after_rollback(
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    keys = _seed_inputs(storage, valid_png, valid_pdf)
    storage.add_failure(FailureRule("write", keys["html"], timing="after"))
    client = _client(storage)

    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "storage_failure"
    assert storage.head(keys["html"]) is None
    assert storage.head(keys["pdf"]) is None
    assert storage.head(keys["staged"]) is not None


def test_purge_failure_is_nonfatal_warning(
    valid_png: bytes,
    valid_pdf: bytes,
) -> None:
    storage = InMemoryObjectStorage()
    keys = _seed_inputs(storage, valid_png, valid_pdf)

    def failing_purge(urls: tuple[str, ...]) -> None:
        del urls
        raise RuntimeError("purge denied")

    client = _client(storage, purge=failing_purge)
    response = client.post("/api/cards", json=_payload())
    assert response.status_code == 201
    assert response.json()["warnings"] == ["cache_purge_failed"]
    assert storage.head(keys["html"]) is not None
    assert storage.head(keys["pdf"]) is not None
