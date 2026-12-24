# Cloudflare Contract — Cache Purge

Read-only reference for Cloudflare cache invalidation of public
`ograph.blog` URLs. This contract records verified Milestone 0 wire behavior
and the M5 offline purge protocol. The real HTTP client and Secret Manager
token retrieval are introduced in Milestone 6.

## Owning adapter

- `src/ograph/adapters/cloudflare.py` owns the purge callable protocol
  (`CloudflarePurger`, structurally matching `PurgeFn`), `CloudflarePurgeError`,
  and `FakeCloudflarePurger` for offline tests.
- `src/ograph/adapters/gcs.py` executors accept an optional purge callback and
  surface purge failures as non-fatal `warnings[]` entries.
- Real Cloudflare HTTP requests, token retrieval from Secret Manager, and
  runtime wiring are owned by the M6 adapter/config.

## Verified Milestone 0 wire behavior

- Purge token is stored in Secret Manager and is never committed, printed, or
  placed in `.env`; only placeholder environment names are tracked
  (`CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_PURGE_TOKEN_SECRET`).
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

## Future HTTP request/response contract (M6)

- Endpoint: Cloudflare API v4 `purge_cache` for the configured zone; request
  body uses the single-file purge list shape with exact public URLs.
- Ordered purge URL tuples are passed from publish/delete/cleanup plans:
  - publish: `(card_html_url, pdf_url)`
  - card delete: `(card_html_url, pdf_url)` even if one object was already absent
  - dangling-PDF cleanup: `(pdf_url,)`
  - staged-PDF delete: `(staged_pdf_url,)`
  - art delete: `(art_url,)`
- Auth tokens are fetched from Secret Manager at runtime (M6); never echoed in
  logs, errors, or API responses. Zone ID and token are placeholders in tracked
  examples only.

## Failure behavior

- Purge failures never roll back committed storage state. Publish/delete/
  cleanup operations succeed with `warnings: ["cache_purge_failed"]`; the UI
  shows an amber warning banner.
- Purge callbacks are best-effort in M5; bounded browser/edge TTL remains the
  fallback if invalidation fails. No blocking retries in M5.
- Offline fake records every attempted URL tuple before raising an injected
  `CloudflarePurgeError` when failures are scheduled.

## Offline testing

- `FakeCloudflarePurger` records ordered `purged_urls` without network access
  and supports failure injection via `failures_remaining` / `fail_next()`.
- Tests assert exact URL tuples for publish, card delete, dangling cleanup,
  staging delete, and art delete, including `cache_purge_failed` warning paths.

## Drift and warning signals

- Cloudflare API response/error shape, purge permission scope, or zone mapping
  changes.
- Cache Rule changes that begin caching `.html` or altering edge TTL;
  `Cache-Control` headers no longer passing through verbatim.
- Observed `CF-Cache-Status` not transitioning HIT → MISS after purge.
- Secret Manager secret name/version or token scope drift.
