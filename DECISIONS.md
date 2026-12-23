# DECISIONS.md — Architectural & Process Decisions

Read at session start alongside `AGENTS.md` and `PLAN.md`. Append new entries when architectural choices are settled; do not silently reverse settled decisions without an explicit proposal and approval.

## Settled Decisions (Bootstrap)

1. **Runtime & Packaging:** Python 3.13 on Google Cloud Run, managed with standard `venv` + `pip` and pinned `requirements*.txt` files. No `uv`.
2. **Frontend & Tooling:** Static HTML + Alpine.js calling the FastAPI JSON API, with minimal standalone JS and 4-layer CSS (`base/tokens`, `layout`, `components`, `utilities`). No SPA framework, no build step, no Jinja2, no HTMX, and no Node/ESLint toolchain.
3. **CRD-Only Semantics:** Cards and `card_art` are Create, Read, Delete only—no in-place editing or replacement. Card changes are delete-and-recreate.
4. **Foreign Previewer:** The previewer (`~/Development/preview-card-previewer`) is a separate, read-only, Python stdlib-only foreign app. It is never modified, imported, or coupled to this repo, and is always run manually by the human (`make -C ~/Development/preview-card-previewer run`).
5. **Delivery Order:** Run a no-code UI Design Interview (`docs/ui_design.md`) in Milestone 2 before building CRD endpoints, then deliver Milestones 3–6 as thin vertical slices (JSON API + static Alpine.js UI together).
6. **V1 PDF Staging:** Use a dedicated staging prefix inside the `ograph.blog` GCS bucket for v1, explicitly accepting public-read exposure of staged files in v1. Planned post-v1 migration: dedicated per-user private staging buckets.
7. **Documentation Standard:** Require strict Google-style Python docstrings in `src/` (enforced via `ruff`) and complete JSDoc for all standalone JS and Alpine helpers in `static/`.

## Pending Decisions (To Be Settled in Milestone 0)

- **Atomic-Publish / Delete Mechanism:** Exact GCS strategy (e.g., generation-checked two-phase write or manifest/pointer) providing observable all-or-nothing publish/delete semantics.
- **GCS Namespace Scaffold:** Exact convention for verifying/initializing a user's namespace on first login in a flat object store.