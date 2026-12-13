# AI Travel Planner

An AI-powered city trip planner that generates personalized, day-by-day
itineraries for a single city (1–5 days). Users choose a city, dates, and
preferences; the backend fetches real places from Geoapify, asks Google Gemini
to select and group them into days, estimates travel times, and the frontend
displays the plan on an interactive MapLibre map.

The LLM only chooses among real places returned by Geoapify — it never invents
locations, coordinates, or travel times.

> **Status:** In development. Setup is done; features are being built issue by issue.

## Tech Stack

| Layer            | Technology                                      |
| ---------------- | ----------------------------------------------- |
| Frontend         | Next.js, TypeScript, Tailwind CSS, shadcn/ui    |
| Backend          | Python, FastAPI, Pydantic                       |
| AI               | Google Gemini API (behind a provider interface) |
| Places & routing | Geoapify (geocoding, places, routing)           |
| Map rendering    | MapLibre GL + OpenFreeMap tiles (free, no key)  |
| Persistence      | None for the MVP (no accounts, no saved trips)  |

All external services are used on free tiers; no credit card is required.

## Repository Structure

```
ai-travel-planner/
├── apps/
│   ├── web/          # Next.js + TypeScript frontend (see apps/web/README.md)
│   └── api/          # Python + FastAPI backend (see apps/api/README.md)
├── docs/             # Product/technical specs; docs/design/ has the design screenshots
├── .github/          # CI workflow, PR template, CONTRIBUTING.md
├── AGENTS.md         # Conventions for AI coding assistants (also useful for humans)
└── package.json      # Root scripts: run both apps with one command
```

## Documentation

Read in this order:

1. [`docs/MVP_PRODUCT_FLOW.md`](docs/MVP_PRODUCT_FLOW.md) — product goal, scope, user flow.
2. [`docs/TRIP_WIZARD_SPEC.md`](docs/TRIP_WIZARD_SPEC.md) — wizard fields and validation rules (source of truth for inputs).
3. [`docs/AI_PLANNING_ARCHITECTURE.md`](docs/AI_PLANNING_ARCHITECTURE.md) — backend design, API contract, planning algorithm.

## Contributing

See [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) for the workflow and the checks CI runs.

## Getting Started

### 1. Prerequisites

- **Node.js 20+** and npm (`apps/web/.nvmrc` pins 20; with nvm: `nvm use` in `apps/web`).
- **uv** for the backend (only needed if you run the API): `brew install uv` or see [uv docs](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/Maddie02/ai-travel-planner.git
cd ai-travel-planner
npm install          # root tools (concurrently)
```

### 2a. Frontend only (no API keys needed)

Use this for UI work (wizard, itinerary, map).

```bash
npm run setup:web
cp apps/web/.env.example apps/web/.env.local
npm run dev:web      # http://localhost:3000
```

> Mock API responses are added in #44. Until then, pages that need data show placeholders, and `NEXT_PUBLIC_USE_MOCKS` has no effect.

### 2b. Full stack (frontend + backend)

Needs your own free API keys in `apps/api/.env`:

- **Geoapify** (city search, places, routing): sign up at https://myprojects.geoapify.com → _Create project_ → copy the key from _API Keys_.
- **Gemini** (needed from issue #38): https://aistudio.google.com/apikey → _Create API key_. Do not enable billing.

```bash
npm run setup                                   # frontend + backend dependencies
cp apps/api/.env.example apps/api/.env          # then fill in the keys
cp apps/web/.env.example apps/web/.env.local
npm run dev                                     # starts both apps
```

- Frontend: http://localhost:3000
- Backend: http://localhost:8000 (interactive API docs at http://localhost:8000/docs)
- Check the key works: http://localhost:8000/api/destinations/search?q=Lisb

Logs from both apps appear in one terminal, prefixed `[api]` and `[web]`; Ctrl+C stops both.
Run one app only with `npm run dev:api` or `npm run dev:web`.

### 3. Pick an issue

Issues are split into `[FE]` and `[BE]`; each lists its dependencies, specs, and (for FE) design screenshots.
Start with an issue whose dependencies are closed, branch from `main`, and follow [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md).

### Editor (VS Code)

Accept the recommended extensions when prompted. The workspace settings point Python to `apps/api/.venv` (run `npm run setup:api` first).

Per-app details: [`apps/api/README.md`](apps/api/README.md), [`apps/web/README.md`](apps/web/README.md).
