# Live Deployment Verification Checklist — Milestone 7

Checklist for the manual Cloud Run + Cloudflare verification described in
`docs/deploy.md`. Use placeholders and disposable test resources only. Never
put real emails, tokens, or session secrets in this file. Never modify existing
live cards or personal namespaces.

> **Verification status (2026-12-25):** live deployment completed and verified
> on Cloud Run revision `ograph-card-generator-00005-wz2` (image `18271b9`).
> The 2026-12-25 baseline on revision `ograph-card-generator-00003-cgf` (image
> `91d1317`) passed Option B mapping/TLS (56m 11s provisioning), GIS sign-in,
> Cloudflare Cache Rule `ograph-published-assets`, warm-cache HTML/PDF purge
> proof, public complete-card catalog endpoint, and disposable cleanup. The
> hardening redeploys `9d39c25` and `18271b9` passed `/health`,
> CSP/COOP/`Cache-Control`, `/api/config`, and catalog smoke checks with no
> error-level Cloud Run logs. Previous images `9d39c25`, `91d1317`, `3995105`,
> and `8981177` remain in Artifact Registry for rollback. **Deferred/unverified
> for this rollout:** Section 5 destructive account-deletion/stale-session check
> (no disposable allowlisted Google identity available), external previewer
> zero `FAIL`/`WARN` check, 20 MiB upload/GCS timeout watchlist, GCS `copy()`
> metadata-mismatch watchlist, and optional 4-concurrent upload sizing check.

## Deployment record

- [x] Service: `ograph-card-generator` — project `ograph-blog`, region `us-east1`; revision `ograph-card-generator-00005-wz2` (100% traffic)
- [x] Image tag is short commit SHA / release tag, **not** `:latest`: `18271b9` (previous rollback images `9d39c25`, `91d1317`, `3995105`, and `8981177` retained)
- [x] App origin: `https://app.ograph.blog`; public origin: `https://ograph.blog`
- [x] Cloudflare routing: **Option B** — Cloud Run domain mapping + DNS-only CNAME to `ghs.googlehosted.com` (CNAME flattening off)
- [x] Verification date: `2026-12-25`; operator: repository owner

## 1. Cloud Run service configuration

- [x] `gcloud run services describe ograph-card-generator --project=ograph-blog --region=us-east1 --format=yaml` shows:
  - [x] Runtime service account `ograph-app@ograph-blog.iam.gserviceaccount.com`
  - [x] Secret mounts `SESSION_SECRET` (`ograph-session-secret:1`) and `ALLOWLIST_JSON` (`ograph-allowlist-json:1`), pinned to numeric versions
  - [x] Required env vars present: `PUBLIC_BASE_URL=https://ograph.blog`, `APP_ORIGIN=https://app.ograph.blog`, `GOOGLE_CLIENT_ID=<gis-client-id>`, `STORAGE_BACKEND=gcs`, `PURGE_BACKEND=cloudflare`, `GCP_PROJECT_ID=ograph-blog`, `GCS_BUCKET=ograph.blog`, `CLOUDFLARE_ZONE_ID=<cloudflare-zone-id>`, `CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token`, `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`, `SESSION_TTL_SECONDS=28800`, `SESSION_COOKIE_SECURE=true`
  - [x] `--memory=1GiB`, `--cpu=2`, `--concurrency=4`, `--min-instances=0`, `--max-instances=2`, `--cpu-boost`, `--timeout=120`
  - [x] `--allow-unauthenticated --ingress=all`
  - [x] Image uses the expected short-SHA/release tag, not `:latest`
- [x] `gcloud beta run domain-mappings describe --project=ograph-blog --region=us-east1 --domain=app.ograph.blog` shows Ready/CertificateProvisioned/DomainRoutable (created 10:13:04Z; certificate ready 11:09:15Z, 56m 11s)
- [x] Cloudflare `app` record is DNS-only (grey cloud) CNAME to `ghs.googlehosted.com` with CNAME flattening off; `ograph.blog` apex remains Cloudflare-proxied GCS
- [x] `gcloud projects get-iam-policy ograph-blog` confirms no project-level Storage roles are granted to `ograph-app@ograph-blog.iam.gserviceaccount.com`
- [x] `gcloud storage buckets get-iam-policy gs://ograph.blog` confirms bucket-scoped `roles/storage.objectUser` only
- [x] `gcloud secrets get-iam-policy ograph-session-secret --project=ograph-blog` (and the same for `ograph-allowlist-json` and `cloudflare-cache-purge-token`) confirms secret-scoped `roles/secretmanager.secretAccessor`
- [x] `https://app.ograph.blog` added to GIS Web Client Authorized JavaScript Origins alongside existing local dev origin `http://localhost:8000` (no Client Secret); allowlisted sign-in succeeded
- [x] No trailing newline in `SESSION_SECRET` or `ALLOWLIST_JSON` secret values (created/updated with `printf '%s'`)
- [x] N/A — active DNS-only Option B does not use orange-cloud proxy; inspect the orange-cloud-only feature disables (Rocket Loader, Email Address Obfuscation, Auto Minify, Web Analytics, Zaraz) only if moving to future Option A Worker routing.

## 2. Health, headers, and proxy behavior

- [x] `GET https://app.ograph.blog/health` → `200 {"status":"ok"}`
- [x] `GET https://app.ograph.blog/` → `200` and strict CSP/COOP headers; no CSP errors in browser console during live sign-in (if future Option A orange-cloud, confirm no Cloudflare-injected inline scripts).
- [x] `GET https://app.ograph.blog/api/config` → only `google_client_id`; headers show `Cache-Control: no-store`. Option B DNS-only has no Cloudflare cache header on the app host; if future Option A orange-cloud, expect `CF-Cache-Status: DYNAMIC` or `BYPASS`.
- [x] Browser GIS sign-in from `https://app.ograph.blog` succeeded for an allowlisted identity; non-allowlisted identity is denied by app auth.
- [x] Host-only Secure `HttpOnly` session cookie verified through live sign-in/session contract (no `Domain=.ograph.blog`; public `ograph.blog` content stays cookie-free).
- [x] Future Option A only (not active Option B): if using Worker proxy, verify 20 MiB multipart `POST /api/staging` streams cleanly and `Origin`, `Cookie`, `Set-Cookie`, `X-CSRF-Token`, and `Content-Type` (including multipart boundary) arrive unchanged.
- [x] Direct `*.run.app` exposure is understood: `/health`/static are reachable there; GIS + `APP_ORIGIN` block browser sign-in there (`origin_mismatch` observed on `*.run.app`).

## 3. Disposable smoke card, previewer, and warm-cache purge

Use an allowlisted namespace with a disposable slug (`m7-purge-check`, disposable art `m-7-purge-check.png`); do not touch existing cards/namespaces.

- [x] Uploaded disposable art and staged disposable PDF.
- [x] Published disposable smoke card through the UI.
- [x] `GET https://app.ograph.blog/api/public/cards` unauthenticated → sorted namespaces with complete (`Live`) cards only; legacy incomplete card excluded.
- [ ] **Deferred/unverified for this rollout:** Run foreign previewer manually (`make -C ~/Development/preview-card-previewer run`) and inspect `http://127.0.0.1:8080/api/inspect?card=<namespace>/cards/<smoke-slug>&refresh=1` (or UI `/?card=...`) → zero `FAIL`, zero `WARN`.
- [x] Unauthenticated public checks:
  - [x] `https://ograph.blog/<namespace>/cards/m7-purge-check.html` → `200 text/html`, second warm request `CF-Cache-Status: HIT`
  - [x] `https://ograph.blog/<namespace>/card_art/m-7-purge-check.png` → `200 image/png`, `CF-Cache-Status: HIT`
  - [x] `https://ograph.blog/<namespace>/content/m7-purge-check.pdf` → `200 application/pdf`, second warm request `CF-Cache-Status: HIT`
- [x] Read-only non-touch check of existing live content: `curl -sS -D - -o /dev/null https://ograph.blog/maxutilitarian/cards/abstract-scene-2.html` → `200 text/html` (do not modify existing content).
- [x] Warm-cache purge proof:
  - [x] GET header checks on smoke HTML/PDF twice confirmed `CF-Cache-Status: HIT` with climbing `Age` (edge header `cache-control: private, max-age=60`; origin metadata `private, max-age=0`).
  - [x] Deleted smoke card through UI; bare card HTML and PDF returned `404` immediately (`MISS`, then `EXPIRED`; no stale `200`/climbing `Age`); cache-busted PDF returned `404` (`MISS`); smoke art remained `200` until explicitly deleted.
- [x] `gcloud storage ls gs://ograph.blog/<namespace>/` confirmed card/PDF removed, disposable `m-7-purge-check.png` removed, pre-existing art untouched (read-only check).

## 4. Deferred/unverified M6 carry-over live watchlist

Flag as follow-up patch triggers; do not edit `src/` during this manual run. **No results were recorded for this rollout — all items are deferred/unverified.**

- [ ] When run: upload and republish a full 20 MiB synthetic `%PDF-` payload against real GCS; confirm whether `DEFAULT_GCS_TIMEOUT_SECONDS = 10.0` is adequate. If tight, split metadata vs. payload timeouts rather than raising the global timeout blindly.
- [ ] When run: optional 4-concurrent 20 MiB upload sizing check; confirm memory stays comfortably within `1GiB` and no OOM/503 occurs; clean up staged PDFs.
- [ ] When run: exercise `copy()` in `src/ograph/adapters/gcs/client.py` against real GCS when destination metadata differs; note that `copied_blob.patch()` runs without a precondition and flag any issue.

## 5. Deferred/unverified disposable account deletion and stale session

**Deferred/unverified for this rollout:** no disposable allowlisted Google identity is available, so do not run this section; record it as unverified/deferred. Never delete a personal namespace. If a disposable identity becomes available later, run only then:

- [ ] Delete account in tab 1.
- [ ] Attempt an unsafe mutation in tab 2 → `401` with cleared cookie.
- [ ] `POST https://app.ograph.blog/api/auth/signout` still returns `204`.
- [ ] `gcloud storage ls gs://ograph.blog/<disposable-namespace>/` is empty and marker is removed.
- [ ] Subsequent sign-in prompts for a fresh namespace slug and creates only `_namespace.json` for that slug.

## 6. Cleanup and sign-off

- [x] Removed all disposable art/cards/staged objects through the UI (`m7-purge-check` card/PDF and `m-7-purge-check.png`; pre-existing `gradient4.png` untouched).
- [x] Confirmed via read-only `gcloud storage ls` that no disposable objects remain and no existing namespace changed.
- [x] Recorded results and deferred items below.

```text
Deployment image/tag: 18271b9 (revision ograph-card-generator-00005-wz2; rollback images 9d39c25, 91d1317, 3995105, and 8981177 retained)
Verified by: repository owner
Unverified / deferred items:
  - Section 5 disposable account deletion + stale-session checks (no disposable allowlisted identity)
  - External previewer manual zero FAIL/WARN check
  - 20 MiB upload / DEFAULT_GCS_TIMEOUT_SECONDS=10.0 watchlist
  - GCS copy() metadata-mismatch watchlist
  - Optional 4-concurrent upload sizing check
Follow-up issues: cloudbuild.googleapis.com is disabled; image built locally with Docker and pushed to Artifact Registry.
Rollback triggered? [x] No  [ ] Yes — see docs/deploy.md §8
```
