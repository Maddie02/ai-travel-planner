# AI Travel Planner — Agent Guide

Monorepo for an MVP city trip planner. Read the guide for the app you are working in:

- Backend (FastAPI): [`apps/api/AGENTS.md`](apps/api/AGENTS.md)
- Frontend (Next.js): [`apps/web/AGENTS.md`](apps/web/AGENTS.md) and [`apps/web/README.md`](apps/web/README.md)

## Shared rules

- Specs live in `docs/` and are the source of truth: `MVP_PRODUCT_FLOW.md` (scope), `TRIP_WIZARD_SPEC.md` (inputs; wins conflicts), `AI_PLANNING_ARCHITECTURE.md` (API contract, errors, planning). `docs/design/` is visual reference only.
- Work from one GitHub issue at a time; issues are split into `[FE]` and `[BE]`.
- Workflow, branch/commit naming, and CI checks: [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md). CI must pass before merging into `main`.
- API keys (Geoapify, Gemini) live only in `apps/api/.env`. Never commit them or expose them to the frontend (`NEXT_PUBLIC_*`).
- Stay within MVP scope: no accounts, persistence, hotels, prices, PDF export, or sharing unless an issue says so.
