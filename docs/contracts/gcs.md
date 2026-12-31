# GCS Contract — Object Storage Adapter

Read-only reference for the `ograph.blog` Google Cloud Storage boundary. This
contract records verified Milestone 0 bucket/IAM behavior and the Milestone 6
real adapter protocol, failure mapping, and account-teardown invariants.

## Owning adapter

- `src/ograph/adapters/gcs/` is the storage adapter package split in M6:
  - `protocol.py` — `ObjectStorage` protocol, `ObjectInfo`, and storage error
    classes (`StorageError`, `StorageNotFound`, `StoragePreconditionFailed`).
  - `memory.py` — `InMemoryObjectStorage`, failure rules, and add/remove hooks
    for offline tests.
  - `execution.py` — publish, cleanup, and account-deletion executors, conflict
    mapping, and non-fatal purge warnings.
  - `client.py` — `GoogleCloudStorage`, the real adapter backed by the pinned
    `google-cloud-storage` SDK using Application Default Credentials.
  - `__init__.py` — preserves the public import surface for existing callers.
- `GoogleCloudStorage.from_settings(project_id, bucket_name)` is wired only
  when `STORAGE_BACKEND=gcs`; the default `create_app()` remains strictly
  offline with `InMemoryObjectStorage` and no purge callback.

## Verified Milestone 0 bucket and IAM facts

- The configured bucket is multi-region US, has uniform bucket-level access
  enabled, object versioning off, and soft delete disabled
  (`retentionDurationSeconds: 0`).
- Public read is granted to `allUsers` through
  `roles/storage.legacyObjectReader` (not `roles/storage.objectViewer`).
  Anonymous listing returns `401`, anonymous write returns `403`, and direct
  public object reads return `200` on both origin and Cloudflare.
- The runtime service account has no project-level Storage roles and only
  bucket-scoped `roles/storage.objectUser` on the configured bucket. A negative
  test against another bucket returned `403` on `storage.objects.list`.
- At M0, runtime Secret Manager access was secret-scoped to the Cloudflare purge
  token only; Milestone 7 added secret-scoped `roles/secretmanager.secretAccessor`
  bindings for `ograph-session-secret` and `ograph-allowlist-json` (see
  `DECISIONS.md` M7 outcomes). No raw Cloudflare purge token or Google client
  secret is stored in `.env`.
- Pre-existing namespaces may contain zero-byte folder-marker objects ending in
  `/`; all card, art, staging, and dangling-PDF listings ignore keys ending in
  `/`.
- Legacy namespace state such as an incomplete card without a paired PDF is
  preserved unless the user explicitly deletes it; onboarding and
  reconciliation never modify legacy objects.
- A legacy email-named prefix was removed during M0; raw email addresses never
  appear in GCS paths.

## Configuration and startup checks

- `STORAGE_BACKEND=memory|gcs` defaults to `memory`.
- `PURGE_BACKEND=none|cloudflare` defaults to `none`.
- `GCP_PROJECT_ID` is required when either real backend is selected;
  `GCS_BUCKET` is required when `STORAGE_BACKEND=gcs`.
- `NAMESPACE_DIRECTORY_BUCKET` is required when `STORAGE_BACKEND=gcs` and must
  differ from `GCS_BUCKET`: the public content bucket is anonymously readable,
  so the private namespace ownership directory (`namespaces/directory.json`)
  must live in a separate private bucket.
- `CLOUDFLARE_ZONE_ID` and `CLOUDFLARE_PURGE_TOKEN_SECRET` are required when
  `PURGE_BACKEND=cloudflare`;
  `CLOUDFLARE_PURGE_TOKEN_SECRET_VERSION` defaults to `latest`.
- Configuration fails closed at settings/app creation only when a real backend
  is selected and its required values are missing. Tests and default local runs
  select neither real backend.

## Protocol mapping

`GoogleCloudStorage` implements `ObjectStorage` with explicit request timeouts
(default 10 seconds for metadata operations and 60 seconds for payload
transfers; `timeout_seconds` can override both):

| Operation | SDK call | Contract |
| --- | --- | --- |
| `head(key)` | `bucket.get_blob(key, timeout=...)` | Returns `ObjectInfo` or `None`; `404` maps to `None`. |
| `read(key)` | `get_blob` + `blob.download_as_bytes(if_generation_match=blob.generation, timeout=...)` | Returns exact bytes and metadata; generation-guarded so a changed object maps to `StoragePreconditionFailed`; absent maps to `StorageNotFound`. |
| `read_prefix(key, max_bytes)` | `get_blob` + `blob.download_as_bytes(start=0, end=max_bytes - 1, if_generation_match=blob.generation, timeout=...)` | Returns at most `max_bytes` leading bytes plus metadata using a generation-guarded GCS range read; used for art header sniffing without full-object downloads (`max_bytes` must be positive; absent maps to `StorageNotFound`). |
| `write(...)` | `bucket.blob(key)` + `upload_from_string(..., content_type=..., if_generation_match=..., timeout=...)` | Sets exact `Content-Type` and `Cache-Control` metadata and forwards create-only/generation preconditions. |
| `copy(...)` | `bucket.copy_blob(..., new_name=..., if_source_generation_match=..., if_generation_match=..., timeout=...)` | Forwards both source and destination generation preconditions and verifies destination metadata matches the requested `Content-Type`/`Cache-Control` (patching with `if_generation_match` if the SDK copy metadata differs). |
| `delete(key, if_generation_match=...)` | `blob.delete(if_generation_match=..., timeout=...)` | Deletes only when the generation matches. |
| `list(prefix)` | `bucket.list_blobs(prefix=..., timeout=...)` | Consumes every page, keeps only keys starting with the exact supplied prefix, and returns sorted metadata. |

Generation and size values are converted safely to integers (`None` or
malformed values become `0`; sizes never become `None`). Account teardown always
lists `f"{namespace_slug}/"` so `alice/` never matches `alice-2/...`; the client
also filters returned SDK blobs by the exact prefix as a defensive guard.

Error mapping and sanitization:

- GCS `404` maps to `StorageNotFound`.
- GCS `412` / precondition failures map to `StoragePreconditionFailed`.
- Other SDK/transport errors map to a generic sanitized `StorageError` message
  (operation name only); credentials, signed URLs, tokens, and raw payloads are
  never included in error strings or warning logs (logs record operation and
  exception class only).

## Cache-control and shared-cache behavior

- Published card HTML, paired content PDFs, `card_art/` uploads, and staged PDFs
  are written with `TARGET_CACHE_CONTROL = "private, max-age=0"`.
- Cloudflare Cache Rule `ograph-published-assets` (see
  `docs/contracts/cloudflare.md`) owns the 1-day edge TTL and 1-minute browser
  TTL for public `ograph.blog` assets; `CloudflareHttpPurger` remains the single
  purge authority.
- This origin policy prevents Google's shared GCS object cache from serving
  deleted objects with climbing `Age` after Cloudflare purge (observed during
  M7 with the previous `public, max-age=60, s-maxage=86400` metadata).
- `NAMESPACE_MARKER_CACHE_CONTROL` remains `public, max-age=60` for the internal
  `_namespace.json` marker, which is excluded from the public Cache Rule.

## Private namespace directory

- `NAMESPACE_DIRECTORY_BUCKET` stores `namespaces/directory.json` with
  `Cache-Control: no-store`. The payload maps each slug to `{owner_sub,
  created_at}` and is the single source of truth for ownership and the
  one-namespace-per-principal invariant.
- Reads/writes use optimistic generation preconditions; conflicts retry a
  bounded read-check-write loop, and malformed payloads fail closed as safe
  storage errors.
- Account deletion removes the directory record after public content teardown
  succeeds and before the session cookie is cleared; a directory failure keeps
  the session for retry.
- The public content bucket remains untouched for auth data: no owner subs,
  emails, or allowlist records may be written under `ograph.blog`.

## Failure behavior and invariants

- Publish/cleanup/account operations use optimistic generation preconditions
  and never create partial card bundles; readers see prior state, new state,
  or absence.
- Cleanup delete precondition failures map to specific conflict codes:
  staged PDFs → `staged_pdf_changed`, paired card PDFs and dangling PDFs →
  `pdf_changed`, card HTML → `card_changed`.
- Publish/delete/cleanup/account purge failures never roll back committed
  storage state; they surface as non-fatal `warnings: ["cache_purge_failed"]`.
- Account deletion (`execute_account_deletion_plan`) deletes every owned key
  under the trailing-slash prefix (cards, content, art, staging, folder
  markers, legacy/nested owned keys), then performs a second full prefix
  listing before deleting `_namespace.json` last. If any unexpected object
  appears concurrently, deletion aborts with `account_deletion_failed`,
  leaving `_namespace.json` and the session intact for idempotent retry.
- Missing delete targets are tolerated on retry. Purge URLs are derived with
  percent-encoding for legacy direct-child card/content/art/staging keys and
  skip `_namespace.json` and `/`-suffixed folder markers.
- On successful account teardown the API clears `ograph_session` with matching
  `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` attributes. Partial storage
  failures keep the session and marker so retry finishes cleanup.

## Namespace mutation lock

- Mutating namespace routes acquire a short-lived lease at reserved root key
  `_locks/<user>.lock` using create-only/generation-preconditioned writes.
- `_locks/` is outside `<user>/`, ignored by card/art/staging/catalog listings,
  and untouched by account teardown's `<user>/` prefix.
- Live lock contention maps to HTTP `409 namespace_busy`; expired leases
  (TTL 180s, longer than the Cloud Run 120s timeout) may be taken over; release
  is a best-effort generation-matched delete. `_namespace.json` remains the
  marker deleted last by account teardown.

## Stateless session note

Sessions are fixed-TTL signed cookies, so other devices' cookies remain valid
until their TTL expires after account deletion (accepted for v1). To prevent a
stale cookie from silently creating markerless orphan objects, unsafe
(`POST`) protected routes other than idempotent account teardown verify the
namespace marker after acquiring the per-namespace mutation lock and before
mutating storage; if the marker is gone, the route returns `401
unauthenticated` and clears the stale cookie. Account teardown itself remains
idempotent when the marker is already absent (it lists and removes any
remaining owned objects and clears the cookie). Signing in again
is prompted for a fresh namespace slug and non-destructively scaffolds that
empty namespace. Safe reads/`GET
/api/session` may continue to report the signed-in session until TTL expiry or
re-sign-in, but cannot write markerless objects.

## Offline testing

- Automated tests never call Google, Secret Manager, or GCS; `make test` and
  default `make run` remain offline.
- Fake and real adapters share the same protocol contract: create-only writes,
  generation-matched deletes/copies, missing-object tolerance, and failure
  injection.
- `GoogleCloudStorage` is tested against an injected fake bucket/blob SDK seam
  covering metadata, preconditions, pagination, trailing-slash isolation,
  error mapping, and message sanitization.
- Account-deletion tests cover prefix isolation (`alice` vs `alice-2`), legacy
  stems, marker-last partial failure and retry idempotence, concurrent upload
  abort on the second list pass, purge warnings, cookie clearing, and stale
  session write rejection.

## Drift and warning signals

- `google-cloud-storage` version changes or `copy_blob` precondition/metadata
  behavior changes.
- Bucket IAM, uniform access, versioning, retention/soft-delete, or location
  changes.
- Listing semantics changing for `/` folder markers, pagination, or trailing
  slash prefixes.
- GCS error classes/messages changing such that 404/412 mapping or sanitization
  drifts.
- Any real cloud calls appearing in automated tests or default local runs.
- Published objects drifting away from `private, max-age=0` cache-control
  metadata or Cloudflare Cache Rule exclusions/TTLs changing.
