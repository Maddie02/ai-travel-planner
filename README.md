# AI Travel Planner

An AI-powered city trip planner that generates personalized, day-by-day
itineraries for a single city (1–5 days). Users choose a city, dates, and
preferences; the backend fetches real places from Geoapify, asks Google Gemini
to select and group them into days, estimates travel times, and the frontend
displays the plan on an interactive MapLibre map.

The LLM only chooses among real places returned by Geoapify — it never invents
locations, coordinates, or travel times.

> **Status:** Early setup. Backend and frontend are scaffolded (see `apps/api/README.md` and `apps/web/README.md`); features are being built.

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
│   ├── web/          # Next.js + TypeScript frontend
│   └── api/          # Python + FastAPI backend
├── docs/             # Product and technical specifications
├── .gitignore
└── README.md
```

## Documentation

Read in this order:

1. [`docs/MVP_PRODUCT_FLOW.md`](docs/MVP_PRODUCT_FLOW.md) — product goal, scope, user flow.
2. [`docs/TRIP_WIZARD_SPEC.md`](docs/TRIP_WIZARD_SPEC.md) — wizard fields and validation rules (source of truth for inputs).
3. [`docs/AI_PLANNING_ARCHITECTURE.md`](docs/AI_PLANNING_ARCHITECTURE.md) — backend design, API contract, planning algorithm.

## Contributing

See [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) for the workflow and the checks CI runs.

## Getting Started

Requirements: Node.js 20+, npm, and [uv](https://docs.astral.sh/uv/).

```bash
npm install                                     # root tools (concurrently)
npm run setup                                   # install frontend + backend dependencies
cp apps/api/.env.example apps/api/.env          # add your Geoapify / Gemini keys
cp apps/web/.env.example apps/web/.env.local    # frontend config (mocks on by default)
npm run dev                                     # starts both apps
```

- Frontend: http://localhost:3000
- Backend: http://localhost:8000 (API docs at http://localhost:8000/docs)

Logs from both apps appear in one terminal, prefixed `[api]` and `[web]`; Ctrl+C stops both.
To run one app only: `npm run dev:api` or `npm run dev:web`.

Per-app details: [`apps/api/README.md`](apps/api/README.md), [`apps/web/README.md`](apps/web/README.md).
