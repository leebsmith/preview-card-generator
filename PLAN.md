# PLAN.md — ograph.blog OpenGraph Management App Roadmap

This is the approved milestone-level roadmap from scaffold to v1. Exact filenames, function signatures, and internal layouts are proposed per increment under the Definition of Ready in `AGENTS.md`. Scope or milestone changes require explicit human approval.

## Milestone 0: Prerequisites, IAM, and Core Decisions (No App Code)

* **Goal / Observable Outcome:** Infrastructure permissions are confirmed and foundational architectural choices are recorded in `DECISIONS.md`.
* **Work:**
  * Verify GCS bucket `ograph.blog` permissions: public unauthenticated reads for social crawlers; service account write/delete scoped strictly to `ograph.blog`.
  * Verify Cloudflare cache-purge credentials (scoped to `ograph.blog` zone) and Google Identity Services (GIS) OAuth client ID.
  * Settle and record in `DECISIONS.md`:
    1. Exact atomic-publish/delete mechanism for GCS (e.g., generation-checked two-phase write or manifest/pointer).
    2. Dedicated PDF staging prefix inside `ograph.blog` for v1 (accepting public-read exposure of staged files in v1), with an explicit planned migration to dedicated per-user private staging buckets post-v1.
    3. User namespace "scaffold" convention in GCS (since GCS is a flat object store).
* **Risks Retired:** Eliminates cloud permission surprises and locks down the atomic-publish and staging invariants before code is written.
* **Verification:** Manual `gcloud storage` / Cloudflare token checks; `DECISIONS.md` reviewed and approved.

## Milestone 1: Walking Skeleton (Falsification Increment)

* **Goal / Observable Outcome:** Prove the pure-core vs. thin-adapter architecture and all-or-nothing atomic card publishing offline.
* **Boundaries & Contracts Introduced:**
  * `src/ograph/domain/cards.py` (path rules, raster/PDF validation, card HTML generation with implied canonical links).
  * `src/ograph/adapters/gcs.py` (storage protocol + in-memory fake with failure injection).
  * `src/ograph/adapters/api/app.py` (`POST /api/cards` with stubbed auth, `GET /health`).
  * `docs/contracts/previewer.md` (URL contract and zero-`FAIL`/zero-`WARN` OpenGraph meta requirements).
  * `tests/guards/test_architecture.py` (one-way import and forbidden-API guards).
* **Non-Goals Protected:** Zero cloud calls in tests; no mocks in pure domain tests; no in-place edit endpoints.
* **Verification:** `make test` passes, including failure-injection tests proving readers never see a partial bundle.

## Milestone 2: UI Design Interview (Design Decisions Only — No Code)

* **Goal / Observable Outcome:** Lock down all UX, navigation, and visual decisions in `docs/ui_design.md` before building any CRD endpoints or screens, so API response shapes match real user workflows.
* **Topics to Decide:**
  * Landing page / unauthenticated sign-in view (GIS button).
  * Navigation / menu structure (if any) and responsive layout.
  * Buttons, pills, and status indicators (e.g., orphan art warnings, staged PDF status, copyable live card URL).
  * Pre-existing bundle management (list cards, copy social-media deliverable link, delete with confirmation).
  * Card art management (upload, list, orphan detection warning, delete).
  * Dedicated PDF staging management (upload, list, delete staged PDFs) and card creation flow.
  * Account deletion confirmation flow.
* **Verification:** `docs/ui_design.md` reviewed and approved by human.

## Milestone 3: Identity, Allowlist, Sessions, CSRF, Onboarding & App Shell (Vertical Slice)

* **Goal / Observable Outcome:** Allowlisted Google users can sign in via the static landing page, establish a signed `HttpOnly` session with CSRF protection, and have their namespace verified/initialized on first login; non-allowlisted users are rejected.
* **Boundaries & Contracts Introduced:**
  * `src/ograph/adapters/gis.py` + `docs/contracts/gis.md` (server-side GIS token verification + offline fake).
  * Session cookie signing, CSRF middleware/dependency, allowlist/ownership enforcement, and post-login onboarding check.
  * Static app shell in `static/` (landing/sign-in page, Alpine.js bootstrap, and 4-layer CSS skeleton: `base/tokens`, `layout`, `components`, `utilities`).
  * Architecture guard in `tests/guards/` verifying the 4-layer `@layer` declaration order.
* **Risks Retired:** Auth bypass, cross-user mutation, CSRF vulnerabilities, and CSS cascade drift.
* **Verification:** `make test` covering allowlisted vs. rejected identities, CSRF checks, cross-user denial, and CSS layer guard + local browser sign-in walkthrough.

## Milestone 4: Reusable Card Art (CRD), Orphan Detection & Art UI (Vertical Slice)

* **Goal / Observable Outcome:** Authenticated users can upload reusable raster art (PNG/JPEG/WEBP), view owned art with reference/orphan warnings in the UI, and delete unreferenced art; deleting art referenced by any card is rejected.
* **Boundaries & Contracts Introduced:**
  * Art validation (MIME/magic-byte check, rejecting SVG/unsupported formats), listing, reference counting, and deletion guards in `domain/`.
  * JSON API endpoints for art upload, list (flagging orphans), and delete.
  * Alpine.js Card Art management view in `static/` matching `docs/ui_design.md`.
  * Architecture guard verifying no `PUT`/`PATCH` edit endpoints exist for `card_art`.
* **Non-Goals Protected:** No in-place art editing/replacement; no SVG; no automatic orphan deletion.
* **Verification:** `make test` verifying orphan listing excludes referenced art, referenced-art deletion fails, and invalid formats are rejected + local browser walkthrough.

## Milestone 5: Dedicated PDF Staging, Atomic Card CRD & Card UI (Vertical Slice)

* **Goal / Observable Outcome:** Users can manage a dedicated PDF staging area, create a card by combining a staged PDF + metadata + pre-existing owned art, receive the live canonical social-media deliverable link, and atomically delete a card + its PDF (leaving art intact and purging cache).
* **Boundaries & Contracts Introduced:**
  * Dedicated PDF staging lifecycle (upload to v1 staging prefix in `ograph.blog`, list/delete staged PDFs, atomic publish to `content/<file>.pdf` + `cards/<file>.html` → remove from staging; preserve staged PDF on failure).
  * Atomic card deletion (removes card HTML + PDF together, never touches `card_art`).
  * `src/ograph/adapters/cloudflare.py` + `docs/contracts/cloudflare.md` (cache purge on publish/delete + offline fake).
  * Alpine.js PDF staging, card creation, and pre-existing bundle management views in `static/`.
  * Architecture guard verifying no `PUT`/`PATCH` edit endpoints exist for cards or PDFs.
* **Risks Retired:** Partial bundles on failure, lost staged PDFs on publish failure, stale CDN cache after delete, missing/foreign art references.
* **Verification:** `make test` with failure injection on both publish and delete plus cache-purge assertions + local browser walkthrough.

## Milestone 6: Account Deletion, Real Cloud Adapters & Account UI (Vertical Slice)

* **Goal / Observable Outcome:** Users can delete their entire account from the UI (removing all owned cards, PDFs, art, and staged PDFs, plus cache purge and session invalidation), and real GCS/Cloudflare adapters are wired behind the tested protocols.
* **Boundaries & Contracts Introduced:**
  * `docs/contracts/gcs.md` and real GCS/Cloudflare adapter implementations alongside existing offline fakes.
  * Account deletion flow in `domain/`, `api/`, and `static/` (with confirmation flow per `docs/ui_design.md`) and failure-injection tests ensuring no orphaned user objects remain.
* **Work:**
  * In `src/ograph/adapters/api/routes/staging.py`, move synchronous `storage.head()`, `storage.write()`, and `_staged_items()` calls out of `async def upload_staging` into a worker thread before wiring real GCS network latency, and reduce `_read_bounded_pdf` peak buffering (`chunks` plus `b"".join(chunks)`) for concurrent 20 MiB uploads.
  * In `upload_staging`, turn a post-write `_staged_items()` failure into a non-fatal fallback returning the written object's metadata (`info`) so a listing hiccup after `storage.write()` does not return HTTP 500, and wrap non-precondition `StorageError` from `storage.write()` into `ApiError(500, "storage_failure", ...)` consistently with `storage.head()`.
  * In `execute_cleanup_plan()` (`src/ograph/adapters/gcs.py`), map `StoragePreconditionFailed` on `DeleteObject` to specific conflict codes (e.g., `staged_pdf_changed` / `pdf_changed`) instead of generic `"conflict"`.
  * Before wiring live GCS bucket access, decide whether `delete_card` and `cleanup_dangling_pdf` (`src/ograph/adapters/api/routes/cards.py`) should allow single-segment legacy non-strict stems (matching `GET /api/cards`'s `listing_card_url()` and Card Art's `validate_art_delete_filename()`) or stay strict `validate_slug()`.
* **Risks Retired:** Incomplete account teardown (including staged files) and drift between fake and real cloud adapter interfaces.
* **Verification:** `make test` passes offline; real adapter contracts verified against `docs/contracts/` + local browser walkthrough.

## Milestone 7: Cloud Run Deployment & Live End-to-End Verification

* **Goal / Observable Outcome:** App is live on Cloud Run behind Cloudflare, and a published card passes the external previewer with zero `FAIL`/`WARN`.
* **Work:**
  * Containerize with Python 3.13 + pinned `pip` requirements (`Dockerfile`).
  * Deploy to Cloud Run with scoped service account and environment secrets.
  * Size Cloud Run RAM and request concurrency for 20 MiB PDF uploads alongside Starlette's `SpooledTemporaryFile` (1 MiB in-memory threshold before disk spooling) and the upload read buffer (per the note in `src/ograph/adapters/api/routes/staging.py`).
* **Verification (Manual / Post-Deploy):**
  * Foreign previewer (run manually): `make -C ~/Development/preview-card-previewer run`
  * Live previewer check: `/api/inspect?card=<user>/cards/<card>&refresh=1` → zero `FAIL`/`WARN`.
  * Public unauthenticated `curl -I` on card HTML, art, and PDF URLs → `200 OK` and correct `Content-Type`.
  * Delete card → `curl -I` fails (404) and Cloudflare cache is purged.
  * `gcloud storage ls gs://ograph.blog/<user>/` confirms expected objects and clean account deletion.