"""Offline integration tests for M5 card list, delete, cleanup, and publish purge."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.cloudflare import FakeCloudflarePurger
from ograph.adapters.gcs import AddObjectHook, InMemoryObjectStorage
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
from ograph.domain.cards import (
    HTML_CONTENT_TYPE,
    TARGET_CACHE_CONTROL,
    card_html_key,
    card_pdf_key,
)
from ograph.domain.identity import parse_allowlist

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


def _seed_card(storage: InMemoryObjectStorage, slug: str, *, with_pdf: bool):
    html = storage.seed(
        card_html_key("alice", slug),
        b"<html><head></head><body></body></html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    pdf = None
    if with_pdf:
        pdf = storage.seed(
            card_pdf_key("alice", slug),
            PDF,
            content_type="application/pdf",
            cache_control=TARGET_CACHE_CONTROL,
        )
    return html, pdf


def test_cards_list_statuses_dangling_generations_and_legacy_stems() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    _, live_pdf = _seed_card(storage, "live", with_pdf=True)
    _seed_card(storage, "incomplete", with_pdf=False)
    storage.seed(
        "alice/content/dangling.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    dangling_info = storage.head("alice/content/dangling.pdf")
    assert live_pdf is not None and dangling_info is not None
    storage.seed(
        "alice/cards/Legacy Card!.html",
        b"<html></html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed("alice/cards/", b"", content_type="application/octet-stream", cache_control="x")
    storage.seed(
        "alice/cards/nested/nested.html",
        b"<html></html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    response = client.get("/api/cards", headers=_headers(csrf))
    assert response.status_code == 200
    body = response.json()
    by_slug = {item["card_slug"]: item for item in body["cards"]}
    assert list(by_slug) == ["Legacy Card!", "incomplete", "live"]
    assert by_slug["live"] == {
        "card_slug": "live",
        "card_url": f"{BASE_URL}/alice/cards/live.html",
        "pdf_url": f"{BASE_URL}/alice/content/live.pdf",
        "has_pdf": True,
        "status": "Live",
        "pdf_generation": live_pdf.generation,
    }
    assert by_slug["incomplete"]["has_pdf"] is False
    assert by_slug["incomplete"]["pdf_url"] is None
    assert by_slug["incomplete"]["pdf_generation"] is None
    assert by_slug["incomplete"]["status"] == "Incomplete"
    assert by_slug["Legacy Card!"]["card_url"] == f"{BASE_URL}/alice/cards/Legacy%20Card%21.html"
    assert by_slug["Legacy Card!"]["status"] == "Incomplete"
    assert body["incomplete_cards"] == ["Legacy Card!", "incomplete"]
    assert body["dangling_pdfs"] == [
        {
            "card_slug": "dangling",
            "pdf_url": f"{BASE_URL}/alice/content/dangling.pdf",
            "pdf_generation": dangling_info.generation,
        }
    ]


def test_cards_list_empty_and_unauth() -> None:
    app, _ = _app()
    client = TestClient(app)
    assert client.get("/api/cards").status_code == 401
    csrf = _auth(client)
    assert client.get("/api/cards", headers=_headers(csrf)).json() == {
        "cards": [],
        "dangling_pdfs": [],
        "incomplete_cards": [],
    }


def test_delete_card_live_generation_guard_purge_and_art_untouched() -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    _, pdf = _seed_card(storage, "demo", with_pdf=True)
    assert pdf is not None
    art = storage.seed(
        "alice/card_art/pic.png",
        b"art",
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )

    wrong = client.post(
        "/api/cards/delete",
        json={"card_slug": "demo", "expected_pdf_generation": pdf.generation + 1},
        headers=_headers(csrf),
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "pdf_changed"
    assert storage.head("alice/cards/demo.html") is not None

    deleted = client.post(
        "/api/cards/delete",
        json={"card_slug": "demo", "expected_pdf_generation": pdf.generation},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert deleted.json() == {
        "deleted": {
            "card_slug": "demo",
            "card_url": f"{BASE_URL}/alice/cards/demo.html",
            "pdf_url": f"{BASE_URL}/alice/content/demo.pdf",
        },
        "warnings": [],
    }
    assert purger.purged_urls == [
        (f"{BASE_URL}/alice/cards/demo.html", f"{BASE_URL}/alice/content/demo.pdf")
    ]
    assert storage.head("alice/cards/demo.html") is None
    assert storage.head("alice/content/demo.pdf") is None
    assert storage.head("alice/card_art/pic.png") == art


def test_delete_card_idempotent_absent_and_purge_failure_warning() -> None:
    purger = FakeCloudflarePurger(failures_remaining=1)
    app, _ = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    response = client.post(
        "/api/cards/delete",
        json={"card_slug": "missing"},
        headers=_headers(csrf),
    )
    assert response.status_code == 200
    assert response.json()["deleted"]["card_slug"] == "missing"
    assert response.json()["warnings"] == ["cache_purge_failed"]
    assert purger.purged_urls == [
        (f"{BASE_URL}/alice/cards/missing.html", f"{BASE_URL}/alice/content/missing.pdf")
    ]


def test_delete_incomplete_guard_and_pdf_disappear_conflict() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    _seed_card(storage, "legacy", with_pdf=False)
    deleted = client.post(
        "/api/cards/delete",
        json={"card_slug": "legacy", "expected_pdf_absent": True},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert storage.head(card_html_key("alice", "legacy")) is None

    _seed_card(storage, "now-live", with_pdf=True)
    mismatch = client.post(
        "/api/cards/delete",
        json={
            "card_slug": "now-live",
            "expected_pdf_generation": 999,
            "expected_pdf_absent": True,
        },
        headers=_headers(csrf),
    )
    assert mismatch.status_code == 400

    _seed_card(storage, "wait", with_pdf=True)
    disappeared = client.post(
        "/api/cards/delete",
        json={"card_slug": "wait", "expected_pdf_generation": 999999},
        headers=_headers(csrf),
    )
    assert disappeared.status_code == 409
    assert disappeared.json()["error"]["code"] == "pdf_changed"
    assert storage.head(card_html_key("alice", "wait")) is not None

    _seed_card(storage, "gone-pdf", with_pdf=False)
    missing_pdf = client.post(
        "/api/cards/delete",
        json={"card_slug": "gone-pdf", "expected_pdf_generation": 5},
        headers=_headers(csrf),
    )
    assert missing_pdf.status_code == 409
    assert missing_pdf.json()["error"]["code"] == "pdf_changed"
    assert storage.head(card_html_key("alice", "gone-pdf")) is not None


def test_delete_incomplete_concurrent_pdf_appearance_returns_409() -> None:
    app, storage = _app()
    html_info, _ = _seed_card(storage, "race", with_pdf=False)
    assert html_info is not None
    pdf_key = card_pdf_key("alice", "race")
    storage.add_hook(
        AddObjectHook(
            operation="head",
            key=pdf_key,
            target_key=pdf_key,
            data=PDF,
            content_type="application/pdf",
            cache_control=TARGET_CACHE_CONTROL,
        )
    )
    client = TestClient(app)
    csrf = _auth(client)
    response = client.post(
        "/api/cards/delete",
        json={"card_slug": "race", "expected_pdf_absent": True},
        headers=_headers(csrf),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pdf_appeared"
    assert storage.head(card_html_key("alice", "race")) is not None
    assert storage.head(pdf_key) is not None


def test_dangling_cleanup_success_conflicts_and_purge_only_pdf() -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    pdf = storage.seed(
        "alice/content/dangling.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    art = storage.seed(
        "alice/card_art/pic.png",
        b"art",
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )

    wrong = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "dangling", "expected_pdf_generation": pdf.generation + 1},
        headers=_headers(csrf),
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "pdf_changed"

    cleaned = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "dangling", "expected_pdf_generation": pdf.generation},
        headers=_headers(csrf),
    )
    assert cleaned.status_code == 200
    assert cleaned.json() == {
        "deleted": {
            "card_slug": "dangling",
            "pdf_url": f"{BASE_URL}/alice/content/dangling.pdf",
        },
        "warnings": [],
    }
    assert purger.purged_urls == [(f"{BASE_URL}/alice/content/dangling.pdf",)]
    assert storage.head("alice/content/dangling.pdf") is None
    assert storage.head("alice/card_art/pic.png") == art

    missing = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "dangling", "expected_pdf_generation": pdf.generation},
        headers=_headers(csrf),
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "missing_pdf"

    _seed_card(storage, "real", with_pdf=True)
    blocked = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "real", "expected_pdf_generation": 1},
        headers=_headers(csrf),
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "card_exists"
    bool_gen = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "real", "expected_pdf_generation": True},
        headers=_headers(csrf),
    )
    assert bool_gen.status_code == 400


def test_dangling_cleanup_concurrent_html_appearance_returns_409() -> None:
    app, storage = _app()
    pdf = storage.seed(
        "alice/content/race.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    html_key = card_html_key("alice", "race")
    storage.add_hook(
        AddObjectHook(
            operation="head",
            key=html_key,
            target_key=html_key,
            data=b"<html>appeared</html>",
            content_type=HTML_CONTENT_TYPE,
            cache_control=TARGET_CACHE_CONTROL,
        )
    )
    client = TestClient(app)
    csrf = _auth(client)
    response = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "race", "expected_pdf_generation": pdf.generation},
        headers=_headers(csrf),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "card_exists"
    assert storage.head("alice/content/race.pdf") is not None


def test_publish_uses_cloudflare_fake_and_reports_purge_warning(valid_png: bytes) -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    storage.seed(
        "alice/_staging/demo.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/card_art/pic.png",
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    response = client.post(
        "/api/cards",
        json={
            "slug": "demo",
            "title": "Demo",
            "description": "Desc",
            "image_alt": "Alt",
            "art": "pic.png",
        },
        headers=_headers(csrf),
    )
    assert response.status_code == 201
    assert response.json()["warnings"] == []
    assert purger.purged_urls == [
        (f"{BASE_URL}/alice/cards/demo.html", f"{BASE_URL}/alice/content/demo.pdf")
    ]

    failing_purger = FakeCloudflarePurger(failures_remaining=1)
    app2, storage2 = _app(purge=failing_purger)
    client2 = TestClient(app2)
    csrf2 = _auth(client2)
    storage2.seed(
        "alice/_staging/demo2.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage2.seed(
        "alice/card_art/pic.png",
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    response2 = client2.post(
        "/api/cards",
        json={
            "slug": "demo2",
            "title": "Demo2",
            "description": "Desc",
            "image_alt": "Alt",
            "art": "pic.png",
        },
        headers=_headers(csrf2),
    )
    assert response2.status_code == 201
    assert response2.json()["warnings"] == ["cache_purge_failed"]
    assert storage2.head(card_html_key("alice", "demo2")) is not None
    assert storage2.head(card_pdf_key("alice", "demo2")) is not None


@pytest.mark.parametrize("path", ["/api/cards/delete", "/api/cards/dangling-pdf/cleanup"])
def test_cards_m5_mutations_require_csrf_and_session(path: str) -> None:
    app, _ = _app()
    client = TestClient(app)
    assert client.post(path, json={"card_slug": "demo"}).status_code == 401
    csrf = _auth(client)
    no_csrf = client.post(path, json={"card_slug": "demo"}, headers={"Origin": ORIGIN})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"
    with_csrf_invalid = client.post(
        path,
        json={"card_slug": "demo"},
        headers=_headers(csrf),
    )
    expected = 200 if path == "/api/cards/delete" else 400
    assert with_csrf_invalid.status_code == expected


def test_delete_and_dangling_cleanup_allow_legacy_single_segment_stems() -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    storage.seed(
        "alice/cards/Legacy Card!.html",
        b"<html></html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    pdf = storage.seed(
        "alice/content/Legacy Card!.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    deleted = client.post(
        "/api/cards/delete",
        json={"card_slug": "Legacy Card!", "expected_pdf_generation": pdf.generation},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == {
        "card_slug": "Legacy Card!",
        "card_url": f"{BASE_URL}/alice/cards/Legacy%20Card%21.html",
        "pdf_url": f"{BASE_URL}/alice/content/Legacy%20Card%21.pdf",
    }
    assert storage.head("alice/cards/Legacy Card!.html") is None
    assert storage.head("alice/content/Legacy Card!.pdf") is None
    assert purger.purged_urls == [
        (
            f"{BASE_URL}/alice/cards/Legacy%20Card%21.html",
            f"{BASE_URL}/alice/content/Legacy%20Card%21.pdf",
        )
    ]

    dangling = storage.seed(
        "alice/content/Dangling One!.pdf",
        PDF,
        content_type="application/pdf",
        cache_control=TARGET_CACHE_CONTROL,
    )
    cleaned = client.post(
        "/api/cards/dangling-pdf/cleanup",
        json={"card_slug": "Dangling One!", "expected_pdf_generation": dangling.generation},
        headers=_headers(csrf),
    )
    assert cleaned.status_code == 200
    assert cleaned.json()["deleted"]["pdf_url"] == (
        f"{BASE_URL}/alice/content/Dangling%20One%21.pdf"
    )
    assert storage.head("alice/content/Dangling One!.pdf") is None


@pytest.mark.parametrize(
    "slug",
    ["../escape", "a/b", "a\\b", "_namespace.json", "_staging", ".", "bad?query", "bad#frag"],
)
def test_delete_and_cleanup_reject_unsafe_legacy_stems(slug: str) -> None:
    app, _ = _app()
    client = TestClient(app)
    csrf = _auth(client)
    for path, body in (
        ("/api/cards/delete", {"card_slug": slug}),
        (
            "/api/cards/dangling-pdf/cleanup",
            {"card_slug": slug, "expected_pdf_generation": 1},
        ),
    ):
        response = client.post(path, json=body, headers=_headers(csrf))
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_slug"
