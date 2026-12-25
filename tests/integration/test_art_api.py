"""Offline integration tests for card-art upload, listing, and deletion APIs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.gcs import InMemoryObjectStorage, ObjectInfo, StorageError
from ograph.adapters.gis import FakeGoogleTokenVerifier, VerifiedIdentity
from ograph.domain.cards import HTML_CONTENT_TYPE, TARGET_CACHE_CONTROL
from ograph.domain.identity import parse_allowlist

SECRET = "test-session-secret-0123456789abcdef"
ORIGIN = "http://localhost:8000"
BASE_URL = "https://ographs.test"
USER = "alice"


def _settings(*, secure: bool = False) -> ApiSettings:
    return ApiSettings(
        base_url=BASE_URL,
        app_origin=ORIGIN,
        google_client_id="test-google-client-id",
        allowlist=parse_allowlist(
            '[{"namespace_slug":"alice","email":"alice@example.com","sub":"sub-alice"}]'
        ),
        session_secret=SECRET,
        session_cookie_secure=secure,
    )


def _app(storage: InMemoryObjectStorage | None = None, purge=None):
    storage = storage if storage is not None else InMemoryObjectStorage()
    app = create_app(
        settings=_settings(),
        storage=storage,
        purge=purge,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("Alice@Example.com", True, "sub-alice")}
        ),
    )
    return app, storage


def _sign_in(client: TestClient) -> str:
    response = client.post(
        "/api/auth/google",
        json={"credential": "alice-token"},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _post_headers(csrf: str) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def _upload(
    client: TestClient,
    csrf: str,
    *,
    filename: str = "pic.png",
    data: bytes,
    content_type: str = "image/png",
    explicit_filename: str | None = None,
):
    form_data = {"filename": explicit_filename} if explicit_filename is not None else None
    return client.post(
        "/api/art",
        files={"file": (filename, data, content_type)},
        data=form_data,
        headers=_post_headers(csrf),
    )


def _seed_art(storage: InMemoryObjectStorage, filename: str, data: bytes, content_type: str):
    storage.seed(
        f"{USER}/card_art/{filename}",
        data,
        content_type=content_type,
        cache_control=TARGET_CACHE_CONTROL,
    )


def _seed_card(
    storage: InMemoryObjectStorage,
    slug: str,
    html: str,
    *,
    with_pdf: bool = True,
) -> None:
    storage.seed(
        f"{USER}/cards/{slug}.html",
        html.encode(),
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    if with_pdf:
        storage.seed(
            f"{USER}/content/{slug}.pdf",
            b"%PDF-1.7\n%%EOF\n",
            content_type="application/pdf",
            cache_control=TARGET_CACHE_CONTROL,
        )


def test_art_api_requires_session_and_csrf(valid_png: bytes) -> None:
    app, _ = _app()
    anonymous = TestClient(app)
    assert anonymous.get("/api/art").status_code == 401
    assert (
        anonymous.post(
            "/api/art",
            files={"file": ("pic.png", valid_png, "image/png")},
            headers={"Origin": ORIGIN},
        ).status_code
        == 401
    )
    assert (
        anonymous.post(
            "/api/art/delete",
            json={"filename": "pic.png"},
            headers={"Origin": ORIGIN},
        ).status_code
        == 401
    )

    client = TestClient(app)
    csrf = _sign_in(client)
    no_csrf_upload = client.post(
        "/api/art",
        files={"file": ("pic.png", valid_png, "image/png")},
        headers={"Origin": ORIGIN},
    )
    assert no_csrf_upload.status_code == 403
    assert no_csrf_upload.json()["error"]["code"] == "csrf_failed"
    wrong_csrf = client.post(
        "/api/art/delete",
        json={"filename": "pic.png"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
    )
    assert wrong_csrf.status_code == 403
    bad_origin = client.post(
        "/api/art/delete",
        json={"filename": "pic.png"},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "forbidden_origin"


def test_upload_success_with_explicit_filename_and_default_basename(valid_png: bytes) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)

    response = _upload(
        client,
        csrf,
        filename="local.png",
        data=valid_png,
        content_type="image/png",
        explicit_filename="custom.png",
    )
    assert response.status_code == 201
    body = response.json()
    art = body["art"]
    assert art["filename"] == "custom.png"
    assert art["url"] == f"{BASE_URL}/alice/card_art/custom.png"
    assert art["format"] == "PNG"
    assert (art["width"], art["height"]) == (1200, 630)
    assert art["size_bytes"] == len(valid_png)
    assert art["referenced_by"] == []
    assert art["is_orphan"] is True
    assert art["generation"] > 0
    stored, info = storage.read("alice/card_art/custom.png")
    assert stored == valid_png
    assert info.content_type == "image/png"
    assert info.cache_control == TARGET_CACHE_CONTROL

    default_name = _upload(
        client,
        csrf,
        filename="C:\\fakepath\\nested/pic.png",
        data=valid_png,
        content_type="image/png",
    )
    assert default_name.status_code == 201
    assert default_name.json()["art"]["filename"] == "pic.png"


def test_upload_duplicate_filename_409_preserves_existing(valid_png: bytes) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    original = b"original"
    _seed_art(storage, "pic.png", original, "image/png")

    response = _upload(client, csrf, data=valid_png)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "art_exists"
    assert response.json()["error"]["message"] == (
        "An art file named pic.png already exists. Filenames are immutable; "
        "choose a different filename, or delete the existing file if it is unreferenced."
    )
    assert storage.read("alice/card_art/pic.png")[0] == original


@pytest.mark.parametrize(
    ("filename", "data_kind", "content_type", "expected_status", "expected_code"),
    [
        ("evil.png", "svg", "image/png", 400, "svg_not_supported"),
        ("pic.png", "png", "image/svg+xml", 400, "svg_not_supported"),
        ("pic.png", "png", "text/plain", 400, "unsupported_mime"),
        ("pic.png", "png", "image/jpeg", 400, "mime_mismatch"),
        ("pic.jpg", "png", "image/jpeg", 400, "extension_mismatch"),
        ("small.png", "small", "image/png", 400, "image_dimensions"),
        ("wide.png", "wide", "image/png", 400, "image_aspect_ratio"),
        ("trailing.txt", "png", "image/png", 400, "unsupported_image_extension"),
    ],
)
def test_upload_rejects_invalid_content_without_writing(
    filename: str,
    data_kind: str,
    content_type: str,
    expected_status: int,
    expected_code: str,
    png_factory,
) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    if data_kind == "svg":
        data = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
    elif data_kind == "small":
        data = png_factory(300, 200)
    elif data_kind == "wide":
        data = png_factory(1600, 900)
    else:
        data = png_factory()
    response = _upload(client, csrf, filename=filename, data=data, content_type=content_type)
    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code
    assert storage.list("alice/card_art/") == []


def test_upload_filename_and_form_validation(valid_png: bytes) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    traversal = _upload(
        client,
        csrf,
        filename="pic.png",
        data=valid_png,
        explicit_filename="../evil.png",
    )
    assert traversal.status_code == 400
    assert traversal.json()["error"]["code"] == "invalid_filename"
    separator = _upload(
        client,
        csrf,
        filename="pic.png",
        data=valid_png,
        explicit_filename="dir\\evil.png",
    )
    assert separator.status_code == 400
    assert separator.json()["error"]["code"] == "invalid_filename"
    missing_file = client.post(
        "/api/art",
        files={"not_file": ("x", b"x", "text/plain")},
        headers=_post_headers(csrf),
    )
    assert missing_file.status_code == 400
    assert missing_file.json()["error"]["code"] == "invalid_request"
    assert storage.list("alice/card_art/") == []


def test_upload_too_large_returns_413_and_writes_nothing(png_factory) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    oversized = png_factory(padding=5 * 1024 * 1024)
    response = _upload(client, csrf, filename="big.png", data=oversized, content_type="image/png")
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "art_too_large"
    assert storage.list("alice/card_art/") == []


def test_list_art_references_legacy_cards_and_ignores_markers(
    valid_png: bytes,
    jpeg_factory,
    webp_factory,
) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    legacy_png = valid_png
    legacy_svg = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
    outside_ratio_png = valid_png  # same valid bytes under legacy name
    _seed_art(storage, "pic.png", legacy_png, "image/png")
    _seed_art(storage, "legacy.svg", legacy_svg, "image/svg+xml")
    _seed_art(storage, "outside.png", outside_ratio_png, "image/png")
    _seed_art(storage, "orphan.webp", webp_factory(), "image/webp")
    storage.seed(
        "alice/card_art/",
        b"",
        content_type="application/octet-stream",
        cache_control="no-cache",
    )
    storage.seed(
        "alice/card_art/nested/nested.png",
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "bob/card_art/bob.png",
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    _seed_card(
        storage,
        "generated",
        '<meta property="og:image" content="https://ograph.blog/alice/card_art/pic.png">',
    )
    _seed_card(
        storage,
        "Legacy Card!",
        '<meta name="og:image" content="https://ograph.blog/alice/card_art/outside.png">',
        with_pdf=False,
    )
    storage.seed(
        "alice/cards/legacy-html.html",
        b'<meta property="og:image" content="https://ograph.blog/alice/card_art/legacy.svg">',
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    storage.seed(
        "alice/cards/",
        b"",
        content_type="application/octet-stream",
        cache_control="no-cache",
    )
    storage.seed(
        "alice/cards/nested/ignored.html",
        b'<meta property="og:image" content="https://ograph.blog/alice/card_art/orphan.webp">',
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )

    response = client.get("/api/art", headers=_post_headers(csrf))
    assert response.status_code == 200
    art = response.json()["art"]
    by_name = {item["filename"]: item for item in art}
    assert list(by_name) == ["legacy.svg", "orphan.webp", "outside.png", "pic.png"]
    assert by_name["pic.png"]["referenced_by"] == ["generated"]
    assert by_name["pic.png"]["is_orphan"] is False
    assert by_name["outside.png"]["referenced_by"] == ["Legacy Card!"]
    assert by_name["outside.png"]["is_orphan"] is False
    assert by_name["legacy.svg"]["referenced_by"] == ["legacy-html"]
    assert by_name["legacy.svg"]["is_orphan"] is False
    assert by_name["legacy.svg"]["format"] is None
    assert by_name["orphan.webp"]["is_orphan"] is True
    assert by_name["orphan.webp"]["format"] == "WEBP"
    for item in art:
        assert item["url"].startswith(f"{BASE_URL}/alice/card_art/")
        assert item["size_bytes"] > 0
        assert item["generation"] > 0


def test_list_art_empty_and_storage_failure_fail_closed() -> None:
    app, _ = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    response = client.get("/api/art", headers=_post_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"art": []}

    class FailingListStorage(InMemoryObjectStorage):
        def list(self, prefix: str) -> list[ObjectInfo]:
            if prefix.endswith("/cards/"):
                raise StorageError("list denied")
            return super().list(prefix)

    failing_app, _ = _app(FailingListStorage())
    failing_client = TestClient(failing_app)
    failing_csrf = _sign_in(failing_client)
    failure = failing_client.get("/api/art", headers=_post_headers(failing_csrf))
    assert failure.status_code == 500
    assert failure.json()["error"]["code"] == "storage_failure"


def test_delete_orphan_art_with_purge_and_warnings(valid_png: bytes) -> None:
    purged: list[tuple[str, ...]] = []

    def recording_purge(urls: tuple[str, ...]) -> None:
        purged.append(urls)

    app, storage = _app(purge=recording_purge)
    client = TestClient(app)
    csrf = _sign_in(client)
    upload = _upload(client, csrf, filename="orphan.png", data=valid_png)
    assert upload.status_code == 201
    item = upload.json()["art"]
    response = client.post(
        "/api/art/delete",
        json={"filename": "orphan.png", "expected_generation": item["generation"]},
        headers=_post_headers(csrf),
    )
    assert response.status_code == 200
    assert response.json() == {
        "deleted": {
            "filename": "orphan.png",
            "url": f"{BASE_URL}/alice/card_art/orphan.png",
        },
        "warnings": [],
    }
    assert purged == [(f"{BASE_URL}/alice/card_art/orphan.png",)]
    assert storage.head("alice/card_art/orphan.png") is None

    upload2 = _upload(client, csrf, filename="orphan2.png", data=valid_png)
    assert upload2.status_code == 201

    def failing_purge(urls: tuple[str, ...]) -> None:
        del urls
        raise RuntimeError("purge unavailable")

    app2 = create_app(
        settings=_settings(),
        storage=storage,
        purge=failing_purge,
        verifier=FakeGoogleTokenVerifier(
            {"alice-token": VerifiedIdentity("alice@example.com", True, "sub-alice")}
        ),
    )
    client2 = TestClient(app2)
    csrf2 = _sign_in(client2)
    response2 = client2.post(
        "/api/art/delete",
        json={
            "filename": "orphan2.png",
            "expected_generation": upload2.json()["art"]["generation"],
        },
        headers=_post_headers(csrf2),
    )
    assert response2.status_code == 200
    assert response2.json()["warnings"] == ["cache_purge_failed"]
    assert storage.head("alice/card_art/orphan2.png") is None


def test_delete_referenced_art_is_rejected_and_guard_covers_legacy_cards(valid_png: bytes) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "pic.png", valid_png, "image/png")
    _seed_art(storage, "legacy.svg", b"<svg></svg>", "image/svg+xml")
    _seed_card(
        storage,
        "generated",
        '<meta property="og:image" content="https://ograph.blog/alice/card_art/pic.png">',
    )
    _seed_card(
        storage,
        "legacy-incomplete",
        '<meta property="og:image" content="https://ograph.blog/alice/card_art/legacy.svg">',
        with_pdf=False,
    )
    pic = storage.head("alice/card_art/pic.png")
    legacy = storage.head("alice/card_art/legacy.svg")
    assert pic is not None and legacy is not None
    response = client.post(
        "/api/art/delete",
        json={"filename": "pic.png", "expected_generation": pic.generation},
        headers=_post_headers(csrf),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "art_referenced"
    assert "generated" in response.json()["error"]["message"]
    assert storage.head("alice/card_art/pic.png") is not None

    legacy_response = client.post(
        "/api/art/delete",
        json={"filename": "legacy.svg"},
        headers=_post_headers(csrf),
    )
    assert legacy_response.status_code == 409
    assert "legacy-incomplete" in legacy_response.json()["error"]["message"]
    assert storage.head("alice/card_art/legacy.svg") is not None


def test_delete_conflicts_missing_and_validation(valid_png: bytes) -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "orphan.png", valid_png, "image/png")
    info = storage.head("alice/card_art/orphan.png")
    assert info is not None

    wrong_generation = client.post(
        "/api/art/delete",
        json={"filename": "orphan.png", "expected_generation": info.generation + 1},
        headers=_post_headers(csrf),
    )
    assert wrong_generation.status_code == 409
    assert wrong_generation.json()["error"]["code"] == "art_changed"
    assert storage.head("alice/card_art/orphan.png") is not None

    missing = client.post(
        "/api/art/delete",
        json={"filename": "missing.png"},
        headers=_post_headers(csrf),
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "missing_art"

    bool_generation = client.post(
        "/api/art/delete",
        json={"filename": "orphan.png", "expected_generation": True},
        headers=_post_headers(csrf),
    )
    assert bool_generation.status_code == 400
    assert bool_generation.json()["error"]["code"] == "invalid_request"

    extra_field = client.post(
        "/api/art/delete",
        json={"filename": "orphan.png", "unexpected": 1},
        headers=_post_headers(csrf),
    )
    assert extra_field.status_code == 400

    for bad in ("../evil.png", "dir/pic.png", "_namespace.json", ""):
        bad_response = client.post(
            "/api/art/delete",
            json={"filename": bad},
            headers=_post_headers(csrf),
        )
        assert bad_response.status_code == 400
        assert bad_response.json()["error"]["code"] == "invalid_filename"
    assert storage.head("alice/card_art/orphan.png") is not None


def test_delete_legacy_unreferenced_art_is_allowed() -> None:
    app, storage = _app()
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "legacy.svg", b"<svg></svg>", "image/svg+xml")
    response = client.post(
        "/api/art/delete",
        json={"filename": "legacy.svg"},
        headers=_post_headers(csrf),
    )
    assert response.status_code == 200
    assert storage.head("alice/card_art/legacy.svg") is None


def test_cross_user_isolation_for_upload_list_and_delete(valid_png: bytes) -> None:
    app, storage = _app()
    alice_client = TestClient(app)
    alice_csrf = _sign_in(alice_client)
    _seed_art(storage, "shared.png", valid_png, "image/png")
    storage.seed(
        "bob/card_art/bob.png",
        valid_png,
        content_type="image/png",
        cache_control=TARGET_CACHE_CONTROL,
    )
    list_response = alice_client.get("/api/art", headers=_post_headers(alice_csrf))
    assert [item["filename"] for item in list_response.json()["art"]] == ["shared.png"]
    bob_delete = alice_client.post(
        "/api/art/delete",
        json={"filename": "bob.png"},
        headers=_post_headers(alice_csrf),
    )
    assert bob_delete.status_code == 404
    assert storage.head("bob/card_art/bob.png") is not None
    upload = _upload(
        alice_client,
        alice_csrf,
        filename="bob.png",
        data=valid_png,
    )
    assert upload.status_code == 201
    assert storage.head("alice/card_art/bob.png") is not None
    assert storage.read("bob/card_art/bob.png")[0] == valid_png


def test_legacy_percent_encoded_reference_blocks_delete_and_list_art_once(valid_png: bytes) -> None:
    class CountingListStorage(InMemoryObjectStorage):
        def __init__(self) -> None:
            super().__init__()
            self.list_prefixes: list[str] = []

        def list(self, prefix: str) -> list[ObjectInfo]:
            self.list_prefixes.append(prefix)
            return super().list(prefix)

    storage = CountingListStorage()
    app, _ = _app(storage)
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "my photo.png", valid_png, "image/png")
    _seed_card(
        storage,
        "legacy",
        '<meta property="og:image" content="https://ograph.blog/alice/card_art/my%20photo.png">',
        with_pdf=False,
    )
    storage.list_prefixes.clear()
    listed = client.get("/api/art", headers=_post_headers(csrf))
    assert listed.status_code == 200
    items = listed.json()["art"]
    assert items[0]["filename"] == "my photo.png"
    assert items[0]["referenced_by"] == ["legacy"]
    assert storage.list_prefixes.count("alice/card_art/") == 1
    assert storage.list_prefixes.count("alice/cards/") == 1

    generation = items[0]["generation"]
    deleted = client.post(
        "/api/art/delete",
        json={"filename": "my photo.png", "expected_generation": generation},
        headers=_post_headers(csrf),
    )
    assert deleted.status_code == 409
    assert deleted.json()["error"]["code"] == "art_referenced"
    assert "legacy" in deleted.json()["error"]["message"]
    assert storage.head("alice/card_art/my photo.png") is not None


def test_delete_fails_closed_when_reference_card_read_fails(valid_png: bytes) -> None:
    class FailingReadStorage(InMemoryObjectStorage):
        def read(self, key: str) -> tuple[bytes, ObjectInfo]:
            if key == "alice/cards/legacy.html":
                raise StorageError("read denied")
            return super().read(key)

    app, storage = _app(FailingReadStorage())
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "orphan.png", valid_png, "image/png")
    storage.seed(
        "alice/cards/legacy.html",
        b"<html></html>",
        content_type=HTML_CONTENT_TYPE,
        cache_control=TARGET_CACHE_CONTROL,
    )
    response = client.post(
        "/api/art/delete",
        json={"filename": "orphan.png"},
        headers=_post_headers(csrf),
    )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "storage_failure"
    assert storage.head("alice/card_art/orphan.png") is not None


def test_list_art_uses_bounded_header_reads_with_large_header_fallback(valid_png: bytes) -> None:
    class TrackingStorage(InMemoryObjectStorage):
        def __init__(self) -> None:
            super().__init__()
            self.full_reads: list[str] = []
            self.prefix_calls: list[tuple[str, int]] = []

        def read(self, key: str) -> tuple[bytes, ObjectInfo]:
            self.full_reads.append(key)
            return super().read(key)

        def read_prefix(self, key: str, max_bytes: int) -> tuple[bytes, ObjectInfo]:
            self.prefix_calls.append((key, max_bytes))
            return super().read_prefix(key, max_bytes)

    storage = TrackingStorage()
    app, _ = _app(storage)
    client = TestClient(app)
    csrf = _sign_in(client)

    padded_png = valid_png + (b"\x00" * (64 * 1024 + 100))
    app_length = 65535
    late_sof_jpeg = (
        b"\xff\xd8\xff\xe1"
        + app_length.to_bytes(2, "big")
        + (b"x" * (app_length - 2))
        + b"\xff\xc0\x00\x11\x08"
        + (315).to_bytes(2, "big")
        + (600).to_bytes(2, "big")
        + (b"\x00" * 8)
        + b"\xff\xd9"
    )
    assert len(padded_png) > 64 * 1024
    assert len(late_sof_jpeg) > 64 * 1024
    _seed_art(storage, "late.jpg", late_sof_jpeg, "image/jpeg")
    _seed_art(storage, "large.png", padded_png, "image/png")
    _seed_art(storage, "small.png", valid_png, "image/png")
    storage.full_reads.clear()
    storage.prefix_calls.clear()

    response = client.get("/api/art", headers=_post_headers(csrf))
    assert response.status_code == 200
    items = {item["filename"]: item for item in response.json()["art"]}
    assert items["large.png"]["format"] == "PNG"
    assert (items["large.png"]["width"], items["large.png"]["height"]) == (1200, 630)
    assert items["large.png"]["size_bytes"] == len(padded_png)
    assert items["late.jpg"]["format"] == "JPEG"
    assert (items["late.jpg"]["width"], items["late.jpg"]["height"]) == (600, 315)
    assert items["late.jpg"]["size_bytes"] == len(late_sof_jpeg)
    assert items["small.png"]["format"] == "PNG"
    assert storage.prefix_calls == [
        ("alice/card_art/large.png", 64 * 1024),
        ("alice/card_art/late.jpg", 64 * 1024),
        ("alice/card_art/small.png", 64 * 1024),
    ]
    assert storage.full_reads == ["alice/card_art/late.jpg"]


def test_list_art_fails_closed_when_prefix_read_fails(valid_png: bytes) -> None:
    class FailingPrefixStorage(InMemoryObjectStorage):
        def read_prefix(self, key: str, max_bytes: int) -> tuple[bytes, ObjectInfo]:
            del key, max_bytes
            raise StorageError("prefix denied")

    storage = FailingPrefixStorage()
    app, _ = _app(storage)
    client = TestClient(app)
    csrf = _sign_in(client)
    _seed_art(storage, "pic.png", valid_png, "image/png")
    response = client.get("/api/art", headers=_post_headers(csrf))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "storage_failure"
