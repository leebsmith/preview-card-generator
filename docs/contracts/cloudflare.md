# Cloudflare Contract — Cache Purge

Read-only reference for Cloudflare cache invalidation of public
`ograph.blog` URLs. This contract records verified Milestone 0 wire behavior
and the Milestone 6 real HTTP purge adapter.

## Owning adapter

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

## Verified Milestone 0 wire behavior

- Purge token is stored in Secret Manager and is never committed, printed, or
  placed in `.env`; only placeholder environment names are tracked
  (`CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_PURGE_TOKEN_SECRET`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION`).
- Browser Cache TTL is **Respect Existing Headers**; origin
  `Cache-Control: public, max-age=60, s-maxage=86400` passes through verbatim
  for `.pdf` and `.html` objects.
- Single-file `purge_cache` requests succeed against the configured
  `ograph.blog` zone; the token is scoped to purge only (DNS reads rejected).
- Live `.pdf` verification observed `CF-Cache-Status: MISS → HIT`, then a
  successful single-file purge, then `MISS` again.
- `.html` objects currently serve `cf-cache-status: DYNAMIC` because no Cache
  Rule is attached; card HTML URLs are still included in purge calls so
  invalidation remains future-proof if a Cache Rule is added later.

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
- Error messages are static and redacted: they never include the bearer token,
  zone ID, request URLs, raw API response bodies, or underlying transport
  exception text.

## Failure behavior

- Purge failures never roll back committed storage state. Publish/delete/
  cleanup/account deletion succeed with
  `warnings: ["cache_purge_failed"]`; the UI shows an amber warning banner
  (including the landing deletion notice when applicable).
- Bounded browser/edge TTL remains the fallback if invalidation fails.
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
- Cache Rule changes that begin caching `.html` or altering edge TTL;
  `Cache-Control` headers no longer passing through verbatim.
- Observed `CF-Cache-Status` not transitioning HIT → MISS after purge.
- Secret Manager secret name/version or token scope drift.
- Any purge network call appearing in automated tests or default local runs.
