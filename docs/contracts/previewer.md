# Previewer Contract

Read-only reference inspection of `~/Development/preview-card-previewer` (foreign
Python stdlib-only app). This repo never modifies, imports, or couples to it; it is
run manually only. This contract records the URL and metadata rules the app's
generated cards must satisfy to receive zero `FAIL` and zero `WARN`.

## Owning component

- `src/ograph/domain/cards.py` owns card key/URL construction, raster/PDF validation,
  and deterministic HTML rendering.
- No runtime adapter calls the previewer. External conformance is checked manually
  after live deployment.

## URL contract

- Card HTML: `https://ograph.blog/<user>/cards/<slug>.html`
- Preview image: flat `https://ograph.blog/<user>/card_art/<file>` matching the card's `<user>` (legacy root/nested paths fail; `/api/image` rejects with `400`)
- Linked PDF: `https://ograph.blog/<user>/content/<slug>.pdf` matching the card's `<user>`
- `og:url` must identify the card HTML page itself, never `/content/` or `.pdf`.
- Current previewer resolves shorthand against `maxutilitarian`; the planned previewer update removes that hardcoded namespace and selects namespace/card from the public catalog below. It rejects traversal and non-`ograph.blog` hosts and refuses cross-host redirects.

## Public card catalog endpoint

The generator exposes an unauthenticated read-only endpoint for previewer discovery:

- `GET https://app.ograph.blog/api/public/cards`
- Response shape: `{"namespaces": [{"namespace": "<namespace>", "cards": ["<card-slug>"]}]}`
- Returns sorted namespaces with at least one valid complete bundle: strict
  namespace/card slugs where direct `<namespace>/cards/<slug>.html` is paired
  with `<namespace>/content/<slug>.pdf` (`Live` state).
- Excludes incomplete cards, dangling PDFs, `_staging/`, `_namespace.json`,
  folder markers, nested keys, `card_art/`, and legacy non-conforming stems. No
  emails or allowlist data are returned.
- Derived live from the GCS object listing using the app's bucket-scoped
  runtime service account; no manifest or pointer object is stored (preserves
  Decision 8). No auth/CSRF/CORS is required for this GET.
- Previewer should allowlist this exact URL in its SSRF-guarded fetcher and fetch
  it server-side; do not grant anonymous GCS bucket listing.

## Zero-FAIL / zero-WARN requirements

All rules below come from `proxy/validator.py`, `proxy/parser.py`, and `proxy/resolver.py`:

- Card fetch: HTTP `200`; Content-Type should include `text/html` (non-HTML is WARN).
- Required non-empty Open Graph fields: `og:title`, `og:type`, `og:url`, `og:image`.
- `og:description`: required for zero WARN and must be `<= 200` characters.
- `twitter:card`: required, one of `summary` or `summary_large_image`.
- `twitter:title` and `twitter:description`: present (or fallback to non-empty OG fields).
- `twitter:image`: present (or fallback to non-empty `og:image`).
- `twitter:image:alt`: required to avoid WARN.
- Linked PDF extraction: an anchor/link containing `/content/` points at the matching user's `.pdf`. It must return `200`/`206` with Content-Type `application/pdf`.
- Image fetch: HTTP `200`; format sniffed from bytes ignoring extension/header:
  - PNG, JPEG, or WEBP only; SVG fails.
  - Dimensions pass `summary_large_image` window: fail below `300x157`, warn below `600x315`; the app accepts only `>= 600x315`.
  - Aspect ratio pass window: `1.80` to `2.05`; target `1200x630`.
  - Extension must match sniffed format (`.png` PNG, `.jpg`/`.jpeg` JPEG, `.webp` WEBP).
  - Size warn over `5 * 1024 * 1024` bytes, fail over `10 * 1024 * 1024`; the app caps at 5 MiB.
  - Declared `og:image:width`/`og:image:height` must match actual bytes to avoid WARN; generated HTML uses parsed dimensions.
  - `summary` window (`0.90` to `1.10`, min `200x200` warn / `100x100` fail) is documented by previewer but cards generated here use `summary_large_image`.

`<link rel="canonical" href="<card_url>">` is emitted alongside `og:url` for
implied canonical links; the previewer records it but does not score it and its
URL does not match the `/content/` PDF candidate heuristic.

## Failure behavior

- Missing card/image/PDF or mismatched host/path is reported as FAIL with no
  proxied image URL.
- Non-fatal previewer warnings (e.g., mislabeled extension, declared dimension
  mismatch, missing alt) degrade the result; generated cards must not produce them.
- M1 tests offline against generated HTML/raster/PDF bytes and does not contact
  `ograph.blog`, Cloudflare, GCS, or the previewer.

## Drift and warning signals

- Any change in previewer `README.md`, `AGENTS.md`, `docs/image-requirements.md`,
  `proxy/validator.py`, `proxy/parser.py`, or `proxy/resolver.py`.
- Any `FAIL` or `WARN` from manual previewer inspection after deployment.
- Manual live check only: `make -C ~/Development/preview-card-previewer run`, then
  inspect either the browser UI
  `http://127.0.0.1:8080/?card=<user>/cards/<slug>.html&refresh=1` or the JSON
  API `http://127.0.0.1:8080/api/inspect?card=<user>/cards/<slug>.html&refresh=1`.
