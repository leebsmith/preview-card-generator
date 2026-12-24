# Deployment Runbook — Cloud Run + Cloudflare

Placeholder-only runbook for building, deploying, and manually verifying the
ograph.blog card manager on Google Cloud Run. Never put real project IDs, zone
IDs, tokens, emails, or session secrets in committed files. Replace every
`<placeholder>` locally when running commands; do not commit filled-in copies.

## 1. Topology and Cloudflare routing

- Public cards, card art, and linked PDFs stay at `https://ograph.blog`.
  Keep the apex `ograph.blog` pointed at the GCS bucket through Cloudflare; do
  **not** point the apex at Cloud Run.
- Serve the app UI/API from `https://app.ograph.blog` on Cloud Run. Set
  `PUBLIC_BASE_URL=https://ograph.blog` and `APP_ORIGIN=https://app.ograph.blog`.
- The production GIS OAuth Web Client must have `https://app.ograph.blog` added
  manually under Authorized JavaScript Origins alongside the existing local dev
  origin (`http://localhost:8000`). No Client Secret is used.

### Cloudflare routing options (no external load balancer)

**Option A (recommended for Cloudflare orange-cloud proxy without LB cost):
Cloudflare Worker proxy to the Cloud Run `*.run.app` URL.**

1. Deploy Cloud Run and note its URL, `https://<run-app-url>`.
2. Add a Cloudflare Worker route for `app.ograph.blog/*` with a minimal proxy
   that streams the request to the Cloud Run origin:

```js
const ORIGIN = "https://<run-app-url>";

export default {
  async fetch(request) {
    const incoming = new URL(request.url);
    const target = new URL(incoming.pathname + incoming.search, ORIGIN);
    return fetch(new Request(target, request));
  },
};
```

3. Verify with a real sign-in and a 20 MiB multipart `POST /api/staging` upload
   that the Worker streams the body without buffering failures and that
   `Origin`, `Cookie`, `Set-Cookie`, `X-CSRF-Token`, `Content-Type` (including
   the multipart boundary), and response headers pass through verbatim. Test
   staging upload/delete, create card, and sign-out from the browser.
4. Cloudflare Workers have a request-body limit (100 MB on standard plans), well
   above the app's 20 MiB PDF cap; confirm no Worker CPU/buffering error occurs
   during the concurrent upload check.

**Option B (simplest, no Cloudflare proxy for the app host): Cloud Run domain
mapping + Cloudflare DNS-only.**

- Requires a domain-mapping-supported region such as `us-central1` or
  `us-east1`.
- Run:

```bash
gcloud beta run domain-mappings create \
  --project=<project> --region=<region> \
  --service=ograph-card-generator --domain=app.ograph.blog
```

- Create the DNS records Cloud Run reports in Cloudflare with proxy set to
  **DNS only (grey cloud)**. The app host is then served directly by Cloud Run
  with Google-managed TLS, while `ograph.blog` content remains Cloudflare-fronted.

**Option C (paid, if direct `run.app` bypass must be closed): Global HTTPS Load
Balancer + serverless NEG.**

- Put Cloud Run behind a serverless network endpoint group and global external
  HTTPS load balancer, then proxy `app.ograph.blog` through Cloudflare to the
  load balancer. This is the standard way to restrict direct `run.app` access
  but adds load-balancer cost and configuration; document it separately if
  adopted.

### Required Cloudflare proxy feature disables (`app.ograph.blog` orange-cloud)

Disable these explicitly for `app.ograph.blog`:

- **Rocket Loader**, **Email Address Obfuscation**, **Auto Minify**
  (JS/HTML/CSS), **Cloudflare Web Analytics**, and **Zaraz**. These inject
  scripts or minify HTML that break the app's strict `@alpinejs/csp` CSP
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
- Rewriting the `Host` header to `*.run.app` with Cloudflare Origin Rules
  generally requires an Enterprise plan and typically fails on Free/Pro plans;
  use the Worker or DNS-only mapping instead.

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

Recommended region: `us-central1` or `us-east1` (the GCS bucket remains
multi-region `US`); service name: `ograph-card-generator`.

Prerequisites (manual, outside this repo): enable `run.googleapis.com`,
`artifactregistry.googleapis.com`, and `cloudbuild.googleapis.com`; create an
Artifact Registry Docker repository if needed; ensure your deploying identity
can build/push and deploy.

```bash
gcloud artifacts repositories create <artifact-repo> \
  --project=<project> --location=<region> --repository-format=docker
# Skip creation if the repository already exists.

SHA="$(git --no-pager rev-parse --short HEAD)"
IMAGE="<region>-docker.pkg.dev/<project>/<artifact-repo>/ograph-card-generator:${SHA}"
gcloud builds submit --project=<project> --tag="${IMAGE}" .
```

- **Never use `:latest` for application image tags.** Always tag by short commit
  SHA and/or release tag (for example `m7-complete`) so `gcloud run services
  describe` and rollbacks stay unambiguous.
- Configure an Artifact Registry cleanup policy so old layers/images do not
  accumulate (for example retain the most recent N versions or delete untagged/
  old versions via `gcloud artifacts repositories set-cleanup-policies`).

## 5. Least-privilege IAM and Secret Manager hygiene

Reuse the existing M0 runtime service account
`ograph-app@<project>.iam.gserviceaccount.com` with only:

- Bucket-scoped `roles/storage.objectUser` on `gs://ograph.blog` (no
  project-level Storage roles).
- Secret-scoped `roles/secretmanager.secretAccessor` on
  `cloudflare-cache-purge-token` and any new production secrets below.

Store **both** `SESSION_SECRET` (CSPRNG, >=32 chars) and `ALLOWLIST_JSON` in
Secret Manager. Keep `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`; this pairs
with M6's single bounded refresh on `401`/`403` for zero-redeploy rotation.

**Trailing-newline warning:** create/add `SESSION_SECRET` and `ALLOWLIST_JSON`
using `printf '%s'` (not `echo`). Cloud Run `--set-secrets` injects raw secret
bytes into env vars without stripping a trailing `\n` (unlike
`GoogleSecretManagerAccessor`, which strips CR/LF for the purge token).

```bash
# SESSION_SECRET: no trailing newline; do not echo or commit the value.
printf '%s' "$(openssl rand -base64 48 | tr -d '\n')" | gcloud secrets create <session-secret> \
  --project=<project> --replication-policy=automatic --data-file=-

# ALLOWLIST_JSON: keep the local source outside the repo and remove it after upload.
printf '%s' "$(cat <allowlist-json-file>)" | gcloud secrets create <allowlist-secret> \
  --project=<project> --replication-policy=automatic --data-file=-

# Future rotations use the same printf '%s' pattern with:
#   gcloud secrets versions add <secret> --project=<project> --data-file=-
```

**IAM binding order:** grant secret-scoped access on newly created secrets
**before** running `gcloud run deploy --set-secrets` (Cloud Run validates secret
access at deploy time):

```bash
for secret in <session-secret> <allowlist-secret>; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --project=<project> \
    --member=serviceAccount:ograph-app@<project>.iam.gserviceaccount.com \
    --role=roles/secretmanager.secretAccessor
done
```

Never pass the purge token value in env vars or committed files; reference the
existing `cloudflare-cache-purge-token` secret by name.

## 6. Cloud Run service configuration and sizing

Recommended initial sizing:

```bash
gcloud run deploy ograph-card-generator \
  --project=<project> \
  --region=<region> \
  --platform=managed \
  --execution-environment=gen2 \
  --image="<region>-docker.pkg.dev/<project>/<artifact-repo>/ograph-card-generator:${SHA}" \
  --service-account=ograph-app@<project>.iam.gserviceaccount.com \
  --allow-unauthenticated \
  --ingress=all \
  --memory=1GiB --cpu=2 --concurrency=4 \
  --min-instances=0 --max-instances=2 \
  --cpu-boost --timeout=120 \
  --set-env-vars=PUBLIC_BASE_URL=https://ograph.blog,APP_ORIGIN=https://app.ograph.blog,GOOGLE_CLIENT_ID=<gis-client-id>,STORAGE_BACKEND=gcs,PURGE_BACKEND=cloudflare,GCP_PROJECT_ID=<project>,GCS_BUCKET=ograph.blog,CLOUDFLARE_ZONE_ID=<zone>,CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token,CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest,SESSION_TTL_SECONDS=28800,SESSION_COOKIE_SECURE=true \
  --set-secrets=SESSION_SECRET=<session-secret>:1,ALLOWLIST_JSON=<allowlist-secret>:1
```

- Mounted secret versions for `SESSION_SECRET` and `ALLOWLIST_JSON` should be
  numeric pins (for example `:1`), not `:latest`. Cloud Run resolves `:latest`
  when starting instances, so numeric pins avoid split-brain instances during
  secret rotation and keep code rollbacks paired with the matching secret
  version. Keep `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest` unchanged;
  `CloudflareHttpPurger` performs a single bounded refresh on `401`/`403` for
  zero-redeploy purge-token rotation.
- `--allow-unauthenticated --ingress=all` is required because Cloud Run is the
  public app origin; application auth remains GIS + signed session cookie.
- `--timeout=120` is the initial setting; `--timeout=300` is an acceptable
  alternative. Note Cloudflare's ~100 s proxy timeout can return `524` to the
  browser while Cloud Run continues writing in the background.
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
  `GCP_PROJECT_ID=<project>`, `GCS_BUCKET=ograph.blog`,
  `CLOUDFLARE_ZONE_ID=<zone>`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET=cloudflare-cache-purge-token`,
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`,
  `SESSION_TTL_SECONDS=28800`, `SESSION_COOKIE_SECURE=true`.
- Required secret mounts: `SESSION_SECRET` and `ALLOWLIST_JSON`.

## 7. Live verification and M6 carry-over watchlist

Record live results manually; do not run automated tests against real cloud
services.

1. **Service config check:**

```bash
gcloud run services describe ograph-card-generator \
  --project=<project> --region=<region> --format=yaml
```

Confirm runtime service account, secret/env mounts, memory/CPU/concurrency,
timeout, CPU boost, ingress, and SHORT-SHA image tag (never `:latest`).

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
     HEAD, but headers are still present): confirm `Cache-Control: no-store` and
     `CF-Cache-Status: DYNAMIC` or `BYPASS` (no upstream caching).

4. **M6 carry-over live checks (flag as follow-up patch triggers; do not edit `src/` now):**
   - Test uploading and republishing a full 20 MiB synthetic `%PDF-` payload
     (plus optional 4-concurrent-upload sizing test) against real GCS to confirm
     whether `DEFAULT_GCS_TIMEOUT_SECONDS = 10.0` in
     `src/ograph/adapters/gcs/client.py` is adequate; if tight, split metadata
     vs. payload timeouts rather than raising the global timeout blindly.
   - Exercise `copy()` in `src/ograph/adapters/gcs/client.py` against real GCS
     when destination metadata differs (remember `copied_blob.patch()` runs
     without a precondition).

5. **Warm-cache purge proof:**
   - Publish a disposable smoke card in an allowlisted namespace (read-only
     non-touch check for existing content:
     `curl -I https://ograph.blog/maxutilitarian/cards/abstract-scene-2.html`
     → `200`; never modify existing live cards).
   - Run `curl -I` on the smoke card's PDF URL **twice** so the second response
     confirms `CF-Cache-Status: HIT`.
   - Then delete the card through the UI and confirm `404` on card HTML and PDF
     (proving purge invalidated a warm cache, not an uncached miss) while the
     art URL remains `200`.

6. **Manual previewer check:**
   - Run `make -C ~/Development/preview-card-previewer run` (never modify/import
     the previewer).
   - Inspect
     `http://127.0.0.1:8080/api/inspect?card=<user>/cards/<card>&refresh=1`
     and confirm zero `FAIL` and zero `WARN`.

7. **Conditional disposable account-deletion and stale-session check:**
   - Only run if a disposable allowlisted Google identity/namespace exists;
     otherwise record as unverified/deferred — never delete a personal
     namespace.
   - Delete in tab 1, then attempt an unsafe mutation in tab 2: expect `401`
     with a cleared cookie. `POST /api/auth/signout` still returns `204`.
   - Confirm `gcloud storage ls gs://ograph.blog/<disposable-namespace>/` is
     empty, marker removed, and subsequent sign-in recreates a fresh namespace.

8. **Smoke-test cleanup:** remove disposable art/cards/staged objects through
   the UI and confirm via read-only `gcloud storage ls`.

## 8. Rollback procedure

```bash
gcloud run services update-traffic ograph-card-generator \
  --region=<region> --to-revisions=<prev-revision>=100
```

- Secret-version rollback: redeploy with `--set-secrets` pinned to the prior
  version, or re-enable the prior secret version. Keeping `SESSION_SECRET`
  unchanged preserves active sessions across code rollbacks; rotating it
  invalidates existing sessions.
- Confirm traffic and revision configuration with
  `gcloud run services describe ograph-card-generator --project=<project> --region=<region>`.

## 9. Troubleshooting

- **Sign-in popup/button blocked:** confirm `APP_ORIGIN` exactly matches the
  browser origin and `https://app.ograph.blog` is an authorized GIS JavaScript
  origin; check CSP/COOP headers and ensure Cloudflare Rocket Loader/Auto Minify/
  Email Obfuscation are disabled.
- **Everything returns 401/403 after deploy:** check `APP_ORIGIN`,
  `SESSION_COOKIE_SECURE`, Cloudflare hostname/path routing, and that `Origin`
  headers pass unchanged through the Worker/mapping.
- **500 storage errors or timeouts:** confirm runtime service account bucket
  access, `STORAGE_BACKEND=gcs`, `GCP_PROJECT_ID`/`GCS_BUCKET`, and remember the
  adapter's 10 s per-GCS-operation timeout for 20 MiB uploads.
- **Purge warnings:** confirm runtime service account has secret-scoped access
  to the purge token secret and `CLOUDFLARE_ZONE_ID` is correct; purge failures
  are non-fatal warnings by design.
- **Upload OOM/503:** lower `--concurrency` or increase `--memory` after
  checking Cloud Run metrics; do not increase workers inside one container.
