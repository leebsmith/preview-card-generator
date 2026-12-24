"""Architecture guards for CSS cascade layers, CSP, and static script hygiene."""

from __future__ import annotations

import re
from pathlib import Path

from ograph.adapters.api.security import CONTENT_SECURITY_POLICY

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC = REPO_ROOT / "static"
LAYER_ORDER = ["base-tokens", "layout", "components", "utilities"]


def test_four_layer_css_declaration_order_and_files() -> None:
    """CSS files declare the four approved cascade layers in order."""
    for layer in LAYER_ORDER:
        path = STATIC / "css" / f"{layer}.css"
        assert path.is_file(), path
        content = path.read_text(encoding="utf-8")
        assert f"@layer {layer} {{" in content
    base_tokens = (STATIC / "css" / "base-tokens.css").read_text(encoding="utf-8")
    first_non_empty = next(line.strip() for line in base_tokens.splitlines() if line.strip())
    assert first_non_empty == "@layer base-tokens, layout, components, utilities;"

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css_links = re.findall(r'href="/static/css/([^"]+\.css)"', html)
    assert css_links == [f"{layer}.css" for layer in LAYER_ORDER]


def test_csp_has_strict_baseline_and_gis_allowances_without_eval() -> None:
    """CSP forbids unsafe-eval/app inline content and permits documented GIS paths."""
    csp = CONTENT_SECURITY_POLICY
    assert "'unsafe-eval'" not in csp
    assert "'unsafe-inline'" not in csp
    assert "blob:" not in csp
    assert "default-src 'self'" in csp
    assert "base-uri 'self'" in csp
    assert "form-action 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self' https://accounts.google.com/gsi/client" in csp
    assert "frame-src https://accounts.google.com/gsi/" in csp
    assert "connect-src 'self' https://accounts.google.com/gsi/" in csp
    assert "style-src 'self' https://accounts.google.com/gsi/style" in csp


def test_static_html_and_js_have_no_inline_handlers_or_dynamic_eval() -> None:
    """Static HTML/JS avoid inline handlers, inline scripts/styles, and eval."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<style" not in html
    assert not re.search(r"\sstyle\s*=", html)
    assert not re.search(r"\son[a-z]+\s*=", html)
    for attrs, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.DOTALL):
        assert "src=" in attrs
        assert body.strip() == ""

    js_files = sorted((STATIC / "js").rglob("*.js"))
    assert any("views" in path.parts for path in js_files)
    for path in js_files:
        content = path.read_text(encoding="utf-8")
        assert content.startswith("/**"), path
        assert "@file" in content, path
        assert "eval(" not in content, path
        assert "new Function" not in content, path
        assert "innerHTML" not in content, path
        assert "blob:" not in content, path
        assert "createObjectURL" not in content, path

    app_js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "Alpine.data(" in app_js
    assert "Alpine.store(" in app_js
    assert "disableAutoSelect" in app_js
    assert "ograph.adapters" not in app_js


def test_script_order_and_m5_safety_guards() -> None:
    """Static scripts load in exact order before Alpine; no unsafe embeds/drag."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    script_srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    assert script_srcs == [
        "/static/js/api.js",
        "/static/js/gis.js",
        "/static/js/art.js",
        "/static/js/views/card-art.js",
        "/static/js/views/staging.js",
        "/static/js/views/cards.js",
        "/static/js/views/account.js",
        "/static/js/app.js",
        "/static/vendor/alpine-csp.min.js",
    ]
    assert "<embed" not in html.lower()
    assert "<object" not in html.lower()
    assert "<iframe" not in html.lower()
    assert "ondrop" not in html.lower()
    assert "ondragover" not in html.lower()
    assert "draggable=" not in html.lower()
    for name in ("staging", "cards", "account", "card-art"):
        assert (STATIC / "js" / "views" / f"{name}.js").is_file()
    app_js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    cards_js = (STATIC / "js" / "views" / "cards.js").read_text(encoding="utf-8")
    staging_js = (STATIC / "js" / "views" / "staging.js").read_text(encoding="utf-8")
    assert "Create card" in html
    assert "Publish card" in html
    assert "Use for card" in html
    assert "Dangling PDFs" in html
    assert "Incomplete cards" in html
    assert "Loading…" in html
    assert "Orphan art count unavailable" in html
    assert "Card diagnostics unavailable" in html
    assert "ograph-return-hash" in app_js
    assert "csrf_failed" in app_js
    assert "file.slice(0, 5)" in staging_js
    assert "MAX_PDF_BYTES" in staging_js
    assert "card_slug" in staging_js
    assert "expected_pdf_absent" in cards_js
    assert "dangling-pdf/cleanup" in cards_js
    assert "No card art uploaded yet." in html
    assert "No orphan art." in html


def test_vendored_alpine_is_local_and_pinned() -> None:
    """Alpine is vendored locally after app scripts register alpine:init."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "/static/vendor/alpine-csp.min.js" in html
    script_srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    assert script_srcs.index("/static/js/app.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    assert script_srcs.index("/static/js/art.js") < script_srcs.index(
        "/static/vendor/alpine-csp.min.js"
    )
    for view in ("card-art", "staging", "cards", "account"):
        assert script_srcs.index(f"/static/js/views/{view}.js") < script_srcs.index(
            "/static/vendor/alpine-csp.min.js"
        )
    assert "cdn." not in html
    assert "unpkg" not in html
    readme = (STATIC / "vendor" / "README.md").read_text(encoding="utf-8")
    assert "3.17.6" in readme
    assert (
        "sha512-QK16UCE0RKyjeq2adGJkXsnDJ86hMensjw93+BybnEgcUz4dMy+e0lhucWjCZpNoKqfiyUBqYHckwVMOCanNuQ=="
        in readme
    )
    assert (STATIC / "vendor" / "alpine-csp.LICENSE").is_file()


def test_card_art_ui_matches_design_and_csp_safe_preview_rules() -> None:
    """Card Art UI uses validated FileReader preview, no drag/drop, safe copy."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    app_js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    art_js = (STATIC / "js" / "art.js").read_text(encoding="utf-8")
    card_art_js = (STATIC / "js" / "views" / "card-art.js").read_text(encoding="utf-8")
    api_js = (STATIC / "js" / "api.js").read_text(encoding="utf-8")
    assert 'id="art-file-input"' in html
    assert 'accept=".png,.jpg,.jpeg,.webp"' in html
    file_input = re.search(r'<input[^>]*id="art-file-input"[^>]*>', html, re.DOTALL)
    assert file_input is not None
    assert "multiple" not in file_input.group(0)
    assert "ondrop" not in html.lower()
    assert "ondragover" not in html.lower()
    assert "Uploaded art cannot be replaced or overwritten in v1." in html
    assert "No card art uploaded yet." in html
    assert "No orphan art." in html
    assert "Orphans only" in html
    assert 'id="art-delete-modal"' in html
    assert "FileReader" in art_js
    assert "readAsDataURL" in art_js
    assert "MAX_RASTER_BYTES" in art_js
    assert "RATIO_MIN" in art_js
    assert "RATIO_MAX" in art_js
    assert "window.ographArt.readThumbnail" in card_art_js
    assert "FileReader" not in card_art_js
    assert "blob:" not in html
    assert "blob:" not in app_js
    assert "blob:" not in art_js
    assert "blob:" not in card_art_js
    assert "An art file named" in card_art_js
    assert "Filenames are immutable" in card_art_js
    assert "Referenced by: " in card_art_js
    assert "Delete those cards first." in card_art_js
    assert "deleteDisabled" in card_art_js
    assert "postForm" in api_js
    assert 'credentials: "same-origin"' in api_js
    assert "X-CSRF-Token" in api_js
    assert "setAuthFailureHandler" in api_js
    assert "ograph-return-hash" in app_js
    assert "csrf_failed" in api_js
    assert "alpine:init" in app_js
