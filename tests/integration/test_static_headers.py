"""Integration tests for static shell delivery and security/cache headers."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from ograph.adapters.api.app import create_app
from ograph.adapters.api.config import ApiSettings
from ograph.adapters.gcs import InMemoryObjectStorage
from ograph.adapters.gis import FakeGoogleTokenVerifier
from ograph.domain.identity import parse_allowlist

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET = "test-session-secret-0123456789abcdef"


def _app() -> object:
    settings = ApiSettings(
        base_url="https://ographs.test",
        app_origin="http://localhost:8000",
        google_client_id="test-google-client-id",
        allowlist=parse_allowlist('[{"namespace_slug":"alice","email":"alice@example.com"}]'),
        session_secret=SECRET,
        session_cookie_secure=False,
    )
    return create_app(
        settings=settings,
        storage=InMemoryObjectStorage(),
        verifier=FakeGoogleTokenVerifier(),
    )


def test_index_served_with_security_and_no_store_headers() -> None:
    client = TestClient(_app())
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["x-content-type-options"] == "nosniff"
    csp = response.headers["content-security-policy"]
    assert "'unsafe-eval'" not in csp
    assert "'unsafe-inline'" not in csp
    for directive in (
        "default-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "script-src 'self' https://accounts.google.com/gsi/client",
        "frame-src https://accounts.google.com/gsi/",
        "connect-src 'self' https://accounts.google.com/gsi/",
        "style-src 'self' https://accounts.google.com/gsi/style",
    ):
        assert directive in csp


def test_api_responses_have_no_store_and_coop() -> None:
    client = TestClient(_app())
    response = client.get("/api/config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"


def test_static_assets_are_no_cache_and_served() -> None:
    client = TestClient(_app())
    for path in (
        "/static/css/base-tokens.css",
        "/static/css/layout.css",
        "/static/css/components.css",
        "/static/css/utilities.css",
        "/static/js/api.js",
        "/static/js/gis.js",
        "/static/js/app.js",
        "/static/vendor/alpine-csp.min.js",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
        head = client.head(path)
        assert head.status_code == 200, path


def test_index_has_no_inline_scripts_styles_or_event_handlers() -> None:
    html = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.DOTALL)
    assert scripts
    for attrs, body in scripts:
        assert "src=" in attrs
        assert body.strip() == ""
    assert not re.search(r"\sstyle\s*=", html)
    assert not re.search(r"\son[a-z]+\s*=", html)
    assert "<style" not in html

    css_links = re.findall(r'href="/static/css/([^"]+\.css)"', html)
    assert css_links == [
        "base-tokens.css",
        "layout.css",
        "components.css",
        "utilities.css",
    ]
    script_srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    assert script_srcs.index("/static/js/api.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    assert script_srcs.index("/static/js/gis.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    assert script_srcs.index("/static/js/art.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    assert script_srcs.index("/static/js/app.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    for view in ("card-art", "staging", "cards", "account"):
        assert script_srcs.index(f"/static/js/views/{view}.js") < script_srcs.index(
            "/static/vendor/alpine-csp.min.js"
        )
    assert "/static/js/api.js" in script_srcs
    assert "/static/js/gis.js" in script_srcs


def test_index_and_frontend_match_m5_shell_views() -> None:
    html = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert "gis-signin-container" in html
    assert "Access is restricted to allowlisted Google accounts." in html
    assert 'href="#/cards"' in html
    assert 'href="#/card-art"' in html
    assert 'href="#/staging"' in html
    assert 'href="#/account"' in html
    assert 'id="account-delete-modal"' in html
    assert "Namespace and all files deleted" in (REPO_ROOT / "static" / "js" / "app.js").read_text(
        encoding="utf-8"
    )
    assert 'type="file"' in html
    assert 'id="art-file-input"' in html
    assert 'id="staging-file-input"' in html
    assert 'accept=".png,.jpg,.jpeg,.webp"' in html
    assert 'accept=".pdf"' in html
    assert "Uploaded art cannot be replaced or overwritten in v1." in html
    assert "No card art uploaded yet." in html
    assert "No orphan art." in html
    assert "Orphans only" in html
    assert 'id="art-delete-modal"' in html
    assert "Create card" in html
    assert "Publish card" in html
    assert "Use for card" in html
    assert "Dangling PDFs" in html
    assert "Incomplete cards" in html
    assert "v1 staged PDFs are publicly readable by URL if guessed" in html
    assert "Loading…" in html
    assert "Orphan art count unavailable" in html
    assert "Card diagnostics unavailable" in html
    assert "/api/cards" not in html
    assert "/api/art" not in html
    assert "/api/staging" not in html
    assert "<embed" not in html.lower()
    assert "<object" not in html.lower()
    assert "<iframe" not in html.lower()

    app_js = (REPO_ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    gis_js = (REPO_ROOT / "static" / "js" / "gis.js").read_text(encoding="utf-8")
    art_js = (REPO_ROOT / "static" / "js" / "art.js").read_text(encoding="utf-8")
    api_js = (REPO_ROOT / "static" / "js" / "api.js").read_text(encoding="utf-8")
    views = REPO_ROOT / "static" / "js" / "views"
    view_texts = "\n".join(path.read_text(encoding="utf-8") for path in sorted(views.glob("*.js")))
    assert "Alpine.data(" in app_js
    assert "Alpine.store(" in app_js
    assert "This Google account is not authorized to access this app." in app_js
    assert (
        "Your session expired — sign in again to continue. Unsaved form entries were not kept."
        in app_js
    )
    assert "disableAutoSelect" in app_js
    assert "disableAutoSelect" in gis_js
    assert "https://accounts.google.com/gsi/client" in gis_js
    assert "eval(" not in app_js
    assert "eval(" not in gis_js
    assert "eval(" not in art_js
    assert "eval(" not in api_js
    assert "eval(" not in view_texts
    assert "innerHTML" not in app_js
    assert "innerHTML" not in art_js
    assert "innerHTML" not in view_texts
    assert "FormData" in view_texts
    assert "postForm" in api_js
    assert "FileReader" in art_js
    assert "readAsDataURL" in art_js
    assert app_js.startswith("/**")
    assert art_js.startswith("/**")
    assert api_js.startswith("/**")

    script_srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    assert script_srcs.index("/static/js/art.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    for view in ("card-art", "staging", "cards", "account"):
        assert script_srcs.index(f"/static/js/views/{view}.js") < script_srcs.index(
            "/static/vendor/alpine-csp.min.js"
        )


def test_vendored_alpine_metadata_and_css_cloak_present() -> None:
    vendor = REPO_ROOT / "static" / "vendor"
    assert (vendor / "alpine-csp.min.js").is_file()
    assert (vendor / "alpine-csp.LICENSE").is_file()
    readme = (vendor / "README.md").read_text(encoding="utf-8")
    assert "@alpinejs/csp" in readme
    assert "3.17.6" in readme
    assert (
        "sha512-QK16UCE0RKyjeq2adGJkXsnDJ86hMensjw93+BybnEgcUz4dMy+e0lhucWjCZpNoKqfiyUBqYHckwVMOCanNuQ=="
        in readme
    )
    base_tokens = (REPO_ROOT / "static" / "css" / "base-tokens.css").read_text(encoding="utf-8")
    assert "[x-cloak]" in base_tokens
    assert "display: none !important;" in base_tokens


def test_account_deletion_ui_copy_modal_and_landing_notice() -> None:
    html = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="account-delete-modal"' in html
    assert "account-delete-cancel" in html
    assert "account-delete-slug-input" in html
    assert "Your Google account and the server allowlist entry are unaffected." in html
    assert "fresh empty namespace" in html
    assert "Social-platform caches outside ograph.blog" in html
    assert "hasAccountDeletedNotice" in html
    assert "accountDeletedPurgeWarning" in html
    assert "alert-success" in html
    account_js = (REPO_ROOT / "static" / "js" / "views" / "account.js").read_text(encoding="utf-8")
    app_js = (REPO_ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "disableAutoSelect" in account_js
    assert "ograph-account-deleted-notice" in account_js
    assert "ograph:account-deleted" in account_js
    assert "confirmation_mismatch" in account_js
    assert "handleModalKeydown" in account_js
    assert "account-delete-cancel" in account_js
    assert "ograph-account-deleted-notice" in app_js
    assert "consumeAccountDeletedNotice" in app_js
    assert "accountDeletedPurgeWarning" in app_js
