# UI Design — ograph.blog OpenGraph Management App

Approved through the Milestone 2 UI Design Interview (Round 1–3). This document
locks the UX, navigation, visual, state, and UX-to-API decisions before CRD
endpoint and screen work begins in Milestones 3–6.

## 1. Purpose, Scope, and Design Principles

- Static HTML + Alpine.js (`@alpinejs/csp`, vendored locally under `static/`) with
  no SPA framework, no build step, no Jinja2, and no HTMX.
- CSS uses four cascade layers in order: `base/tokens`, `layout`, `components`,
  `utilities`.
- CRD-only: cards and card art are Create, Read, Delete only. No edit/replace
  controls exist anywhere in the UI; changes are delete-and-recreate.
- Responsive, keyboard accessible, and safe for public-sharing workflows.
- All external links open in a new tab with `target="_blank" rel="noopener noreferrer"`.
- The foreign previewer is not embedded in v1; validation errors are explained
  from our own contract rules. Previewer runs remain manual after deploy.
- Listings ignore object keys ending in `/` (folder markers). Automation never
  modifies `_namespace.json`, `_staging/`, orphan art, or legacy objects.
- Non-goals: open sign-up, in-place art/PDF/card edits, shared/reusable PDFs,
  non-PDF linked content, SVG art, multiple images per card, cross-user access,
  legacy path redirects, automatic orphan-art deletion, batch operations, search
  beyond the orphan filter, inline PDF preview, and drag-and-drop uploads in v1.

## 2. Terminology and State Vocabulary

Always distinguish:

- `namespace_slug` — the user's public namespace prefix (e.g. `maxutilitarian`),
  owned by the signed-in principal in the private namespace directory and used
  in URL templates: `https://ograph.blog/<namespace_slug>/cards/<card_slug>.html`.
- `card_slug` — a card stem matching `^[a-z0-9-]+$` (e.g. `smoke-test`), paired
  1:1 between `cards/<card_slug>.html` and `content/<card_slug>.pdf`.

UI state labels:

- `Live` — card HTML exists with a matching `content/<card_slug>.pdf`.
- `Incomplete` — card HTML exists without a matching PDF (covers legacy and
  failed/partial publish states).
- `Dangling PDF` — `content/<card_slug>.pdf` exists without
  `cards/<card_slug>.html`; blocks publishing that `card_slug` with `409`.
- `Orphan art` — an owned `card_art/` object not referenced by any owned card
  HTML; safe to delete, never deleted automatically.

## 3. Visual Language and CSS Layers

- Light theme only; no dark mode.
- System font stack; neutral slate/stone palette; one blue/teal accent for
  primary actions and links; semantic green/amber/red status colors.
- Accessible contrast: all text, helper text, and status pills meet at least
  **4.5:1** contrast.
- 4px spacing scale; 8px corner radii; breakpoints at **720px** and **1024px**.
- Layer ownership:
  - `base/tokens` — reset/base element styles, color/typography/spacing/radius
    tokens, focus-visible ring, reduced-motion handling.
  - `layout` — app shell, header, mobile drawer, page grids, card/art lists,
    responsive breakpoints.
  - `components` — buttons, tabs, pills, banners/alerts, modals, form fields,
    file pickers, copy controls, empty/loading states.
  - `utilities` — small single-purpose helpers (visually hidden, text truncation,
    spacing helpers) with no component definitions.

## 4. App Shell, Navigation, and Identity

### Unauthenticated

- Landing view served at `/` with the GIS sign-in card (Section 5).

### Authenticated

- Top bar: brand, four tabs — `Cards`, `Card Art`, `PDF Staging`, `Account` —
  and right-side identity chip plus **Sign out**.
- Hash routes: `#/cards` (default after sign-in), `#/card-art`, `#/staging`,
  `#/account`.
- Mobile (below 720px): tabs collapse into a hamburger drawer. Drawer closes on
  navigation and on `Escape`, and restores focus to the triggering control.
- Identity chip shows `email · namespace_slug` on desktop and `namespace_slug`
  on mobile. No copy button in the header.
- Sign out: immediate, no confirmation modal. CSRF-protected `POST`, destroys
  only the session (no GCS changes), calls
  `google.accounts.id.disableAutoSelect()`, and returns to `/`.
- No Alpine inline JS expressions: components use `Alpine.data()` /
  `Alpine.store()` so M3+ can serve a strict CSP without `'unsafe-eval'`.
  `docs/contracts/gis.md` (M3) must still record Google's documented GIS CSP
  allowances (`accounts.google.com/gsi/`). Exact vendored Alpine version is
  pinned in M3.

### Session expiry, CSRF, and auth errors

- On `401` (expired or invalid session): clear in-memory UI state, save the
  intended `#/...` hash route in `sessionStorage`, redirect to `/`, and show an
  amber banner: “Your session expired — sign in again to continue. Unsaved form
  entries were not kept.” Restore the stored hash route after successful
  sign-in. Do not claim unsaved input fields survive.
- On `403` (CSRF failure): handle in place with an error banner instructing the
  user to reload and retry. Do not wipe a valid session or label it “Session
  expired.”
- Sign-out and account deletion call `google.accounts.id.disableAutoSelect()`.

## 5. Landing and GIS Sign-In

- Centered minimal card: product name plus a concise 1–2 line description (no
  marketing feature bullets).
- Explanatory copy above the Google GIS button, rendered in its fixed-style
  iframe container without custom restyling.
- Inline alert area beneath the button with a retry action.
- Short note that access is restricted to allowlisted Google accounts.
- First sign-in for an admitted account with no namespace shows a namespace
  slug picker (`Create namespace`) with inline validation/conflict errors before
  the authenticated shell is entered; legacy allowed entries claim their
  existing namespace without the picker.
- Generic denial message: “This Google account is not authorized to access this
  app.”
- Distinct messages for expired/unverifiable token errors versus network or
  service errors.
- After successful sign-in, navigate to `#/cards` or the stored intended hash
  route.

## 6. Account View

Displays:

- Verified email.
- `namespace_slug` displayed as selectable plain text (no separate copy button;
  card/art actions provide their own URL copy controls).
- Public namespace URL prefix: `https://ograph.blog/<namespace_slug>/`.
- Active allowlist status.
- Short note that public URLs use the slug rather than the email.
- Asset summary with counts and jump links to `#/cards`
  (dangling PDFs/incomplete cards) and `#/card-art` (orphan art).

### Account deletion confirmation

- Accessible modal lists the full deletion scope: cards, PDFs, card art, staged
  PDFs, `_namespace.json`, folder markers, best-effort Cloudflare cache purge,
  and session invalidation.
- States plainly that it does **not** affect the user's Google account or the
  server allowlist entry, that signing in again requires choosing a fresh
  namespace slug, and that social-platform caches outside `ograph.blog` may
  linger briefly.
- Requires typing the `namespace_slug` to enable the destructive button; shows
  mismatch errors inline; initial focus is on **Cancel**.
- On success: clear state, call `disableAutoSelect()`, return to `/`, and show
  the notice “Namespace and all files deleted” via a pop-on-read
  `sessionStorage` flag (survives one redirect/reload without leaving a
  bookmarkable query parameter). If the response includes
  `warnings: ["cache_purge_failed"]`, the landing view also shows an amber
  best-effort purge warning beside the success notice. The identity remains
  allowlisted; signing in again prompts for a fresh namespace slug and
  non-destructively scaffolds that empty namespace.
- Partial failure: stay signed in, show a partial-failure/error state
  (`role="alert"`), and do not redirect as if deletion succeeded.

## 7. Cards View (`#/cards`)

- Lists owned `cards/` entries by `card_slug` only, ignoring `/`-suffixed folder
  markers, alphabetically sorted. No HTML parsing for titles/descriptions in
  this list. Rows display the compact path `cards/<card_slug>.html` with CSS
  ellipsis (full URL remains in Copy/Open actions and title attribute), keeping
  long URLs inside compact grid cards.
- Status pills: `Live` (green) when matching PDF exists; `Incomplete` (amber)
  when no matching PDF exists.
- Row actions:
  - **Copy card link** — copies
    `https://ograph.blog/<namespace_slug>/cards/<card_slug>.html`; clipboard
    error shows selectable input plus inline error. For `Incomplete` cards show
    a subtle warning or confirmation before copying so a card with a missing PDF
    is not shared accidentally.
  - **Open card** — enabled for `Incomplete` cards.
  - **Open PDF** — disabled when missing; opens in a new tab.
  - **Delete** — destructive modal.
- No separate Copy PDF link button in v1.
- Tab badge: optional subtle amber count badge for namespace notices.

### Card delete modal

- Lists `card_slug`, card HTML URL, and paired PDF URL when present.
- States explicitly that card HTML and, when present, the paired content PDF are
  permanently deleted and cannot be undone, that the PDF is not returned to PDF
  Staging, that card art is never deleted, and that Cloudflare purge is
  best-effort (non-fatal warning if purge fails); uses Confirm/Cancel with
  initial focus on **Cancel**.
- No typed slug required (reserved for account deletion).
- For `Incomplete` cards, states clearly that only HTML exists and passes the
  expected PDF absence/generation to the server; if a PDF appears concurrently
  before confirm, the server returns `409` and the UI refreshes instead of
  silently deleting it.
- Uses idempotent delete-by-slug; never touches `card_art/`.

### Namespace notices (only when issues exist)

- `Dangling PDF`: lists `card_slug`, PDF URL with **Open PDF**, explains it
  blocks publishing that slug (`409`), and offers distinct **Clean up PDF**
  action. Modal states it deletes only `content/<card_slug>.pdf` with a
  generation precondition, triggers best-effort Cloudflare purge of the PDF URL
  (non-fatal warning on failure), and never touches HTML or art. On `409` (HTML
  appeared), show conflict message and refresh.
- `Incomplete card`: summarizes and links/jumps to the Cards row; no duplicate
  delete button in notices. Legacy objects such as
  `maxutilitarian/cards/abstract-scene-2.html` are never auto-modified and can
  be removed only through explicit user-initiated delete from the Cards list.

## 8. Card Art View (`#/card-art`)

### Upload

- Standard accessible file picker only; no drag-and-drop in v1.
- Accepts `.png`, `.jpg`, `.jpeg`, `.webp`.
- Editable target filename defaults to the local basename and follows
  `domain/cards.py` safe-filename rules.
- Client-side preflight before enabling upload:
  - thumbnail preview;
  - sniffed format/magic-byte check and extension-mismatch check;
  - pixel dimensions and aspect-ratio check against the previewer pass window.
- Rules copied verbatim from `docs/contracts/previewer.md` and
  `src/ograph/domain/cards.py`:
  - Supported formats: PNG, JPEG, WEBP only; SVG is rejected even when
    disguised.
  - Filename: must match `^[A-Za-z0-9][A-Za-z0-9._-]*$`; must not contain `/`,
    `\`, `..`, `?`, `#`, or NUL; must not start with `_` or equal reserved
    `_namespace.json`; extension must be `.png` (PNG), `.jpg`/`.jpeg` (JPEG), or
    `.webp` (WEBP) and match the sniffed format.
  - Maximum size: `5 * 1024 * 1024` bytes (5 MiB, 5,242,880 bytes); previewer
    hard-fails above `10 * 1024 * 1024` bytes.
  - Minimum dimensions: `600x315` pixels; previewer warns below `600x315` and
    fails below `300x157`.
  - Aspect ratio pass window: `1.80` to `2.05`; `1200x630` is the documented
    target, not a hard requirement.
- Note near the list/upload header: “Uploaded art cannot be replaced or
  overwritten in v1.”
- `image_alt` is entered at card creation, not art upload.

### List and references

- Items show thumbnail (served from public URL; load failures handled
  gracefully), filename, file size and pixel dimensions when available, and
  reference state: green `Used by N card(s)` with keyboard/touch-accessible card
  slug disclosure (inline or expandable, not hover-only tooltips) versus amber
  `Orphan — not referenced`.
- **Copy image URL** with copy fallback behavior; destructive **Delete**.
- `Orphans only` filter; default sort orphans first, then alphabetical.
- Empty states distinguish “No card art uploaded yet” from “No orphan art.”
- Reference tracking MUST resolve `og:image` references across all owned card
  HTML files, including pre-app legacy cards without custom metadata. References
  from `Incomplete` cards still count as referenced.
- For referenced art, **Delete** stays visible but disabled with visible inline
  text beside it: “Referenced by: `<card_slugs>`. Delete those cards first.”
  Do not rely on hover-only tooltips for disabled buttons.
- Deleting orphan art opens a modal naming filename, public URL, permanent
  deletion, and best-effort Cloudflare purge of the art URL (non-fatal warning
  if purge fails). Unexpected `409` shows an inline alert and refreshes the
  list.

### Duplicate filename conflict

- `409` duplicate filename alert preserves form state so the user can rename:
  “An art file named `<file>` already exists. Filenames are immutable; choose a
  different filename, or delete the existing file if it is unreferenced.”

## 9. PDF Staging View (`#/staging`)

- Persistent amber banner: v1 staged PDFs are publicly readable by URL if
  guessed; do not upload sensitive documents; private per-user staging is
  planned post-v1.
- Staged key convention:
  `<namespace_slug>/_staging/<card_slug>.pdf`, create-only (`409` if that staged
  PDF exists). `card_slug` is chosen up front and validated with the same
  `^[a-z0-9-]+$` and reserved-name rules as `domain/cards.py`.
- Upload form optionally pre-fills `card_slug` with a sanitized basename from
  the selected `.pdf` file; editable before upload.
- Upload preflight and limits (Section 10).
- Upload collision feedback: warn/block during staging upload if `card_slug`
  already exists in `cards/` (`Live` or `Incomplete`) or `content/`
  (`Dangling PDF`), with a link to `#/cards`, so users do not upload a large PDF
  only to hit `409` at publish.
- Alphabetical list (ignoring `/`-suffixed markers) with filename, `card_slug`,
  compact ellipsized path `_staging/<card_slug>.pdf` (full URL in title/actions),
  size, **Open PDF**, **Use for card**, and destructive **Delete**.
- Rows whose `card_slug` collides with an existing card/dangling PDF are flagged
  and **Use for card** is disabled or clearly flagged with a link to
  `#/cards`.
- **Use for card** switches to `#/cards` create panel with that staged PDF
  preselected via transient Alpine state or a cleanly parsed hash parameter;
  if that staged PDF no longer exists on refresh, degrade gracefully back to the
  selector.
- Delete modal: filename, public URL, notes best-effort Cloudflare purge and
  permanent removal of only the staged copy (published cards unaffected),
  initial focus on **Cancel**.

## 10. Upload Limits and Preflight

### Card art

- Client preflight: non-empty, supported extension/format/magic bytes,
  extension matches sniffed format, dimensions within `600x315` minimum and
  `1.80–2.05` ratio, size `<= 5 * 1024 * 1024` bytes.
- Server remains authoritative; definite client failures disable upload and
  server validation errors render inline.
- Size-cap rejection is an upload-size `413` (`art_too_large` when introduced);
  format, extension, dimension, aspect, and filename failures are domain
  validation `400` errors.

### PDF staging upload

- Accepts `.pdf`; no drag-and-drop in v1.
- Client preflight checks non-empty file, size `<= 20 MiB`
  (`20 * 1024 * 1024` bytes, headroom under Cloud Run's ~32 MiB HTTP/1 request
  limit), and `%PDF-` header; shows filename, size, target staging key, and the
  public-exposure reminder before enabling upload.
- Server enforces the cap with HTTP `413` and error code `pdf_too_large`;
  malformed/non-PDF content is a domain validation `400` (`invalid_pdf`).
- Staged PDFs are immutable: `409` conflict instructs the user to delete the
  staged PDF to replace it.

### Card description

- Live `n/200` counter during card creation; server `len()` is authoritative
  for the 200-character limit.

## 11. Create Card Panel (inside `#/cards`)

- No new tab; opened from Cards view **Create card** button.
- Inputs (each label has concise helper text and `aria-describedby`, with
  example placeholders where useful):
  - Staged PDF selector: “The PDF you uploaded in PDF Staging. On publish it
    becomes this card's linked PDF and is removed from staging.”
  - Read-only `card_slug` inherited from the selected staged PDF: “Public card
    path is cards/<card_slug>.html. The slug comes from the staged PDF and
    cannot be changed here.” Plus live URL preview labelled “Public card URL
    (the link you will share)”: `https://ograph.blog/<namespace_slug>/cards/<card_slug>.html`.
  - Existing owned art selector with thumbnail and filename: “The preview image
    shown in social cards. Choose an image already uploaded in Card Art
    (1200×630 recommended).” No inline art upload — if none, link to Card Art.
  - Title: “Headline shown on social previews (og:title).”
  - Description (`n/200` counter): “Short summary shown below the headline in
    social previews. Maximum 200 characters.”
  - Image alt text: “Describes the preview image for screen readers and social
    platforms (for example, ‘Teal and orange abstract brushstrokes’).”
  - PDF Staging `card_slug` helper: lowercase letters, digits, and hyphens only;
    used in the card URL and filename. Card Art target filename helper:
    filename under `card_art/`, immutable after upload, matching supported
    raster extension/format.
- **Publish card** button disabled while invalid or in flight; uses an in-flight
  flag and `aria-busy` to prevent double submission.
- Success panel: move focus to the success heading; show copyable live card URL,
  **Open card**, **Open PDF**, and links to Cards/Staging. Staged row disappears
  on clean success, or stays in PDF Staging with an amber warning if post-commit
  staged-PDF cleanup failed. Non-fatal purge warnings appear as amber banners.
- Failure/conflict handling preserves typed inputs on all failures:
  - `409 card_exists` — explains existing card and refreshes list.
  - `409 dangling_pdf` — links to `Cards → Namespace notices`.
  - `404` missing staged PDF or art — refresh selectors and clear only the stale
    selection.
  - Pre-commit failure preserves the staged PDF.
- **Use for card** handoff uses transient Alpine state or a cleanly parsed hash
  parameter and degrades gracefully if the staged PDF is gone on refresh.

## 12. Shared Components, Feedback, and Accessibility

- Buttons: primary, secondary, destructive, ghost; disabled states visible and
  explained with visible inline text where destructive actions are blocked.
- Modal behavior: accessible dialog semantics, initial focus on **Cancel** for
  destructive confirmations, focus trap and return focus on close; errors stay
  open inside modal.
- Copy actions: transient inline confirmation plus selectable fallback on
  clipboard error.
- Feedback semantics:
  - `role="alert"` for errors and partial/destructive failures.
  - `role="status"` (`aria-live="polite"`) for copy confirmations and
    non-urgent status updates.
  - Focus management on modal open/close and form submit outcomes.
- Banners persist until dismissed or next action; never report success when a
  destructive/publish operation failed partially.
- Empty states distinguish “nothing yet” from “no matching filter results.”
- All external links use `target="_blank" rel="noopener noreferrer"`.
- Keyboard focus-visible styles, drawer Escape/focus restore, reduced-motion
  support, and contrast >= 4.5:1 are mandatory.

## 13. Error and Feedback Matrix

| Condition | HTTP / shape | UI behavior |
| --- | --- | --- |
| Request/domain validation | `400` `{"error":{"code","message"}}` | Inline field/form errors; typed inputs preserved |
| Session expired/invalid | `401` | Save intended `#/...` hash in `sessionStorage`, redirect `/`, amber “session expired” banner; unsaved fields not kept |
| CSRF failure | `403` | In-place error banner asking reload/retry; do not label as session expired |
| Missing resource | `404` (`missing_staged_pdf`, `missing_art`) | Inline error; refresh selectors and clear stale selection only |
| Card exists / dangling PDF | `409` (`card_exists`, `dangling_pdf`) | Explain conflict; link to `#/cards` notices or refresh; inputs preserved |
| Duplicate immutable filename | `409` | Inline duplicate-filename alert; form state preserved for rename |
| Staged cleanup / art delete conflict | `409` | Inline alert and refresh affected list |
| Upload too large | `413` (`pdf_too_large`, later `art_too_large`) | Inline upload-size error; client preflight blocks first when possible |
| Storage/publish fatal failure | `500` (`storage_failure`, etc.) | Inline error (`role="alert"`); partial operation never reported as success |
| Non-fatal cleanup/purge failure | Success response `warnings[]` | Amber warning banner; operation remains committed/live |

## 14. UX-to-API Data Requirements (M3–M6 Input)

These are UX requirements, not endpoint signatures; exact interfaces are proposed
in each milestone.

- **Session/account**: verified email, `namespace_slug`, allowlist active state;
  sign-out CSRF POST; account deletion with typed `namespace_slug` confirm and
  scope; partial-failure reporting.
- **Cards list**: owned card entries derived from `cards/` keys ignoring `/`
  markers; `card_slug`, live URL, paired PDF presence/status; delete by
  `card_slug` with expected PDF absence/generation precondition; best-effort
  purge warning surfaced.
- **Namespace notices**: dangling PDFs (`content/` stems without card HTML) with
  generation for cleanup; incomplete cards (`cards/` without PDF); distinct
  cleanup endpoint verified to delete only the dangling PDF and conflict if HTML
  exists.
- **Card art list/upload/delete**: owned art metadata (filename, size, URL,
  dimensions when available), orphan/reference state, referencing card slugs,
  create-only upload with collision `409`, unreferenced delete guard, purge
  warning. **Reference resolution MUST parse `og:image` across all owned card
  HTML objects, including legacy cards without custom metadata; do not rely
  solely on metadata absent from legacy objects.**
- **PDF staging**: list staged PDFs ignoring `/` markers; create-only upload
  keyed by `<card_slug>.pdf`; delete staged PDF; collision flags against
  existing `cards/`/`content/`; public-exposure notice.
- **Create card**: staged PDF selector, owned art selector, `card_slug`, title,
  description (≤200 chars), `image_alt`; publish result with live URLs and
  warnings; conflict codes `card_exists`/`dangling_pdf`; missing codes; staged
  PDF preserved on pre-commit failure.
- **Common**: standard error envelope, explicit `warnings[]` on success,
  CSRF-protected mutating requests, session cookie behavior, `403` vs `401`
  distinction, upload `413` vs validation `400`.

## 15. Future Refactor Handoff (No M2 Refactoring)

Tracked recommendations for later milestones; no code changed in M2.

- **`src/ograph/adapters/api/app.py`**: currently combines request/response
  models, error handlers, stub auth dependency, route handlers, and app factory.
  Before M3 adds GIS/session/CSRF/static serving, split into
  `adapters/api/schemas.py`, `errors.py`, `deps.py`, route modules (e.g.
  `routes/cards.py`, `routes/health.py`), and a thin `app.py` wiring module.
- **`src/ograph/adapters/gcs.py`**: currently combines protocol, exceptions,
  `ObjectInfo`, in-memory fake, fault hooks, and publish executor. As listing,
  delete/staging/onboarding, and real GCS client arrive (M3–M6), split into a
  package (`protocol.py`, `memory.py`, real `client.py` in M6) and move the
  publish executor to a focused adapter module if it no longer fits storage.
- **Domain**: consider splitting `domain/cards.py` / `publishing.py` as art
  reference counting, deletion reconciliation, and account teardown arrive
  (M4–M6), while preserving zero-I/O pure-core rules and existing guards.
- Keep `opencode.json` untouched in M2; its `UI_SPEC.md` / `contracts/` path
  drift is handled in a separate commit before M3.
- Leave the Starlette/httpx TestClient deprecation warning unchanged for now; it
  is non-failing and test-only. Revisit when FastAPI/Starlette updates or if it
  becomes an error.
