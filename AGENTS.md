# AGENTS.md — ograph.blog OpenGraph Management App

Read `DECISIONS.md` and `PLAN.md` at session start. `DECISIONS.md` records settled architectural choices (including the atomic-publish mechanism); `PLAN.md` holds the approved milestone-level roadmap from walking skeleton to v1.

## 1. Mission, Scope, and Decisions

**Mission:** A Cloud Run-hosted, Cloudflare-fronted multi-user app for atomically managing per-user OpenGraph preview cards (`cards/<file>.html` + per-card `content/<file>.pdf`) with reusable `card_art/<file>` assets in the `ograph.blog` GCS bucket. Allowlisted Google users manage their own namespace; publishing makes card HTML, its PDF, and referenced art publicly visible together and valid in the external previewer; deleting a card removes card + PDF atomically while preserving art; account deletion removes all user objects.

**Supported surface & runtime:**
- Backend: Python 3.13 on Google Cloud Run, FastAPI JSON API, GCS client, server-side Google Identity Services (GIS) token verification, signed `HttpOnly` session cookie, CSRF protection. Managed with standard `venv` + `pip` (no `uv`).
- Frontend: Static HTML + Alpine.js calling the JSON API; minimal standalone JS (no Node/ESLint toolchain); CSS in four cascade layers (`base/tokens`, `layout`, `components`, `utilities`). No SPA framework/build step, no Jinja2, no HTMX.
- Storage & CDN: GCS bucket `ograph.blog` behind Cloudflare; public unauthenticated reads for social crawlers, owner-only writes.
- Previewer: Separate, read-only foreign app (Python stdlib-only) used strictly as an external validator and URL-contract reference—never modified, imported, or coupled, and always run manually by the human.

**Explicit non-goals:** Open sign-up beyond the allowlist; in-place editing/replacing of `card_art`, PDFs, or cards (card changes are delete-and-recreate); reusable/shared PDFs; non-PDF linked content in v1; SVG or non-PNG/JPEG/WEBP art; multiple images per card; cross-user access; legacy path redirects; automatic deletion of orphaned art; changes to the previewer.

**Scope control:** Any scope, roadmap (`PLAN.md`), or boundary change requires an explicit proposal and human approval before editing.

## 2. Paired Commitments

- **Human:** Define scope/surface/non-goals; approve `PLAN.md`, increment proposals, and boundary changes; review risky interfaces rather than rubber-stamping; run the foreign previewer manually; answer blockers promptly; keep decisions in `DECISIONS.md`; allow autonomous test runs; reject vague proposals.
- **Agent:** Propose before production edits; implement small increments against `PLAN.md`; preserve behavior unless change is approved; prefer clear, pure helpers; verify every increment; report failures honestly; never weaken tests; stop on fail-closed or thrash conditions.

## 3. Boundaries and Architecture

- **Pure domain core (`src/ograph/domain/`):** Zero I/O, no FastAPI, GCS, `httpx`, or filesystem imports. Owns namespace/path rules (`<user>/cards/<file>.html`, `<user>/card_art/<file>`, `<user>/content/<file>.pdf`), allowlist/ownership checks, raster art (PNG/JPEG/WEBP) & PDF validation, app-generated card HTML with implied canonical links, orphan-art calculation, referenced-art deletion guards, and atomic publish/delete state transitions. Must run and test without network, filesystem, runtime, or API mocks.
- **Shared pure helpers (`src/ograph/helpers/`):** Pure utilities only. Every helper requires a clear name, an owner, and a real reuse or testability reason.
- **Thin adapters (`src/ograph/adapters/`):** Own all external I/O, framework/runtime APIs, process/shell calls, and privileged permissions:
  - `api/` — Single external HTTP entry point (FastAPI JSON API, session cookies, CSRF).
  - `gcs.py` — Scoped GCS client for `ograph.blog`.
  - `gis.py` — Server-side GIS token verification.
  - `cloudflare.py` — Scoped Cloudflare cache-purge client.
  - `logging.py` — Single structured logging boundary.
- **Static frontend (`static/`):** Static HTML, Alpine.js, and 4-layer CSS consuming `api/`.
- **Import direction:** Strictly one-way from `adapters/` → `domain/` and `helpers/`. Pure layers never import adapters or runtime-specific types/APIs.

## 4. Increment Loop, Definition of Ready, and Stop Conditions

- **Loop:** Propose against `PLAN.md` → wait for approval → implement only the approved increment → run verification → report.
- **Definition of Ready:** No production edit begins until the proposal states: exact files to create/modify; interfaces and data shapes; increment non-goals; boundary/dependency impact; verification commands; and how the increment proves design viability.
- **Review granularity:** Review new boundaries, public interfaces, permissions, and high-risk files one file at a time. Batch low-risk internal edits once boundaries are proven.
- **Evidence:** No "done" claim without verification output. Explicitly report unverified behavior and any modified or deleted test assertions.
- **Pre-edit stop conditions (fail closed):** Stop and ask if scope or verification is undefined, a boundary is unclear or needs a new dependency/permission, pure logic requires mocks, tests would be weakened, or hidden scope appears.
- **Mid-loop thrash circuit-breaker:** If two consecutive attempts fail to resolve the same test or verification failure, stop editing and report root-cause hypotheses plus the smallest decision needed to proceed.

## 5. Testing and Architecture Guards

- **Autonomous tests (`tests/unit/`, `tests/integration/`):** Feature/unit tests may be authored and run autonomously. Never weaken an existing assertion. Add a direct unit test for every new pure helper or domain behavior.
- **Offline requirement:** Automated tests must never call real Google, GCS, or Cloudflare. Test thin adapters against offline fakes with failure injection (proving readers see only complete prior state, complete new state, or absence—never a partial bundle).
- **Protected architecture guards (`tests/guards/`):** Enforce one-way imports, forbidden runtime/I/O imports in `domain/` and `helpers/`, absence of in-place edit endpoints for art/PDF/cards, 4-layer CSS cascade order, and bucket/permission invariants. Guard edits require explicit human review; they are excluded from autonomous test editing.
- **Verification commands:**
  - Offline suite `[Assumption]`: `make test` (unit, integration, and `tests/guards/`)
  - Foreign previewer (manual only): `make -C ~/Development/preview-card-previewer run`
  - Live checks (manual/post-deploy): `/api/inspect?card=<user>/cards/<card>&refresh=1`, unauthenticated `curl -I` on public card/art/PDF URLs, `gcloud storage ls gs://ograph.blog/<user>/`.
- **Guardrails:** Treat size/complexity limits as guardrails, never targets to game. Readability and behavior preservation win.

## 6. Contracts and Documentation

- **External contracts (`docs/contracts/`):** Maintain short contract docs for unstable external surfaces (`gis.md`, `gcs.md`, `cloudflare.md`, `previewer.md`) covering assumptions, owning adapter, failure behavior, and drift/warning signals. Update the contract in the same increment as any dependency or URL-contract change.
- **Python docstrings (strict):** Every module, class, function, and method in `src/` must have a complete Google-style docstring covering purpose, `Args`, `Returns`, `Raises`, contracts, invariants, and non-obvious edge cases. Keep docstrings accurate and in sync with code changes (enforced via `ruff` docstring rules).
- **JSDoc (strict):** Every standalone JS file, exported symbol, function, and Alpine component/store helper in `static/` must have complete JSDoc (`@param`, `@returns`, `@throws` where applicable, plus state/side-effect invariants).
- **Formatting:** Prefer readable formatting over exploded call expressions or code golf.

## 7. Tooling

### Non-paged git output

- Disable git's interactive pager in all shell commands and checks so pagers do not stall execution or break chained output. Use `git --no-pager <subcommand>` (e.g., `git --no-pager diff --stat`, `git --no-pager log -n 5`) or prefix commands with `GIT_PAGER=cat`. Do not rely on `PAGER=cat` alone (it does not override `core.pager`), and do not modify global `core.pager` settings.
