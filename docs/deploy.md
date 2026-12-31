# Deployment Runbook — Cloud Run + Cloudflare

Runbook for building, deploying, and manually verifying the ograph.blog card
manager on Google Cloud Run. Use the documented non-secret infrastructure
identifiers (`ograph-blog`, `us-east1`, Artifact Registry repo `ograph`, runtime
service account `ograph-app@ograph-blog.iam.gserviceaccount.com`, and secret
names `ograph-session-secret`, `ograph-allowlist-json`, and
`cloudflare-cache-purge-token`). Keep all secret values, `GOOGLE_CLIENT_ID`
(`<gis-client-id>`), `CLOUDFLARE_ZONE_ID` (`<cloudflare-zone-id>`), and personal
allowlist emails/slugs strictly as placeholders; never commit real values.

> **Live deployment status (verified 2026-12-25):** Cloud Run service
> `ograph-card-generator` serves revision `ograph-card-generator-00005-wz2` at
> 100% traffic with image
> `us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:18271b9`.
> Previous images `...:9d39c25` (revision `ograph-card-generator-00004-2zm`),
> `...:91d1317` (revision `ograph-card-generator-00003-cgf`), `...:3995105`
> (revision `ograph-card-generator-00002-qjx`), and `...:8981177` (revision
> `ograph-card-generator-00001-mx2`) remain in Artifact Registry for rollback.
> Option B `app.ograph.blog` mapping/CNAME, Google-managed TLS (56m 11s
> provisioning), GIS production origin/sign-in, Cloudflare Cache Rule
> `ograph-published-assets`, the warm-cache HTML/PDF delete/purge test, the
> public complete-card catalog endpoint (`GET /api/public/cards`), and the
> post-`91d1317` hardening releases (catalog cache, fail-closed runtime backend
> config, namespace mutation lock/marker re-check, standard-library logging,
> bounded art-list header reads) are verified. **Deferred/unverified:**
> Section 5 disposable account-deletion/stale-session check (no disposable
> allowlisted Google identity), manual external previewer zero `FAIL`/`WARN`
> check, 20 MiB upload/timeout watchlist, GCS `copy()` metadata-mismatch
> watchlist, and optional 4-concurrent upload sizing check.

## 1. Topology and Cloudflare routing

- Public cards, card art, and linked PDFs stay at `https://ograph.blog`.
  Keep the apex `ograph.blog` pointed at the GCS bucket through Cloudflare; do
  **not** point the apex at Cloud Run.
- Serve the app UI/API from `https://app.ograph.blog` on Cloud Run. Set
  `PUBLIC_BASE_URL=https://ograph.blog` and `APP_ORIGIN=https://app.ograph.blog`.
- The production GIS OAuth Web Client must have `https://app.ograph.blog` added
  manually under Authorized JavaScript Origins alongside the existing local dev
  origin (`http://localhost:8000`). No Client Secret is used.

### Public-asset caching (Cloudflare zone `ograph.blog`)

Public storefront caching is independent of the `app.ograph.blog` routing
options below; do not confuse the two “Option A” usages.

- Cloudflare Cache Rule `ograph-published-assets` (order **First**):
  - Expression:
    `(http.host eq "ograph.blog" and not (http.request.uri.path contains "/_staging/") and not ends_with(http.request.uri.path, "/_namespace.json") and ((http.request.uri.path contains "/cards/" and ends_with(http.request.uri.path, ".html")) or (http.request.uri.path contains "/content/" and ends_with(http.request.uri.path, ".pdf")) or (http.request.uri.path contains "/card_art/")))`
  - Cache eligibility: Eligible for cache
  - Edge TTL: Ignore cache-control header and use 1 day
  - Status code TTL: 404 to 599 → No cache
  - Browser TTL: Override origin and use 1 minute
  - Excludes `_staging/` and `_namespace.json`.
- Origin GCS objects are written with `TARGET_CACHE_CONTROL = "private, max-age=0"`
  (`src/ograph/domain/cards.py`), preventing Google's shared cache from serving
  deleted objects after Cloudflare purge. `CloudflareHttpPurger` remains the
  single purge authority. Cached edge responses show `cache-control: private,
  max-age=60` from the Browser TTL override. `NAMESPACE_MARKER_CACHE_CONTROL`
  stays `public, max-age=60`.

### Active deployment path: Option B — Cloud Run domain mapping + Cloudflare DNS-only

The active target is Cloud Run domain mapping in `us-east1` with a Cloudflare
DNS-only CNAME. Keep apex `ograph.blog` on GCS + Cloudflare proxied; only
`app.ograph.blog` points to Cloud Run. Cloudflare steps out of the app's
HTTP/TLS path: the browser connects to Google Front End (GFE), which holds the
Google-managed TLS certificate for the domain mapping and forwards encrypted
internal transport/headers to Cloud Run.

Create and inspect the mapping:

```bash
gcloud beta run domain-mappings create \
  --project=ograph-blog --region=us-east1 \
  --service=ograph-card-generator --domain=app.ograph.blog

gcloud beta run domain-mappings describe \
  --project=ograph-blog --region=us-east1 --domain=app.ograph.blog
```

In Cloudflare DNS for `ograph.blog`, create the DNS-only (grey cloud) CNAME
record for `app` to `ghs.googlehosted.com` (or the exact target reported by
`describe`), with **CNAME flattening off** and proxy **off**. Do not enable
orange-cloud proxying for this host under Option B.

**Option B ("Preview") constraints:** Cloud Run domain mapping has no formal
SLA, may add latency, does not disable older TLS 1.0/1.1 server-side, and
initial Google-managed certificate provisioning can take roughly 15 minutes up
to 24 hours. It is an intentional v1 tradeoff with a clean exit ramp to Option A
or Option C below.

### Future alternatives (not the active Option B path)

**Option A — Cloudflare Worker proxy (future alternative, orange-cloud):**
proxy `app.ograph.blog/*` to the Cloud Run `*.run.app` URL with a Worker.
Verify 20 MiB multipart uploads stream cleanly and that `Origin`, `Cookie`,
`Set-Cookie`, `X-CSRF-Token`, and `Content-Type` (including multipart boundary)
pass through unchanged. Workers have a 100 MB request-body limit on standard
plans, above the 20 MiB PDF cap. Cloudflare orange-cloud feature disables below
apply only to this option. Rewriting `Host` to `*.run.app` with Cloudflare
Origin Rules generally requires an Enterprise plan and typically fails on
Free/Pro plans.

**Option C — Global HTTPS Load Balancer + serverless NEG (future paid
alternative):** put Cloud Run behind a serverless network endpoint group and
global external HTTPS load balancer, then proxy `app.ograph.blog` through
Cloudflare. This is the standard way to close direct `*.run.app` bypass and
adds load-balancer cost/configuration.

### If orange-cloud proxied (Option A only): Cloudflare feature disables

These features are **not required** for DNS-only Option B because Cloudflare is
not in the app's HTTP/TLS path. Use them only if moving to orange-cloud Option
A:

- Disable **Rocket Loader**, **Email Address Obfuscation**, **Auto Minify**
  (JS/HTML/CSS), **Cloudflare Web Analytics**, and **Zaraz**. They inject
  scripts or minify HTML, which violates the strict `@alpinejs/csp` CSP
  (`script-src 'self' https://accounts.google.com/gsi/client`, blocking injected
  scripts and disallowing `'unsafe-inline'`).
- Confirm **Bot Fight Mode** and any **caching rules** do not challenge or cache
  `/api/*` or HTML mutations. Add a Bypass Cache rule for `app.ograph.blog/*` or
  confirm origin `Cache-Control: no-store` is respected; `/api/*` and `/` must
  never be served from Cloudflare cache.
- Do not place Cloudflare Access in front of GIS/session flows; app-level Google
  allowlist authentication remains authoritative.
- Asset-transforming options (Mirage/Polish) should remain off for the app host.
- Use Full (strict) TLS where Cloudflare connects to a custom origin; the Worker
  target is the HTTPS `*.run.app` URL.

### Direct `run.app` exposure and proxy-header trust

- With `--ingress=all`, the default `*.run.app` URL remains directly reachable.
  GIS plus `APP_ORIGIN` block browser auth from `run.app`, while unauthenticated
  routes such as `/health` and static assets remain exposed there. Closing that
  bypass requires Option C (paid load balancer) or accepting it for v1.
- The container runs uvicorn with `--proxy-headers --forwarded-allow-ips=*`,
  trusting forwarded headers from the Cloud Run proxy boundary so HTTPS scheme
  and client metadata are preserved. This trust-boundary assumption is only safe
  when uvicorn is reachable through Cloud Run's front proxy (or a trusted Worker/
  LB path), not exposed directly on an untrusted network.
- `SESSION_COOKIE_SECURE=true` requires browser traffic over HTTPS; keep
  `APP_ORIGIN` exactly equal to the browser origin (`https://app.ograph.blog`,
  no trailing slash).

## 2. Pre-flight findings to account for

Read-only checks against the M6 baseline identified:

- `src/ograph/adapters/api/config.py` defaults `APP_ORIGIN` to
  `http://localhost:8000`. Production **must** override it with
  `APP_ORIGIN=https://app.ograph.blog`; the local default and `http://localhost:8000`
  are only for local development. This is the only `127.0.0.1`/`localhost` hit
  in `src/` or `static/`.
- Static assets resolve from `Path(__file__).resolve().parents[4] / "static"`.
  In the image layout `/app/src/ograph/adapters/api/config.py` resolves to
  `/app/static`; keep `/app/src` and `/app/static` together.
- `src/ograph/adapters/gcs/client.py` sets `DEFAULT_GCS_TIMEOUT_SECONDS = 10.0`.
  Each GCS operation has an explicit 10 s timeout; 20 MiB staging uploads must
  complete each GCS write/read within that window. Monitor Cloud Run logs during
  live smoke uploads; do not change source in this deployment increment.

## 3. Local image build and offline container verification

The image contains runtime code and pinned requirements only; `.env`, tests,
docs, development tools, and local scratch files are excluded by `.dockerignore`.
Build with the short commit SHA, never `:latest`:

```bash
SHA="$(git --no-pager rev-parse --short HEAD)"
docker build --platform linux/amd64 -t "ograph-card-generator:${SHA}" .

# Inspect image identity/runtime settings
docker image inspect "ograph-card-generator:${SHA}" \
  --format 'user={{.Config.User}} cmd={{json .Config.Cmd}}'

# Confirm non-root identity, layout, permissions, and absence of excluded files
docker run --rm --entrypoint sh "ograph-card-generator:${SHA}" -c \
  'id && python --version && find /app -maxdepth 3 -name ".env*" && test -r /app/static && ! test -w /app/static'

# Run offline (memory storage, no purge) on a local port
docker run --rm -d --name ograph-m7-smoke \
  -p 127.0.0.1:8080:8080 \
  -e PORT=8080 \
  -e SESSION_SECRET=local-container-test-session-secret-0123456789 \
  -e GOOGLE_CLIENT_ID=local-container-test-client-id \
  -e APP_ORIGIN=http://127.0.0.1:8080 \
  -e PUBLIC_BASE_URL=https://ograph.blog \
  -e ALLOWLIST_JSON='[{"namespace_slug":"smoke-test","email":"smoke@example.invalid"}]' \
  -e SESSION_COOKIE_SECURE=false \
  -e STORAGE_BACKEND=memory \
  -e PURGE_BACKEND=none \
  "ograph-card-generator:${SHA}"

curl -fsS http://127.0.0.1:8080/health
curl -fsS -D - -o /dev/null http://127.0.0.1:8080/ | sed -n '1,20p'
curl -fsS http://127.0.0.1:8080/api/config
curl -fsSI http://127.0.0.1:8080/static/js/app.js | sed -n '1,12p'
curl -fsSI http://127.0.0.1:8080/static/vendor/alpine-csp.min.js | sed -n '1,12p'
docker stop ograph-m7-smoke
docker rm ograph-m7-smoke
```

Expected: container user is `10001:10001`; no `.env*` files exist under
`/app`; `/app/static` is readable and not writable by `appuser`; `/health`
returns `{"status":"ok"}`; `/` and static assets return `200` with strict
CSP/COOP headers; `/api/config` returns only `google_client_id`; `docker stop`
exits cleanly through uvicorn's `SIGTERM` graceful shutdown.

## 4. Artifact Registry and build/push (no `:latest` tags)

Active target: project `ograph-blog`, region `us-east1`, service
`ograph-card-generator`, Artifact Registry repository `ograph` (the GCS bucket
remains multi-region `US`).

Prerequisites (manual, outside this repo): enable `run.googleapis.com` and
`artifactregistry.googleapis.com`; create the Artifact Registry Docker repository
if needed; ensure your deploying identity can build/push and deploy.
`cloudbuild.googleapis.com` is currently disabled on `ograph-blog` and is not
required for the active path; Cloud Build remains an optional future CI path
(enable it first if you choose to use `gcloud builds submit`).

```bash
gcloud artifacts repositories create ograph \
  --project=ograph-blog --location=us-east1 --repository-format=docker
# Skip creation if the repository already exists.

SHA="$(git --no-pager rev-parse --short HEAD)"
IMAGE="us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:${SHA}"

# Active path: local Docker build/push (used for images 3995105, 91d1317, 9d39c25, and 18271b9).
gcloud auth configure-docker us-east1-docker.pkg.dev --quiet
docker build --platform linux/amd64 -t "${IMAGE}" .
docker push "${IMAGE}"
```

Optional future CI path (requires enabling Cloud Build API):

```bash
gcloud services enable cloudbuild.googleapis.com --project=ograph-blog
gcloud builds submit --project=ograph-blog --tag="${IMAGE}" .
```

- **Never use `:latest` for application image tags.** Always tag by short commit
  SHA and/or release tag (for example `m7-complete`) so `gcloud run services
  describe` and rollbacks stay unambiguous.
- Configure an Artifact Registry cleanup policy so old layers/images do not
  accumulate (for example retain the most recent N versions or delete untagged/
  old versions via `gcloud artifacts repositories set-cleanup-policies`).

## 5. Least-privilege IAM and Secret Manager hygiene

Reuse the existing M0 runtime service account
`ograph-app@ograph-blog.iam.gserviceaccount.com` with only:

- Bucket-scoped `roles/storage.objectUser` on `gs://ograph.blog` and on the
  private namespace-directory bucket named by `NAMESPACE_DIRECTORY_BUCKET` (no
  project-level Storage roles).
- Secret-scoped `roles/secretmanager.secretAccessor` on
  `ograph-session-secret`, `ograph-allowlist-json`, and
  `cloudflare-cache-purge-token`.

Store **both** `SESSION_SECRET` (CSPRNG, >=32 chars) and `ALLOWLIST_JSON` in
Secret Manager as `ograph-session-secret` and `ograph-allowlist-json`. Keep
`CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`; this pairs with M6's single
bounded refresh on `401`/`403` for zero-redeploy token rotation.

**Trailing-newline warning:** create/add `SESSION_SECRET` and `ALLOWLIST_JSON`
using `printf '%s'` (not `echo`). Cloud Run `--set-secrets` injects raw secret
bytes into env vars without stripping a trailing `\n` (unlike
`GoogleSecretManagerAccessor`, which strips CR/LF for the purge token).

```bash
# SESSION_SECRET: no trailing newline; do not echo or commit the value.
printf '%s' "$(openssl rand -base64 48 | tr -d '\n')" | gcloud secrets create ograph-session-secret \
  --project=ograph-blog --replication-policy=automatic --data-file=-

# ALLOWLIST_JSON: keep the local source outside the repo and remove it after upload.
printf '%s' "$(cat <allowlist-json-file>)" | gcloud secrets create ograph-allowlist-json \
  --project=ograph-blog --replication-policy=automatic --data-file=-

# Future rotations use the same printf '%s' pattern with:
#   gcloud secrets versions add ograph-session-secret --project=ograph-blog --data-file=-
#   gcloud secrets versions add ograph-allowlist-json --project=ograph-blog --data-file=-
```

**IAM binding order:** grant secret-scoped access on newly created secrets
**before** running `gcloud run deploy --set-secrets` (Cloud Run validates secret
access at deploy time):

```bash
for secret in ograph-session-secret ograph-allowlist-json; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --project=ograph-blog \
    --member=serviceAccount:ograph-app@ograph-blog.iam.gserviceaccount.com \
    --role=roles/secretmanager.secretAccessor
done
```

Never pass the purge token value in env vars or committed files; reference the
existing `cloudflare-cache-purge-token` secret by name.

**Live verified (2026-12-25):** `ograph-session-secret:1` and
`ograph-allowlist-json:1` are mounted, and secret-scoped
`roles/secretmanager.secretAccessor` bindings exist for those two secrets and
`cloudflare-cache-purge-token` (no project-level Storage/Secret roles).

## 6. Cloud Run service configuration and sizing

Recommended initial sizing:

```bash
gcloud run deploy ograph-card-generator \
  --project=ograph-blog \
  --region=us-east1 \
  --platform=managed \
  --execution-environment=gen2 \
  --image="us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:${SHA}" \
  --service-account=ograph-app@ograph-blog.iam.gserviceaccount.com \
  --allow-unauthenticated \
  --ingress=all \
  --memory=1GiB --cpu=2 --concurrency=4 \
  --min-instances=0 --max-instances=2 \
  --cpu-boost --timeout=120 \
  --set-env-vars=PUBLIC_BASE_URL=https://ograph.blog,APP_ORIGIN=https://app.ograph.blog,GOOGLE_CLIENT_ID=<gis-client-id>,STORAGE_BACKEND=gcs,PURGE_BACKEND=cloudflare,GCP_PROJECT_ID=ograph-blog,GCS_BUCKET=ograph.blog,NAMESPACE_DIRECTORY_BUCKET=<private-namespace-directory-bucket>,CLOUDFLARE_ZONE_ID=<cloudflare-zone-id>,CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token,CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest,SESSION_TTL_SECONDS=28800,SESSION_COOKIE_SECURE=true \
  --set-secrets=SESSION_SECRET=ograph-session-secret:1,ALLOWLIST_JSON=ograph-allowlist-json:1
```

- Mounted secret versions for `SESSION_SECRET` (`ograph-session-secret`) and
  `ALLOWLIST_JSON` (`ograph-allowlist-json`) should be numeric pins (`:1`, not
  `:latest`). Cloud Run resolves `:latest` when starting instances, so numeric
  pins avoid split-brain instances during secret rotation and keep code
  rollbacks paired with the matching secret version. Keep
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest` unchanged;
  `CloudflareHttpPurger` performs a single bounded refresh on `401`/`403` for
  zero-redeploy purge-token rotation.
- Cloud Run deployments fail closed when `K_SERVICE` is set unless
  `STORAGE_BACKEND=gcs` and `PURGE_BACKEND=cloudflare` are configured; the
  `ALLOW_OFFLINE_BACKENDS=true` override is only for an intentional offline
  Cloud Run run.
- `NAMESPACE_DIRECTORY_BUCKET` must be a private bucket distinct from public
  `GCS_BUCKET`; it holds `namespaces/directory.json` (owner `sub`, slug,
  creation timestamp) and is required whenever `STORAGE_BACKEND=gcs`. Grant the
  runtime service account bucket-scoped `roles/storage.objectUser` on it.
- `ALLOWLIST_JSON` entries admit verified identities only (`email` and/or
  `sub`). Legacy `namespace_slug` entries remain accepted as one-time
  first-sign-in migration hints; new admitted users choose a unique slug in the
  browser before a session cookie is issued.
- `--allow-unauthenticated --ingress=all` is required because Cloud Run is the
  public app origin; application auth remains GIS + signed session cookie.
- `--timeout=120` is the initial setting; `--timeout=300` is an acceptable
  alternative. If app traffic is later orange-cloud proxied (Option A),
  Cloudflare's ~100 s proxy timeout can return `524` to the browser while Cloud
  Run continues writing in the background. Under DNS-only Option B there is no
  Cloudflare proxy timeout on the app host.
- Default request-based CPU throttling is safe because `staging.py`, purge, and
  delete work runs synchronously inside the request lifecycle.
- Peak RAM rationale: ~120–180 MiB baseline (Python 3.13 + FastAPI + GCS/Secret
  Manager clients) plus roughly ~45–60 MiB per concurrent 20 MiB upload
  (Starlette memory-backed `/tmp` spool past 1 MiB + `_read_bounded_pdf` bytes +
  GCS upload buffers) = roughly ~330–420 MiB peak at concurrency 4, comfortably
  inside `1GiB` compared to OOM risk at default concurrency 80. Cloud Run's
  ~32 MiB HTTP/1 request limit sits above the 20 MiB PDF cap.
- `--workers 1` in the container avoids multiplying 20 MiB upload buffers across
  processes inside the `1GiB` container.
- Manual OAuth step: add `https://app.ograph.blog` alongside the existing local
  dev origin (`http://localhost:8000`) in the GIS Web Client's Authorized
  JavaScript Origins (no Client Secret).
- Required env vars: `PUBLIC_BASE_URL=https://ograph.blog`,
  `APP_ORIGIN=https://app.ograph.blog`, `GOOGLE_CLIENT_ID=<gis-client-id>`,
  `STORAGE_BACKEND=gcs`, `PURGE_BACKEND=cloudflare`,
  `GCP_PROJECT_ID=ograph-blog`, `GCS_BUCKET=ograph.blog`,
  `CLOUDFLARE_ZONE_ID=<cloudflare-zone-id>`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`,
  `SESSION_TTL_SECONDS=28800`, `SESSION_COOKIE_SECURE=true`.
- Required secret mounts: `SESSION_SECRET` (`ograph-session-secret:1`) and
  `ALLOWLIST_JSON` (`ograph-allowlist-json:1`).
- After deploy, create/inspect the Option B domain mapping and Cloudflare
  DNS-only CNAME as described in §1; keep the `ograph.blog` apex on GCS +
  Cloudflare.
- **Live verified:** current revision `ograph-card-generator-00005-wz2`
  (`18271b9`); previous revisions `ograph-card-generator-00004-2zm` (`9d39c25`),
  `ograph-card-generator-00003-cgf` (`91d1317`),
  `ograph-card-generator-00002-qjx` (`3995105`), and
  `ograph-card-generator-00001-mx2` (`8981177`) remain available for rollback.
  Option B TLS became ready in 56m 11s; GIS `https://app.ograph.blog` sign-in
  succeeded, and `GET https://app.ograph.blog/api/public/cards` returned only
  complete cards.

## 7. Live verification and M6 carry-over watchlist

Record live results manually; do not run automated tests against real cloud
services.

1. **Service config check:**

```bash
gcloud run services describe ograph-card-generator \
  --project=ograph-blog --region=us-east1 --format=yaml
gcloud beta run domain-mappings describe \
  --project=ograph-blog --region=us-east1 --domain=app.ograph.blog
```

Confirm runtime service account, secret/env mounts, memory/CPU/concurrency,
timeout, CPU boost, ingress, domain mapping, DNS-only CNAME to
`ghs.googlehosted.com` with CNAME flattening off, and SHORT-SHA image tag
(never `:latest`). Verified live on 2026-12-25 as revision
`ograph-card-generator-00005-wz2` with image `18271b9`; mapping/TLS ready in
56m 11s, the public catalog endpoint returned complete cards only, and the
hardening revisions passed `/health`, CSP/COOP/`Cache-Control` header,
`/api/config`, and catalog smoke checks with zero error-level Cloud Run logs.

2. **Health and GIS sign-in:**
   - `curl -fsS https://app.ograph.blog/health` → `200 {"status":"ok"}`.
   - GIS sign-in succeeds from `https://app.ograph.blog`.

3. **Cookie and proxy-header checks:**
   - Inspect `Set-Cookie` after GIS sign-in on `app.ograph.blog`: confirm
     `Secure`, `HttpOnly`, and **no `Domain=.ograph.blog`** (host-only cookie
     kept off public `ograph.blog`).
   - Check API caching headers, for example
     `curl -sS -D - -o /dev/null https://app.ograph.blog/api/config` or
     `curl -sSI https://app.ograph.blog/api/config` (GET routes return 405 to
     HEAD, but headers are still present): confirm `Cache-Control: no-store`.
     Under DNS-only Option B, Cloudflare is not in the app HTTP path, so no
     `CF-Cache-Status`/Cloudflare cache header is expected; if later orange-cloud
     Option A is used, expect `CF-Cache-Status: DYNAMIC` or `BYPASS`.

4. **Deferred/unverified for this rollout — M6 carry-over live checks (follow-up patch triggers; do not edit `src/` now):**
   - No 20 MiB upload/timeout or GCS `copy()` live results are recorded for this
     rollout. When run, test uploading and republishing a full 20 MiB synthetic
     `%PDF-` payload (plus optional 4-concurrent-upload sizing test) against real
     GCS to confirm whether `DEFAULT_GCS_TIMEOUT_SECONDS = 10.0` in
     `src/ograph/adapters/gcs/client.py` is adequate; if tight, split metadata
     vs. payload timeouts rather than raising the global timeout blindly.
   - When run, exercise `copy()` in `src/ograph/adapters/gcs/client.py` against
     real GCS when destination metadata differs (remember `copied_blob.patch()`
     runs without a precondition).

5. **Warm-cache purge proof (verified live 2026-12-25):**
   - Publish a disposable smoke card in an allowlisted namespace (read-only
     non-touch check for existing content:
     `curl -I https://ograph.blog/maxutilitarian/cards/abstract-scene-2.html`
     → `200`; never modify existing live cards).
   - Run GET header checks on the smoke card HTML and PDF URLs **twice** so the
     second responses confirm `CF-Cache-Status: HIT` (observed HTML/PDF HIT with
     climbing `Age`; edge header `cache-control: private, max-age=60`).
   - Delete the card through the UI and confirm bare card HTML and PDF return
     `404` immediately (`MISS` then `EXPIRED`; no stale `200`/climbing `Age`),
     cache-busted PDF returns `404` (`MISS`) confirming GCS origin deletion,
     and the art URL remains `200`. Disposable test objects
     (`m7-purge-check.html`, `m7-purge-check.pdf`, `m-7-purge-check.png`) were
     cleaned up.

6. **Deferred/unverified for this rollout — manual previewer check:**
   - Not run/recorded for this rollout. When run, use
     `make -C ~/Development/preview-card-previewer run` (never modify/import
     the previewer).
   - Inspect
     `http://127.0.0.1:8080/api/inspect?card=<namespace>/cards/<smoke-slug>&refresh=1`
     (or the browser UI `/?card=...`) and confirm zero `FAIL` and zero `WARN`.

7. **Deferred/unverified for this rollout — disposable account-deletion and
   stale-session check:**
   - Deferred because no disposable allowlisted Google identity is available;
     record as unverified/deferred — never delete a personal namespace.
   - If a disposable identity is later available, only then run: delete in tab
     1 and attempt an unsafe mutation in tab 2; expect `401` with a cleared
     cookie, `POST /api/auth/signout` still returns `204`, and
     `gcloud storage ls gs://ograph.blog/<disposable-namespace>/` is empty,
     marker removed and directory record removed, and subsequent sign-in prompts for a fresh namespace slug.

8. **Smoke-test cleanup:** remove disposable art/cards/staged objects through
   the UI and confirm via read-only `gcloud storage ls`.

## 8. Rollback procedure

```bash
gcloud run services update-traffic ograph-card-generator \
  --project=ograph-blog --region=us-east1 --to-revisions=<prev-revision>=100
```

- Secret-version rollback: redeploy with `--set-secrets` pinned to the prior
  version of `ograph-session-secret` / `ograph-allowlist-json`, or re-enable the
  prior secret version. Keeping `SESSION_SECRET` unchanged preserves active
  sessions across code rollbacks; rotating it invalidates existing sessions.
- Confirm traffic and revision configuration with
  `gcloud run services describe ograph-card-generator --project=ograph-blog --region=us-east1`.
- **Current M7 rollback target:** revision `ograph-card-generator-00004-2zm`
  (image `9d39c25`) is retained in Artifact Registry; current live revision is
  `ograph-card-generator-00005-wz2` (image `18271b9`). Earlier revisions
  `ograph-card-generator-00003-cgf` (image `91d1317`),
  `ograph-card-generator-00002-qjx` (image `3995105`), and
  `ograph-card-generator-00001-mx2` (image `8981177`) are also retained.

## 9. Troubleshooting

- **Sign-in popup/button blocked:** confirm `APP_ORIGIN` exactly matches the
  browser origin and `https://app.ograph.blog` is an authorized GIS JavaScript
  origin; check CSP/COOP headers. If orange-cloud proxied (Option A), disable
  Cloudflare Rocket Loader/Auto Minify/Email Obfuscation/Web Analytics/Zaraz; for
  DNS-only Option B, check the domain mapping and `ghs.googlehosted.com` CNAME.
- **Everything returns 401/403 after deploy:** check `APP_ORIGIN`,
  `SESSION_COOKIE_SECURE`, Cloudflare hostname/path routing, and that `Origin`
  headers pass unchanged through the Option B mapping (or future Worker path).
- **500 storage errors or timeouts:** confirm runtime service account bucket
  access, `STORAGE_BACKEND=gcs`, `GCP_PROJECT_ID`/`GCS_BUCKET`, and remember the
  adapter's 10 s per-GCS-operation timeout for 20 MiB uploads.
- **Purge warnings:** confirm runtime service account has secret-scoped access
  to the purge token secret and `CLOUDFLARE_ZONE_ID` is correct; purge failures
  are non-fatal warnings by design.
- **Deleted object still returns `200` with rising `Age`:** confirm origin
  objects have `Cache-Control: private, max-age=0`, Cache Rule
  `ograph-published-assets` owns the 1-day edge TTL with 404–599 no-cache, and
  `CloudflareHttpPurger` purged the URL; do not revert to `public,
  max-age=60, s-maxage=86400` (lets Google's shared GCS cache serve deleted
  objects).
- **Upload OOM/503:** lower `--concurrency` or increase `--memory` after
  checking Cloud Run metrics; do not increase workers inside one container.
