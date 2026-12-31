# Architecture — ograph.blog Card Manager

Plain-English map of the systems that run `ograph.blog` (public card/art/PDF
storefront) and `app.ograph.blog` (private management back office).

**Live deployment status (verified 2026-12-25):** the service is live on
Cloud Run at revision `ograph-card-generator-00005-wz2` (100% traffic) with
image `us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:18271b9`.
Previous images `...:9d39c25` (`ograph-card-generator-00004-2zm`),
`...:91d1317` (`ograph-card-generator-00003-cgf`), `...:3995105`
(`ograph-card-generator-00002-qjx`), and `...:8981177`
(`ograph-card-generator-00001-mx2`) remain in Artifact Registry for rollback.
Option B app mapping (`app.ograph.blog`), Google-managed TLS (certificate
provisioned in 56m 11s), the Cloudflare DNS-only CNAME, GIS production
origin/sign-in, the public-asset Cache Rule `ograph-published-assets`,
warm-cache delete/purge verification, the public complete-card catalog endpoint,
and the post-`91d1317` hardening releases (catalog cache, fail-closed runtime
backend config, namespace mutation lock/marker re-check, standard-library
logging, and bounded art-list header reads) are complete.
**Deferred/unverified for this rollout:** Section 5 destructive
account-deletion/stale-session live check (no disposable allowlisted Google
identity available), manual external previewer zero `FAIL`/`WARN` check, 20 MiB
upload/GCS timeout watchlist, GCS `copy()` metadata-mismatch watchlist, and
optional 4-concurrent upload sizing check. See `docs/live_checklist.md` and
`DECISIONS.md` M7 outcomes.

## 1. At a Glance (What Lives Where)

| System | Role in this app | Main gotcha |
| --- | --- | --- |
| **GoDaddy** | Domain registrar for `ograph.blog` (registration/billing only). | DNS edits in GoDaddy are ignored because the domain's nameservers are delegated to Cloudflare. Make DNS changes in Cloudflare. |
| **Cloudflare** | Authoritative DNS for the zone; proxied TLS front end + CDN + Cache Rule `ograph-published-assets` for public `https://ograph.blog` content; DNS-only CNAME to `ghs.googlehosted.com` for `https://app.ograph.blog` (routing Option B). | Keep the `ograph.blog` apex on GCS, never Cloud Run. Public caching uses origin GCS metadata `private, max-age=0` and the Cache Rule (Edge TTL 1 day, Browser TTL override 1 minute, 404–599 no-cache, excludes `_staging/` and `_namespace.json`). Do not confuse this public-asset cache layer with app-host routing Option A/B/C. If app traffic is ever orange-cloud proxied (routing Option A), Rocket Loader, Email Address Obfuscation, Auto Minify, Web Analytics, and Zaraz inject scripts/minify HTML that violate the strict CSP. CLI defaults often point at `us-east4` while this service deploys to `us-east1`. |
| **Google Search Console** | Search visibility/ownership checks for the public `ograph.blog` domain only; not in the runtime request path. | DNS TXT verification records must be added in Cloudflare (the authoritative DNS), not GoDaddy. It does not control app routing or TLS. |
| **GCP IAM & Secret Manager** | Project `ograph-blog`; least-privilege runtime service account `ograph-app@ograph-blog.iam.gserviceaccount.com`; secrets `ograph-session-secret`, `ograph-allowlist-json`, and `cloudflare-cache-purge-token`; private namespace-directory bucket (`NAMESPACE_DIRECTORY_BUCKET`). | No project-level roles. Bucket-scoped `roles/storage.objectUser` on `gs://ograph.blog` and on the private namespace-directory bucket; secret-scoped `roles/secretmanager.secretAccessor` on each secret. Bind IAM before `gcloud run deploy --set-secrets`. Create/mount `SESSION_SECRET` and `ALLOWLIST_JSON` with numeric `:1` pins and no trailing newline (`printf '%s'`); keep `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`. The allowlist admits verified identities only; ownership is in the private directory. |
| **Docker & Artifact Registry** | Builds the `linux/amd64` container from `Dockerfile` + pinned `requirements.txt`; pushes SHA-tagged images to `us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:<sha>`. | Never tag app images `:latest`; SHA tags keep deploys and rollbacks unambiguous. Keep an Artifact Registry cleanup policy so old layers do not accumulate. `us-east1` repo, not a CLI default region. |
| **Cloud Run & GIS** | Runs service `ograph-card-generator` in `us-east1` at plain HTTP port `8080` (`uvicorn --proxy-headers --workers 1`), mapped to `https://app.ograph.blog` via Option B; GIS Web Client signs in allowlisted Google users. | Google Front End provides Google-managed TLS and forwards HTTPS metadata; `APP_ORIGIN` must exactly equal `https://app.ograph.blog`. GIS uses the public client ID `<gis-client-id>` and Authorized JavaScript Origin `https://app.ograph.blog`; no Client Secret. Option B domain mapping is a Preview feature with no SLA. |

## 2. Plain-English Glossary

- **Domain registrar (GoDaddy):** the company where `ograph.blog` is registered
  and renewed. Once nameservers are delegated to Cloudflare, registrar DNS
  records are not consulted.
- **Authoritative DNS vs. recursive DNS resolver:** authoritative DNS (Cloudflare
  for this zone) holds the real DNS records and answers queries; a recursive
  resolver (browser/ISP/public resolver) looks up and caches those answers on
  behalf of clients.
- **DNS only ("grey cloud") vs. Proxied ("orange cloud"):** Cloudflare-specific
  DNS record modes. DNS-only returns the origin address directly and Cloudflare
  is out of the HTTP/TLS path; proxied returns Cloudflare anycast IPs, terminates
  TLS, caches, and can inject features/scripts. Option B uses DNS-only for
  `app.ograph.blog`; `ograph.blog` public content uses proxied mode.
- **TLS-terminating reverse proxy ("TLS front end"):** a front end that
  terminates browser HTTPS/TLS and forwards plain HTTP internally. A GCS bucket
  only serves HTTP directly, so Cloudflare provides this HTTPS front end for
  public `https://ograph.blog` content; Google Front End provides it for
  `https://app.ograph.blog`.
- **CDN & cache purge:** a CDN caches responses at edge locations near users;
  cache purge tells the CDN to invalidate cached URLs so readers see fresh or
  deleted content. Cloudflare is the CDN for `ograph.blog`, and
  `CloudflareHttpPurger` calls its purge API after publish/delete operations.
- **Google Front End (GFE) & encrypted internal transport:** Google's front-end
  proxy that terminates Google-managed TLS for Cloud Run domain mappings and
  forwards requests internally to the container, using encrypted transport
  (ALTS) and forwarded headers such as `X-Forwarded-Proto: https`. Cloud Run's
  proxy boundary is why uvicorn runs with `--proxy-headers
  --forwarded-allow-ips=*`.
- **Least-privilege IAM binding:** granting one identity the smallest role at
  the smallest resource scope. Here the runtime account gets bucket-scoped
  Storage access and secret-scoped Secret Manager access, with **no**
  project-level roles.
- **Secret Manager numeric pin (`:1`) vs. `latest`:** a numeric version mounts
  exactly that secret version (used for `SESSION_SECRET` and `ALLOWLIST_JSON` so
  instances do not split versions during rotation and code rollbacks match the
  intended secret); `latest` resolves when instances start (used for
  `cloudflare-cache-purge-token` with `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`
  so new token versions can rotate without redeploy, paired with one bounded
  refresh on `401`/`403`).

## 3. The Two Request Paths

### Path 1 — Public storefront (`https://ograph.blog/...`)

```text
Browser / social crawler
        |
        v
Cloudflare (authoritative DNS + proxied TLS front end + CDN)
        |
        v
gs://ograph.blog  (public anonymous read: allUsers roles/storage.legacyObjectReader)
  ├── <namespace>/cards/<slug>.html
  ├── <namespace>/content/<slug>.pdf
  └── <namespace>/card_art/<file>
```

Published card HTML bundles its own metadata, `og:image` artifact URL, and
paired PDF link. That lets the external `preview-card-previewer` validate a
published card from a single card URL and makes social crawlers read all three
public GCS objects through Cloudflare without touching the private back office.
Cloudflare terminates HTTPS for the apex; GCS itself has no HTTPS front end.

Public-asset edge caching is handled by Cloudflare Cache Rule
`ograph-published-assets` (order First) for `ograph.blog` paths
`cards/*.html`, `content/*.pdf`, and `card_art/*`, excluding `_staging/` and
`_namespace.json`: Eligible for cache, Edge TTL ignores origin cache-control
and uses 1 day, status codes 404–599 are not cached, and Browser TTL overrides
origin to 1 minute. GCS objects are written with `private, max-age=0` so
Google's shared object cache cannot retain deleted objects after
`CloudflareHttpPurger` invalidates Cloudflare. Cached edge responses show
`cache-control: private, max-age=60` from the Browser TTL override.

### Path 2 — Private back office (`https://app.ograph.blog/...`, active Option B)

```text
Browser
        |
        v
Cloudflare (DNS only: CNAME app.ograph.blog -> ghs.googlehosted.com; steps out of HTTP/TLS)
        |
        v
Google Front End (Google-managed TLS cert, Cloud Run domain mapping, ALTS + forwarded headers)
        |
        v
Cloud Run service ograph-card-generator (us-east1)
  container: python 3.13 + uvicorn --host 0.0.0.0 --port 8080 --proxy-headers --workers 1
        |
        +--> Google Cloud Storage gs://ograph.blog (runtime SA bucket-scoped objectUser)
        |
        +--> Cloudflare Purge API via CloudflareHttpPurger
             (token lazily read from Secret Manager secret cloudflare-cache-purge-token)
```

The container listens on plain HTTP `8080`; GFE terminates TLS and forwards
HTTPS metadata, which uvicorn trusts through the Cloud Run proxy boundary. The
user signs in with GIS at `https://app.ograph.blog`; browser API requests carry
the signed `HttpOnly` session cookie and CSRF header. The session cookie holds
the verified principal (`email`, `sub`, CSRF) but no namespace slug; requests
resolve the principal's single namespace from the private directory bucket.
First sign-in for an admitted principal with no namespace requires choosing a
unique slug in the UI before a session is issued. Cloud Run `--ingress=all`
keeps the default `*.run.app` URL reachable, but GIS + `APP_ORIGIN` block browser
sign-in from `run.app`; unauthenticated `/health` and static assets remain
exposed there.

The app also exposes an unauthenticated read-only public catalog at
`GET https://app.ograph.blog/api/public/cards`, used by the external previewer
to discover namespaces and complete cards. It derives results from the bucket
listing (no manifest/pointer object), returning only valid strict
namespace/card slugs with paired HTML + PDF (`Live`), excluding incomplete
cards, dangling PDFs, `_staging/`, `_namespace.json`, markers, nested keys,
card art, and legacy non-conforming stems; no emails/allowlist data are exposed.
The endpoint uses a 30-second in-process catalog cache; loader failures are
never cached.

**Option B ("Preview") constraints:** Cloud Run domain mapping is a Preview
feature with **no formal SLA**, potential extra latency, older TLS 1.0/1.1 not
disabled server-side, and initial Google-managed certificate provisioning that
can take roughly 15 minutes up to 24 hours. The exit ramp is clean: move later
to **Option A** (Cloudflare Worker proxy to `*.run.app`, with orange-cloud
script-injection features disabled) or **Option C** (GCP Global External HTTPS
Load Balancer + Serverless NEG, if direct `run.app` bypass must be closed).

## 4. Least-Privilege IAM & Secret Manager Hygiene

Runtime service account: `ograph-app@ograph-blog.iam.gserviceaccount.com`.
Project: `ograph-blog`.

| Scope | Binding | Notes |
| --- | --- | --- |
| Project `ograph-blog` | **None** | No project-level Storage or Secret Manager roles. |
| Bucket `gs://ograph.blog` | `roles/storage.objectUser` (bucket-scoped) | App object read/write/delete only in this bucket. Public read is separate `allUsers` → `roles/storage.legacyObjectReader`. |
| Private namespace-directory bucket | `roles/storage.objectUser` (bucket-scoped) | Stores only `namespaces/directory.json` (owner `sub` and slug; no PII in the public bucket). |
| Secret `ograph-session-secret` | `roles/secretmanager.secretAccessor` (secret-scoped) | Mounted as `SESSION_SECRET`, pinned `:1`, created/rotated with `printf '%s'` (no trailing newline; >=32 CSPRNG chars). |
| Secret `ograph-allowlist-json` | `roles/secretmanager.secretAccessor` (secret-scoped) | Mounted as `ALLOWLIST_JSON`, pinned `:1`, created/rotated with `printf '%s'` (no trailing newline). Placeholder allowlist values only (`<email>`, `<allowlist-slug>`). |
| Secret `cloudflare-cache-purge-token` | `roles/secretmanager.secretAccessor` (secret-scoped) | `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`; supports M6 single bounded refresh on `401`/`403` and zero-redeploy rotation. |

Grant secret-scoped access **before** running `gcloud run deploy --set-secrets`:
Cloud Run validates secret access at deploy time. Numeric pins for
`SESSION_SECRET` and `ALLOWLIST_JSON` prevent split-brain instances during
secret rotation and keep code rollbacks paired with the matching secret
version. The purge token stays on `latest` because its in-process client can
refresh once on `401`/`403` without a redeploy. Secret values, the public
`GOOGLE_CLIENT_ID` (`<gis-client-id>`), `CLOUDFLARE_ZONE_ID`
(`<cloudflare-zone-id>`), and personal allowlist emails/slugs stay placeholders
in docs. These bindings were verified live during M7 deployment on 2026-12-25 (secret
names `ograph-session-secret` `:1`, `ograph-allowlist-json` `:1`, and
`cloudflare-cache-purge-token` `latest`; no project-level roles).

## 5. Container, Artifact Registry & Sizing

- **Image build:** single-stage Python `3.13.5-slim-bookworm` container from
  `Dockerfile`, pinned by digest, runtime files root-owned, app runs as
  non-root UID/GID `10001:10001`, `HOME=/tmp`, deps from pinned
  `requirements.txt`. `cloudbuild.googleapis.com` is disabled on `ograph-blog`;
  current deployments build locally with `docker build --platform linux/amd64`
  and `docker push` to Artifact Registry using
  `gcloud auth configure-docker us-east1-docker.pkg.dev`. Cloud Build is
  optional future CI infrastructure.
- **Architecture & tag:** build for `linux/amd64`; tag with the short commit SHA
  (current live image `18271b9`; rollback images `9d39c25`, `91d1317`,
  `3995105`, and `8981177`), **never `:latest`**, then push to
  `us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:<sha>`.
  Live service revision is `ograph-card-generator-00005-wz2`.
- **Cloud Run settings:** `--memory=1GiB --cpu=2 --concurrency=4
  --min-instances=0 --max-instances=2 --cpu-boost --timeout=120
  --allow-unauthenticated --ingress=all`, with `--workers 1` inside the
  container.
- **Why workers 1 + concurrency 4:** baseline Python 3.13 + FastAPI + GCS/Secret
  Manager clients use roughly 120–180 MiB. Each concurrent 20 MiB PDF upload can
  add roughly 45–60 MiB (Starlette memory-backed `/tmp` spool past its 1 MiB
  threshold, `_read_bounded_pdf` materialized bytes, and GCS upload buffers).
  Concurrency 4 keeps peak roughly 330–420 MiB, comfortably inside `1GiB`,
  whereas default concurrency 80 risks OOM. Cloud Run's ~32 MiB HTTP/1 request
  limit sits above the 20 MiB PDF cap. A single uvicorn worker avoids
  multiplying those upload buffers across processes.
- **Namespace mutation lock:** mutating routes serialize per namespace through a
  180-second lease at reserved root `_locks/<user>.lock` (generation-preconditioned
  writes; `409 namespace_busy` on live contention). `_locks/` is outside
  `<user>/`, ignored by listings/catalog, and never deleted by account teardown.
- **Published-asset caching:** Cloudflare Cache Rule `ograph-published-assets`
  owns the 1-day Edge TTL / 1-minute Browser TTL and no-cache TTL for 404–599;
  GCS objects use `private, max-age=0`; `CloudflareHttpPurger` is the single
  purge authority. `NAMESPACE_MARKER_CACHE_CONTROL` remains `public, max-age=60`.
- **Logging boundary:** adapters use standard-library logging via
  `src/ograph/adapters/logging.py` under the `ograph.*` logger namespace. Log
  lines carry operation names and exception class names only (never secret
  values, tokens, signed URLs, or raw payloads); handlers/formatting remain owned
  by the process runtime.
- **Timeout note:** `--timeout=120` is initial; `--timeout=300` is an acceptable
  alternative. Only if app traffic is later orange-cloud proxied (Option A)
  does Cloudflare's ~100 s proxy timeout apply to app requests; a slow upload
  could then return `524` while Cloud Run continues in the background. Under
  DNS-only Option B, Cloudflare is not in the app HTTP path. Request-based CPU
  throttling is safe because staging/purge/delete run synchronously within the
  request lifecycle.

## 6. "When You Change X, Update Y" Maintenance Matrix

| Change | Update | Ripple / verification |
| --- | --- | --- |
| Rotate `cloudflare-cache-purge-token` | Add a new Secret Manager version via `printf '%s'`/no trailing newline; keep `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION=latest`. | No Cloud Run redeploy needed; new instances pick up `latest` and the M6 `CloudflareHttpPurger` does one bounded refresh on `401`/`403`. Re-test card delete/publish purge with no warning. |
| Add/remove allowlisted Google account | Update `ALLOWLIST_JSON` in `ograph-allowlist-json` secret (`printf '%s'`, no trailing newline) as admission-only `{email}`/`{sub}` entries, create a new secret version, and pin the next numeric version (`:2`, etc.) in Cloud Run. New accounts choose a unique namespace at first sign-in; legacy `namespace_slug` entries are migration hints only. If the GIS OAuth app is in Testing mode, add/remove the account under OAuth Test users. | Redeploy/revision with updated numeric secret pin (or `gcloud run services update`), then verify sign-in allowed/denied behavior and namespace onboarding. Use placeholders (`<email>`) in docs; never commit real allowlist contents. |
| Rotate `SESSION_SECRET` | Add a new version to `ograph-session-secret` (`printf '%s'`, no newline, >=32 CSPRNG chars) and update the numeric pin in Cloud Run from `:1` to `:2`. | All existing sessions are invalidated immediately; users must sign in again. Keep the old version/pin if you need active sessions preserved across code rollback. |
| Ship a code change | Commit, build/push a new `linux/amd64` SHA tag to `us-east1-docker.pkg.dev/ograph-blog/ograph/ograph-card-generator:<sha>`; update Cloud Run `--image`. | Never use `:latest` app tags. Keep numeric secret pins; verify `/health`, GIS sign-in, headers, and the applicable smoke/carry-over checks. |
| Roll back a bad revision | Shift traffic: `gcloud run services update-traffic ograph-card-generator --project=ograph-blog --region=us-east1 --to-revisions=<prev-revision>=100`. | Confirm revision/image and secret pins; keep `SESSION_SECRET` unchanged to preserve active sessions (rotating it invalidates them); if rollback needs an older secret version, pin/re-enable that version. |
| Change public-asset caching (Cloudflare Cache Rule or `TARGET_CACHE_CONTROL`) | Update Cache Rule `ograph-published-assets` and/or `src/ograph/domain/cards.py`; rebuild/redeploy if code changes. | Keep origin metadata `private, max-age=0`; re-run warm-cache delete/purge test (HTML/PDF HIT → immediate 404, no stale Age; art remains 200) and update `docs/contracts/cloudflare.md` + `docs/contracts/gcs.md`. |
| Move off Option B later | Option A: Cloudflare Worker proxy to `*.run.app`; disable Rocket Loader/Email Obfuscation/Auto Minify/Web Analytics/Zaraz and verify 20 MiB streaming/headers. Option C: Global External HTTPS LB + Serverless NEG. | Update Cloudflare routing/TLS, DNS records, GIS authorized origin if hostname changes, Cloud Run ingress/LB config, and `docs/deploy.md`/`docs/live_checklist.md`; re-verify cookies, caching, and warm-cache purge. |

## 7. Related Documents

- **`docs/deploy.md`:** procedural runbook for local image build, Artifact
  Registry push, Secret Manager/IAM setup, Option B domain mapping, Cloud Run
  deployment, troubleshooting, and rollback; commands use the explicit
  non-secret identifiers and placeholders.
- **`docs/live_checklist.md`:** manual post-deploy verification checkboxes and
  sign-off record; Section 5's destructive disposable account-deletion test,
  the external previewer check, and the 20 MiB/copy watchlist checks are
  explicitly deferred/unverified for this rollout.
- **`DECISIONS.md`:** durable architectural decisions and verified infrastructure
  outcomes only; update after live verification (never store secrets or real
  identifiers that belong as placeholders in docs).
