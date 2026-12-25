# Cloudflare Contract — Cache Purge & Public Asset Caching

Read-only reference for Cloudflare cache invalidation and edge caching of
public `ograph.blog` URLs. This contract records Milestone 0 wire behavior,
the Milestone 6 HTTP purge adapter, and the Milestone 7 Cache Rule amendment.

## Owning adapter / configuration

- `src/ograph/adapters/cloudflare.py` owns:
  - `CloudflarePurgeError` and the `CloudflarePurger` callable protocol
    (structurally matching `PurgeFn`).
  - `FakeCloudflarePurger` for offline tests.
  - `CloudflareHttpPurger`, the real stdlib-`urllib` API v4 client.
  - `UrllibCloudflareTransport` and `PurgeHttpResponse`, the transport seam.
- `src/ograph/adapters/secret_manager.py` owns lazy Secret Manager token
  retrieval (`SecretAccessor`, `GoogleSecretManagerAccessor`,
  `FakeSecretAccessor`).
- `src/ograph/adapters/gcs/execution.py` accepts an optional purge callback and
  surfaces purge failures as non-fatal `warnings[]` entries.
- `src/ograph/domain/cards.py` owns origin `TARGET_CACHE_CONTROL`; Cloudflare
  zone `ograph.blog` owns Cache Rule `ograph-published-assets`.
- `docs/deploy.md` owns the operator procedures for applying/checking the rule.

## Milestone 0 verified wire behavior (historical)

- Purge token is stored in Secret Manager and is never committed, printed, or
  placed in `.env`; only placeholder environment names are tracked
  (`CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_PURGE_TOKEN_SECRET`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION`).
- Single-file `purge_cache` requests succeeded against the configured
  `ograph.blog` zone; the token is scoped to purge only (DNS reads rejected).
- Live `.pdf` verification observed `CF-Cache-Status: MISS → HIT`, then a
  successful single-file purge, then `MISS` again.
- At M0, Browser Cache TTL was **Respect Existing Headers**, origin
  `Cache-Control: public, max-age=60, s-maxage=86400` passed through verbatim,
  and `.html` served `cf-cache-status: DYNAMIC` because no Cache Rule existed.
  **Superseded by the Milestone 7 Cache Rule below.**

## Milestone 7 verified public-asset caching

- **Cache Rule `ograph-published-assets`** (zone `ograph.blog`, order **First**):
  - Expression:

    ```text
    (http.host eq "ograph.blog" and not (http.request.uri.path contains "/_staging/") and not ends_with(http.request.uri.path, "/_namespace.json") and ((http.request.uri.path contains "/cards/" and ends_with(http.request.uri.path, ".html")) or (http.request.uri.path contains "/content/" and ends_with(http.request.uri.path, ".pdf")) or (http.request.uri.path contains "/card_art/")))
    ```

  - Cache eligibility: **Eligible for cache**
  - Edge TTL: **Ignore cache-control header and use this TTL → 1 day**
  - Status code TTL: **Range 404 to 599 → No cache**
  - Browser TTL: **Override origin and use this TTL → 1 minute**
  - Excludes `_staging/` and `_namespace.json` from edge caching.
- **Origin metadata:** published card HTML/PDF and `card_art/` objects are
  written with `TARGET_CACHE_CONTROL = "private, max-age=0"` (and are copied
  with that metadata). This prevents Google's shared object cache from serving
  deleted objects after Cloudflare purge. `NAMESPACE_MARKER_CACHE_CONTROL`
  remains `public, max-age=60` for `_namespace.json`.
- **Observed edge behavior:** cached public responses serve
  `cache-control: private, max-age=60` and `cf-cache-status: HIT` (Browser TTL
  override), while origin GCS metadata remains `private, max-age=0`. Fresh 404
  responses are not cached (`MISS`/`EXPIRED`, no stale `200` or climbing `Age`).
- **Live purge proof (2026-12-25):** HTML card, PDF, and `.webp` art returned
  `HIT`; after UI card delete, bare HTML/PDF returned `404` immediately and
  remained `404` on repeat, cache-busted PDF returned `404` from GCS, and art
  remained `200`. This replaced the earlier M7 discovery where the old
  `public, max-age=60, s-maxage=86400` origin header let GCS serve stale `200`
  with climbing `Age` after Cloudflare purge.
- **Purge authority:** `CloudflareHttpPurger` remains the single purge authority
  for cards, PDFs, staged PDFs, art, and account teardown.

## HTTP request/response contract (M6)

- Endpoint: `POST https://api.cloudflare.com/client/v4/zones/<zone_id>/purge_cache`.
- Request body uses the single-file purge shape `{"files": [exact-url, ...]}`
  with exact public URLs from ordered plan tuples:
  - publish: `(card_html_url, pdf_url)`
  - card delete: `(card_html_url, pdf_url)` even if one object was already absent
  - dangling-PDF cleanup: `(pdf_url,)`
  - staged-PDF delete: `(staged_pdf_url,)`
  - art delete: `(art_url,)`
  - account deletion: all recognized owned public asset URLs (percent-safe;
    excludes `_namespace.json` and `/` folder markers)
- URLs are batched in order with a conservative maximum of **30 URLs per
  request**. Cloudflare's current documentation lists plan-dependent
  single-file purge operation limits (up to 100 operations per request on
  current plans; older docs cite 30 for non-Enterprise plans); the adapter
  keeps the approved 30-URL ceiling so requests stay within documented limits.
- Request headers include `Authorization: Bearer <token>`,
  `Content-Type: application/json`, and `Accept: application/json`, with an
  explicit bounded timeout (default 5 seconds).
- Success requires **both** an HTTP 2xx status and JSON `success: true`.
- Token retrieval is lazy on the first purge (never during offline
  `create_app()`), cached in memory, and stripped of trailing CR/LF by the
  Secret Manager accessor. If Cloudflare returns HTTP `401`/`403` for a cached
  token, the client performs one bounded token refresh and retries that batch
  once; no general retry loop exists.
- Error messages and warning logs are static and redacted: they never include
  the bearer token, zone ID, request URLs, raw API response bodies, or underlying
  transport exception text (logs record operation/exception class only).

## Failure behavior

- Purge failures never roll back committed storage state. Publish/delete/
  cleanup/account deletion succeed with
  `warnings: ["cache_purge_failed"]`; the UI shows an amber warning banner
  (including the landing deletion notice when applicable).
- Bounded browser/edge TTL remains the fallback if invalidation fails (1 day
  edge TTL and 1 minute browser TTL via the Cache Rule).
- Empty URL tuples are a no-op without fetching credentials.
- Secret Manager failures (missing/empty/transport) map to
  `CloudflarePurgeError` with no secret values.

## Offline testing

- `FakeCloudflarePurger` records ordered `purged_urls` without network access
  and supports failure injection via `failures_remaining` / `fail_next()`.
- `CloudflareHttpPurger` accepts an injected transport seam; tests cover lazy
  token fetch/cache, batch splitting, request URL/headers/body/timeout,
  `success: false`, invalid JSON, HTTP 4xx/5xx, single `401`/`403` refresh,
  credential failures, and strict redaction.
- Tests assert exact URL tuples for publish, card delete, dangling cleanup,
  staging delete, art delete, and account teardown, including
  `cache_purge_failed` warning paths.

## Drift and warning signals

- Cloudflare API response/error shape, purge permission scope, batch limit, or
  zone mapping changes.
- Cache Rule `ograph-published-assets` missing, reordered, expression changed
  (`cards/*.html`, `content/*.pdf`, `card_art/*`, or exclusions `_staging/`,
  `_namespace.json`), Edge TTL no longer 1 day, Browser TTL no longer 1 minute
  override, or 404–599 status TTL changed to cache errors.
- Origin GCS `Cache-Control` drifting away from `private, max-age=0` for
  published objects (risk of Google shared cache serving deleted objects).
- Observed `CF-Cache-Status` not transitioning HIT → MISS after purge or deleted
  URLs returning `200` with climbing `Age`; 404 responses unexpectedly cached.
- Secret Manager secret name/version or token scope drift.
- Any purge network call appearing in automated tests or default local runs.
