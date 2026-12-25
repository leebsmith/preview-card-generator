# Live Deployment Verification Checklist — Milestone 7

Checklist for the manual Cloud Run + Cloudflare verification described in
`docs/deploy.md`. Use placeholders and disposable test resources only. Never
put real project IDs, zone IDs, emails, tokens, or session secrets in this file.
Never modify existing live cards or personal namespaces.

> **Live status as of commit `8981177`:** all live deployment steps — enabling
> GCP APIs, Secret Manager/IAM setup, image build/push, Cloud Run deploy, Option
> B domain mapping, Cloudflare DNS-only CNAME, GIS origin update, and this
> checklist — are **pending live verification**. Section 5's destructive
> account-deletion/stale-session check is deferred/unverified for this rollout
> because no disposable allowlisted Google identity is available.

## Deployment record

- [ ] Service: `ograph-card-generator` — project `ograph-blog`, region `us-east1`
- [ ] Image tag is short commit SHA / release tag, **not** `:latest`: `<sha>`
- [ ] App origin: `https://app.ograph.blog`; public origin: `https://ograph.blog`
- [ ] Cloudflare routing: **Option B** — Cloud Run domain mapping + DNS-only CNAME to `ghs.googlehosted.com` (CNAME flattening off)
- [ ] Verification date/operator: `<date>` / `<operator>`

## 1. Cloud Run service configuration

- [ ] `gcloud run services describe ograph-card-generator --project=ograph-blog --region=us-east1 --format=yaml` shows:
  - [ ] Runtime service account `ograph-app@ograph-blog.iam.gserviceaccount.com`
  - [ ] Secret mounts `SESSION_SECRET` (`ograph-session-secret:1`) and `ALLOWLIST_JSON` (`ograph-allowlist-json:1`), pinned to numeric versions
  - [ ] Required env vars present: `PUBLIC_BASE_URL=https://ograph.blog`, `APP_ORIGIN=https://app.ograph.blog`, `GOOGLE_CLIENT_ID=<gis-client-id>`, `STORAGE_BACKEND=gcs`, `PURGE_BACKEND=cloudflare`, `GCP_PROJECT_ID=ograph-blog`, `GCS_BUCKET=ograph.blog`, `CLOUDFLARE_ZONE_ID=<cloudflare-zone-id>`, `CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token`, `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`, `SESSION_TTL_SECONDS=28800`, `SESSION_COOKIE_SECURE=true`
  - [ ] `--memory=1GiB`, `--cpu=2`, `--concurrency=4`, `--min-instances=0`, `--max-instances=2`, `--cpu-boost`, `--timeout=120`
  - [ ] `--allow-unauthenticated --ingress=all`
  - [ ] Image uses the expected short-SHA/release tag, not `:latest`
- [ ] `gcloud beta run domain-mappings describe --project=ograph-blog --region=us-east1 --domain=app.ograph.blog` shows the mapping and DNS target `ghs.googlehosted.com`.
- [ ] Cloudflare `app` record is DNS-only (grey cloud) CNAME to `ghs.googlehosted.com` with CNAME flattening off; `ograph.blog` apex remains Cloudflare-proxied GCS.
- [ ] `gcloud projects get-iam-policy ograph-blog` confirms no project-level Storage roles are granted to `ograph-app@ograph-blog.iam.gserviceaccount.com`.
- [ ] `gcloud storage buckets get-iam-policy gs://ograph.blog` confirms bucket-scoped `roles/storage.objectUser` only.
- [ ] `gcloud secrets get-iam-policy ograph-session-secret --project=ograph-blog` (and the same for `ograph-allowlist-json` and `cloudflare-cache-purge-token`) confirms secret-scoped `roles/secretmanager.secretAccessor`.
- [ ] `https://app.ograph.blog` added to GIS Web Client Authorized JavaScript Origins alongside existing local dev origin `http://localhost:8000` (no Client Secret).
- [ ] No trailing newline in `SESSION_SECRET` or `ALLOWLIST_JSON` secret values (created/updated with `printf '%s'`).
- [ ] Only if orange-cloud proxied (Option A; not DNS-only Option B): Cloudflare for `app.ograph.blog` has Rocket Loader, Email Address Obfuscation, Auto Minify, Web Analytics, and Zaraz disabled (the CSP enforces `script-src 'self' https://accounts.google.com/gsi/client`, blocking injected scripts); Bot Fight Mode/cache rules do not challenge or cache `/api/*` or HTML mutations.

## 2. Health, headers, and proxy behavior

- [ ] `GET https://app.ograph.blog/health` → `200 {"status":"ok"}`
- [ ] `GET https://app.ograph.blog/` → `200` and strict CSP/COOP headers; no CSP errors in browser console (if future Option A orange-cloud, confirm no Cloudflare-injected inline scripts).
- [ ] `GET https://app.ograph.blog/api/config` → only `google_client_id`; headers show `Cache-Control: no-store`. Option B DNS-only expects no Cloudflare cache header; if future Option A orange-cloud, expect `CF-Cache-Status: DYNAMIC` or `BYPASS`.
- [ ] Browser GIS sign-in from `https://app.ograph.blog` succeeds for an allowlisted identity; non-allowlisted identity is denied.
- [ ] Inspect `Set-Cookie` on sign-in: `Secure`, `HttpOnly`, and **no `Domain=.ograph.blog`** (host-only cookie).
- [ ] Future Option A only (not active Option B): if using Worker proxy, verify 20 MiB multipart `POST /api/staging` streams cleanly and `Origin`, `Cookie`, `Set-Cookie`, `X-CSRF-Token`, and `Content-Type` (including multipart boundary) arrive unchanged.
- [ ] Direct `*.run.app` exposure is understood: `/health`/static are reachable there; GIS + `APP_ORIGIN` block browser sign-in there.

## 3. Disposable smoke card, previewer, and warm-cache purge

Use an allowlisted namespace with a disposable slug (`<smoke-slug>`, art `<smoke-art>`); do not touch existing cards/namespaces.

- [ ] Upload disposable art and stage disposable PDF.
- [ ] Publish disposable smoke card through the UI.
- [ ] Run foreign previewer manually: `make -C ~/Development/preview-card-previewer run`.
- [ ] Inspect `http://127.0.0.1:8080/api/inspect?card=<namespace>/cards/<smoke-slug>&refresh=1` → zero `FAIL`, zero `WARN`.
- [ ] Unauthenticated `curl -sSI` checks:
  - [ ] `https://ograph.blog/<namespace>/cards/<smoke-slug>.html` → `200`, `text/html`
  - [ ] `https://ograph.blog/<namespace>/card_art/<smoke-art>` → `200`, correct image content type
  - [ ] `https://ograph.blog/<namespace>/content/<smoke-slug>.pdf` → `200`, `application/pdf`
- [ ] Read-only non-touch check of existing live content:
  - [ ] `curl -sSI <existing-live-card-url>` → `200` (do not modify it).
- [ ] Warm-cache purge proof:
  - [ ] `curl -sSI` on smoke PDF URL twice; second response shows `CF-Cache-Status: HIT`.
  - [ ] Delete smoke card through UI; card HTML and PDF URLs return `404` on unauthenticated `curl -sSI`; smoke art URL remains `200`.
- [ ] `gcloud storage ls gs://ograph.blog/<namespace>/` shows expected objects (read-only check).

## 4. M6 carry-over live watchlist

Flag as follow-up patch triggers; do not edit `src/` during this manual run.

- [ ] Upload and republish a full 20 MiB synthetic `%PDF-` payload against real GCS; confirm whether `DEFAULT_GCS_TIMEOUT_SECONDS = 10.0` is adequate. If tight, note to split metadata vs. payload timeouts rather than raising the global timeout blindly.
- [ ] Optional 4-concurrent 20 MiB upload sizing check: confirm memory stays comfortably within `1GiB` and no OOM/503 occurs; clean up staged PDFs.
- [ ] Exercise `copy()` in `src/ograph/adapters/gcs/client.py` against real GCS when destination metadata differs; note that `copied_blob.patch()` runs without a precondition and flag any issue.

## 5. Deferred/unverified disposable account deletion and stale session

**Deferred/unverified for this rollout:** no disposable allowlisted Google identity is available, so do not run this section; record it as unverified/deferred. Never delete a personal namespace. If a disposable identity becomes available later, run only then:

- [ ] Delete account in tab 1.
- [ ] Attempt an unsafe mutation in tab 2 → `401` with cleared cookie.
- [ ] `POST https://app.ograph.blog/api/auth/signout` still returns `204`.
- [ ] `gcloud storage ls gs://ograph.blog/<disposable-namespace>/` is empty and marker is removed.
- [ ] Subsequent sign-in recreates a fresh empty namespace (`_namespace.json` only).

## 6. Cleanup and sign-off

- [ ] Remove all disposable art/cards/staged objects through the UI.
- [ ] Confirm via read-only `gcloud storage ls` that no disposable objects remain and no existing namespace changed.
- [ ] Record results and any follow-up patch triggers below.

```text
Deployment image/tag:
Verified by:
Unverified / deferred items:
Follow-up issues:
Rollback triggered? [ ] No  [ ] Yes — see docs/deploy.md §8
```
