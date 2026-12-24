"""Offline integration tests for PDF staging routes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.cloudflare import FakeCloudflarePurger
from ograph.adapters.gcs import InMemoryObjectStorage
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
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


def _upload(
    client: TestClient,
    csrf: str,
    *,
    card_slug: str = "demo",
    data: bytes = PDF,
    filename: str = "demo.pdf",
    content_type: str = "application/pdf",
):
    return client.post(
        "/api/staging",
        files={"file": (filename, data, content_type)},
        data={"card_slug": card_slug},
        headers=_headers(csrf),
    )


def test_staging_requires_session_csrf_and_origin() -> None:
    app, _ = _app()
    anon = TestClient(app)
    assert anon.get("/api/staging").status_code == 401
    assert (
        anon.post(
            "/api/staging",
            files={"file": ("demo.pdf", PDF, "application/pdf")},
            data={"card_slug": "demo"},
            headers={"Origin": ORIGIN},
        ).status_code
        == 401
    )
    client = TestClient(app)
    csrf = _auth(client)
    no_csrf = client.post(
        "/api/staging",
        files={"file": ("demo.pdf", PDF, "application/pdf")},
        data={"card_slug": "demo"},
        headers={"Origin": ORIGIN},
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"
    bad_origin = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": 1},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "forbidden_origin"


def test_staging_upload_list_delete_success_and_purge() -> None:
    purger = FakeCloudflarePurger()
    app, storage = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    response = _upload(client, csrf, card_slug="demo")
    assert response.status_code == 201
    item = response.json()["staged_pdf"]
    assert item["card_slug"] == "demo"
    assert item["file_url"] == f"{BASE_URL}/alice/_staging/demo.pdf"
    assert item["size_bytes"] == len(PDF)
    assert item["generation"] > 0
    assert item["collision"] is None
    stored, info = storage.read("alice/_staging/demo.pdf")
    assert stored == PDF
    assert info.content_type == "application/pdf"
    assert info.cache_control == "public, max-age=60, s-maxage=86400"

    listed = client.get("/api/staging", headers=_headers(csrf))
    assert listed.status_code == 200
    assert [x["card_slug"] for x in listed.json()["staged_pdfs"]] == ["demo"]

    wrong = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": item["generation"] + 1},
        headers=_headers(csrf),
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "staged_pdf_changed"
    assert storage.head("alice/_staging/demo.pdf") is not None

    deleted = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": item["generation"]},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert deleted.json() == {
        "deleted": {
            "card_slug": "demo",
            "file_url": f"{BASE_URL}/alice/_staging/demo.pdf",
        },
        "warnings": [],
    }
    assert purger.purged_urls == [(f"{BASE_URL}/alice/_staging/demo.pdf",)]
    assert storage.head("alice/_staging/demo.pdf") is None
    missing = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": item["generation"]},
        headers=_headers(csrf),
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "missing_staged_pdf"


def test_staging_delete_purge_failure_warning_and_bool_generation() -> None:
    purger = FakeCloudflarePurger(failures_remaining=1)
    app, _ = _app(purge=purger)
    client = TestClient(app)
    csrf = _auth(client)
    upload = _upload(client, csrf)
    gen = upload.json()["staged_pdf"]["generation"]
    deleted = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": gen},
        headers=_headers(csrf),
    )
    assert deleted.status_code == 200
    assert deleted.json()["warnings"] == ["cache_purge_failed"]
    second = client.post(
        "/api/staging/delete",
        json={"card_slug": "demo", "expected_generation": True},
        headers=_headers(csrf),
    )
    assert second.status_code == 400
    assert second.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "content_type",
    ["application/pdf", "application/pdf; charset=binary", "", "application/octet-stream"],
)
def test_staging_upload_accepts_pdf_mimes(content_type: str) -> None:
    app, _ = _app()
    client = TestClient(app)
    csrf = _auth(client)
    response = _upload(client, csrf, card_slug="ok", content_type=content_type)
    assert response.status_code == 201


@pytest.mark.parametrize(
    ("data", "slug", "content_type", "status", "code"),
    [
        (PDF, "Bad_Slug", "application/pdf", 400, "invalid_slug"),
        (PDF, "", "application/pdf", 400, "invalid_slug"),
        (PDF, "demo", "text/plain", 400, "unsupported_mime"),
        (b"<html>no</html>", "demo", "application/pdf", 400, "invalid_pdf"),
        (b"", "demo", "application/pdf", 400, "invalid_pdf"),
    ],
)
def test_staging_upload_validation_errors(
    data: bytes, slug: str, content_type: str, status: int, code: str
) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    response = _upload(client, csrf, card_slug=slug, data=data, content_type=content_type)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert storage.list("alice/_staging/") == []


def test_staging_upload_duplicate_and_missing_file() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    first = _upload(client, csrf, card_slug="demo")
    assert first.status_code == 201
    dup = _upload(client, csrf, card_slug="demo")
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "staged_pdf_exists"
    assert "delete the staged pdf" in dup.json()["error"]["message"].lower()
    assert len(storage.list("alice/_staging/")) == 1
    missing = client.post(
        "/api/staging",
        files={"not_file": ("x", b"x", "text/plain")},
        data={"card_slug": "demo"},
        headers=_headers(csrf),
    )
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "invalid_request"


def test_staging_upload_too_large_413(monkeypatch) -> None:
    import ograph.adapters.api.routes.staging as staging_route

    monkeypatch.setattr(staging_route, "MAX_PDF_BYTES", 8)
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    response = _upload(client, csrf, card_slug="big", data=b"%PDF-12345")
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "pdf_too_large"
    assert storage.list("alice/_staging/") == []


def test_staging_list_collisions_markers_and_cross_user() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)
    storage.seed("alice/cards/live.html", b"h", content_type="text/html", cache_control="cc")
    storage.seed(
        "alice/content/dangling.pdf", PDF, content_type="application/pdf", cache_control="cc"
    )
    storage.seed("alice/_staging/live.pdf", PDF, content_type="application/pdf", cache_control="cc")
    storage.seed(
        "alice/_staging/dangling.pdf", PDF, content_type="application/pdf", cache_control="cc"
    )
    storage.seed(
        "alice/_staging/fresh.pdf", PDF, content_type="application/pdf", cache_control="cc"
    )
    storage.seed("alice/_staging/", b"", content_type="application/octet-stream", cache_control="x")
    storage.seed(
        "alice/_staging/nested/x.pdf", PDF, content_type="application/pdf", cache_control="cc"
    )
    storage.seed("bob/_staging/bob.pdf", PDF, content_type="application/pdf", cache_control="cc")
    listed = client.get("/api/staging", headers=_headers(csrf))
    assert listed.status_code == 200
    rows = listed.json()["staged_pdfs"]
    assert [(r["card_slug"], r["collision"]) for r in rows] == [
        ("dangling", "dangling_pdf"),
        ("fresh", None),
        ("live", "card_exists"),
    ]
    assert rows[0]["file_url"] == f"{BASE_URL}/alice/_staging/dangling.pdf"
    assert rows[1]["size_bytes"] == len(PDF)
    assert storage.head("bob/_staging/bob.pdf") is not None


def test_staging_upload_post_write_listing_failure_falls_back_to_written_metadata(
    monkeypatch,
) -> None:
    import ograph.adapters.api.routes.staging as staging_route

    app, storage = _app()
    client = TestClient(app)
    csrf = _auth(client)

    def failing_items(storage_arg, settings_arg, user_arg):
        del storage_arg, settings_arg, user_arg
        raise staging_route.ApiError(500, "storage_failure", "listing hiccup")

    monkeypatch.setattr(staging_route, "_staged_items", failing_items)
    response = _upload(client, csrf, card_slug="fallback")
    assert response.status_code == 201
    item = response.json()["staged_pdf"]
    assert item["card_slug"] == "fallback"
    assert item["file_url"] == f"{BASE_URL}/alice/_staging/fallback.pdf"
    assert item["size_bytes"] == len(PDF)
    assert item["generation"] > 0
    assert item["collision"] is None
    assert storage.head("alice/_staging/fallback.pdf") is not None


def test_staging_upload_wraps_non_precondition_write_storage_error() -> None:
    from ograph.adapters.gcs import StorageError

    class FailingStagingWriteStorage(InMemoryObjectStorage):
        def write(self, key, data, *, content_type, cache_control, if_generation_match=None):
            if key.startswith("alice/_staging/"):
                raise StorageError("write outage")
            return super().write(
                key,
                data,
                content_type=content_type,
                cache_control=cache_control,
                if_generation_match=if_generation_match,
            )

    storage = FailingStagingWriteStorage()
    app, _ = _app(storage)
    client = TestClient(app)
    csrf = _auth(client)
    response = _upload(client, csrf, card_slug="outage")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "storage_failure"
    assert storage.list("alice/_staging/") == []


def test_staging_bounded_reader_single_read_and_413_boundary(monkeypatch) -> None:
    from types import SimpleNamespace

    import ograph.adapters.api.routes.staging as staging_route

    class _File:
        def __init__(self, data: bytes) -> None:
            self.data = data
            self.calls: list[int] = []

        def read(self, size: int) -> bytes:
            self.calls.append(size)
            return self.data[:size]

    fake_file = _File(PDF)
    upload = SimpleNamespace(file=fake_file)
    assert staging_route._read_bounded_pdf(upload) == PDF
    assert fake_file.calls == [staging_route.MAX_PDF_BYTES + 1]

    monkeypatch.setattr(staging_route, "MAX_PDF_BYTES", 4)
    too_big_file = _File(b"%PDF-12345")
    with pytest.raises(staging_route.ApiError) as excinfo:
        staging_route._read_bounded_pdf(SimpleNamespace(file=too_big_file))
    assert excinfo.value.status_code == 413
    assert excinfo.value.code == "pdf_too_large"
    assert too_big_file.calls == [5]
