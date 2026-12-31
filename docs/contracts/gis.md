# GIS Contract — Google Identity Services Sign-In

Read-only reference: Google Identity Services (GIS) web sign-in and server-side
ID-token verification. This contract records assumptions, the owning adapter,
failure behavior, security headers, and drift/warning signals.

## Owning adapter

- `src/ograph/adapters/gis.py` owns server-side ID-token verification and the
  offline `FakeGoogleTokenVerifier` used by tests.
- `static/js/gis.js` owns browser script loading, fixed-style button rendering,
  credential callback handoff, and `google.accounts.id.disableAutoSelect()`.
- `src/ograph/adapters/api/routes/auth.py` owns allowlist resolution, session
  creation, and onboarding.
- No Client Secret is used, read, or stored; `GOOGLE_CLIENT_ID` is a public Web
  Client ID supplied via configuration.

## ID-token verification rules

- Verify Google ID tokens with `google-auth` (`google.oauth2.id_token`), which
  checks the RS256 signature against Google JWKS, expiry, audience, and issuer.
- Accepted issuers: `accounts.google.com` and `https://accounts.google.com`.
- Audience must equal `GOOGLE_CLIENT_ID`.
- Require strict boolean `email_verified is True` and a non-empty `sub`; reject
  missing/unverified email or missing subject.
- Email matching normalizes strip/lowercase. When an allowlist entry specifies
  `sub`, the token must carry the exact matching `sub`; email alone never
  bypasses a mismatched sub. Unverified emails are rejected.
- The allowlist admits identities only: entries are `{email}` and/or `{sub}`.
  A legacy `namespace_slug` field is accepted only as a first-sign-in migration
  hint for an existing namespace; it is never ownership or per-request scope.
  Raw emails never appear in GCS paths.
- Namespace ownership is authoritative in the private namespace directory
  (`namespaces/directory.json` in `NAMESPACE_DIRECTORY_BUCKET`), keyed by Google
  `sub` and unique by slug. The signed session cookie carries only `email`,
  `sub`, and `csrf_token`; each protected request resolves the principal's
  namespace from the directory, and `GET /api/session` returns
  `authenticated: false` (clearing the cookie) when the namespace record is gone.
- Server-side transport wrapper uses the Python standard library with an
  explicit 5 second default timeout and returns status/data/case-insensitive
  headers; network, timeout, and HTTP errors map to `GisServiceUnavailable`.
- Successful certificate responses are cached in memory behind a thread-safe
  bounded cache (Cache-Control `max-age` clamped to 1 hour; failures and
  non-200 responses are never cached), so repeated sign-ins avoid re-fetching
  JWKS unless the cache expires or the process restarts.
- Verify both issuer spellings (`accounts.google.com` and
  `https://accounts.google.com`) in tests via offline verification.

## Browser integration and fixed-style container

- Load the GIS client only from
  `https://accounts.google.com/gsi/client` (dynamic script element, no
  self-hosted copy).
- `static/index.html` reserves a container (`#gis-signin-container`); GIS
  renders its fixed-style iframe button via
  `google.accounts.id.renderButton(container, {theme:"outline", size:"large",
  text:"signin_with", shape:"rectangular"})`. Do not restyle or replace the
  iframe internals; keep the container available for a retry.
- `google.accounts.id.initialize({client_id, callback})`; callback sends only
  the encoded credential to `POST /api/auth/google` as JSON.
- Sign-out and account deletion call
  `google.accounts.id.disableAutoSelect()` so the browser does not immediately
  auto-sign back in.
- `POST /api/auth/google` requires `Content-Type: application/json`; when an
  `Origin` header is sent it must match `APP_ORIGIN` (login CSRF/config-leak
  guard). `GET /api/config` returns only `google_client_id`.

## Required security headers

- `Cross-Origin-Opener-Policy: same-origin-allow-popups` on responses so the GIS
  popup can return credentials.
- Strict CSP without `'unsafe-eval'` and with no app-authored inline scripts,
  inline styles, or `style=""` attributes. Permitted GIS allowances verified
  against Google's current GIS setup documentation:
  - `script-src 'self' https://accounts.google.com/gsi/client`
  - `frame-src https://accounts.google.com/gsi/`
  - `connect-src 'self' https://accounts.google.com/gsi/`
  - `style-src 'self' https://accounts.google.com/gsi/style`
  - No `img-src` allowance is required by Google's documented GIS directives;
    the app keeps `img-src 'self' data: https://ograph.blog` for its own
    thumbnails.
  - Baseline directives: `default-src 'self'`, `base-uri 'self'`,
    `form-action 'self'`, `object-src 'none'`, `frame-ancestors 'none'`.
  - Note: GIS may inject inline styles from its script; if the fixed button
    reports CSP style violations in manual browser testing, a documented
    per-response nonce or Google's documented adjustment is required rather
    than enabling app-authored inline styles or `'unsafe-eval'`.

## Failure modes and user messages

- `GisTokenInvalid` (malformed, expired, invalid signature/audience/issuer, or
  unverified email) → API `401` `google_token_invalid`; UI message: “Your Google
  sign-in token could not be verified. Please try again.”
- Not allowlisted → API `403` `not_authorized`; exact UI denial: “This Google
  account is not authorized to access this app.”
- `GisServiceUnavailable` (network/timeout/JWKS/HTTP failure) → API `503`
  `google_service_unavailable`; UI message: “Google sign-in is temporarily
  unavailable. Please try again.”
- Admitted principal with no namespace → sign-in returns
  `{"authenticated": false, "onboarding_required": true}` with no cookie and no
  marker. The frontend asks for a slug and resubmits the same GIS credential
  plus `namespace_slug`; success creates the namespace directory record, then
  the marker, then issues the session cookie.
- Invalid slug → `400 invalid_namespace`; slug already used →
  `409 namespace_taken`; directory owner conflict → `409 namespace_conflict`;
  attempting a second namespace for the same principal → `400
  namespace_already_set`; marker failure rolls back a newly created directory
  record.
- Legacy allowlist `namespace_slug` entries claim that existing namespace
  automatically on first sign-in (no picker). All existing markers are
  validated non-destructively as before.
- Onboarding marker malformed/unsupported → API `500` `namespace_invalid`; no
  session cookie is issued. Storage failures → API `503` `onboarding_failed`;
  no session cookie is issued.
- Missing/invalid session on protected API → `401`:
  frontend clears state, saves intended `#/...` hash in `sessionStorage`,
  redirects `/`, shows amber banner (“Your session expired — sign in again to
  continue. Unsaved form entries were not kept.”), and restores the hash after
  sign-in. `403 csrf_failed` shows an in-place reload/retry error instead of
  clearing the session.

## Offline testing

- Automated tests never contact Google. `FakeGoogleTokenVerifier` maps test
  tokens to `VerifiedIdentity` or configured exceptions.
- The real verifier is tested with injected offline verification callables and
  transport failures to prove audience/issuer/email_verified/sub checks and
  error classification.

## Drift and warning signals

- Google GIS setup/CSP/COOP documentation changes, or changes to
  `accounts.google.com/gsi/` CSP paths.
- `google-auth` or `@alpinejs/csp` version updates.
- Browser console CSP violations, blocked GIS iframe/popup, or `disableAutoSelect`
  regressions during manual walkthrough.
- Any change to the verified issuer list or ID-token claim shape.
